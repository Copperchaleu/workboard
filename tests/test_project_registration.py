from functools import cached_property
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from workboard.app import create_app


class ProjectRegistrationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.workspace = root / "资料"
        self.client = TestClient(create_app(root / "state", schedule=False), base_url="http://localhost")
        self.addCleanup(self.client.close)
        self.client.headers["X-Workboard-Token"] = self.client.get("/api/settings").json()["token"]
        self.call("PUT", "/settings", {"workspace": str(self.workspace)})
        self.call("POST", "/settings/subjects", {"name": "虚构主体"})

    @cached_property
    def project(self):
        return self.call("POST", "/projects", {
            "subject": "虚构主体", "title": "示例设备项目", "request_id": "project",
        })

    def call(self, method, path, data=None):
        response = self.client.request(method, "/api" + path, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_title_only_creates_original_folder_in_each_ledger(self):
        categories = {
            "contract": "合同审核",
            "archive": "档案库",
            "collection": "法务催款",
            "litigation": "诉讼仲裁",
        }
        for kind, category in categories.items():
            with self.subTest(kind=kind):
                data = {"kind": kind, "title": "示例设备项目", "project_id": self.project["id"]}
                if kind == "contract":
                    data.update(date="", contract_type="", company="", subject="", contract_number="")
                preview = self.call("POST", "/preview", data)
                self.assertEqual(preview["path"], str(self.workspace / category / "示例设备项目"))
                payload = {**data, "request_id": kind}
                record = self.call("POST", "/records", payload)
                self.assertEqual(record["path"], preview["path"])
                self.assertEqual(record["date"], "")
                self.assertEqual(record["subject"], "")
                self.assertTrue(Path(record["path"]).is_dir())
                self.assertEqual(record["managed_project"]["id"], self.project["id"])
                self.assertEqual(self.call("POST", "/records", payload)["id"], record["id"])
                self.assertEqual(self.call("GET", f"/records?kind={kind}&date_to=2026-12-31"), [])

    def test_completing_registration_preserves_original_and_uses_original_naming_rules(self):
        data = {"kind": "archive", "title": "示例设备项目", "project_id": self.project["id"]}
        entry = self.call("POST", "/records", {**data, "request_id": "archived"})
        self.call("POST", "/records", {**data, "request_id": "other", "allow_suffix": True})
        self.assertTrue((self.workspace / "档案库" / "示例设备项目（2）").is_dir())
        original = Path(entry["path"]) / "签署件.txt"
        original.write_text("虚构签署件", encoding="utf-8")

        changes = {"kind": "archive", "subject": "虚构主体", "contract_number": "CG-01",
                   "date": "2026-01-02", "company": "虚构客户"}
        preview = self.call("POST", "/preview", {**changes, "record_id": entry["id"]})
        changed = self.call("PUT", f"/records/{entry['id']}", changes)
        self.assertEqual(changed["path"], preview["path"])
        self.assertEqual(changed["folder_name"], "虚构主体-CG-01-2026-01-02-虚构客户-示例设备项目")
        self.assertEqual((Path(changed["path"]) / original.name).read_text(encoding="utf-8"), "虚构签署件")
        self.assertFalse(original.exists())

    def test_new_contract_and_archive_sync_only_the_edited_project_fields(self):
        self.call("POST", "/settings/subjects", {"name": "新登记主体"})
        project = self.call("POST", "/projects", {
            "title": "采购项目", "subject": "新登记主体", "company": "原对方单位",
            "project_number": "P-31", "owner_name": "原对接人", "owner_contact": "原联系方式",
            "contract_amount": "50", "priority": "优先级2", "note": "项目备注", "request_id": "shared-fields",
        })
        project_path = f"/projects/{project['id']}"
        contract = self.call("POST", "/records", {
            "kind": "contract", "project_id": project["id"], "request_id": "shared-contract",
            "title": "修订采购项目", "subject": "虚构主体", "company": "新对方单位",
            "contract_number": "HT-31", "sales": "新对接人", "amount": "52.50",
            "sync_project_fields": ["title", "company", "sales", "amount"],
        })
        self.assertEqual(contract["managed_project"]["title"], "修订采购项目")
        self.assertEqual(contract["amount"], "52.5")
        expected = {**project, "title": "修订采购项目", "company": "新对方单位", "owner_name": "新对接人",
                    "contract_amount": "52.5"}
        detail = self.call("GET", project_path)
        self.assertEqual({key: detail[key] for key in expected}, expected)

        archive = self.call("POST", "/records", {
            "kind": "archive", "project_id": project["id"], "request_id": "shared-archive",
            "title": "修订采购项目", "subject": "虚构主体", "company": "", "sales": "新对接人",
            "contract_number": "DA-31", "amount": "", "sync_project_fields": ["subject", "company", "amount"],
        })
        expected.update(subject="虚构主体", company="", contract_amount=None)
        detail = self.call("GET", project_path)
        self.assertEqual({key: detail[key] for key in expected}, expected)
        self.assertEqual({row["id"]: row["contract_number"] for row in detail["records"]},
                         {contract["id"]: "HT-31", archive["id"]: "DA-31"})
        self.assertEqual(self.call("GET", f"/records/{contract['id']}")["path"], contract["path"])

    def test_project_field_sync_commits_with_registration_and_does_not_reapply_on_retry(self):
        project_id = self.project["id"]
        project_path = f"/projects/{project_id}"
        data = {"project_id": project_id, "kind": "archive", "title": "修改后的设备项目",
                "request_id": "retry-project-sync", "sync_project_fields": ["title"]}
        with patch("workboard.store._rename", side_effect=OSError("模拟目录不可写")):
            failed = self.client.post("/api/records", json=data)
        self.assertEqual(failed.status_code, 503, failed.text)
        before = self.call("GET", project_path)
        self.assertEqual(before["title"], self.project["title"])
        self.assertEqual(before["records"], [])

        saved = self.call("POST", "/records", data)
        self.assertTrue(Path(saved["path"]).is_dir())
        self.assertEqual(self.call("GET", project_path)["title"], data["title"])
        self.call("PUT", project_path, {"title": "随后编辑的项目名称"})
        self.assertEqual(self.call("POST", "/records", data)["id"], saved["id"])
        self.assertEqual(self.call("GET", project_path)["title"], "随后编辑的项目名称")

    def test_project_edit_keeps_precedence_over_interrupted_registration(self):
        project_id = self.project["id"]
        project_path = f"/projects/{project_id}"
        data = {"project_id": project_id, "kind": "contract", "title": "登记时的项目名称",
                "request_id": "interrupted-project-sync", "sync_project_fields": ["title"]}

        def interrupt_after_rename(source, destination):
            source.rename(destination)
            raise OSError("模拟目录更名后中断")

        with patch("workboard.store._rename", side_effect=interrupt_after_rename):
            response = self.client.post("/api/records", json=data)
        self.assertEqual(response.status_code, 503, response.text)

        self.call("PUT", project_path, {"title": "后来保存的项目名称"})
        detail = self.call("GET", project_path)
        self.assertEqual(detail["title"], "后来保存的项目名称")
        self.assertEqual([row["title"] for row in detail["records"]], [data["title"]])

    def test_project_registration_requires_title_and_existing_project(self):
        data = {"kind": "archive", "date": "", "project_id": self.project["id"], "request_id": "bad"}
        response = self.client.post("/api/records", json={**data, "title": " "})
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/api/records", json={**data, "title": "虚构", "project_id": 999})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(list((self.workspace / "档案库").iterdir()), [])

    def test_draft_project_previews_without_creating_a_folder(self):
        payload = {"kind": "litigation", "title": "拟登记事项", "draft_project": True}
        preview = self.call("POST", "/preview", payload)
        self.assertEqual(preview["path"], str(self.workspace / "诉讼仲裁" / "拟登记事项"))
        self.assertEqual(list((self.workspace / "诉讼仲裁").iterdir()), [])
        response = self.client.post("/api/records", json={**payload, "request_id": "must-attach"})
        self.assertEqual(response.status_code, 422)

    def test_archive_inherits_contract_project_and_can_replay_after_source_deletion(self):
        contract = self.call("POST", "/records", {
            "kind": "contract", "title": "测试合同", "project_id": self.project["id"],
            "request_id": "contract",
        })
        payload = {"kind": "archive", "title": "测试签署件", "source_contract_id": contract["id"]}
        preview = self.call("POST", "/preview", payload)
        self.assertEqual(preview["folder_name"], "测试签署件")
        other_project = self.call("POST", "/projects", {
            "subject": "虚构主体", "title": "另一个项目", "request_id": "other-project",
        })
        conflict = self.client.post("/api/records", json={
            **payload, "project_id": other_project["id"], "request_id": "blocked",
        })
        self.assertEqual(conflict.status_code, 409)

        data = {**payload, "request_id": "archive"}
        archive = self.call("POST", "/records", data)
        self.assertEqual(archive["path"], preview["path"])
        self.assertEqual(archive["managed_project"]["id"], self.project["id"])
        self.assertEqual(self.call("GET", f"/records/{contract['id']}/archives")[0]["id"], archive["id"])
        self.call("DELETE", f"/records/{contract['id']}")
        self.assertEqual(self.call("POST", "/records", data)["id"], archive["id"])

    def test_linking_existing_archive_assigns_project_without_renaming_its_folder(self):
        contract = self.call("POST", "/records", {
            "kind": "contract", "title": "测试合同", "project_id": self.project["id"],
            "request_id": "contract",
        })
        archive = self.call("POST", "/records", {
            "kind": "archive", "title": "测试签署件", "company": "虚构客户", "subject": "虚构主体",
            "date": "2026-01-02", "contract_number": "CG-01", "request_id": "existing-archive",
        })
        original = Path(archive["path"]) / "签署件.txt"
        original.write_text("虚构签署件", encoding="utf-8")
        self.call("PUT", f"/records/{contract['id']}/archives/{archive['id']}")
        changed = self.call("GET", f"/records/{archive['id']}")
        self.assertEqual(changed["managed_project"]["id"], self.project["id"])
        self.assertEqual(changed["path"], archive["path"])
        self.assertEqual(original.read_text(encoding="utf-8"), "虚构签署件")

    def test_supplement_links_to_a_distinct_contract_in_the_same_project(self):
        project_id = self.project["id"]
        primary = self.call("POST", "/records", {
            "kind": "contract", "project_id": project_id, "title": "设备主合同", "request_id": "primary",
        })
        supplemental = {
            "kind": "contract", "project_id": project_id, "title": "设备补充协议", "contract_type": "补充协议",
            "parent_contract_id": primary["id"], "request_id": "supplemental",
        }
        agreement = self.call("POST", "/records", supplemental)
        detail = f"/records/{agreement['id']}"
        self.assertEqual(self.call("GET", detail)["parent_contract_id"], primary["id"])
        project = self.call("GET", f"/projects/{project_id}")
        summary = next(item for item in project["records"] if item["id"] == agreement["id"])
        self.assertEqual(summary["parent_contract_id"], primary["id"])
        self.assertEqual(self.call("POST", "/records", supplemental)["id"], agreement["id"])
        self.assertEqual(self.call("PUT", detail, {"kind": "contract", "parent_contract_id": None})["parent_contract_id"], None)
        self.call("PUT", detail, {"kind": "contract", "parent_contract_id": primary["id"]})

        for record, parent in ((agreement, agreement), (primary, agreement)):
            invalid = self.client.put(f"/api/records/{record['id']}", json={
                "kind": "contract", "parent_contract_id": parent["id"],
            })
            self.assertIn(invalid.status_code, (400, 409))

        other_project = self.call("POST", "/projects", {"title": "另一个项目", "request_id": "other-project"})
        invalid = self.client.post("/api/records", json={
            **supplemental, "project_id": other_project["id"], "request_id": "wrong-project",
        })
        self.assertEqual(invalid.status_code, 409)
        self.call("DELETE", f"/projects/{project_id}/records/{primary['id']}")
        unlinked = self.call("GET", detail)
        self.assertIsNone(unlinked["parent_contract_id"])
        self.assertEqual(unlinked["path"], agreement["path"])
        self.assertTrue(Path(primary["path"]).is_dir())
        self.call("PUT", f"/projects/{project_id}/records/{primary['id']}")
        self.call("PUT", detail, {"kind": "contract", "parent_contract_id": primary["id"]})
        self.call("DELETE", f"/records/{primary['id']}")
        self.assertIsNone(self.call("GET", detail)["parent_contract_id"])
        self.assertTrue(Path(primary["path"]).is_dir())

    def test_litigation_case_number_is_searchable_and_keeps_project_number_and_folder(self):
        project_id = self.project["id"]
        payload = {"kind": "litigation", "title": "设备争议", "project_id": project_id,
                   "contract_number": "SS-01", "case_number": "（2026）沪0101民初123号", "request_id": "litigation"}
        case = self.call("POST", "/records", payload)
        self.assertEqual(case["contract_number"], "SS-01")
        self.assertEqual(case["case_number"], payload["case_number"])
        self.assertEqual(case["folder_name"], "SS-01-设备争议")
        self.assertEqual(self.call("GET", "/records?kind=litigation&q=123号")[0]["id"], case["id"])
        project = self.call("GET", f"/projects/{project_id}")
        self.assertEqual(project["records"][0]["case_number"], payload["case_number"])

        detail = f"/records/{case['id']}"
        changed = self.call("PUT", detail, {
            "kind": "litigation", "case_number": "（2026）沪0101民初456号",
        })
        self.assertEqual(changed["path"], case["path"])
        self.assertEqual(self.call("GET", detail)["case_number"], "（2026）沪0101民初456号")
        cleared = self.call("PUT", detail, {"kind": "litigation", "case_number": ""})
        self.assertEqual((cleared["case_number"], cleared["contract_number"]), ("", "SS-01"))

    def test_contract_version_opens_its_snapshot_after_original_changes_and_backup_restore(self):
        entry = self.call("POST", "/records", {
            "kind": "contract", "title": "设备合同", "subject": "虚构主体",
            "date": "2026-01-01", "contract_type": "采购合同",
            "request_id": "versioned",
        })
        route = f"/records/{entry['id']}"
        source = Path(entry["path"]) / "合同原件.txt"
        source.write_text("第一版", encoding="utf-8")
        files = self.call("GET", route)["files"]
        version_data = {
            "title": "业务审定稿", "note": "修订交付日期", "date": "2026-01-02",
            "status": "approved", "file_id": files[0]["id"], "request_id": "version-one",
        }
        first = self.call("POST", route + "/versions", version_data)
        self.assertEqual(first["file_name"], source.name)
        self.assertEqual(first["number"], 1)
        source.write_text("第二版", encoding="utf-8")
        self.assertEqual(self.call("POST", route + "/versions", version_data), first)
        second = self.call("POST", route + "/versions", {**version_data, "request_id": "version-two"})
        self.assertEqual(second["number"], 2)
        self.assertEqual(self.call("GET", route + "/versions"), [second, first])
        self.assertEqual(self.call("GET", route)["files"], files)

        archive = self.call("POST", "/backup", {})["archive"]
        restored = self.call("POST", "/restore", {
            "archive": archive, "destination": str(self.workspace.parent / "恢复"),
        })
        self.client = TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost")
        self.addCleanup(self.client.close)
        self.client.headers["X-Workboard-Token"] = self.client.get("/api/settings").json()["token"]
        self.assertEqual(self.call("GET", route + "/versions"), [second, first])
        for version, content in ((first, "第一版"), (second, "第二版")):
            with patch("workboard.desktop.open_native") as open_native:
                self.call("POST", route + f"/versions/{version['id']}/open", {})
            frozen_path = open_native.call_args.args[0]
            self.assertEqual(frozen_path.read_text(encoding="utf-8"), content)
            self.assertTrue(frozen_path.is_relative_to(Path(restored["workspace_root"])))

        edit = {"title": "签署稿", "note": "", "date": "2026-01-03", "status": "signed"}
        changed = self.call("PUT", route + f"/versions/{second['id']}", edit)
        self.assertEqual(changed, {**second, **edit})
        self.call("DELETE", route + f"/versions/{second['id']}")
        self.assertEqual(self.call("GET", route + "/versions"), [first])
        self.assertEqual(frozen_path.read_text(encoding="utf-8"), "第二版")
        original = Path(self.call("GET", route)["path"]) / source.name
        self.assertEqual(original.read_text(encoding="utf-8"), "第二版")
