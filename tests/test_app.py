import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from workboard import desktop
from workboard.app import create_app


class LocalWorkflow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        app = create_app(self.base / "state", schedule=False)
        self.client = TestClient(app, base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)
        self.headers = {"X-Workboard-Token": self.client.get("/api/settings").json()["token"]}
        self.form = dict(kind="contract", date="2026-12-02", contract_type="采购合同", contract_number="CG-001",
                         company="示例客户甲有限公司", title="示例设备采购项目", amount="128000", sales="示例销售甲")

    def post(self, path, data):
        response = self.client.post("/api/" + path, json=data, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_navigation_order_uses_one_setting_and_survives_restart_and_restore(self):
        defaults = ["todos", "projects", "contract", "archive", "collection", "litigation", "accounts", "registry"]
        url = "/api/settings/navigation"
        original = self.client.get("/api/settings").json()
        self.assertEqual(original["navigation_order"], defaults)
        custom = {"navigation_order": ["litigation", "archive", "accounts", "registry", "contract", "projects", "todos", "collection"]}
        self.assertEqual(self.client.put(url, json=custom).status_code, 403)
        saved = self.client.put(url, json=custom, headers=self.headers)
        self.assertEqual((saved.status_code, saved.json()), (200, custom))
        self.assertEqual(self.client.get("/api/settings").json(), {**original, **custom})
        for invalid in (defaults[:-1], defaults + ["unknown"], [*defaults[:-1], "archive"],
                        [*defaults[:-1], "unknown"], [*defaults[:-1], []], None):
            with self.subTest(invalid=invalid):
                response = self.client.put(url, json={"navigation_order": invalid}, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.client.get("/api/settings").json()["navigation_order"], custom["navigation_order"])
        archive = self.post("backup", {})["archive"]
        restored = self.post("restore", {"archive": archive, "destination": str(self.base / "恢复")})
        for state in (self.base / "state", Path(restored["state_dir"])):
            with TestClient(create_app(state, schedule=False), base_url="http://localhost") as restarted:
                self.assertEqual(restarted.get("/api/settings").json()["navigation_order"], custom["navigation_order"])

    def test_invalid_navigation_in_stored_settings_uses_default_until_replaced(self):
        default = self.client.get("/api/settings").json()["navigation_order"]
        with closing(sqlite3.connect(self.base / "state" / "workboard.sqlite3")) as db:
            for value in ("truncated JSON", "null", '{"todos":0}', '[[],{},"todos",null,"archive"]'):
                with self.subTest(value=value), db:
                    db.execute("INSERT OR REPLACE INTO settings VALUES('navigation_order',?)", (value,))
                    db.commit()
                    self.assertEqual(self.client.get("/api/settings").json()["navigation_order"], default)
        custom = {"navigation_order": default[::-1]}
        self.assertEqual(self.client.put("/api/settings/navigation", json=custom, headers=self.headers).json(), custom)

    def test_legacy_navigation_adds_new_entries_without_reordering_existing_ones(self):
        prior = ["archive", "todos", "litigation", "contract", "collection"]
        variants = (
            (prior, [*prior, "projects", "accounts", "registry"]),
            (["accounts", *prior], ["accounts", *prior, "projects", "registry"]),
            (["accounts", "projects", *prior], ["accounts", "projects", *prior, "registry"]),
        )
        with closing(sqlite3.connect(self.base / "state" / "workboard.sqlite3")) as db:
            for saved, expected in variants:
                with self.subTest(saved=saved), db:
                    db.execute("INSERT OR REPLACE INTO settings VALUES('navigation_order',?)", (json.dumps(saved),))
                    db.commit()
                    self.assertEqual(self.client.get("/api/settings").json()["navigation_order"], expected)

    def test_create_open_search_backup_and_restore(self):
        response = self.client.put("/api/settings", headers=self.headers,
                                   json={"workspace": str(self.base / "项目 台账")})
        self.assertEqual(response.status_code, 200, response.text)
        preview = self.post("preview", self.form)
        item = self.post("records", {**self.form, "request_id": "contract-1"})
        self.assertEqual(preview["path"], item["path"])
        folder = Path(item["path"])
        self.assertEqual(folder.name, "CG-001-20261202-采购合同-示例客户甲有限公司-示例设备采购项目-128000-示例销售甲")
        file = folder / "发出的版本" / "采购合同.txt"
        file.parent.mkdir()
        file.write_text("合同原件", encoding="utf-8")
        self.assertEqual(self.post("refresh", {"kind": "contract"})["errors"], [])
        results = self.client.get("/api/records", params={
            "kind": "contract", "q": "采购合同.txt", "amount_min": "128000",
            "amount_max": "128000", "contract_type": "采购合同", "company": "示例客户甲",
        }).json()
        self.assertEqual([r["matched_files"] for r in results], [["发出的版本/采购合同.txt"]])
        detail = self.client.get(f"/api/records/{item['id']}").json()
        with patch.object(desktop, "open_native") as opener:
            self.post(f"records/{item['id']}/open", {"file_id": detail["files"][0]["id"]})
            opener.assert_called_with(file)
            self.post(f"records/{item['id']}/open", {})
            opener.assert_called_with(folder)
        archive = self.post("backup", {})["archive"]
        restored = self.post("restore", {"archive": archive, "destination": str(self.base / "恢复")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False),
                        base_url="http://localhost") as restored_client:
            new = restored_client.get(f"/api/records/{item['id']}").json()
            self.assertNotEqual(new["path"], item["path"])
            self.assertEqual((Path(new["path"]) / new["files"][0]["relative_path"]).read_text("utf-8"), "合同原件")
            self.assertTrue(new["available"])

    def test_only_local_browser_may_act(self):
        self.assertEqual(self.client.get("/api/settings", headers={"Host": "unrelated.example"}).status_code, 403)
        for headers in [{}, {**self.headers, "Origin": "https://unrelated.example"}]:
            response = self.client.post("/api/backup", json={}, headers=headers)
            self.assertEqual(response.status_code, 403)
        self.assertIsNone(self.client.get("/api/settings").json()["workspace"])

    def test_minimum_contract_review_remembers_custom_type_after_save(self):
        self.client.put("/api/settings", headers=self.headers, json={"workspace": str(self.base / "项目")})
        self.post("settings/subjects", {"name": "演示主体"})
        form = {"kind": "contract", "subject": "演示主体", "date": "2026-12-03", "contract_type": " 技术合规协议 "}
        types_url = "/api/settings"
        defaults = ["采购合同", "销售合同", "其他合同"]
        preview = self.post("preview", form)
        self.assertEqual(preview["folder_name"], "演示主体-20261203-技术合规协议")
        self.assertEqual(self.client.get(types_url).json()["contract_types"], defaults)
        for required in ("subject", "date", "contract_type"):
            invalid = {**form, required: "", "request_id": "blank-" + required}
            response = self.client.post("/api/records", json=invalid, headers=self.headers)
            self.assertEqual(response.status_code, 400, response.text)
        no_subject = {key: value for key, value in form.items() if key != "subject"}
        response = self.client.post("/api/records", json={**no_subject, "request_id": "no-subject"}, headers=self.headers)
        self.assertEqual(response.status_code, 400, response.text)
        item = self.post("records", {**form, "request_id": "minimum-review"})
        self.assertEqual(item["path"], preview["path"])
        self.assertTrue(Path(item["path"]).is_dir())
        self.assertEqual([item[key] for key in ("contract_number", "company", "title", "sales", "amount")],
                         ["", "", "", "", None])
        types = self.client.get(types_url).json()["contract_types"]
        self.assertEqual(types, [*defaults, "技术合规协议"])
        with TestClient(create_app(self.base / "state", schedule=False), base_url="http://localhost") as restarted:
            self.assertEqual(restarted.get(types_url).json()["contract_types"], types)
            results = restarted.get("/api/records", params={"kind": "contract", "contract_type": types[-1]}).json()
            self.assertEqual([row["id"] for row in results], [item["id"]])

    def test_contract_can_link_existing_and_create_archive_in_same_register(self):
        self.client.put("/api/settings", headers=self.headers, json={"workspace": str(self.base / "项目")})
        contract = self.post("records", {**self.form, "request_id": "review-for-archive"})
        url = f"/api/records/{contract['id']}/archives"
        self.assertEqual(self.client.get(url).json(), [])
        archive_form = {**self.form, "kind": "archive", "date": "2027-01-03", "contract_type": None}
        existing = self.post("records", {**archive_form, "request_id": "existing-archive"})
        existing_url = f"{url}/{existing['id']}"
        for _ in range(2):
            self.assertEqual(self.client.put(existing_url, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.put(f"{url}/{contract['id']}", headers=self.headers).status_code, 400)
        from_contract = {**archive_form, "title": "直接归档", "request_id": "from-review",
                         "source_contract_id": contract["id"]}
        new = self.post("records", from_contract)
        self.assertEqual(self.post("records", from_contract)["id"], new["id"])
        self.assertEqual([row["id"] for row in self.client.get(url).json()], [new["id"], existing["id"]])
        results = self.client.get("/api/records", params={"kind": "archive"}).json()
        self.assertEqual([row["id"] for row in results], [new["id"], existing["id"]])
        self.assertTrue(Path(new["path"]).is_dir())

        self.assertEqual(self.client.delete(existing_url, headers=self.headers).status_code, 200)
        self.assertTrue(Path(existing["path"]).is_dir())
        backup = self.post("backup", {})["archive"]
        restored = self.post("restore", {"archive": backup, "destination": str(self.base / "关联恢复")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost") as client:
            self.assertEqual([row["id"] for row in client.get(url).json()], [new["id"]])

    def test_subject_catalog_filters_folders_and_backup_across_registers(self):
        workspace = self.base / "虚构资料"
        initial = self.client.put("/api/settings", headers=self.headers, json={"workspace": str(workspace)})
        self.assertEqual(initial.json()["subjects"], [])
        official = "示例Group甲"
        secondary = "示例乙"
        settings = self.post("settings/subjects", {"name": "  " + official + "  "})
        self.assertEqual(settings["subjects"], [official])
        self.assertEqual(settings["workspace"], str(workspace))
        self.assertEqual(self.post("settings/subjects", {"name": "示例GROUP甲"})["subjects"], [official])
        self.post("settings/subjects", {"name": secondary})
        self.assertEqual(set(self.client.get("/api/settings").json()["subjects"]), {official, secondary})
        unlisted = dict(self.form, subject="未登记主体")
        for route, payload in (("preview", unlisted), ("records", {**unlisted, "request_id": "bad"})):
            response = self.client.post("/api/" + route, headers=self.headers, json=payload)
            self.assertTrue(400 <= response.status_code < 500, response.text)

        expected_suffix = {
            "contract": "CG-001-20261202-采购合同-示例客户甲有限公司-示例设备采购项目-128000-示例销售甲",
            "archive": "CG-001-2026-12-02-示例客户甲有限公司-示例设备采购项目",
            "collection": "CG-001-示例客户甲有限公司-示例设备采购项目",
            "litigation": "CG-001-示例客户甲有限公司-示例设备采购项目",
        }
        for kind, suffix in expected_suffix.items():
            with self.subTest(kind=kind):
                form = dict(self.form, kind=kind)
                new = self.post("records", {**form, "subject": official, "request_id": kind + "-new"})
                self.assertEqual((new["subject"], new["folder_name"]), (official, official + "-" + suffix))
                self.assertTrue(Path(new["path"]).is_dir())
                # A pre-subject client can still create or retry its original request.
                old_form = {**form, "request_id": kind + "-old"}
                old = self.post("records", old_form)
                old_dir = Path(old["path"])
                attachment = old_dir / "附件.txt"
                attachment.write_text(kind, encoding="utf-8")
                self.assertEqual(old["subject"], "")
                self.assertEqual(old_dir.name, suffix)

                def selected(**query):
                    rows = self.client.get("/api/records", params={"kind": kind, **query}).json()
                    return [row["id"] for row in rows]

                self.assertEqual(selected(subject=official), [new["id"]])
                self.assertEqual(selected(no_subject=1), [old["id"]])
                self.assertEqual(selected(q="group甲"), [new["id"]])
                url = f"/api/records/{old['id']}"
                occupied = self.client.put(url, headers=self.headers, json={**form, "subject": official})
                self.assertEqual(occupied.status_code, 409, occupied.text)
                self.assertEqual(attachment.read_text("utf-8"), kind)
                self.assertEqual(selected(no_subject=1), [old["id"]])
                expected = self.post("preview", {**form, "record_id": old["id"], "subject": secondary})
                edited = self.client.put(url, headers=self.headers, json={**form, "subject": secondary})
                self.assertEqual(edited.status_code, 200, edited.text)
                self.assertEqual(edited.json()["path"], expected["path"])
                self.assertEqual(edited.json()["folder_name"], secondary + "-" + suffix)
                self.assertFalse(old_dir.exists())
                self.assertEqual((Path(expected["path"]) / attachment.name).read_text("utf-8"), kind)
                self.assertEqual(selected(no_subject=1), [])
                self.assertEqual(self.post("records", old_form)["subject"], secondary)
                self.assertEqual(self.client.put(url, headers=self.headers, json=form).json()["subject"], secondary)
                self.assertEqual(self.client.get(url).json()["files"][0]["name"], attachment.name)

        archive = self.post("backup", {})["archive"]
        restored = self.post("restore", {"archive": archive, "destination": str(self.base / "主体恢复")})
        with TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost") as client:
            self.assertEqual(set(client.get("/api/settings").json()["subjects"]), {official, secondary})
            for kind in expected_suffix:
                rows = client.get("/api/records", params={"kind": kind, "subject": secondary}).json()
                self.assertEqual(len(rows), 1)
                self.assertEqual((Path(rows[0]["path"]) / "附件.txt").read_text("utf-8"), kind)

    def test_matter_pages_use_project_folders_and_independent_timelines(self):
        self.client.put("/api/settings", headers=self.headers, json={"workspace": str(self.base / "工作资料")})
        for kind, category in [("collection", "法务催款"), ("litigation", "诉讼仲裁")]:
            with self.subTest(kind=kind):
                form = dict(kind=kind, date="2026-12-02", contract_number="演示-001",
                            title="示例项目", company="示例客户", amount="150.88",
                            progress="45", priority="优先级1", sales_name="示例销售", sales_contact="销售分机",
                            client_name="示例联系人", client_contact="客户分机")
                if kind == "litigation":
                    form.update(court_name="示例机构", court_contact_name="示例书记员",
                                court_contact="机构分机", hearing_date="2027-01-04")
                entry = self.post("records", {**form, "request_id": kind})
                folder = Path(entry["path"])
                self.assertEqual(folder.relative_to(self.base / "工作资料").as_posix(),
                                 category + "/演示-001-示例客户-示例项目")
                route = f"records/{entry['id']}/events"
                event = dict(event_date="2026-12-02", note="收到阶段款", payment="0.008825", request_id="payment-1")
                self.post(route, event)
                seen = self.post(route, event)
                self.assertEqual(len(seen["timeline"]), 1)
                self.assertEqual(seen["recovered_amount"], "0.008825")
                self.assertEqual(set(seen["timeline"][0]), {"id", "event_date", "note", "payment"})
                self.assertEqual(seen["client_contact"], "客户分机")
                self.assertEqual(self.client.post("/api/" + route, headers=self.headers,
                    json={**event, "request_id":"moved-field", "client_name":"不属于进展"}).status_code, 422)
                event_url = "/api/" + route + "/" + str(seen["timeline"][0]["id"])
                self.assertEqual(self.client.put(event_url, headers=self.headers,
                    json={"event_date":event["event_date"], "hearing_date":"2027-01-10"}).status_code, 422)
                amended = self.client.put("/api/" + route + "/" + str(seen["timeline"][0]["id"]),
                                          headers=self.headers, json={"event_date": event["event_date"],
                                                                     "note": "已核对到账"})
                self.assertEqual(amended.status_code, 200, amended.text)
                self.assertEqual(amended.json()["recovered_amount"], "0.008825")
                self.assertEqual(amended.json()["client_contact"], "客户分机")
                if kind == "litigation":
                    self.assertEqual(seen["hearing_date"], "2027-01-04")
                record_url = f"/api/records/{entry['id']}"
                update = {**form, "sales_contact":"更新后的分机"}
                if kind == "litigation":
                    update["hearing_date"] = None
                changed = self.client.put(record_url, headers=self.headers, json=update)
                self.assertEqual(changed.status_code, 200, changed.text)
                detail = self.client.get(record_url).json()
                self.assertEqual(detail["sales_contact"], "更新后的分机")
                if kind == "litigation":
                    self.assertIsNone(detail["hearing_date"])
                else:
                    self.assertNotIn("hearing_date", detail)
                    self.assertFalse(self.client.put(record_url, headers=self.headers,
                                                      json={**form, "court_name":"错误台账"}).is_success)
                self.post("refresh", {"kind": kind})
                listed = self.client.get("/api/records", params={"kind": kind, "priority": "优先级1",
                                        "progress": "45", "q": "演示-001"}).json()
                self.assertEqual([item["id"] for item in listed], [entry["id"]])

    def test_dragged_original_survives_removal_from_register(self):
        from urllib.parse import quote

        self.client.put("/api/settings", headers=self.headers, json={"workspace": str(self.base / "项目")})
        entry = self.post("records", dict(self.form, kind="archive", request_id="add"))
        url = "/api/records/" + str(entry["id"])
        upload = self.client.post(url + "/files", content=b"contract",
                                  headers={**self.headers, "Content-Type": "application/octet-stream",
                                           "X-Workboard-Filename": quote("签章件.pdf")})
        self.assertEqual(upload.status_code, 200, upload.text)
        self.assertEqual(upload.json()["name"], "签章件.pdf")
        self.assertEqual(self.client.get("/api/records?kind=archive&q=CG-001").json()[0]["id"], entry["id"])
        self.assertEqual(self.client.delete(url, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/api/records?kind=archive").json(), [])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual((Path(entry["path"]) / "签章件.pdf").read_bytes(), b"contract")

    def test_dragged_folder_keeps_subdirectories_and_copies_same_name(self):
        self.client.put("/api/settings", headers=self.headers, json={"workspace": str(self.base / "项目")})
        item = self.post("records", {**self.form, "request_id": "folder-upload"})
        url = f"/api/records/{item['id']}"
        folder = Path(item["path"])
        name = "证据.清单"
        entries = [{"path": "版本", "size": None}, {"path": "版本/原件.txt", "size": 3},
                   {"path": "版本/待补", "size": None}, {"path": "空白.txt", "size": 0}]
        manifest = json.dumps(entries, ensure_ascii=False).encode()
        headers = {**self.headers, "Content-Type": "application/octet-stream",
                   "X-Workboard-Filename": quote(name, safe=""), "X-Workboard-Manifest-Size": str(len(manifest))}

        for expected in (name, f"{name}（2）"):
            response = self.client.post(url + "/folders", content=manifest + b"abc", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {"name": expected, "file_count": 2})
            self.assertEqual((folder / expected / "版本" / "原件.txt").read_bytes(), b"abc")
            self.assertEqual((folder / expected / "空白.txt").read_bytes(), b"")
            self.assertTrue((folder / expected / "版本" / "待补").is_dir())

        detail = self.client.get(url).json()
        self.assertEqual({f["relative_path"] for f in detail["files"]},
                         {f"{base}/{path}" for base in (name, f"{name}（2）") for path in ("版本/原件.txt", "空白.txt")})
        archive = self.post("backup", {})["archive"]
        restored = self.post("restore", {"archive": archive, "destination": str(self.base / "目录恢复")})
        recovered = Path(restored["workspace_root"]) / "合同审核" / folder.name
        self.assertTrue((recovered / name / "版本" / "待补").is_dir())
        self.assertEqual((recovered / f"{name}（2）" / "版本" / "原件.txt").read_bytes(), b"abc")

    def test_native_desktop_dispatch(self):
        sample = self.base / "原件 含空格.pdf"
        sample.touch()
        for platform, command in [("darwin", "/usr/bin/open"), ("linux", "xdg-open")]:
            with self.subTest(platform=platform), patch("sys.platform", platform), patch("subprocess.Popen") as run:
                run.return_value.wait.return_value = 0
                desktop.open_native(sample)
                self.assertEqual(run.call_args.args[0], [command, str(sample)])
        with patch("sys.platform", "win32"), patch("os.startfile", create=True) as open_file:
            desktop.open_native(sample)
            open_file.assert_called_once_with(str(sample))
