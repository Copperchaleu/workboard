from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from workboard.app import create_app
from workboard import store as store_module


class ProjectWorkflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.client = self.connect(self.root / "state")
        self.call("PUT", "/settings", {"workspace": str(self.root / "资料")})
        self.call("POST", "/settings/subjects", {"name": "虚构主体"})

    def connect(self, state):
        client = TestClient(create_app(state, schedule=False), base_url="http://localhost")
        self.addCleanup(client.close)
        client.headers["X-Workboard-Token"] = client.get("/api/settings").json()["token"]
        return client

    def call(self, method, path, data=None):
        response = self.client.request(method, "/api" + path, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def project(self, key, **fields):
        data = {"title": "虚构采购 " + key, "subject": "虚构主体", "company": "虚构客户",
                "project_number": "P-01", "status": "active", "request_id": key, **fields}
        return self.call("POST", "/projects", data)

    def ledger(self, kind, key, **fields):
        return self.call("POST", "/records", {
            "kind": kind, "subject": "虚构主体", "company": "虚构客户", "title": "样例 " + key,
            "contract_number": key, "date": "2025-03-01", "request_id": key, **fields,
        })

    def detail(self, project):
        return self.call("GET", f"/projects/{project['id']}")

    def test_project_contacts_survive_list_detail_and_restart(self):
        contacts = {
            "owner_name": "项目负责人",
            "owner_contact": "010-12345678",
            "counterparty_contact_name": "客户经办人",
            "counterparty_contact": "contact@example.com",
            "court_name": "虚构仲裁委员会",
            "court_contact_name": "机构经办人",
            "court_contact": "010-12340000",
        }
        project = self.project("contacts", **contacts)
        self.assertEqual({field: project[field] for field in contacts}, contacts)
        self.assertEqual(self.project("contacts", **contacts), project)
        changed = self.client.post("/api/projects", json={
            "title": "虚构采购 contacts", "subject": "虚构主体", "company": "虚构客户",
            "project_number": "P-01", "status": "active", "request_id": "contacts",
            **{**contacts, "owner_contact": "020-87654321"},
        })
        self.assertEqual(changed.status_code, 409, changed.text)

        self.client = self.connect(self.root / "state")
        summary, = self.call("GET", "/projects")
        for result in (summary, self.detail(project)):
            self.assertEqual({field: result[field] for field in contacts}, contacts)

    def test_project_edit_preserves_omitted_contacts_and_clears_explicit_empty_values(self):
        project = self.project("edit-contacts", owner_name="原负责人", owner_contact="12345",
                               counterparty_contact_name="对方经办人", counterparty_contact="67890",
                               court_name="虚构法院", court_contact_name="机构经办人", court_contact="10000")
        url = f"/projects/{project['id']}"
        edited = self.call("PUT", url, {
            "title": "更新项目", "owner_name": "新负责人", "counterparty_contact": "", "court_contact": "",
        })
        self.assertEqual(edited["owner_name"], "新负责人")
        self.assertEqual(edited["owner_contact"], "12345")
        self.assertEqual(edited["counterparty_contact_name"], "对方经办人")
        self.assertEqual(edited["counterparty_contact"], "")
        self.assertEqual((edited["court_name"], edited["court_contact_name"], edited["court_contact"]),
                         ("虚构法院", "机构经办人", ""))
        self.assertEqual(self.detail(project)["counterparty_contact"], "")

    def test_linked_record_summaries_preserve_legacy_liaison_values(self):
        project = self.project("record-contacts", owner_name="项目对接人")
        contacts = {"sales": "旧销售人员", "sales_name": "旧联系人", "sales_contact": "010-12345678"}
        record = self.ledger("collection", "record-contacts", project_id=project["id"], **contacts)

        updated = self.call("PUT", f"/records/{record['id']}", {"kind": "collection", "amount": "5"})
        self.assertEqual(updated["path"], record["path"])
        project_summary, = self.call("GET", "/projects")
        for view in (updated, project_summary["records"][0], self.detail(project)["records"][0]):
            self.assertEqual({field: view.get(field) for field in contacts}, contacts)

    def test_project_edit_preserves_omitted_status_and_accepts_explicit_legacy_status(self):
        project = self.project("edit-status", status="paused", owner_name="原负责人", contract_amount="23")
        url = f"/projects/{project['id']}"
        stages = [{"id": "review", "name": "审核"}, {"id": "approval", "name": "审批"}]
        self.call("PUT", url + "/stages", {"stages": stages, "current_stage_id": "approval"})

        payload = {"title": "更新项目", "subject": project["subject"], "project_number": project["project_number"]}
        self.call("PUT", url, payload)
        edited = self.detail(project)
        self.assertEqual(edited["status"], "paused")
        self.assertEqual(edited["current_stage"], {**stages[1], "color": "#64748B"})
        self.assertEqual({field: edited[field] for field in payload}, payload)
        self.assertEqual((edited["owner_name"], edited["contract_amount"]), ("原负责人", "23"))

        self.call("PUT", url, {**payload, "status": "done"})
        self.assertEqual(self.detail(project)["status"], "done")

    def test_project_contract_amount_survives_list_detail_and_restart(self):
        project = self.project("contract-amount", contract_amount=" 125.0000010 ")
        self.assertEqual(project["contract_amount"], "125.000001")
        self.assertEqual(self.project("contract-amount", contract_amount="125.000001"), project)

        self.client = self.connect(self.root / "state")
        summary, = self.call("GET", "/projects")
        self.assertEqual(summary["contract_amount"], "125.000001")
        self.assertEqual(self.detail(project)["contract_amount"], "125.000001")

    def test_project_edit_preserves_omitted_contract_amount_and_supports_clearing(self):
        project = self.project("edit-amount", contract_amount="23")
        url = f"/projects/{project['id']}"
        payload = {"title": "更新项目"}
        self.assertEqual(self.call("PUT", url, payload)["contract_amount"], "23")
        for empty in (None, " \t "):
            with self.subTest(empty=empty):
                self.assertEqual(self.call("PUT", url, {**payload, "contract_amount": "0"})["contract_amount"], "0")
                self.assertIsNone(self.call("PUT", url, {**payload, "contract_amount": empty})["contract_amount"])
                self.assertIsNone(self.detail(project)["contract_amount"])

    def test_project_priority_can_be_set_edited_and_cleared_in_project_views(self):
        new = {"title": "需要关注的项目", "request_id": "project-priority"}
        project = self.call("POST", "/projects", {**new, "priority": "优先级2"})
        self.assertEqual(project["priority"], "优先级2")
        self.assertEqual(self.call("POST", "/projects", {**new, "priority": "优先级2"}), project)
        conflict = self.client.post("/api/projects", json={**new, "priority": "优先级3"})
        self.assertEqual(conflict.status_code, 409, conflict.text)

        url = f"/projects/{project['id']}"
        fields = {"title": project["title"]}
        self.assertEqual(self.call("PUT", url, fields)["priority"], "优先级2")
        self.assertEqual(self.call("PUT", url, {**fields, "priority": "优先级1"})["priority"], "优先级1")
        invalid = self.client.put("/api" + url, json={**fields, "priority": "优先级5"})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.client = self.connect(self.root / "state")
        self.assertEqual(self.detail(project)["priority"], "优先级1")
        self.assertEqual(self.call("GET", "/projects")[0]["priority"], "优先级1")
        for empty in (None, ""):
            with self.subTest(empty=empty):
                self.call("PUT", url, {**fields, "priority": "优先级4"})
                cleared = self.call("PUT", url, {**fields, "priority": empty})
                self.assertEqual(cleared["priority"], "")

    def test_project_star_is_optional_persistent_and_independent_of_project_edits(self):
        project = self.project("starred-project", priority="优先级2")
        other = self.project("another-project")
        base = f"/projects/{project['id']}"
        self.assertIs(project["starred"], False)
        for _ in range(2):
            self.assertEqual(self.call("PUT", base + "/star", {"starred": True}), {"starred": True})
        self.call("PUT", base, {"title": "重命名的重点项目"})
        self.client = self.connect(self.root / "state")
        listed = {item["id"]: item["starred"] for item in self.call("GET", "/projects")}
        self.assertEqual(listed, {project["id"]: True, other["id"]: False})
        self.assertIs(self.detail(project)["starred"], True)
        self.assertEqual(self.detail(project)["priority"], "优先级2")
        invalid = self.client.put("/api" + base + "/star", json={"starred": "false"})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertEqual(self.call("PUT", base + "/star", {"starred": False}), {"starred": False})
        self.assertIs(self.detail(project)["starred"], False)
        self.call("DELETE", base)
        missing = self.client.put("/api" + base + "/star", json={"starred": True})
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_progress_export_uses_selection_inclusive_dates_and_visible_cards(self):
        project = self.project("export-selected", title="重点项目甲", project_number="DEMO-01", priority="优先级1")
        empty = self.project("export-empty", title="没有期间进展的项目")
        other = self.project("export-excluded", title="未勾选的项目")
        base = f"/projects/{project['id']}"
        self.call("PUT", base + "/star", {"starred": True})
        for key, day, note in (
            ("before", "2025-04-10", "开始前的进展"),
            ("start", "2025-04-11", "=按原文导出的首日进展"),
            ("end", "2025-04-20", "末日案件进展"),
            ("after", "2025-04-21", "结束后的进展"),
        ):
            self.call("POST", base + "/notes", {"request_id": key, "event_date": day, "note": note,
                                               "stage_id": "litigation", "record_kind": "litigation",
                                               "category": "和解" if key == "end" else ""})
        self.call("POST", f"/projects/{other['id']}/notes", {
            "request_id": "other-project-note", "event_date": "2025-04-13", "note": "其他项目的进展",
        })
        for key, day, note in (("shown", "2025-04-13", "收到款项"), ("hidden", "2025-04-14", "从时间线移除的到账")):
            self.call("POST", base + "/finance/receipts", {"received_date": day, "amount": "2.5",
                                                            "request_id": key, "note": note})
        hidden = next(item for item in self.detail(project)["timeline"] if item["note"] == "从时间线移除的到账")
        self.call("DELETE", base + "/timeline/receipt/" + hidden["id"].split(":")[1])

        url = "/api/projects/progress-export"
        request = {"project_ids": [project["id"], empty["id"], project["id"]],
                   "start_date": "2025-04-11", "end_date": "2025-04-20"}
        response = self.client.post(url, json=request)
        self.assertEqual(response.status_code, 200, response.text[:300] if not response.is_success else "")
        self.assertEqual(response.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("2025-04-11-2025-04-20.xlsx", response.headers["content-disposition"])
        with closing(load_workbook(BytesIO(response.content), read_only=True)) as workbook:
            self.assertEqual(workbook.sheetnames, ["项目进展", "项目清单"])
            progress = list(workbook["项目进展"].iter_rows())
            header = [cell.value for cell in progress[0]]
            content_col = header.index("进展内容")
            date_col = header.index("发生日期")
            payment_col = header.index("回款金额（万元）")
            rows = {row[content_col].value: row for row in progress[1:]}
            self.assertEqual(set(rows), {"=按原文导出的首日进展", "收到款项", "末日案件进展"})
            self.assertEqual(rows["=按原文导出的首日进展"][content_col].data_type, "s")
            self.assertEqual(rows["=按原文导出的首日进展"][date_col].value.isoformat()[:10], "2025-04-11")
            self.assertEqual(rows["末日案件进展"][date_col].value.isoformat()[:10], "2025-04-20")
            self.assertEqual(rows["末日案件进展"][header.index("所属阶段")].value, "诉讼仲裁")
            self.assertEqual(rows["末日案件进展"][header.index("业务节点")].value, "和解")
            self.assertEqual(rows["收到款项"][payment_col].value, 2.5)
            projects = list(workbook["项目清单"].values)
            self.assertEqual([(row[0], row[-2], row[-1]) for row in projects[1:]],
                             [("重点项目甲", "是", 3), ("没有期间进展的项目", "否", 0)])
        self.assertEqual(self.detail(project)["received_amount"], "5")

        for changed, status in (
            ({"project_ids": []}, 422), ({"project_ids": [True]}, 422),
            ({"start_date": "2025-04-21"}, 422), ({"project_ids": [project["id"], 999999]}, 404),
        ):
            with self.subTest(changed=changed):
                invalid = self.client.post(url, json={**request, **changed})
                self.assertEqual(invalid.status_code, status, invalid.text)

    def test_priority_migration_carries_over_the_highest_linked_ledger_priority_once(self):
        project = self.project("historical-priority")
        empty = self.project("no-historical-priority")
        collection = self.ledger("collection", "legacy-collection-priority", project_id=project["id"], priority="优先级3")
        self.ledger("litigation", "legacy-litigation-priority", project_id=project["id"], priority="优先级1")
        self.ledger("collection", "unlinked-priority", priority="优先级1")
        with closing(sqlite3.connect(self.root / "state" / "workboard.sqlite3")) as db, db:
            if "priority" in {row[1] for row in db.execute("PRAGMA table_info(projects)")}:
                db.execute("ALTER TABLE projects DROP COLUMN priority")

        self.client = self.connect(self.root / "state")
        self.assertEqual(self.project("historical-priority")["priority"], "优先级1")
        self.assertEqual(self.detail(project)["priority"], "优先级1")
        self.assertEqual(self.detail(empty)["priority"], "")
        self.assertEqual(self.call("GET", f"/records/{collection['id']}")["priority"], "优先级3")
        self.call("PUT", f"/projects/{project['id']}", {"title": project["title"], "priority": None})
        self.client = self.connect(self.root / "state")
        self.assertEqual(self.detail(project)["priority"], "")

    def test_project_contacts_enforce_field_length_limits(self):
        payload = {"title": "联系人字段长度", "request_id": "contact-lengths"}
        limits = {"owner_name": 200, "owner_contact": 500,
                  "counterparty_contact_name": 200, "counterparty_contact": 500,
                  "court_name": 200, "court_contact_name": 200, "court_contact": 500}
        project = self.call("POST", "/projects", {**payload, **{field: "字" * limit for field, limit in limits.items()}})
        for field, limit in limits.items():
            with self.subTest(field=field):
                response = self.client.put(f"/api/projects/{project['id']}",
                                           json={"title": payload["title"], field: "字" * (limit + 1)})
                self.assertEqual(response.status_code, 422, response.text)

    def test_pre_contact_project_migrates_and_preserves_original_request_id(self):
        state = self.root / "legacy-state"
        state.mkdir()
        values = {"subject": "", "company": "虚构客户", "title": "旧项目", "project_number": "P-OLD",
                  "status": "active", "note": "旧备注"}
        fingerprint = hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        with closing(sqlite3.connect(state / "workboard.sqlite3")) as db, db:
            db.execute("""CREATE TABLE projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, company TEXT NOT NULL,
                title TEXT NOT NULL, project_number TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
                request_key TEXT NOT NULL UNIQUE, initial_hash TEXT NOT NULL)""")
            db.execute("""INSERT INTO projects(id,subject,company,title,project_number,status,note,request_key,initial_hash)
                VALUES(27,:subject,:company,:title,:project_number,:status,:note,'old-request',:fingerprint)""",
                {**values, "fingerprint": fingerprint})

        self.client = self.connect(state)
        contacts = {"owner_name": "", "owner_contact": "", "counterparty_contact_name": "", "counterparty_contact": "",
                    "court_name": "", "court_contact_name": "", "court_contact": ""}
        detail = self.call("GET", "/projects/27")
        self.assertEqual({field: detail[field] for field in (*values, *contacts)}, {**values, **contacts})
        payload = {**values, "request_id": "old-request"}
        self.assertEqual(detail.get("contract_amount", "missing"), None)
        for fields in ({}, contacts, {"contract_amount": None}, {"contract_amount": ""}, {"priority": None}, {"priority": ""}):
            replay = self.call("POST", "/projects", {**payload, **fields})
            self.assertEqual(replay, {"id": 27, **values, **contacts, "contract_amount": None, "priority": "", "starred": False})
        for fields in ({"owner_name": "其他负责人"}, {"contract_amount": "0"}, {"priority": "优先级2"}):
            changed = self.client.post("/api/projects", json={**payload, **fields})
            self.assertEqual(changed.status_code, 409, changed.text)

    def test_institution_migration_copies_one_clear_contact_group_without_guessing_conflicts(self):
        single = self.project("one-institution")
        conflicts = self.project("several-institutions")
        fields = {"court_name": "甲仲裁院", "court_contact_name": "原联系人", "court_contact": "010-12340000"}
        case = self.ledger("litigation", "original-case", project_id=single["id"], **fields)
        self.ledger("litigation", "another-linked-case", project_id=conflicts["id"], **fields)
        self.ledger("litigation", "different-institution", project_id=conflicts["id"], court_name="乙仲裁院")
        with closing(sqlite3.connect(self.root / "state" / "workboard.sqlite3")) as db, db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(projects)")}
            for field in fields.keys() & columns:
                db.execute(f"ALTER TABLE projects DROP COLUMN {field}")

        self.client = self.connect(self.root / "state")
        detail = self.detail(single)
        self.assertEqual({field: detail[field] for field in fields}, fields)
        self.assertEqual({field: detail["records"][0][field] for field in fields}, fields)
        multiple = self.detail(conflicts)
        self.assertTrue(all(not multiple[field] for field in fields))
        self.assertEqual({row["court_name"] for row in multiple["records"]}, {"甲仲裁院", "乙仲裁院"})
        self.call("PUT", f"/projects/{single['id']}", {"title": single["title"], "court_contact": ""})
        self.client = self.connect(self.root / "state")
        self.assertEqual(self.detail(single)["court_contact"], "")
        self.assertEqual(self.call("GET", f"/records/{case['id']}")["court_contact"], fields["court_contact"])

    def test_title_only_project_gets_a_snapshot_of_the_current_stage_template(self):
        initial = self.call("GET", "/projects/stage-template")
        project = self.call("POST", "/projects", {"title": "只有名称", "request_id": "title-only"})
        template = [{"id": "review", "name": "待审核"}, {"id": "done", "name": "结束"}]
        configured = [{**template[0], "color": "#2563EB"}, {**template[1], "color": "#64748B"}]
        self.assertEqual(self.call("PUT", "/projects/stage-template", {"stages": template}), configured)
        newer = self.call("POST", "/projects", {"title": "新模板", "request_id": "new-template"})
        self.client = self.connect(self.root / "state")
        self.assertEqual(self.detail(project)["stages"], initial)
        self.assertEqual(self.detail(newer)["stages"], configured)
        self.assertEqual(self.detail(newer)["current_stage"], configured[0])
        self.assertEqual(self.detail(project)["subject"], "")

    def test_stage_changes_keep_the_original_names_after_rename_and_removal(self):
        stages = [{"id": "first", "name": "第一阶段", "color": "#1D4ED8"},
                  {"id": "second", "name": "第二阶段", "color": "#15803D"}]
        self.call("PUT", "/projects/stage-template", {"stages": stages})
        project = self.project("stages")
        url = f"/projects/{project['id']}/stages"
        self.call("PUT", url, {"stages": stages, "current_stage_id": "second"})
        recreated = [{"id": "later", "name": "新阶段", "color": "#4338CA"},
                     {**stages[1], "name": "重命名阶段"}]
        self.call("PUT", url, {"stages": recreated})
        result = self.call("PUT", url, {"stages": recreated[:1]})
        self.assertIsNone(result["current_stage"])
        self.assertEqual(result["stages"], recreated[:1])
        changes = [item for item in result["timeline"] if item["type"] == "stage_change"]
        self.assertEqual([(item["from_stage"], item["to_stage"]) for item in reversed(changes)],
                         [(stages[0], stages[1]), (stages[1], recreated[1]), (recreated[1], None)])
        response = self.client.put("/api" + url, json={"stages": recreated[:1], "current_stage_id": "second"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.detail(project)["timeline"], result["timeline"])

    def test_gantt_reuses_stage_history_and_earliest_visible_actual_date(self):
        project = self.project("gantt-dated")
        blank = self.project("gantt-empty")
        deleted = self.project("gantt-deleted")
        path = f"/projects/{project['id']}"
        review = self.detail(project)["current_stage"]
        court = {"id": "custom", "name": "争议评估", "color": "#6B21A8"}
        self.call("PUT", path + "/stages", {"stages": [review, court], "current_stage_id": court["id"]})
        renamed = {**court, "name": "争议跟进", "color": "#991B1B"}
        self.call("PUT", path + "/stages", {"stages": [review, renamed]})
        first = self.call("POST", path + "/notes", {
            "event_date": "2025-03-01", "note": "原合同反馈", "stage_id": review["id"], "request_id": "gantt-activity",
        })
        same_day = self.call("POST", path + "/notes", {
            "event_date": "2025-03-01", "note": "安排评估会议", "stage_id": court["id"], "request_id": "gantt-same-day",
        })
        second = self.call("POST", path + "/notes", {
            "event_date": "2025-03-05", "note": "更新评估意见", "stage_id": court["id"], "request_id": "gantt-later-activity",
        })
        removed = self.call("POST", path + "/notes", {
            "event_date": "2025-02-01", "note": "应移除的记录", "stage_id": review["id"], "request_id": "gantt-removed-note",
        })
        self.call("DELETE", path + f"/notes/{removed['note_id']}")
        self.call("POST", path + "/finance/receipts", {"received_date": "2025-01-01", "amount": "2", "request_id": "gantt-hidden"})
        receipt = next(activity for activity in self.detail(project)["timeline"] if activity["type"] == "receipt")
        self.call("DELETE", path + "/timeline/receipt/" + receipt["id"].split(":")[1])
        self.call("POST", f"/projects/{blank['id']}/notes", {
            "event_date": "2099-03-01", "note": "未来日期", "request_id": "gantt-future",
        })
        self.call("DELETE", f"/projects/{deleted['id']}")

        result = self.call("GET", "/projects/gantt")
        items = {item["project_id"]: item for item in result["items"]}
        self.assertEqual(set(items), {project["id"], blank["id"]})
        dated = items[project["id"]]
        self.assertEqual(dated["first_activity_date"], "2025-03-01")
        self.assertEqual([(change["date"], change["stage"]) for change in dated["stage_changes"]], [
            (result["as_of"], {**court, "color": renamed["color"]}), (result["as_of"], renamed),
        ])
        self.assertEqual(dated["stage_changes"][0]["from_stage"], review)
        self.assertEqual(dated["activities"], [
            {"id": first["id"], "date": "2025-03-01", "stage": review, "label": "原合同反馈", "added_order": first["added_order"]},
            {"id": same_day["id"], "date": "2025-03-01", "stage": renamed, "label": "安排评估会议", "added_order": same_day["added_order"]},
            {"id": second["id"], "date": "2025-03-05", "stage": renamed, "label": "更新评估意见", "added_order": second["added_order"]},
        ])
        self.assertEqual(items[blank["id"]], {
            "project_id": blank["id"], "first_activity_date": None, "stage_changes": [], "activities": [],
        })

    def test_stage_color_and_progress_snapshot_survive_recolor_removal_and_restart(self):
        project = self.project("colored-stage")
        url = f"/projects/{project['id']}"
        review = self.detail(project)["current_stage"]
        self.assertEqual(review["color"], "#2563EB")
        custom = {"id": "custom", "name": "补充审核", "color": "#6B21A8"}
        self.call("PUT", url + "/stages", {"stages": [review, custom], "current_stage_id": "custom"})
        data = {"stage_id": "custom", "event_date": "2025-03-12", "note": "归属补充审核", "request_id": "colored"}
        note = self.call("POST", url + "/notes", data)
        self.assertEqual(note["stage"], custom)
        legacy = self.call("POST", url + "/notes", {
            "event_date": data["event_date"], "note": "旧记录", "request_id": "legacy-no-stage",
        })
        self.assertIsNone(legacy.get("stage"))

        recolored = {**custom, "color": "#991B1B"}
        updated = self.call("PUT", url + "/stages", {"stages": [review, recolored], "current_stage_id": "custom"})
        changes = [item for item in updated["timeline"] if item["type"] == "stage_change"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["to_stage"], recolored)
        self.assertEqual(changes[0]["stage"], recolored)
        self.assertEqual(next(item for item in updated["timeline"] if item["id"] == note["id"])["stage"], recolored)
        self.call("PUT", url + "/stages", {"stages": [review], "current_stage_id": "review"})

        self.client = self.connect(self.root / "state")
        replay = self.call("POST", url + "/notes", data)
        self.assertEqual(replay["id"], note["id"])
        self.assertEqual(replay["stage"]["id"], "custom")
        self.assertEqual(replay["stage"]["name"], custom["name"])
        response = self.client.post("/api" + url + "/notes", json={**data, "request_id": "removed-stage"})
        self.assertEqual(response.status_code, 400, response.text)
        updated = self.call("PUT", url + f"/notes/{note['note_id']}", {
            "event_date": data["event_date"], "note": "旧阶段内容修改",
        })
        self.assertEqual(updated["stage"], replay["stage"])

    def test_staged_matter_events_and_quick_notes_follow_their_project(self):
        project = self.project("stage-matter")
        other = self.project("other-stage-matter")
        record = self.ledger("collection", "stage-matter", project_id=project["id"])
        url = f"/records/{record['id']}/events"
        stage = next(stage for stage in self.detail(project)["stages"] if stage["id"] == "collection")
        data = {"stage_id": stage["id"], "event_date": "2025-03-12", "note": "已联系", "request_id": "staged-event"}
        saved = self.call("POST", url, data)
        event_id = saved["saved_event_id"]
        self.assertEqual(saved["timeline"][0]["stage"], stage)

        quick_data = {"stage_id": stage["id"], "record_id": record["id"], "event_date": data["event_date"],
                      "note": "随心记关联阶段", "request_id": "stage-quick-note"}
        quick = self.call("POST", "/quick-notes", quick_data)
        self.assertEqual(quick["stage"], stage)
        for item in self.detail(project)["timeline"]:
            if item["type"] in {"event", "quick_note"}:
                self.assertEqual(item["stage"], stage)
        invalid = self.client.put(f"/api{url}/{event_id}", json={
            "event_date": data["event_date"], "stage_id": "does-not-exist",
        })
        self.assertEqual(invalid.status_code, 400, invalid.text)
        stages = [item for item in self.detail(project)["stages"] if item["id"] != stage["id"]]
        project_url = f"/projects/{project['id']}"
        self.call("PUT", project_url + "/stages", {"stages": stages})
        self.assertEqual(self.call("POST", url, data)["saved_event_id"], event_id)
        self.assertEqual(self.call("POST", "/quick-notes", quick_data)["id"], quick["id"])
        edited_quick = self.call("PUT", f"/quick-notes/{quick['id']}", {
            "event_date": quick_data["event_date"], "note": "旧阶段随心记修改", "stage_id": stage["id"],
        })
        self.assertEqual(edited_quick["stage"], stage)
        self.call("DELETE", project_url + f"/records/{record['id']}")
        self.call("PUT", f"/projects/{other['id']}/records/{record['id']}")
        for item in self.detail(other)["timeline"]:
            self.assertIsNone(item.get("stage"))
        record_view = self.call("GET", f"/records/{record['id']}")
        self.assertTrue(all(item.get("stage") is None for item in record_view["timeline"]))

    def test_stage_color_validation_and_omitted_color_preserve_existing_configuration(self):
        path = "/projects/stage-template"
        stage = {"id": "new", "name": "新阶段", "color": "#80ab8d"}
        first = self.call("PUT", path, {"stages": [stage]})
        self.assertEqual(first[0]["color"], "#80AB8D")
        self.assertEqual(self.call("PUT", path, {"stages": [{"id": "new", "name": "改名"}]})[0]["color"], "#80AB8D")
        response = self.client.put("/api" + path, json={"stages": [{**stage, "color": "red"}]})
        self.assertEqual(response.status_code, 422, response.text)

    def test_pre_color_database_loads_default_colors_without_reassigning_legacy_progress(self):
        project = self.project("pre-color")
        path = f"/projects/{project['id']}"
        stages = [{"id": "review", "name": "审核"}, {"id": "collection", "name": "催款"}]
        self.call("PUT", "/projects/stage-template", {"stages": stages})
        self.call("PUT", path + "/stages", {"stages": stages, "current_stage_id": "collection"})
        self.call("POST", path + "/notes", {
            "event_date": "2025-03-12", "note": "原项目进展", "request_id": "before-color",
        })
        record = self.ledger("collection", "pre-color", project_id=project["id"])
        self.call("POST", f"/records/{record['id']}/events", {
            "event_date": "2025-03-12", "note": "原催款进展", "request_id": "before-color-matter",
        })
        state = self.root / "state"
        with closing(sqlite3.connect(state / "workboard.sqlite3")) as db, db:
            db.execute("UPDATE project_workflows SET stages=? WHERE project_id=?", (json.dumps(stages), project["id"]))
            db.execute("UPDATE settings SET value=? WHERE key='project_stage_template'", (json.dumps(stages),))
            for table, columns in (("project_notes", ("stage_snapshot",)),
                                   ("matter_events", ("stage_snapshot", "stage_project_id")),
                                   ("project_stage_history", ("from_color", "to_color"))):
                for column in columns:
                    db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        self.client = self.connect(state)
        detail = self.detail(project)
        stage = {**stages[1], "color": "#D97706"}
        self.assertEqual(detail["current_stage"], stage)
        self.assertEqual(self.call("GET", "/projects/stage-template")[1], stage)
        change, = [item for item in detail["timeline"] if item["type"] == "stage_change"]
        self.assertEqual(change["stage"], stage)
        legacy = [item for item in detail["timeline"] if item["type"] in {"project_note", "event"}]
        self.assertEqual(len(legacy), 2)
        self.assertTrue(all(item.get("stage") is None for item in legacy))

    def test_linked_business_status_is_independent_of_workflow_and_preserves_original_records(self):
        project = self.project("status")
        collection = self.ledger("collection", "follow-up", project_id=project["id"], amount="8.5")
        litigation = self.ledger("litigation", "dispute", project_id=project["id"], hearing_date="2099-05-13")
        self.call("POST", f"/records/{collection['id']}/events", {
            "event_date": "2025-03-12", "note": "客户来函", "payment": "2.75", "promise_date": "2099-01-15",
            "request_id": "payment",
        })
        task = self.call("POST", "/todos", {
            "title": "跟进", "due_date": "2099-01-01", "record_id": collection["id"], "request_id": "task",
        })
        summary = self.call("GET", "/projects")[0]
        records = {row["kind"]: row for row in summary["records"]}
        self.assertEqual(records["collection"]["status"], "active")
        self.assertEqual(records["collection"]["recovered_amount"], "2.75")
        self.assertEqual(records["collection"]["latest_communication"], {"event_date": "2025-03-12", "note": "客户来函"})
        self.assertEqual(records["collection"]["next_promise_date"], "2099-01-15")
        self.assertEqual(summary["next_todo"]["id"], task["id"])
        self.assertEqual(summary["next_hearing"]["record_id"], litigation["id"])

        status_url = f"/projects/{project['id']}/records/{{record}}/status"
        self.call("PUT", status_url.format(record=collection["id"]), {"status": "transferred"})
        result = self.call("PUT", status_url.format(record=litigation["id"]), {"status": "closed"})
        self.assertEqual({row["kind"]: row["status"] for row in result["records"]},
                         {"collection": "transferred", "litigation": "closed"})
        self.assertIsNone(result["next_hearing"])
        self.assertEqual(result["current_stage"], summary["current_stage"])
        self.assertEqual(self.call("GET", f"/records/{collection['id']}")["recovered_amount"], "2.75")

    def test_project_note_can_be_written_edited_and_deleted_without_a_ledger_record(self):
        project = self.project("only-note")
        url = f"/projects/{project['id']}/notes"
        data = {"event_date": "2025-03-12", "note": "确认分工", "request_id": "project-note"}
        note = self.call("POST", url, data)
        self.assertEqual(self.call("POST", url, data), note)
        self.assertEqual((note["type"], note["record_id"]), ("project_note", None))
        note_url = f"{url}/{note['note_id']}"
        changed = self.call("PUT", note_url, {"event_date": "2025-03-14", "note": "分工已确认"})
        self.assertEqual(self.detail(project)["latest_activity"], changed)
        self.assertEqual(self.call("GET", "/projects")[0]["latest_activity"]["note"], "分工已确认")
        self.assertEqual(self.call("DELETE", note_url), {"deleted": True})
        self.assertEqual(self.call("DELETE", note_url), {"deleted": True})
        self.assertEqual(self.detail(project)["timeline"], [])
        replay = self.client.post("/api" + url, json=data)
        self.assertEqual(replay.status_code, 410, replay.text)

    def test_linked_undated_legacy_record_stays_visible_without_a_dated_milestone(self):
        project = self.project("blank-date")
        record = self.ledger("archive", "blank-date", project_id=project["id"])
        with closing(sqlite3.connect(self.root / "state" / "workboard.sqlite3")) as db, db:
            db.execute("UPDATE records SET date='' WHERE id=?", (record["id"],))
        detail = self.detail(project)
        self.assertEqual(detail["records"][0]["date"], "")
        self.assertEqual(detail["timeline"][0]["record_id"], record["id"])
        self.assertIsNone(detail["latest_milestone"])

    def test_deleting_generated_timeline_cards_preserves_their_sources(self):
        project = self.project("remove-generated-cards")
        another = self.project("another-timeline")
        base = f"/projects/{project['id']}"
        contract = self.ledger("contract", "timeline-contract", project_id=project["id"], contract_type="销售合同")
        original = Path(contract["path"]) / "签署件.txt"
        original.write_bytes(b"sample original")
        version_url = f"/records/{contract['id']}/versions"
        version = self.call("POST", version_url, {"title": "审核稿", "status": "draft",
                            "date": "2025-03-10", "request_id": "timeline-version"})
        case = self.ledger("litigation", "timeline-case", project_id=project["id"], hearing_date="2099-10-15")
        case_url = f"/records/{case['id']}"
        event, = self.call("POST", case_url + "/events", {
            "event_date": "2025-04-03", "appointment_date": "2099-10-13", "note": "历史庭期安排",
            "request_id": "timeline-event",
        })["timeline"]
        note = self.call("POST", base + "/notes", {
            "event_date": "2025-04-04", "appointment_date": "2099-10-11", "note": "收到新的庭期安排",
            "stage_id": "litigation", "record_kind": "litigation", "request_id": "timeline-note",
        })
        finance_url = base + "/finance"
        receipt, = self.call("POST", finance_url + "/receipts", {
            "received_date": "2025-05-03", "amount": "3.5", "request_id": "timeline-receipt",
        })["receipts"]
        self.call("PUT", base + "/stages", {"stages": self.detail(project)["stages"], "current_stage_id": "litigation"})
        before = self.detail(project)
        generated = [item for item in before["timeline"] if item["type"] not in {"event", "project_note"}]
        self.assertEqual({item["type"] for item in generated}, {
            "stage_change", "milestone", "contract_version", "hearing", "appointment", "project_appointment", "receipt",
        })
        receipt_card = f"/timeline/receipt/{receipt['id']}"
        foreign = self.client.delete(f"/api/projects/{another['id']}{receipt_card}")
        self.assertEqual(foreign.status_code, 404, foreign.text)
        for item in generated:
            kind, source_id = item["id"].split(":")
            self.assertEqual(self.call("DELETE", f"{base}/timeline/{kind}/{source_id}"), {"deleted": True})
        self.assertEqual(self.call("DELETE", base + receipt_card), {"deleted": True})

        self.client = self.connect(self.root / "state")
        detail = self.detail(project)
        self.assertEqual({item["id"] for item in detail["timeline"]}, {f"event:{event['id']}", note["id"]})
        self.assertEqual(detail["current_stage_id"], "litigation")
        self.assertEqual(detail["received_amount"], "3.5")
        self.assertEqual(detail["next_hearing"]["date"], "2099-10-11")
        self.assertEqual(self.call("GET", finance_url)["receipts"], [receipt])
        self.assertEqual(self.call("GET", version_url), [version])
        self.assertEqual({record["id"] for record in detail["records"]}, {contract["id"], case["id"]})
        self.assertEqual(self.call("GET", case_url)["timeline"], [event])
        self.assertEqual(original.read_bytes(), b"sample original")

    def test_timeline_records_the_addition_order_across_card_types_and_preserves_it_on_edit(self):
        project = self.project("timeline-added-order")
        base = f"/projects/{project['id']}"
        self.call("PUT", base + "/stages", {"stages": self.detail(project)["stages"], "current_stage_id": "litigation"})
        note_data = {"event_date": "2025-05-06", "note": "补录收到庭期通知", "stage_id": "litigation",
                     "record_kind": "litigation", "appointment_date": "2099-04-05", "request_id": "later-older-note"}
        note = self.call("POST", base + "/notes", note_data)
        self.call("POST", base + "/finance/receipts", {
            "received_date": "2025-04-06", "amount": "1.8", "request_id": "latest-older-receipt",
        })
        self.client = self.connect(self.root / "state")
        cards = {item["type"]: item for item in self.detail(project)["timeline"]}
        self.assertLess(cards["stage_change"]["added_order"], cards["project_note"]["added_order"])
        self.assertLess(cards["project_note"]["added_order"], cards["receipt"]["added_order"])
        self.assertEqual(cards["project_appointment"]["added_order"], cards["project_note"]["added_order"])
        self.assertEqual(self.call("POST", base + "/notes", note_data), note)
        changed = self.call("PUT", base + f"/notes/{note['note_id']}", {
            "event_date": "2025-03-05", "note": "更正进展内容",
        })
        self.assertEqual(changed["added_order"], note["added_order"])
        self.assertEqual(changed["date"], "2025-03-05")

    def test_collection_communication_belongs_to_project_without_a_ledger_or_directory(self):
        self.client = self.connect(self.root / "no-workspace")
        project = self.call("POST", "/projects", {"title": "项目催款沟通", "request_id": "collection-project"})
        endpoint = f"/projects/{project['id']}/notes"
        data = {
            "request_id": "collection-note", "record_kind": "collection", "stage_id": "collection",
            "event_date": "2025-03-03", "note": "确认收到了催款函", "category": "电话沟通",
            "promise_date": "2025-04-01", "add_to_todos": True, "todo_title": "跟进客户付款",
        }
        created = self.call("POST", endpoint, data)
        self.assertEqual((created["record_kind"], created["record_id"]), ("collection", None))
        self.assertEqual(created["stage"]["id"], "collection")
        self.assertEqual(self.call("POST", endpoint, data), created)
        detail = self.detail(project)
        self.assertEqual(detail["records"], [])
        self.assertIn(created, detail["timeline"])
        self.assertEqual(detail["next_todo"]["due_date"], "2025-04-01")

        self.call("POST", endpoint, {"request_id": "general", "event_date": "2025-03-04", "note": "其他进展"})
        summary, = self.call("GET", "/projects")
        self.assertEqual(summary["latest_collection_activity"], created)
        self.assertEqual(summary["next_collection_promise_date"], "2025-04-01")
        self.assertTrue(any(row["id"] == created["id"] and row["project_id"] == project["id"]
                            for row in self.call("GET", "/projects/recent-progress")))

        note_endpoint = endpoint + f"/{created['note_id']}"
        edited = self.call("PUT", note_endpoint, {"event_date": "2025-03-03", "note": "补充沟通说明"})
        self.assertEqual((edited["category"], edited["promise_date"]), ("电话沟通", "2025-04-01"))
        self.call("PUT", note_endpoint, {"event_date": "2025-03-03", "note": "取消承诺日期", "promise_date": None})
        self.assertIsNone(self.detail(project)["next_collection_promise_date"])
        self.call("DELETE", note_endpoint)
        self.assertIsNone(self.detail(project)["latest_collection_activity"])

    def test_business_node_choices_reuse_saved_progress_by_kind_after_restart(self):
        first = self.project("first-node")
        second = self.project("second-node")
        collection = "/projects/progress-categories?kind=collection"
        litigation = "/projects/progress-categories?kind=litigation"
        self.assertEqual(self.call("GET", collection), [])

        record = self.ledger("collection", "legacy-node", project_id=first["id"])
        self.call("POST", f"/records/{record['id']}/events", {
            "event_date": "2025-06-01", "request_id": "legacy-event", "category": " 历史来函 ",
        })

        def add_note(project, key, kind, category):
            return self.call("POST", f"/projects/{project['id']}/notes", {
                "request_id": key, "record_kind": kind, "stage_id": kind, "event_date": "2025-03-03",
                "note": "自定义节点测试", "category": category,
            })

        add_note(first, "legacy-duplicate", "collection", "历史来函")
        add_note(second, "new-litigation-node", "litigation", "庭前阅卷")
        saved = add_note(second, "new-collection-node", "collection", " 分期方案确认 ")
        self.assertEqual(saved["category"], "分期方案确认")
        self.assertEqual(self.call("GET", collection), ["分期方案确认", "历史来函"])

        self.client = self.connect(self.root / "state")
        self.assertEqual(self.call("GET", collection), ["分期方案确认", "历史来函"])
        self.assertEqual(self.call("GET", litigation), ["庭前阅卷"])

    def test_litigation_progress_is_visible_across_project_views_without_registering_a_case(self):
        self.client = self.connect(self.root / "no-workspace")
        project = self.call("POST", "/projects", {"title": "诉前准备", "request_id": "litigation-project"})
        endpoint = f"/projects/{project['id']}/notes"
        data = {"request_id": "litigation-note", "record_kind": "litigation", "event_date": "2025-04-03",
                "note": "准备仲裁申请", "category": "举证", "stage_id": "litigation", "add_to_todos": True}
        progress = self.call("POST", endpoint, data)
        self.assertEqual(self.call("POST", endpoint, data), progress)
        self.assertEqual((progress["record_kind"], progress["record_id"]), ("litigation", None))
        self.assertEqual(self.detail(project)["records"], [])
        self.assertIn(progress, self.detail(project)["timeline"])
        summary, = self.call("GET", "/projects")
        self.assertEqual(summary["latest_litigation_activity"], progress)
        self.assertIsNone(summary["latest_collection_activity"])
        self.assertEqual([item["id"] for item in self.call("GET", "/projects/recent-progress")], [progress["id"]])

        progress_url = endpoint + f"/{progress['note_id']}"
        edited = self.call("PUT", progress_url, {"event_date": data["event_date"], "note": "提交仲裁申请"})
        self.assertEqual(edited["category"], "举证")
        self.call("DELETE", progress_url)
        self.assertIsNone(self.detail(project)["latest_litigation_activity"])

    def test_prior_litigation_stage_notes_are_recovered_without_changing_the_request_key(self):
        project = self.project("old-litigation-note")
        endpoint = f"/projects/{project['id']}/notes"
        data = {"request_id": "original-note", "event_date": "2025-04-03",
                "note": "案件材料预审", "stage_id": "litigation"}
        original = self.call("POST", endpoint, data)
        with closing(sqlite3.connect(self.root / "state" / "workboard.sqlite3")) as db, db:
            db.execute("UPDATE project_notes SET record_kind=NULL WHERE id=?", (original["note_id"],))
        self.client = self.connect(self.root / "state")
        current = self.call("POST", endpoint, data)
        self.assertEqual((current["id"], current["record_kind"]), (original["id"], "litigation"))
        self.assertEqual(self.detail(project)["latest_litigation_activity"], current)

    def test_project_litigation_progress_schedules_a_hearing_and_preserves_historical_hearings(self):
        project = self.project("project-hearing")
        self.ledger("litigation", "old-hearing", project_id=project["id"], hearing_date="2099-11-19")
        endpoint = f"/projects/{project['id']}/notes"
        data = {"request_id": "new-project-hearing", "record_kind": "litigation", "stage_id": "litigation",
                "event_date": "2025-03-03", "note": "收到开庭通知", "appointment_date": "2099-09-10"}
        progress = self.call("POST", endpoint, data)
        self.assertEqual(self.call("POST", endpoint, data), progress)
        changed = self.client.post("/api" + endpoint, json={**data, "appointment_date": None})
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertIsNone(progress["record_id"])
        self.assertEqual(progress["appointment_date"], data["appointment_date"])
        detail = self.detail(project)
        appointment = detail["next_hearing"]
        self.assertEqual((appointment["type"], appointment["date"], appointment["stage"]["id"]),
                         ("project_appointment", "2099-09-10", "litigation"))
        self.assertIn(appointment, detail["timeline"])
        self.assertEqual(self.call("GET", "/projects")[0]["next_hearing"], appointment)

        progress_url = endpoint + f"/{progress['note_id']}"
        values = {"event_date": data["event_date"], "note": "通知已确认"}
        self.assertEqual(self.call("PUT", progress_url, values)["appointment_date"], "2099-09-10")
        self.call("PUT", progress_url, {**values, "appointment_date": None})
        detail = self.detail(project)
        self.assertNotIn(appointment, detail["timeline"])
        self.assertEqual(detail["next_hearing"]["date"], "2099-11-19")

    def test_project_note_creates_one_independent_follow_up_task(self):
        project = self.project("note-and-todo")
        url = f"/projects/{project['id']}/notes"
        data = {"event_date": "2025-03-12", "note": "等待书面回复", "request_id": "note-with-task",
                "add_to_todos": True, "todo_title": "确认回复", "todo_due_date": "2099-04-01"}
        note = self.call("POST", url, data)
        self.assertEqual(self.call("POST", url, data), note)
        task, = self.call("GET", f"/todos?project_id={project['id']}")
        self.assertEqual((task["title"], task["due_date"], task["managed_project"]["id"], task["project"]),
                         ("确认回复", "2099-04-01", project["id"], None))
        self.assertEqual(self.detail(project)["next_todo"]["id"], task["id"])
        self.call("DELETE", f"{url}/{note['note_id']}")
        self.assertEqual(self.call("GET", "/todos"), [task])

    def test_todo_with_project_and_ledger_requires_their_link(self):
        project = self.project("task-project")
        record = self.ledger("contract", "task-record", contract_type="采购合同")
        data = {"title": "分工", "record_id": record["id"], "project_id": project["id"], "request_id": "both"}
        response = self.client.post("/api/todos", json=data)
        self.assertEqual(response.status_code, 409, response.text)
        url = f"/projects/{project['id']}/records/{record['id']}"
        self.call("PUT", url)
        todo = self.call("POST", "/todos", data)
        self.assertEqual(todo["project"]["id"], record["id"])
        self.call("DELETE", url)
        saved = self.call("GET", f"/todos/{todo['id']}")
        self.assertIsNone(saved["project"])
        self.assertEqual(saved["managed_project"]["id"], project["id"])

    def test_recent_progress_returns_original_notes_and_events_with_project_identity(self):
        project = self.project("recent")
        record = self.ledger("collection", "recent-record", project_id=project["id"])
        self.call("POST", f"/records/{record['id']}/events", {
            "event_date": "2025-03-12", "note": "已联系客户", "request_id": "record-note",
        })
        self.call("POST", f"/projects/{project['id']}/notes", {
            "event_date": "2025-03-15", "note": "已分给经办人", "request_id": "recent-project-note",
        })
        progress = self.call("GET", "/projects/recent-progress")
        self.assertEqual([(item["type"], item["project_id"], item["project_title"], item["note"]) for item in progress], [
            ("project_note", project["id"], project["title"], "已分给经办人"),
            ("event", project["id"], project["title"], "已联系客户"),
        ])

    def test_deleted_project_disappears_from_project_views_after_restart(self):
        removed = self.project("remove")
        retained = self.project("retain")
        url = f"/projects/{removed['id']}"
        record = self.ledger("collection", "deleted-project-record", project_id=removed["id"])
        self.call("POST", f"/records/{record['id']}/events", {
            "event_date": "2025-03-10", "note": "原跟进", "request_id": "removed-record-event",
        })
        self.call("POST", "/todos", {"title": "原待办", "record_id": record["id"], "request_id": "removed-todo"})
        for project in (removed, retained):
            self.call("POST", f"/projects/{project['id']}/notes", {
                "event_date": "2025-03-15", "note": project["title"], "request_id": f"note-{project['id']}",
            })
        self.assertEqual(self.call("DELETE", url), {"deleted": True})
        self.client = self.connect(self.root / "state")
        self.assertEqual(self.call("DELETE", url), {"deleted": True})
        self.assertEqual([row["id"] for row in self.call("GET", "/projects")], [retained["id"]])
        self.assertEqual([row["note"] for row in self.call("GET", "/projects/recent-progress")], [retained["title"]])
        for method, path, data, status in (
            ("GET", url, None, 404),
            ("PUT", url, {"title": "再次编辑"}, 404),
            ("POST", "/projects", {"title": "虚构采购 remove", "subject": "虚构主体", "company": "虚构客户",
                                   "project_number": "P-01", "status": "active", "request_id": "remove"}, 410),
            ("DELETE", "/projects/999", None, 404),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, "/api" + path, json=data)
                self.assertEqual(response.status_code, status, response.text)

    def test_deleting_project_preserves_ledger_context_and_original_files_through_restore(self):
        project = self.project("keep-ledger")
        record = self.ledger("litigation", "keep-case", project_id=project["id"])
        unrelated = self.ledger("litigation", "unrelated-case")
        record_url = f"/records/{record['id']}"
        original = Path(record["path"]) / "证据.txt"
        original.write_bytes(b"fictional original data")
        attachment, = self.call("GET", record_url)["files"]
        event, = self.call("POST", record_url + "/events", {
            "event_date": "2025-03-10", "category": "举证", "file_ids": [attachment["id"]], "request_id": "keep-event",
        })["timeline"]
        note = self.call("POST", "/quick-notes", {
            "event_date": "2025-03-15", "note": "原随心记", "record_id": record["id"], "request_id": "keep-note",
        })
        todo = self.call("POST", "/todos", {"title": "原待办", "project_id": project["id"],
                                          "record_id": record["id"], "request_id": "keep-todo"})

        self.call("DELETE", f"/projects/{project['id']}")
        detail = self.call("GET", record_url)
        self.assertNotIn("managed_project", detail)
        self.assertEqual(detail["files"], [attachment])
        self.assertEqual(next(row for row in detail["timeline"] if row["id"] == event["id"])["attachments"], [attachment])
        self.assertEqual(original.read_bytes(), b"fictional original data")
        rows = {row["id"]: row for row in self.call("GET", "/records?kind=litigation")}
        self.assertTrue(rows[record["id"]]["linked_to_deleted_project"])
        self.assertNotIn("linked_to_deleted_project", rows[unrelated["id"]])
        self.assertEqual(self.call("GET", "/quick-notes")["items"], [{**note, "linked_to_deleted_project": True}])
        saved = self.call("GET", f"/todos/{todo['id']}")
        self.assertNotIn("managed_project", saved)
        self.assertEqual(saved["project"]["id"], record["id"])

        archive = self.call("POST", "/backup", {})["archive"]
        restore = self.call("POST", "/restore", {"archive": archive, "destination": str(self.root / "恢复")})
        self.client = self.connect(Path(restore["state_dir"]))
        self.assertEqual(self.call("GET", "/projects"), [])
        restored = self.call("GET", record_url)
        self.assertEqual(restored["files"], [attachment])
        self.assertEqual((Path(restored["path"]) / original.name).read_bytes(), b"fictional original data")

    def test_archive_link_does_not_assign_new_record_to_a_deleted_project(self):
        project = self.project("keep-contract")
        contract = self.ledger("contract", "kept-contract", project_id=project["id"], contract_type="采购合同")
        archive = self.ledger("archive", "another-archive")
        url = f"/records/{contract['id']}/archives"
        self.call("DELETE", f"/projects/{project['id']}")

        response = self.client.put(f"/api{url}/{archive['id']}")
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.call("GET", url), [])
        self.assertNotIn("linked_to_deleted_project", self.call("GET", f"/records/{archive['id']}"))

    def test_case_activity_refs_only_its_own_originals_and_supplies_upcoming_appointment(self):
        project = self.project("case-files")
        record = self.ledger("litigation", "case-files", project_id=project["id"])
        other = self.ledger("litigation", "other-files", project_id=project["id"])
        files = []
        for entry in (record, other):
            original = Path(entry["path"]) / "证据.txt"
            original.write_text("虚构证据", encoding="utf-8")
            files.append(self.call("GET", f"/records/{entry['id']}")["files"][0])
        url = f"/records/{record['id']}/events"
        form = {"event_date": "2025-03-12", "appointment_date": "2099-03-12", "category": "举证", "file_ids": [files[0]["id"]],
                "request_id": "case-progress"}
        invalid = self.client.post("/api" + url, json={**form, "file_ids": [files[1]["id"]]})
        self.assertEqual(invalid.status_code, 400, invalid.text)
        event, = self.call("POST", url, form)["timeline"]
        self.assertEqual(event["attachments"], [files[0]])
        detail = self.detail(project)
        progress = next(item for item in detail["timeline"] if item["type"] == "event")
        self.assertEqual((progress["category"], progress["attachments"]), ("举证", [files[0]]))
        self.assertEqual(detail["next_hearing"]["date"], "2099-03-12")
        self.call("PUT", f"{url}/{event['id']}", {"event_date": "2025-03-15", "note": "已收证据", "file_ids": []})
        self.assertTrue((Path(record["path"]) / "证据.txt").is_file())
        self.assertNotIn("attachments", self.call("GET", f"/records/{record['id']}")["timeline"][0])

    def test_contract_version_edits_refresh_the_same_project_timeline_entry(self):
        project = self.project("versions")
        record = self.ledger("contract", "versions", project_id=project["id"], contract_type="销售合同")
        url = f"/records/{record['id']}/versions"
        version = self.call("POST", url, {"title": "合同初稿", "date": "2025-03-12", "request_id": "version"})
        archive = self.ledger("archive", "archived-version", source_contract_id=record["id"])
        previous, = [item for item in self.detail(project)["timeline"] if item["type"] == "contract_version"]
        self.call("PUT", f"{url}/{version['id']}", {"title": "合同签署稿", "date": "2025-03-13", "status": "signed"})
        detail = self.detail(project)
        edited, = [item for item in detail["timeline"] if item["type"] == "contract_version"]
        self.assertEqual((edited["id"], edited["title"], edited["version_status"]), (previous["id"], "合同签署稿", "signed"))
        current = next(item for item in detail["records"] if item["id"] == record["id"])
        self.assertEqual((current["version_status"], current["version_number"], current["version_date"],
                          current["archive_count"]), ("signed", 1, "2025-03-13", 1))
        self.assertIn(archive["id"], [item["id"] for item in detail["records"]])

    def test_contract_quick_note_edits_update_the_existing_project_timeline_item(self):
        project = self.project("contract-notes")
        record = self.ledger("contract", "contract-notes", project_id=project["id"], contract_type="销售合同")
        note = self.call("POST", "/quick-notes", {
            "record_id": record["id"], "event_date": "2025-03-12", "note": "修改合同", "request_id": "quick",
        })
        url = f"/quick-notes/{note['id']}"
        self.call("PUT", url, {"event_date": "2025-03-13", "note": "已修改合同"})
        self.assertEqual(self.detail(project)["latest_activity"]["note"], "已修改合同")
        self.call("DELETE", url)
        self.assertIsNone(self.detail(project)["latest_activity"])

    def test_linking_legacy_contract_adopts_unambiguous_archives_and_preserves_files_on_restore(self):
        first = self.project("archive-owner")
        second = self.project("archive-conflict")
        contract = self.ledger("contract", "legacy-contract", contract_type="采购合同")
        archive = self.ledger("archive", "legacy-archive")
        contract_id, archive_id = contract["id"], archive["id"]
        original = Path(archive["path"]) / "原始签署件.txt"
        original.write_text("虚构签署件", encoding="utf8")
        self.call("PUT", f"/records/{contract_id}/archives/{archive_id}")
        self.call("PUT", f"/projects/{first['id']}/records/{contract_id}")
        self.assertEqual({item["id"] for item in self.detail(first)["records"]}, {contract_id, archive_id})
        current_archive = self.call("GET", f"/records/{archive_id}")
        self.assertEqual(current_archive["path"], archive["path"])
        self.assertEqual(current_archive["managed_project"]["id"], first["id"])

        self.call("DELETE", f"/projects/{first['id']}/records/{archive_id}")
        conflicting = self.client.put(f"/api/projects/{second['id']}/records/{archive_id}")
        self.assertEqual(conflicting.status_code, 409, conflicting.text)
        another_contract = self.ledger("contract", "another-contract", contract_type="采购合同", project_id=second["id"])
        via_archive_route = self.client.put(f"/api/records/{another_contract['id']}/archives/{archive_id}")
        self.assertEqual(via_archive_route.status_code, 409, via_archive_route.text)
        self.call("PUT", f"/projects/{first['id']}/records/{contract_id}")

        snapshot = self.call("POST", "/backup", {})["archive"]
        result = self.call("POST", "/restore", {"archive": snapshot, "destination": str(self.root / "归档恢复")})
        self.client = self.connect(Path(result["state_dir"]))
        self.assertEqual({item["id"] for item in self.detail(first)["records"]}, {contract_id, archive_id})
        self.assertEqual([item["id"] for item in self.call("GET", f"/records/{contract_id}/archives")], [archive_id])
        restored = self.call("GET", f"/records/{archive_id}")
        self.assertEqual((Path(restored["path"]) / original.name).read_text(encoding="utf8"), "虚构签署件")

    def test_linking_contract_rejects_archive_owned_by_another_project(self):
        first = self.project("first-owner")
        second = self.project("second-owner")
        contract = self.ledger("contract", "unassigned-contract", contract_type="采购合同")
        archive = self.ledger("archive", "assigned-archive", project_id=first["id"])
        self.call("PUT", f"/records/{contract['id']}/archives/{archive['id']}")
        conflicting = self.client.put(f"/api/projects/{second['id']}/records/{contract['id']}")
        self.assertEqual(conflicting.status_code, 409, conflicting.text)
        self.assertEqual(self.detail(second)["records"], [])

    def test_explicit_archive_confirmation_requires_a_linked_archive_and_survives_restart(self):
        project = self.project("archive-confirmation")
        url = f"/projects/{project['id']}/archive"
        blocked = self.client.put("/api" + url, json={"archived": True})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIsNone(self.detail(project)["archived_at"])
        original = self.ledger("archive", "final-archive", project_id=project["id"])
        attachment = Path(original["path"]) / "签署件.txt"
        attachment.write_text("虚构签署文件", encoding="utf8")
        closed = self.call("PUT", url, {"archived": True})
        self.assertTrue(closed["archived_at"])
        self.client = self.connect(self.root / "state")
        self.assertEqual(self.call("GET", "/projects")[0]["archived_at"], closed["archived_at"])
        self.assertEqual(self.call("PUT", url, {"archived": True})["archived_at"], closed["archived_at"])
        reopened = self.call("PUT", url, {"archived": False})
        self.assertIsNone(reopened["archived_at"])
        self.assertTrue(attachment.is_file())

    def test_finance_receipt_replaces_original_timeline_payment_after_legacy_adoption(self):
        project = self.project("receipt-timeline")
        collection = self.ledger("collection", "receipt-timeline", project_id=project["id"])
        ledger_url = f"/records/{collection['id']}/events"
        source, = self.call("POST", ledger_url, {"event_date": "2025-03-14", "payment": "2.5", "note": "沟通后收到款项",
                                                "request_id": "historical"})["timeline"]
        before = [item for item in self.detail(project)["timeline"] if item["payment"] is not None]
        self.assertEqual([(item["type"], item["payment"]) for item in before], [("event", "2.5")])
        url = f"/projects/{project['id']}/finance/receipts"
        self.call("POST", url, {"received_date": "2025-03-14", "amount": "2.5", "note": "财务确认",
                                "legacy_event_id": source["id"], "request_id": "adopt-historical"})
        after = self.detail(project)
        self.assertEqual([(item["type"], item["payment"]) for item in after["timeline"] if item["payment"] is not None],
                         [("receipt", "2.5")])
        self.assertTrue(any(item["type"] == "event" and item["note"] == "沟通后收到款项" for item in after["timeline"]))
        self.assertEqual(after["latest_activity"]["type"], "receipt")
        self.assertEqual(self.call("GET", "/projects")[0]["latest_activity"], after["latest_activity"])
        recent = self.call("GET", "/projects/recent-progress")
        self.assertEqual([(item["type"], item["note"]) for item in recent], [("event", "沟通后收到款项")])

    def test_each_linked_ledger_is_one_milestone_with_single_project_ownership(self):
        project = self.project("one")
        other = self.project("two")
        self.assertEqual(self.project("one")["id"], project["id"])
        self.assertIsNone(self.detail(project)["latest_milestone"])
        ledger = self.ledger("contract", "review", contract_type="采购合同")
        url = f"/projects/{project['id']}/records/{ledger['id']}"
        self.call("PUT", url)
        self.call("PUT", url)
        response = self.client.put(f"/api/projects/{other['id']}/records/{ledger['id']}")
        self.assertEqual(response.status_code, 409, response.text)
        detail = self.detail(project)
        self.assertEqual([(row["type"], row["record_id"]) for row in detail["timeline"]], [("milestone", ledger["id"])])
        self.assertEqual(detail["latest_milestone"], detail["timeline"][0])
        self.assertIsNone(detail["latest_activity"])
        self.assertEqual(detail["status"], project["status"])
        self.assertEqual(self.call("GET", f"/records/{ledger['id']}")["managed_project"]["id"], project["id"])
        standalone = self.client.post(f"/api/projects/{project['id']}/milestones",
                                      json={"title": "独立条目", "request_id": "separate"})
        self.assertIn(standalone.status_code, (404, 405))

        self.call("DELETE", url)
        self.assertEqual(self.detail(project)["timeline"], [])
        self.assertEqual(self.detail(project)["status"], project["status"])
        self.assertTrue(Path(ledger["path"]).is_dir())
        self.assertNotIn("managed_project", self.call("GET", f"/records/{ledger['id']}"))

    def test_linked_record_recovers_after_interrupted_folder_publish(self):
        project = self.project("recovery")
        fields = {"project_id": project["id"]}
        rename = store_module._rename

        def interrupt_after_rename(source, target):
            rename(source, target)
            raise RuntimeError("interrupted after folder rename")

        with patch.object(store_module, "_rename", side_effect=interrupt_after_rename):
            with self.assertRaisesRegex(RuntimeError, "interrupted after folder rename"):
                self.ledger("archive", "resume", **fields)
        self.client = self.connect(self.root / "state")
        linked = self.detail(project)["timeline"]
        self.assertEqual(len(linked), 1)
        record = self.ledger("archive", "resume", **fields)
        self.assertEqual((linked[0]["type"], linked[0]["record_id"]), ("milestone", record["id"]))
        self.assertTrue(Path(record["path"]).is_dir())

    def test_project_creation_of_ledgers_and_full_business_timeline(self):
        project = self.project("timeline", owner_name="项目负责人", owner_contact="010-12345678",
                               counterparty_contact_name="客户联系人", counterparty_contact="contact@example.com",
                               contract_amount="100.5")
        forms = {
            "contract": {"contract_type": "销售合同"},
            "archive": {"date": "2025-03-03"},
            "collection": {"date": "2025-03-04"},
            "litigation": {"date": "2025-03-05", "hearing_date": "2025-09-10"},
        }
        created = {}
        for kind, fields in forms.items():
            entry = self.ledger(kind, kind, project_id=project["id"], **fields)
            created[kind] = entry
            self.assertEqual(self.ledger(kind, kind, project_id=project["id"], **fields)["id"], entry["id"])
            self.assertEqual([row["id"] for row in self.call("GET", "/records?kind=" + kind)], [entry["id"]])
            self.assertTrue(Path(entry["path"]).is_dir())
        payment = self.call("POST", f"/records/{created['collection']['id']}/events", {
            "event_date": "2025-03-12", "note": "第一笔款已收到", "payment": "12.8", "request_id": "first-payment",
        })["timeline"][0]
        self.call("POST", f"/records/{created['collection']['id']}/events", {
            "event_date": "2025-03-15", "payment": "1", "request_id": "second-payment",
        })
        self.call("POST", f"/records/{created['litigation']['id']}/events", {
            "event_date": "2025-03-20", "note": "法院已收材料", "request_id": "first-court-call",
        })
        self.call("POST", "/quick-notes", {
            "event_date": "2025-03-06", "note": "补充合同沟通", "record_id": created["contract"]["id"],
            "request_id": "contract-note",
        })
        self.call("POST", "/quick-notes", {
            "event_date": "2025-03-08", "note": "再次跟进催款", "record_id": created["collection"]["id"],
            "request_id": "collection-note",
        })
        detail = self.detail(project)
        timeline = detail["timeline"]
        self.assertEqual([item["date"] for item in timeline], sorted((item["date"] for item in timeline), reverse=True))
        self.assertEqual(len(timeline), 10)
        self.assertEqual([(item["record_kind"], item["record_id"]) for item in timeline if item["type"] == "milestone"],
                         [(kind, created[kind]["id"]) for kind in reversed(forms)])
        self.assertEqual([(item["date"], item["payment"]) for item in timeline if item["payment"] is not None],
                         [("2025-03-15", "1"), ("2025-03-12", "12.8")])
        self.assertEqual(detail["received_amount"], "13.8")
        self.assertEqual(detail["contract_amount"], "100.5")
        self.assertEqual([item["note"] for item in timeline if item["type"] == "quick_note"],
                         ["再次跟进催款", "补充合同沟通"])
        self.assertEqual([item["note"] for item in timeline if item["payment"] == "12.8"], ["第一笔款已收到"])
        self.assertEqual(detail["latest_activity"]["note"], "法院已收材料")
        self.assertEqual(detail["latest_milestone"]["record_id"], created["litigation"]["id"])
        summary = self.call("GET", "/projects")[0]
        self.assertEqual(summary["latest_activity"], detail["latest_activity"])
        self.assertEqual(summary["latest_milestone"], detail["latest_milestone"])

        self.call("PUT", f"/records/{created['collection']['id']}/events/{payment['id']}", {
            "event_date": "2025-03-12", "note": "回款确认", "payment": "12.8",
        })
        self.assertIn("回款确认", [item["note"] for item in self.detail(project)["timeline"]])
        source = Path(created["archive"]["path"]) / "原件.txt"
        source.write_text("虚构原件", encoding="utf-8")
        expected = self.detail(project)
        archive = self.call("POST", "/backup", {})["archive"]
        restore = self.call("POST", "/restore", {"archive": archive, "destination": str(self.root / "恢复")})
        self.client = self.connect(Path(restore["state_dir"]))
        self.assertEqual(self.detail(project), expected)
        restored = self.call("GET", f"/records/{created['archive']['id']}")
        self.assertEqual((Path(restored["path"]) / source.name).read_text(encoding="utf-8"), "虚构原件")

    def test_upgrade_keeps_legacy_milestone_dates_and_original_ledger_links(self):
        project = self.project("old-data")
        archive = self.ledger("archive", "old-archive", project_id=project["id"])
        hearing = self.ledger("litigation", "old-litigation", project_id=project["id"], date="2025-03-20")
        state = self.root / "state"
        with closing(sqlite3.connect(state / "workboard.sqlite3")) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS project_milestones (
                id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
                planned_date TEXT, completed_date TEXT, status TEXT NOT NULL, position INTEGER NOT NULL,
                request_key TEXT NOT NULL, initial_hash TEXT NOT NULL)""")
            if not any(column[1] == "milestone_id" for column in db.execute("PRAGMA table_info(project_record_links)")):
                db.execute("ALTER TABLE project_record_links ADD COLUMN milestone_id INTEGER REFERENCES project_milestones(id)")
            old_id = db.execute("""INSERT INTO project_milestones(project_id,title,planned_date,completed_date,status,position,
                               request_key,initial_hash) VALUES(?,?,'2025-03-10','2025-03-11','done',1,'previous','previous')""",
                               (project["id"], "原计划节点")).lastrowid
            db.execute("UPDATE project_record_links SET milestone_id=? WHERE project_id=?", (old_id, project["id"]))
        self.client = self.connect(state)
        detail = self.detail(project)
        self.assertEqual([(item["type"], item["record_id"]) for item in detail["timeline"]],
                         [("milestone", hearing["id"]), ("milestone", archive["id"])])
        self.assertEqual(detail["legacy_plans"], [{"id": old_id, "title": "原计划节点", "status": "done",
                                                 "planned_date": "2025-03-10", "completed_date": "2025-03-11"}])
        self.call("PUT", f"/projects/{project['id']}/records/{archive['id']}")
        with closing(sqlite3.connect(state / "workboard.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT milestone_id FROM project_record_links WHERE record_id=?",
                                        (archive["id"],)).fetchone()[0], old_id)
        self.assertTrue(Path(archive["path"]).is_dir())
