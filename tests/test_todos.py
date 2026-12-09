import sqlite3
import tempfile
import unittest
from contextlib import closing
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

    def test_project_picker_pages_in_ledger_order(self):
        url = "/todos/projects"
        empty = {"items": [], "has_more": False}
        self.assertEqual(self.api("GET", url, kind="archive"), empty)
        for params in ({}, {"kind": "unknown"}, {"kind": "archive", "page": 0}):
            self.assertEqual(self.client.get("/api" + url, params=params).status_code, 422)

        first, form = self.project("archive")
        self.project("contract")
        records = [first]
        for index in range(12):
            records.append(self.api("POST", "/records", {
                **form, "request_id": f"page-{index}", "contract_number": f"TEST-{index}",
                "title": f"演示清单-{index}", "date": "2026-12-04",
            }))
        page = self.api("GET", url, kind="archive")
        self.assertTrue(page["has_more"])
        self.assertEqual([row["id"] for row in page["items"]], [row["id"] for row in reversed(records[1:])])
        tail = self.api("GET", url, kind="archive", page=2)
        self.assertEqual([row["id"] for row in tail["items"]], [first["id"]])
        self.assertFalse(tail["has_more"])
        self.assertEqual(self.api("GET", url, kind="archive", page=3), empty)
        exact_page = self.api("GET", url, kind="archive", q="演示清单")
        self.assertEqual(exact_page, {"items": page["items"], "has_more": False})

    def test_project_picker_uses_metadata_and_literal_search(self):
        record, form = self.project("archive")
        self.api("POST", "/settings/subjects", {"name": "示例主体乙"})
        selected = self.api("POST", "/records", {
            **form, "request_id": "search", "title": "虚构归档条目", "subject": "示例主体乙",
            "company": "虚构Straße单位", "contract_number": "SAMPLE-%_012",
        })
        other, _ = self.project("litigation")
        # Simulate a pre-registration record and a disconnected materials drive.
        with closing(sqlite3.connect(self.base / "state" / "workboard.sqlite3")) as db:
            db.execute("UPDATE records SET subject='',contract_number='' WHERE id=?", (record["id"],))
            db.commit()
        Path(selected["path"], "仅附件检索词.txt").write_text("演示附件", encoding="utf-8")
        self.api("GET", f"/records/{selected['id']}")
        (self.base / "资料").rename(self.base / "暂时离线")

        url = "/todos/projects"
        fields = ("id", "kind", "title", "subject", "contract_number", "company")
        expected = {"items": [{k: selected[k] for k in fields}], "has_more": False}
        for keyword in ("  STRASSE  ", "主体乙", "归档条", "%_", "_012"):
            with self.subTest(keyword=keyword):
                self.assertEqual(self.api("GET", url, kind="archive", q=keyword), expected)
        self.assertEqual(self.api("GET", url, kind="archive", subject="示例主体乙", q="STRASSE"), expected)
        self.assertFalse(self.api("GET", url, kind="archive", subject="示例主体乙", q=record["title"])["items"])
        self.assertFalse(self.api("GET", url, kind="archive", q="仅附件检索词")["items"])
        legacy = self.api("GET", url, kind="archive", no_subject=True)["items"]
        self.assertEqual(legacy, [{**{k: record[k] for k in fields}, "subject": "", "contract_number": ""}])
        self.assertEqual(self.api("GET", url, kind="litigation")["items"], [{k: other[k] for k in fields}])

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

    def test_subtasks_control_parent_completion_and_stay_under_the_parent(self):
        project = self.api("POST", "/projects", {"title": "测试项目", "request_id": "parent-project"})
        parent = self.api("POST", "/todos", {"title": "核对材料", "request_id": "parent", "project_id": project["id"],
                                             "done": True})
        parent_url = f"/todos/{parent['id']}"
        details = {"title": "核对签章页", "note": "分项检索词", "parent_id": parent["id"], "request_id": "signature"}
        first = self.api("POST", "/todos", details)
        self.assertEqual(self.api("POST", "/todos", details), first)
        second = self.api("POST", "/todos", {**details, "title": "补齐附件", "note": "", "request_id": "attachments"})
        self.assertEqual(first["managed_project"]["id"], project["id"])
        self.assertEqual(self.ids(project_id=project["id"], q="分项检索"), {parent["id"]})
        current = self.api("GET", parent_url)
        self.assertEqual(current["subtasks"], [first, second])
        self.assertFalse(current["done"])
        blocked = self.client.patch("/api" + parent_url, json={"done": True}, headers=self.headers)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        nested = self.client.post("/api/todos", json={**details, "parent_id": first["id"], "request_id": "nested"},
                                  headers=self.headers)
        self.assertEqual(nested.status_code, 409, nested.text)

        first_url, second_url = f"/todos/{first['id']}", f"/todos/{second['id']}"
        self.api("PATCH", first_url, {"done": True})
        self.assertEqual(self.ids(status="open"), {parent["id"]})
        self.api("PATCH", second_url, {"done": True})
        self.assertEqual(self.ids(status="done"), {parent["id"]})
        self.assertIsNone(self.api("GET", f"/projects/{project['id']}")["next_todo"])
        self.api("PATCH", first_url, {"done": False})
        self.assertFalse(self.api("GET", parent_url)["done"])
        self.assertEqual(self.api("GET", f"/projects/{project['id']}")["next_todo"]["id"], parent["id"])

        self.api("DELETE", first_url)
        self.assertTrue(self.api("GET", parent_url)["done"])
        self.api("DELETE", parent_url)
        self.api("DELETE", parent_url)
        self.assertEqual(self.client.get("/api" + second_url).status_code, 404)
        replay = self.client.post("/api/todos", json={**details, "title": "补齐附件", "note": "", "request_id": "attachments"},
                                  headers=self.headers)
        self.assertEqual(replay.status_code, 410, replay.text)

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
        subtask = self.api("POST", "/todos", {"title": "确认初次备份", "parent_id": todo["id"], "request_id": "first-check",
                                              "done": True})
        archive = self.api("POST", "/backup", {})["archive"]
        restored = self.api("POST", "/restore", {"archive": archive, "destination": str(self.base / "独立待办恢复")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost") as client:
            self.assertEqual(client.get("/api/todos").json(), [{**todo, "done": True, "subtasks": [subtask]}])


if __name__ == "__main__":
    unittest.main()
