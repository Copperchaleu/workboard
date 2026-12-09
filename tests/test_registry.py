from pathlib import Path
from tempfile import TemporaryDirectory
import json
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from workboard.app import create_app


class RegistryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.client = self.connect(self.base / "state")

    def connect(self, path):
        client = TestClient(create_app(path, schedule=False), base_url="http://localhost")
        self.addCleanup(client.close)
        client.headers["X-Workboard-Token"] = client.get("/api/settings").json()["token"]
        return client

    def api(self, method, path, data=None, **kwargs):
        response = self.client.request(method, "/api" + path, json=data, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def entity(self, name, kind="company", **fields):
        return self.api("POST", "/registry/entities", {
            "kind": kind, "request_id": f"entity:{name}", "fields": {"name": name, **fields},
            "change": {"effective_date": "2025-01-01"},
        })

    def test_legacy_subject_and_old_projects_follow_the_company_id_after_rename(self):
        self.api("POST", "/settings/subjects", {"name": "示例旧公司"})
        project = self.api("POST", "/projects", {"title": "原有合同项目", "subject": "示例旧公司", "request_id": "old"})
        company, = self.api("GET", "/registry")["entities"]
        self.assertTrue(company["managed"])
        edited = self.api("PATCH", f"/registry/entities/{company['id']}", {
            "fields": {"name": "示例新公司"}, "change": {"effective_date": "2025-02-16", "note": "营业执照更名"},
        })
        self.assertEqual(edited["id"], company["id"])
        self.assertIn("示例旧公司", edited["aliases"])
        self.assertIn("示例新公司", self.api("GET", "/settings")["subjects"])
        self.assertEqual(self.api("GET", f"/projects/{project['id']}")["subject"], "示例旧公司")
        self.assertEqual([row["id"] for row in self.api("GET", f"/registry/entities/{company['id']}/projects")], [project["id"]])
        self.assertEqual(len(self.api("GET", "/registry")["entities"]), 1)

    def test_backfilled_history_and_archiving_keep_both_company_histories(self):
        parent = self.entity("示例出资公司", managed=True)
        child = self.entity("示例被投公司", managed=True, registered_capital="100万元")
        relation_data = {
            "request_id": "first-equity",
            "fields": {"from_id": parent["id"], "to_id": child["id"], "type": "shareholding", "ratio": "40"},
            "change": {"effective_date": "2025-02-01", "note": "登记", "source": "章程"},
        }
        relation = self.api("POST", "/registry/relations", relation_data)
        self.assertEqual(self.api("POST", "/registry/relations", relation_data), relation)
        path = f"/registry/relations/{relation['id']}"
        self.api("PATCH", path, {"fields": {"ratio": "60"}, "change": {"effective_date": "2025-04-01"}})
        self.api("PATCH", path, {"fields": {"ratio": "50"}, "change": {"effective_date": "2025-03-01"}})
        self.assertEqual(self.api("GET", "/registry")["relations"][0]["ratio"], "60")
        dated = self.api("GET", "/registry?as_of=2025-03-10")
        self.assertEqual(dated["relations"][0]["ratio"], "50")
        for company in (parent, child):
            history = self.api("GET", f"/registry/entities/{company['id']}/history")
            backfill = next(row for row in history if row["effective_date"] == "2025-03-01")
            self.assertEqual(backfill["diff"]["ratio"], {"before": "40", "after": "50"})
            self.assertTrue(backfill["recorded_at"])

        self.api("PATCH", path, {"fields": {"archived": True}, "change": {"effective_date": "2025-05-01"}})
        self.assertTrue(self.api("GET", "/registry")["relations"][0]["archived"])
        self.assertFalse(self.api("GET", "/registry?as_of=2025-04-20")["relations"][0]["archived"])
        self.api("PATCH", path, {"fields": {"archived": False}})
        self.assertFalse(self.api("GET", "/registry")["relations"][0]["archived"])
        self.assertTrue(self.api("GET", "/registry?as_of=2025-06-01")["relations"][0]["archived"])

    def test_company_file_versions_evidence_and_backup_restore(self):
        self.api("PUT", "/settings", {"workspace": str(self.base / "原件")})
        company = self.entity("示例档案公司", managed=True)
        base = f"/registry/entities/{company['id']}"
        headers = {"Content-Type": "application/octet-stream", "X-Workboard-Filename": quote("章程.docx"),
                   "X-Workboard-Request-Id": "file-1"}
        first = self.api("POST", base + "/files?category=章程", content=b"v1", headers=headers)
        self.assertEqual(self.api("POST", base + "/files?category=章程", content=b"v1", headers=headers), first)
        version_path = base + f"/files/{first['id']}/versions"
        second = self.api("POST", version_path, content=b"v2", headers={**headers, "X-Workboard-Request-Id": "file-2"})
        version = first["versions"][0]["id"]
        self.assertEqual([v["number"] for v in second["versions"]], [2, 1])
        self.api("PATCH", base, {"fields": {"registered_capital": "120万元"},
                                  "change": {"file_version_ids": [version], "note": "据留档章程核对"}})
        record = next(row for row in self.api("GET", base + "/history") if row["note"] == "据留档章程核对")
        self.assertEqual(record["evidence"][0]["version_id"], version)
        archive = self.api("POST", "/backup", {})["archive"]
        restored = self.api("POST", "/restore", {"archive": archive, "destination": str(self.base / "迁移")})
        self.client = self.connect(Path(restored["state_dir"]))
        files, = self.api("GET", base + "/files")
        self.assertEqual([v["number"] for v in files["versions"]], [2, 1])
        with patch("workboard.registry_files.open_native") as opened:
            self.api("POST", version_path + f"/{version}/open", {})
            self.assertEqual(opened.call_args.args[0].read_bytes(), b"v1")

    def test_selected_project_appears_in_both_company_archives(self):
        supplier = self.entity("演示供应公司", managed=True)
        customer = self.entity("演示客户公司")
        project = self.api("POST", "/projects", {"title": "供应合同", "company": "客户简称", "subject": supplier["name"],
                                                 "request_id": "supplier-project"})
        self.assertEqual(self.api("GET", f"/registry/entities/{customer['id']}/projects"), [])
        self.api("POST", "/registry/relations", {
            "request_id": "confirmed-supply",
            "fields": {"type": "supplier", "from_id": supplier["id"], "to_id": customer["id"], "project_id": project["id"]},
        })
        for company in (supplier, customer):
            linked, = self.api("GET", f"/registry/entities/{company['id']}/projects")
            self.assertEqual((linked["id"], linked["company"]), (project["id"], "客户简称"))

    def test_dated_edges_show_imported_subject_names_without_inventing_historical_facts(self):
        self.api("POST", "/settings/subjects", {"name": "原工作台主体"})
        parent, = self.api("GET", "/registry")["entities"]
        child = self.api("POST", "/registry/entities", {
            "request_id": "undated-company", "fields": {"name": "关联公司", "registered_capital": "20万元"},
        })
        self.api("POST", "/registry/relations", {
            "request_id": "known-start",
            "fields": {"type": "shareholding", "from_id": parent["id"], "to_id": child["id"], "starts_on": "2025-04-01"},
        })
        self.assertFalse(self.api("GET", "/registry?as_of=2025-03-30")["relations"])
        historical = self.api("GET", "/registry?as_of=2025-04-02")
        self.assertTrue(historical["relations"][0]["active"])
        self.assertEqual({row["name"] for row in historical["entities"]}, {"原工作台主体", "关联公司"})
        self.assertTrue(all(row["name_from_current"] and "registered_capital" not in row for row in historical["entities"]))

    def test_tianyan_is_on_demand_and_returns_reference_without_changing_local_fields(self):
        company = self.entity("示例参考公司", registered_capital="10万元")
        path = "/registry/tianyan/query"
        registration = {"sources": {"base": {"name": company["name"], "regCapital": "50万元",
                                            "legalPersonName": "示例人员", "estiblishTime": "2020-01-15 00:00:00"}}}
        search = {"items": [{"name": company["name"], "creditCode": "9111010831813798XE", "id": 123, "extra": "忽略"}]}
        changes = {"sources": {"changes": {"items": [{"changeDate": "2025-04-18", "changeItem": "注册资本",
                                                     "contentBefore": "10万元", "contentAfter": "50万元"}], "total": 21}}}
        with patch("workboard.tianyan._command", return_value=["tyc"]), patch("workboard.tianyan.subprocess.run") as run:
            def result(document):
                run.return_value = CompletedProcess([], 0, json.dumps(document), "")

            result(search)
            found, = self.api("POST", path, {"mode": "search", "query": company["name"]})["items"]
            self.assertEqual(found["external_id"], "123")
            self.assertEqual(run.call_args.args[0][-2:], ["--", company["name"]])
            result(registration)
            preview = self.api("POST", path, {"mode": "registration", "query": found["credit_code"]})["registration"]
            self.assertEqual((preview["registered_capital"], preview["founded_on"], preview["legal_person"]),
                             ("50万元", "2020-01-15", "示例人员"))
            result(changes)
            returned = self.api("POST", path, {"mode": "changes", "query": found["credit_code"], "page": 2})
            self.assertEqual(returned["tables"][0]["rows"][0]["变更后"], "50万元")
            self.assertTrue(returned["has_more"])
            run.return_value = CompletedProcess([], 1, "", "HTTP 429 quota_exceeded")
            response = self.client.post("/api" + path, json={"mode": "registration", "query": found["credit_code"]})
            self.assertEqual(response.status_code, 429)
        self.assertEqual(self.api("GET", "/registry")["entities"][0]["registered_capital"], "10万元")


if __name__ == "__main__":
    unittest.main()
