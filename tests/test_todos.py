import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from workboard.app import create_app


class TodoWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.client = TestClient(create_app(self.base / "state", schedule=False), base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)
        self.headers = {"X-Workboard-Token": self.client.get("/api/settings").json()["token"]}

    def api(self, method, path, data=None, **params):
        response = self.client.request(method, "/api" + path, json=data, headers=self.headers, params=params)
        self.assertTrue(response.is_success, response.text)
        return response.json() if response.content else None

    def ids(self, **filters):
        return {item["id"] for item in self.api("GET", "/todos", **filters)}

    def project(self, kind):
        self.api("PUT", "/settings", {"workspace": str(self.base / "资料")})
        self.api("POST", "/settings/subjects", {"name": "演示主体"})
        form = {"kind": kind, "date": "2026-12-03", "contract_number": "编号-" + kind,
                "company": "虚构单位-" + kind, "title": "项目-" + kind, "subject": "演示主体",
                "amount": "12", "sales": "虚构销售", "contract_type": "采购合同" if kind == "contract" else None}
        record = self.api("POST", "/records", {**form, "request_id": "record-" + kind})
        return record, form

    def test_independent_crud_and_request_replay(self):
        self.assertIsNone(self.api("GET", "/settings")["workspace"])
        self.assertEqual(self.ids(), set())
        form = {"title": "核对资料", "note": "备注检索词", "due_date": "2027-01-10", "request_id": "original"}
        created = self.api("POST", "/todos", form)
        rid = created["id"]
        url = f"/todos/{rid}"
        self.assertEqual(created, {"id": rid, "title": form["title"], "note": form["note"],
                                   "due_date": form["due_date"], "done": False, "project": None})
        self.assertEqual(self.api("GET", url), created)
        self.assertEqual(self.ids(q="备注检索", status="open"), {rid})
        self.assertFalse(self.ids(q="核对", status="done"))
        revised = self.api("PATCH", url, {"title": "原件已核对", "done": True, "due_date": None})
        self.assertEqual(revised, {**created, "title": "原件已核对", "done": True, "due_date": None})
        self.assertEqual(self.api("POST", "/todos", form), revised)
        self.assertEqual(self.ids(status="done"), {rid})
        conflict = self.client.post("/api/todos", json={**form, "title": "不同请求"}, headers=self.headers)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        for changes in ({"title":"  "}, {"due_date":"2027-02-30"}):
            invalid = self.client.patch("/api" + url, json=changes, headers=self.headers)
            self.assertTrue(400 <= invalid.status_code < 500, invalid.text)
            self.assertEqual(self.api("GET", url), revised)
        self.assertFalse(self.api("PATCH", url, {"done": False})["done"])
        for _ in range(2):
            self.api("DELETE", url)
        self.assertEqual(self.client.get("/api" + url).status_code, 404)
        self.assertEqual(self.client.post("/api/todos", json=form, headers=self.headers).status_code, 410)
        self.assertEqual(self.ids(), set())

    def test_live_links_filters_and_unlink_when_project_is_deleted(self):
        independent = self.api("POST", "/todos", {"title":"独立待办", "request_id":"standalone"})
        projects = {}
        todos = {}
        for kind in ("contract", "archive", "collection", "litigation"):
            project, form = self.project(kind)
            projects[kind] = project, form
            todo = self.api("POST", "/todos", {"title":"联系经办人", "record_id":project["id"], "request_id":kind})
            todos[kind] = todo
            self.assertEqual(todo["project"], {k: project[k] for k in ("id", "kind", "title", "subject", "contract_number", "company")})
            self.assertEqual(self.ids(kind=kind, record_id=project["id"], status="open"), {todo["id"]})
            for needle in (form["title"], form["contract_number"], form["company"]):
                self.assertEqual(self.ids(q=needle), {todo["id"]})
        self.assertEqual(self.ids(q="演示主体"), {t["id"] for t in todos.values()})
        contract, form = projects["contract"]
        archive, _ = projects["archive"]
        self.assertFalse(self.ids(kind="archive", record_id=contract["id"]))
        self.api("PUT", f"/records/{contract['id']}", {**form, "title":"更正后的项目名"})
        self.assertEqual(self.ids(q=form["title"]), set())
        self.assertEqual(self.ids(q="更正后的项目名"), {todos["contract"]["id"]})
        linked_url = f"/todos/{todos['contract']['id']}"
        self.assertEqual(self.api("GET", linked_url)["project"]["title"], "更正后的项目名")
        linked = self.api("PATCH", linked_url, {"record_id":archive["id"], "done":True})
        self.assertEqual(linked["project"]["id"], archive["id"])
        self.assertEqual(self.ids(kind="archive", record_id=archive["id"], status="done"), {linked["id"]})
        self.assertFalse(self.ids(record_id=contract["id"]))
        self.assertIsNone(self.api("PATCH", linked_url, {"record_id":None})["project"])
        self.api("PATCH", linked_url, {"record_id":archive["id"]})
        self.api("DELETE", f"/records/{archive['id']}")
        self.assertEqual(self.api("GET", linked_url), {**linked, "project":None})
        self.assertIsNone(self.api("GET", f"/todos/{todos['archive']['id']}")["project"])
        self.assertEqual(self.ids(), {independent["id"], *(t["id"] for t in todos.values())})
        invalid = self.client.patch("/api" + linked_url, json={"record_id":archive["id"]}, headers=self.headers)
        self.assertEqual(invalid.status_code, 404, invalid.text)

    def test_backup_restores_standalone_and_linked_todos(self):
        record, _ = self.project("litigation")
        expected = [
            self.api("POST", "/todos", {"title":"独立归档", "request_id":"unlinked"}),
            self.api("POST", "/todos", {"title":"开庭前复核", "note":"虚构说明", "due_date":"2027-05-09",
                                        "done":True, "record_id":record["id"], "request_id":"linked"}),
        ]
        archive = self.api("POST", "/backup", {})["archive"]
        self.api("DELETE", f"/todos/{expected[1]['id']}")
        restored = self.api("POST", "/restore", {"archive":archive, "destination":str(self.base / "恢复")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost") as client:
            actual = client.get("/api/todos").json()
            self.assertEqual(sorted(actual, key=lambda item:item["id"]), expected)
            for todo in expected:
                self.assertEqual(client.get(f"/api/todos/{todo['id']}").json(), todo)
            restored_record = client.get(f"/api/records/{record['id']}").json()
            self.assertTrue(Path(restored_record["path"]).is_relative_to(Path(restored["workspace_root"])))

    def test_backup_without_workspace_preserves_independent_todos(self):
        todo = self.api("POST", "/todos", {"title": "首次启动时登记", "request_id": "first-use"})
        self.assertIsNone(self.api("GET", "/settings")["workspace"])
        archive = self.api("POST", "/backup", {})["archive"]
        restored = self.api("POST", "/restore", {"archive": archive, "destination": str(self.base / "独立待办恢复")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost") as client:
            self.assertEqual(client.get("/api/todos").json(), [todo])


if __name__ == "__main__":
    unittest.main()
