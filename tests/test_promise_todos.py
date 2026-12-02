import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from workboard.app import create_app


class PromiseTodosTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.state = self.base / "state"
        self.client = TestClient(create_app(self.state, schedule=False), base_url="http://localhost")
        self.addCleanup(self.client.close)
        self.headers = {"X-Workboard-Token": self.client.get("/api/settings").json()["token"]}
        self.ok("PUT", "/settings", {"workspace": str(self.base / "虚构资料")})
        self.project = self.record("collection")
        self.events = f"/records/{self.project}/events"
        self.promised = {"event_date": "2026-12-04", "promise_date": "2027-01-16", "request_id": "promise"}

    def call(self, method, path, data=None):
        return self.client.request(method, "/api" + path, headers=self.headers, json=data)

    def ok(self, method, path, data=None):
        response = self.call(method, path, data)
        self.assertTrue(response.is_success, response.text)
        return response.json()

    def record(self, kind):
        return self.ok("POST", "/records", {"kind": kind, "date": "2026-12-03", "contract_number": kind,
                       "title": "虚构项目", "company": "示例客户", "request_id": kind})["id"]

    def test_promise_only_and_unchanged_legacy_timeline(self):
        old = {"event_date": self.promised["event_date"], "note": "普通进展", "request_id": "old"}
        previous = self.ok("POST", self.events, old)["timeline"][0]
        self.assertNotIn("promise_date", previous)
        self.assertEqual(self.ok("POST", self.events, {**old, "promise_date": None, "add_to_todos": False})["timeline"], [previous])
        event = self.ok("POST", self.events, self.promised)["timeline"][0]
        self.assertEqual(event["promise_date"], self.promised["promise_date"])
        self.assertEqual(event["note"], "")
        self.assertEqual(self.ok("GET", "/todos"), [])
        self.assertEqual(self.call("POST", self.events, {**self.promised, "add_to_todos": True}).status_code, 409)

    def test_retry_edit_and_backup(self):
        data = {**self.promised, "add_to_todos": True, "note": "客户书面确认", "payment": "1.200001"}
        event = self.ok("POST", self.events, data)["timeline"][0]
        self.assertEqual(self.ok("POST", self.events, data)["timeline"], [event])
        todo, = self.ok("GET", "/todos")
        self.assertEqual((todo["title"], todo["note"], todo["due_date"], todo["done"], todo["project"]["id"]),
                         ("跟进客户承诺", data["note"], data["promise_date"], False, self.project))
        changed = self.ok("PUT", f"{self.events}/{event['id']}", {"event_date": data["event_date"],
                          "promise_date": "2027-02-10", "note": "调整时间"})["timeline"][0]
        self.assertEqual(changed["promise_date"], "2027-02-10")
        self.assertEqual(self.ok("GET", "/todos"), [todo])
        self.assertEqual(self.ok("POST", self.events, data)["timeline"], [changed])
        backup = self.ok("POST", "/backup", {})["archive"]
        restored = self.ok("POST", "/restore", {"archive": backup, "destination": str(self.base / "还原")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost") as client:
            self.assertEqual(client.get(f"/api/records/{self.project}").json()["timeline"], [changed])
            self.assertEqual(client.get("/api/todos").json(), [todo])
        self.ok("DELETE", f"/todos/{todo['id']}")
        self.ok("POST", self.events, data)
        self.assertEqual(self.ok("GET", "/todos"), [])

    def test_todo_write_failure_rolls_back_event_and_retry_succeeds(self):
        data = {**self.promised, "add_to_todos": True, "payment": "2.5"}
        path = self.state / "workboard.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TRIGGER fail_todo BEFORE INSERT ON todos
                        BEGIN SELECT RAISE(ABORT,'simulated write failure'); END""")
        self.assertFalse(self.call("POST", self.events, data).is_success)
        record = self.ok("GET", f"/records/{self.project}")
        self.assertEqual((record["timeline"], record["recovered_amount"], self.ok("GET", "/todos")), ([], "0", []))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TRIGGER fail_todo")
        self.assertEqual(self.ok("POST", self.events, data)["recovered_amount"], "2.5")
        self.assertEqual(len(self.ok("GET", "/todos")), 1)

    def test_validation_for_creation_and_edit(self):
        for changes in ({"promise_date": None}, {"promise_date": "2027-02-29"}, {"note": "字" * 10001}):
            invalid = {**self.promised, "add_to_todos": True, "note": "跟进", **changes}
            self.assertTrue(400 <= self.call("POST", self.events, invalid).status_code < 500)
        self.assertEqual(self.ok("GET", f"/records/{self.project}")["timeline"], [])
        litigation = self.record("litigation")
        route = f"/records/{litigation}/events"
        for changes in ({"add_to_todos": True}, {"promise_date": "2027-01-16"}):
            response = self.call("POST", route, {"event_date": "2026-12-04", "note": "跟进", "request_id": "sync", **changes})
            self.assertTrue(400 <= response.status_code < 500)
        event = self.ok("POST", route, {"event_date": "2026-12-04", "note": "正常进展", "request_id": "normal"})["timeline"][0]
        for field in ({"promise_date": "2027-01-16"}, {"add_to_todos": True}):
            self.assertTrue(400 <= self.call("PUT", f"{route}/{event['id']}", {"event_date": event["event_date"], **field}).status_code < 500)
        self.assertNotIn("promise_date", self.ok("GET", f"/records/{litigation}")["timeline"][0])
        self.assertEqual(self.ok("GET", "/todos"), [])
