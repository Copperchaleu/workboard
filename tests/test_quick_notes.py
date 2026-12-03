import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from workboard.app import create_app


class QuickNoteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.state = self.base / "state"
        self.client = self.connect(self.state)
        self.ok("PUT", "/settings", {"workspace": str(self.base / "虚构资料")})
        self.ok("POST", "/settings/subjects", {"name": "测试主体"})

    def connect(self, state):
        client = TestClient(create_app(state, schedule=False), base_url="http://localhost")
        self.addCleanup(client.close)
        client.headers["X-Workboard-Token"] = client.get("/api/settings").json()["token"]
        return client

    def ok(self, method, route, data=None, **query):
        response = self.client.request(method, "/api" + route, json=data, params=query)
        self.assertTrue(response.is_success, response.text)
        return response.json()

    def project(self, kind):
        return self.ok("POST", "/records", {
            "kind": kind, "subject": "测试主体", "contract_number": "TEST-" + kind, "date": "2026-12-01",
            "title": "示例项目", "company": "虚构客户", "contract_type": "采购合同" if kind == "contract" else None,
            "amount": "1", "sales": "示例销售", "request_id": kind,
        })

    def draft(self, record, key):
        return {"record_id": record["id"], "event_date": "2026-12-03", "note": "记录示例",
                "request_id": key}

    def test_all_registers_isolation_order_and_latest_communication(self):
        expected = []
        for kind in ("contract", "archive", "collection", "litigation"):
            record = self.project(kind)
            data = self.draft(record, kind)
            note = self.ok("POST", "/quick-notes", data)
            fields = ("id", "kind", "title", "subject", "contract_number", "company")
            self.assertEqual(note, {"id": note["id"], "note": data["note"], "event_date": data["event_date"],
                                    "project": {f: record[f] for f in fields}})
            self.assertEqual(self.ok("GET", "/quick-notes", record_id=record["id"]), {"items": [note], "has_more": False})
            if kind in {"collection", "litigation"}:
                detail = self.ok("GET", f"/records/{record['id']}")
                self.assertEqual(detail["timeline"], [{"id": note["id"], "note": note["note"],
                                                        "event_date": note["event_date"], "payment": None}])
                self.assertEqual(detail["recovered_amount"], "0")
                self.assertEqual(self.ok("GET", "/records", kind=kind)[0]["latest_communication"],
                                 {"note": note["note"], "event_date": note["event_date"]})
            expected.append(note)
        self.assertEqual(self.ok("GET", "/quick-notes"), {"items": expected[::-1], "has_more": False})
        self.assertEqual(self.ok("GET", "/todos"), [])

    def test_text_request_key_isolation_edit_delete_and_replay(self):
        record = self.project("collection")
        route = f"/records/{record['id']}/events"
        data = self.draft(record, "shared")
        ordinary = self.ok("POST", route, {"event_date": data["event_date"], "note": "普通进展",
                                           "request_id": "quick-note:shared"})["timeline"][0]
        note = self.ok("POST", "/quick-notes", data)
        self.assertNotEqual(ordinary["id"], note["id"])
        self.assertEqual(self.ok("POST", "/quick-notes", data), note)
        for changes in ({"note": "不同请求"}, {"record_id": self.project("archive")["id"]}):
            response = self.client.post("/api/quick-notes", json={**data, **changes})
            self.assertEqual(response.status_code, 409, response.text)
        updates = {"event_date": "2026-12-05", "note": "更正后的说明"}
        event_route = route + f"/{note['id']}"
        self.ok("PUT", event_route, updates)
        self.assertEqual(self.ok("GET", "/quick-notes")["items"], [{**note, **updates}])
        self.assertEqual(self.ok("POST", "/quick-notes", data), {**note, **updates})
        self.assertEqual(self.ok("GET", "/records", kind="collection")[0]["latest_communication"], updates)
        self.ok("DELETE", event_route)
        self.assertEqual(self.ok("GET", "/quick-notes")["items"], [])
        self.assertEqual(self.client.post("/api/quick-notes", json=data).status_code, 410)
        self.assertEqual(self.ok("GET", f"/records/{record['id']}")["timeline"], [ordinary])

    def test_validation_and_pages(self):
        record = self.project("contract")
        data = self.draft(record, "validate")
        empty = {"items": [], "has_more": False}
        for changes in ({"note": ""}, {"note": "　 \n"}, {"note": "记" * 10001}, {"event_date": "2026-02-30"},
                        {"record_id": 0}, {"record_id": None}, {"request_id": " "}):
            response = self.client.post("/api/quick-notes", json={**data, **changes})
            self.assertTrue(400 <= response.status_code < 500, response.text)
        self.assertEqual(self.client.post("/api/quick-notes", json={**data, "record_id": 999}).status_code, 404)
        self.assertEqual(self.ok("GET", "/quick-notes"), empty)
        self.assertEqual(self.client.get("/api/quick-notes?page=0").status_code, 422)
        early = self.ok("POST", "/quick-notes", {**data, "event_date": "2026-11-29", "note": "记" * 10000})
        later = [self.ok("POST", "/quick-notes", {**data, "request_id": f"item-{i}"}) for i in range(12)]
        self.assertEqual(self.ok("GET", "/quick-notes"), {"items": later[::-1], "has_more": True})
        self.assertEqual(self.ok("GET", "/quick-notes", page=2, record_id=record["id"]), {"items": [early], "has_more": False})
        self.assertEqual(self.ok("GET", "/quick-notes", page=3), empty)
        self.ok("DELETE", f"/records/{record['id']}")
        self.assertEqual(self.ok("GET", "/quick-notes"), empty)
        self.assertEqual(self.client.post("/api/quick-notes", json=data).status_code, 404)

    def test_upgrade_and_backup_keep_same_note_and_request_key(self):
        record = self.project("litigation")
        route = f"/records/{record['id']}/events"
        ordinary = self.ok("POST", route, {"event_date": "2026-12-01", "note": "已有记录", "request_id": "old"})["timeline"][0]
        # The preceding release uses the same tables with TEXT event keys, without these indexes.
        with closing(sqlite3.connect(self.state / "workboard.sqlite3")) as db, db:
            db.execute("DROP INDEX quick_notes_key")
            db.execute("DROP INDEX quick_notes_date")
        self.client = self.connect(self.state)
        self.assertEqual(self.ok("GET", "/quick-notes")["items"], [])
        data = self.draft(record, "持久请求")
        note = self.ok("POST", "/quick-notes", data)
        archive = self.ok("POST", "/backup", {})["archive"]
        restored = self.ok("POST", "/restore", {"archive": archive, "destination": str(self.base / "恢复")})
        self.client = self.connect(Path(restored["state_dir"]))
        self.assertEqual(self.ok("GET", "/quick-notes")["items"], [note])
        self.assertEqual(self.ok("POST", "/quick-notes", data), note)
        self.assertEqual([e["id"] for e in self.ok("GET", f"/records/{record['id']}")["timeline"]],
                         [note["id"], ordinary["id"]])
