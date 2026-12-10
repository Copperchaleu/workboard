from pathlib import Path
from tempfile import TemporaryDirectory
import json
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from workboard.app import create_app
from workboard.registry import Change, create_entry, record_change
from workboard.store import Store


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

    def test_project_subjects_and_company_archives_are_independent(self):
        self.api("POST", "/settings/subjects", {"name": "示例旧公司"})
        project = self.api("POST", "/projects", {"title": "原有合同项目", "subject": "示例旧公司", "request_id": "old"})
        self.assertEqual(self.api("GET", "/registry")["entities"], [])
        self.entity("工商专用公司", managed=True)
        company = self.entity("示例旧公司", managed=True)
        edited = self.api("PATCH", f"/registry/entities/{company['id']}", {
            "fields": {"name": "示例新公司"}, "change": {"effective_date": "2025-02-16", "note": "营业执照更名"},
        })
        self.assertEqual(edited["id"], company["id"])
        self.assertIn("示例旧公司", edited["aliases"])
        self.assertEqual(self.api("GET", "/settings")["subjects"], ["示例旧公司"])
        self.assertEqual(self.api("GET", f"/projects/{project['id']}")["subject"], "示例旧公司")
        self.api("POST", "/settings/subjects", {"name": "另一项目主体"})
        self.assertEqual({row["name"] for row in self.api("GET", "/registry")["entities"]}, {"示例新公司", "工商专用公司"})

    def test_company_profile_fields_are_dated_and_capital_is_calculated_exactly(self):
        company = self.entity("示例投资企业", registered_capital="登记资本原文", taxpayer_id="0090012345",
                              enterprise_level="三级", industrial_track="遥感", registered_region="北京市",
                              industry="信息服务", main_business="提供遥感数据服务。", has_actual_business=False,
                              operating_address="示例经营地址", holding_method="间接持股",
                              penetrated_shareholding_ratio="25.25000000", is_largest_shareholder=True,
                              upper_control_method="相对控股", equity_acquisition_method="增资",
                              initial_investment_date="2024-07-01", contribution_method="货币",
                              our_subscribed_capital_wan="502.45", our_paid_in_capital_wan="321.01",
                              charter_contribution_schedule="首期 2026-12-31，余款 2027-12-31",
                              officer_status="任期内", registered_capital_wan="1234567890123.000001")
        self.assertEqual(company["taxpayer_id"], "0090012345")
        self.assertIs(company["has_actual_business"], False)
        self.assertIs(company["is_largest_shareholder"], True)
        self.assertEqual(company["penetrated_shareholding_ratio"], "25.25")
        self.assertEqual(company["registered_capital"], "登记资本原文")
        self.assertIsNone(company.get("unpaid_capital_wan"))

        path = f"/registry/entities/{company['id']}"
        paid = self.api("PATCH", path, {"fields": {"paid_in_capital_wan": "1234567890122.000002"},
                                      "change": {"effective_date": "2025-02-01"}})
        self.assertEqual(paid["unpaid_capital_wan"], "0.999999")
        before, = self.api("GET", "/registry?as_of=2025-01-18")["entities"]
        self.assertIsNone(before.get("unpaid_capital_wan"))
        after, = self.api("GET", "/registry?as_of=2025-03-01")["entities"]
        self.assertEqual(after["unpaid_capital_wan"], "0.999999")
        self.api("PATCH", path, {"fields": {"paid_in_capital_wan": "1234567890123.000001", "has_actual_business": None},
                                 "change": {"effective_date": "2025-04-01"}})
        current, = self.api("GET", "/registry")["entities"]
        self.assertEqual(current["unpaid_capital_wan"], "0")
        self.assertIsNone(current["has_actual_business"])
        change, earlier, created = self.api("GET", path + "/history")
        self.assertEqual(change["diff"]["has_actual_business"], {"before": False, "after": None})
        self.assertEqual(earlier["diff"]["paid_in_capital_wan"]["after"], "1234567890122.000002")
        self.assertEqual(created["diff"]["officer_status"]["after"], "任期内")
        self.assertNotIn("unpaid_capital_wan", earlier["diff"])

    def test_company_profile_validates_capital_and_designated_shareholder(self):
        company = self.entity("示例被投公司")
        holder = self.entity("示例持股单位")
        person = self.entity("示例自然人股东", kind="person")
        path = f"/registry/entities/{company['id']}"
        for fields, status in (({"registered_capital_wan": "-1"}, 400), ({"paid_in_capital_wan": "13万元"}, 400),
                               ({"penetrated_shareholding_ratio": "101"}, 422), ({"initial_investment_date": "2025-02-29"}, 400),
                               ({"upper_shareholder_id": holder["id"]}, 422)):
            with self.subTest(fields=fields):
                response = self.client.patch("/api" + path, json={"fields": fields})
                self.assertEqual(response.status_code, status, response.text)
        for shareholder in (holder, person):
            self.api("POST", "/registry/relations", {"request_id": "share:" + shareholder["name"],
                "fields": {"from_id": shareholder["id"], "to_id": company["id"], "type": "shareholding", "ratio": "40"},
                "change": {"effective_date": "2025-02-01"}})

        response = self.client.patch("/api" + path, json={"fields": {"upper_shareholder_id": person["id"]}})
        self.assertEqual(response.status_code, 422, response.text)
        response = self.client.patch("/api" + path, json={"fields": {"upper_shareholder_id": holder["id"]},
                                                         "change": {"effective_date": "2025-01-31"}})
        self.assertEqual(response.status_code, 422, response.text)
        chosen = self.api("PATCH", path, {"fields": {"upper_shareholder_id": holder["id"]},
                                          "change": {"effective_date": "2025-02-02"}})
        self.assertEqual(chosen["upper_shareholder_id"], holder["id"])
        self.assertIsNone(self.api("PATCH", path, {"fields": {"upper_shareholder_id": None}})["upper_shareholder_id"])

        response = self.client.patch(f"/api/registry/entities/{person['id']}", json={"fields": {"has_actual_business": False}})
        self.assertEqual(response.status_code, 422, response.text)

    def test_upgrade_separates_unused_automatic_entries_and_preserves_used_data(self):
        unused_company = self.entity("原工商写入的选项", managed=True)
        used_company = self.entity("项目正在使用的名称", managed=True)
        for name in ("项目原有主体", "项目已维护工商档案", unused_company["name"], used_company["name"]):
            self.api("POST", "/settings/subjects", {"name": name})
        project = self.api("POST", "/projects", {
            "title": "仍有所属主体的项目", "subject": used_company["name"], "request_id": "legacy-use",
        })
        state = self.base / "state"
        with Store(state / "workboard.sqlite3")._session() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS registry_subject_names (
                name_key TEXT PRIMARY KEY, name TEXT NOT NULL, entity_id INTEGER NOT NULL REFERENCES registry_entries(id))""")
            for company in (unused_company, used_company):
                db.execute("INSERT OR IGNORE INTO registry_subject_names VALUES(?,?,?)",
                           (company["name"], company["name"], company["id"]))
            for name in ("项目原有主体", "项目已维护工商档案"):
                entry, _ = create_entry(db, "company", "subject:" + name, "")
                record_change(db, entry, {"name": name, "managed": True}, [entry], Change(source="所属主体设置"), action="create")
                db.execute("INSERT OR IGNORE INTO registry_subject_names VALUES(?,?,?)", (name, name, entry))
                if name == "项目已维护工商档案":
                    record_change(db, entry, {"registered_capital": "800万元"}, [entry], Change(source="章程"))

        self.client = self.connect(state)
        companies = {company["name"]: company for company in self.api("GET", "/registry")["entities"]}
        self.assertTrue(companies["项目原有主体"]["archived"])
        self.assertEqual(companies["项目已维护工商档案"]["registered_capital"], "800万元")
        self.assertFalse(companies["项目已维护工商档案"].get("archived", False))
        self.assertFalse(companies[unused_company["name"]]["archived"])
        self.assertNotIn(unused_company["name"], self.api("GET", "/settings")["subjects"])
        self.assertIn("项目原有主体", self.api("GET", "/settings")["subjects"])
        self.assertEqual(self.api("GET", f"/projects/{project['id']}")["subject"], used_company["name"])
        self.assertIn(used_company["name"], self.api("GET", "/settings")["subjects"])

        # A project subject added explicitly after the upgrade is an independent option.
        self.api("POST", "/settings/subjects", {"name": unused_company["name"]})
        archived = companies["项目原有主体"]
        self.api("PATCH", f"/registry/entities/{archived['id']}", {"fields": {"archived": False}})
        self.client = self.connect(state)
        self.assertIn(unused_company["name"], self.api("GET", "/settings")["subjects"])
        restored = next(row for row in self.api("GET", "/registry")["entities"] if row["id"] == archived["id"])
        self.assertFalse(restored["archived"])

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

    def test_registry_rejects_business_relations_and_project_links(self):
        parent = self.entity("示例总公司", managed=True)
        child = self.entity("示例分公司")
        project = self.api("POST", "/projects", {"title": "示例合同项目", "request_id": "example-project"})
        parties = {"from_id": parent["id"], "to_id": child["id"]}
        for relation_type in ("supplier", "partner", "other"):
            with self.subTest(relation_type=relation_type):
                response = self.client.post("/api/registry/relations", json={"request_id": relation_type,
                    "fields": {**parties, "type": relation_type, "label": "原业务关系"}})
                self.assertEqual(response.status_code, 422, response.text)
        branch_data = {"request_id": "branch", "fields": {**parties, "type": "branch"}}
        response = self.client.post("/api/registry/relations", json={**branch_data,
            "fields": {**branch_data["fields"], "project_id": project["id"]}})
        self.assertEqual(response.status_code, 422, response.text)

        branch = self.api("POST", "/registry/relations", branch_data)
        self.assertEqual(branch["type"], "branch")
        self.assertEqual(self.api("POST", "/registry/relations", {**branch_data,
            "fields": {**branch_data["fields"], "project_id": None}}), branch)
        response = self.client.get(f"/api/registry/entities/{parent['id']}/projects")
        self.assertEqual(response.status_code, 404, response.text)

    def test_legacy_business_relations_are_hidden_and_history_is_preserved(self):
        parent = self.entity("示例工商主体", managed=True)
        child = self.entity("示例关联主体")
        project = self.api("POST", "/projects", {"title": "已有供应项目", "request_id": "legacy-project"})
        owner_ids = [parent["id"], child["id"]]
        legacy_ids = {}
        with Store(self.base / "state" / "workboard.sqlite3")._session() as db:
            for relation_type in ("supplier", "partner", "other", "branch"):
                entry_id, _ = create_entry(db, "relation", f"legacy-{relation_type}", "")
                record_change(db, entry_id, {"type": relation_type, "from_id": parent["id"], "to_id": child["id"],
                    "project_id": project["id"]}, owner_ids, Change(effective_date="2025-03-01"), action="create")
                legacy_ids[relation_type] = entry_id

        for suffix in ("", "?as_of=2025-03-02"):
            overview = self.api("GET", "/registry" + suffix)
            self.assertEqual({item["id"] for item in overview["entities"]}, set(owner_ids))
            branch, = overview["relations"]
            self.assertEqual(branch["id"], legacy_ids["branch"])
            self.assertNotIn("project_id", branch)
        response = self.client.patch(f"/api/registry/relations/{legacy_ids['supplier']}", json={"fields": {"type": "branch"}})
        self.assertEqual(response.status_code, 404, response.text)
        edited = self.api("PATCH", f"/registry/relations/{legacy_ids['branch']}", {"fields": {"note": "分支机构登记"}})
        self.assertEqual(edited["note"], "分支机构登记")
        self.assertNotIn("project_id", edited)
        for entity_id in owner_ids:
            history = self.api("GET", f"/registry/entities/{entity_id}/history")
            prior = {row["entry_id"]: row for row in history if row["kind"] == "relation" and row["action"] == "create"}
            self.assertEqual(set(prior), set(legacy_ids.values()))
            self.assertEqual(prior[legacy_ids["supplier"]]["diff"]["project_id"]["after"], project["id"])
        self.assertEqual(self.api("GET", f"/projects/{project['id']}")["title"], "已有供应项目")

    def test_dated_edges_show_undated_company_names_without_inventing_historical_facts(self):
        parent = self.api("POST", "/registry/entities", {
            "request_id": "undated-parent", "fields": {"name": "管理公司", "managed": True},
        })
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
        self.assertEqual({row["name"] for row in historical["entities"]}, {"管理公司", "关联公司"})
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
