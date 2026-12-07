import concurrent.futures
from contextlib import closing
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workboard import store as module
from workboard.backup import BackupManager
from workboard.store import SnapshotChanged, Store, StoreError


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.store = Store(self.base / "state" / "register.db")
        self.root = self.base / "我的 工作台"
        self.store.set_workspace(str(self.root))
        self.contract = dict(kind="contract", date="2026-12-02", contract_type="采购合同", contract_number="0007",
                             company="示例客户甲有限公司", title="示例设备采购项目", amount="128000", sales="示例销售甲")
        self.archive = dict(kind="archive", date="2026-12-02", contract_number="档/001", company="示例客户甲有限公司", title="示例往来函件")

    def test_names_dates_money_and_filters(self):
        r = self.store.create(self.contract, "a")
        self.assertEqual(r["folder_name"], "0007-20261202-采购合同-示例客户甲有限公司-示例设备采购项目-128000-示例销售甲")
        changed = {**self.contract, "amount":"12.80", "date":"2026-11-30", "company":"甲/乙:公司"}
        c = self.store.create(changed, "c")
        self.assertIn("甲_乙_公司", c["folder_name"])
        self.assertIn("-12.8-", c["folder_name"])
        self.assertEqual(c["company"], "甲/乙:公司")
        a = self.store.create(self.archive, "b")
        self.assertEqual(a["folder_name"], "档_001-2026-12-02-示例客户甲有限公司-示例往来函件")
        self.assertIsNone(a["amount"])
        self.assertEqual([r["id"], c["id"]], [item["id"] for item in self.store.list("contract", {})])
        self.assertEqual([c["id"]], [i["id"] for i in self.store.list("contract", {
            "date_from":"2026-11-30", "date_to":"2026-12-02", "sales":"销售甲", "company":"乙",
            "contract_type":"采购合同", "amount_min":"12.8", "amount_max":"12.800", "q":"设备"})])
        self.assertEqual(len(self.store.list("archive", {"no_amount":"true"})), 1)
        self.assertEqual(self.store.create({**self.contract,"amount":"0"}, "zero")["amount"], "0")
        for bad in ("0.0000001", "-1", "NaN", "1e100", "99999999999999"):
            with self.subTest(bad=bad), self.assertRaises(StoreError):
                self.store.preview({**self.contract, "amount":bad})
        with self.assertRaises(StoreError):
            self.store.preview({**self.contract, "date":"2026-02-30"})
        self.assertEqual(Store(self.store.db_path).get(c["id"])["amount"], "12.8")
        with self.assertRaises(StoreError):
            self.store.set_workspace(str(self.base / "elsewhere"))

    def test_contract_number_is_optional_for_review_and_required_for_archive(self):
        for payload in (self.contract, self.archive):
            with self.subTest(kind=payload["kind"]):
                invalid_numbers = ("", "   ", 42, None) if payload["kind"] == "archive" else (42,)
                for invalid in invalid_numbers:
                    with self.assertRaisesRegex(StoreError, "合同编号"):
                        self.store.create({**payload, "contract_number": invalid}, "invalid")
                number = " 001-A/b:01 "
                record = self.store.create({**payload, "contract_number": number}, payload["kind"])
                self.assertEqual(record["contract_number"], number)
                self.assertTrue(record["folder_name"].startswith("001-A_b_01-"))
                self.assertEqual(self.store.list(payload["kind"], {"q": "001-a/B"})[0]["id"], record["id"])
                if payload["kind"] == "archive":
                    with self.assertRaisesRegex(StoreError, "合同编号"):
                        self.store.update(record["id"], {"contract_number": ""})
                else:
                    self.assertEqual(self.store.update(record["id"], {"contract_number": ""})["contract_number"], "")
        self.assertTrue(self.store.preview({**self.archive, "contract_number": "CON.txt"})["folder_name"].startswith("_CON.txt-"))

    def test_delete_forgets_record_preserves_originals_and_never_reuses_id(self):
        first = self.store.create(self.contract, "delete-key")
        folder = Path(first["path"])
        original = folder / "保留.txt"
        original.write_text("内容保留", encoding="utf-8")
        old_file_id = self.store.get(first["id"])["files"][0]["id"]
        with patch.object(module, "_rename", side_effect=PermissionError("正在使用")), self.assertRaises(StoreError):
            self.store.update(first["id"], {"title": "待更名"})
        result = self.store.delete(first["id"])
        self.assertTrue(result["deleted"])
        self.assertEqual(self.store.delete(first["id"]), result)
        self.assertEqual(original.read_text(encoding="utf-8"), "内容保留")
        self.assertEqual(self.store.list("contract", {"q": "保留.txt"}), [])
        with closing(sqlite3.connect(self.store.db_path)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM files WHERE record_id=?", (first["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM pending").fetchone()[0], 0)
        reopened = Store(self.store.db_path)
        with self.assertRaises(StoreError) as replay:
            reopened.create(self.contract, "delete-key")
        self.assertEqual(replay.exception.status, 410)
        second = reopened.create(self.contract, "new-key", allow_suffix=True)
        self.assertGreater(second["id"], first["id"])
        self.assertNotEqual(second["path"], first["path"])
        for stale in (lambda: reopened.get(first["id"]), lambda: reopened.update(first["id"], {"title":"过期窗口"}),
                      lambda: reopened.open_path(first["id"], old_file_id)):
            with self.assertRaises(StoreError) as missing:
                stale()
            self.assertEqual(missing.exception.status, 404)

    def test_linked_archive_recovers_when_its_folder_was_moved_before_database_commit(self):
        contract = self.store.create(self.contract, "review")
        rename = module._rename

        def interrupted(source, target):
            rename(source, target)
            raise RuntimeError("interrupted after directory rename")

        with patch.object(module, "_rename", side_effect=interrupted), self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.store.create(self.archive, "linked", source_contract_id=contract["id"])
        reopened = Store(self.store.db_path)
        archive = reopened.create(self.archive, "linked", source_contract_id=contract["id"])
        self.assertEqual([item["id"] for item in reopened.linked_archives(contract["id"])], [archive["id"]])
        self.assertEqual([item["id"] for item in reopened.list("archive", {})], [archive["id"]])
        reopened.delete(contract["id"])
        self.assertEqual(reopened.get(archive["id"])["kind"], "archive")
        self.assertTrue(Path(archive["path"]).is_dir())

    def _legacy_db(self):
        path = self.base / "previous.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE pending (token TEXT PRIMARY KEY, details TEXT NOT NULL);
                CREATE TABLE files (
                    id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id),
                    relative_path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL, available INTEGER NOT NULL, UNIQUE(record_id,relative_path));
                CREATE TABLE records (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, date TEXT NOT NULL, contract_type TEXT,
                    company TEXT NOT NULL, title TEXT NOT NULL, amount INTEGER, sales TEXT NOT NULL,
                    folder TEXT NOT NULL, external TEXT, available INTEGER NOT NULL DEFAULT 1, issue TEXT,
                    request_key TEXT NOT NULL UNIQUE, initial TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(kind,folder));
            """)
            db.execute("INSERT INTO settings VALUES('workspace',?)", (str(self.root),))
        return path

    def test_legacy_schema_folders_replay_and_restored_copy(self):
        path = self._legacy_db()
        old_data = {k:v for k,v in self.archive.items() if k != "contract_number"}
        old_data.update(amount=None, sales="", contract_type=None)
        old_folder = self.root / "档案库" / "2026-12-02-示例客户甲有限公司-示例往来函件"
        old_folder.mkdir()
        (old_folder / "原件.txt").write_text("升级前", encoding="utf-8")
        fingerprint = json.dumps(old_data, ensure_ascii=False, sort_keys=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""INSERT INTO records(kind,date,company,title,sales,folder,request_key,initial)
                       VALUES(?,?,?,?,?,?,?,?)""", ("archive",old_data["date"],old_data["company"],old_data["title"],"",
                                                   old_folder.name,"previous",fingerprint))
        archived = self.base / "old-backup.sqlite3"
        shutil.copyfile(path, archived)
        manager = BackupManager(self.store, self.store.db_path.parent)
        archive = self.base / "旧版备份.zip"
        manager._pack(archived, [(f"档案库/{old_folder.name}", old_folder)], archive, manager.default_dir)
        store = Store(path)
        record = store.create(old_data, "previous")
        self.assertEqual(record["contract_number"], "")
        self.assertEqual(record["subject"], "")
        self.assertEqual(store.preview({"title":"更正项目"}, record["id"])["path"], str(old_folder))
        self.assertEqual(store.update(record["id"], {"title":"更正项目"})["path"], str(old_folder))
        restored = manager.restore(str(archive), str(self.base / "恢复旧备份"))
        new_root = Path(restored["workspace_root"])
        recovered = Store(Path(restored["db_path"]))
        recovered_record = recovered.get(record["id"])
        self.assertEqual(recovered_record["contract_number"], "")
        self.assertEqual(Path(recovered_record["path"]), new_root / "档案库" / old_folder.name)
        self.assertEqual(recovered.open_path(record["id"], recovered_record["files"][0]["id"]).read_text(encoding="utf-8"), "升级前")
        store.add_subject("旧档主体")
        preview = store.preview({"subject":"旧档主体"}, record["id"])
        tagged = store.update(record["id"], {"subject":"旧档主体"})
        self.assertEqual(tagged["path"], preview["path"])
        self.assertTrue(tagged["folder_name"].startswith("旧档主体-"))
        self.assertEqual(tagged["contract_number"], "")
        self.assertEqual((Path(tagged["path"]) / "原件.txt").read_text(encoding="utf-8"), "升级前")
        self.assertEqual(store.create(old_data, "previous")["id"], tagged["id"])
        expected = store.preview({"contract_number":"0008"}, record["id"])
        edited = store.update(record["id"], {"contract_number":"0008"})
        self.assertEqual(edited["path"], expected["path"])
        self.assertTrue(edited["folder_name"].startswith("旧档主体-0008-"))
        self.assertFalse(old_folder.exists())
        self.assertEqual((Path(edited["path"]) / "原件.txt").read_text(encoding="utf-8"), "升级前")

    def test_pre_upgrade_pending_creates_before_and_after_disk_rename(self):
        path = self._legacy_db()
        with closing(sqlite3.connect(path)) as db, db:
            for moved in (False, True):
                title = "已更名" if moved else "未更名"
                data = dict(kind="archive", date="2026-12-02", company="旧客户", title=title,
                            contract_type=None, amount=None, sales="")
                base = self.root / "档案库"
                src = base / (".workboard-" + title)
                dst = base / ("2026-12-02-旧客户-" + title)
                src.mkdir()
                fingerprint = json.dumps(data, ensure_ascii=False, sort_keys=True)
                op = dict(id=None, src=str(src), dst=str(dst), folder=dst.name, external=None,
                          identity=module._identity(src), data=data, initial=fingerprint)
                db.execute("INSERT INTO pending VALUES(?,?)", ("c:" + title, json.dumps(op)))
                if moved:
                    src.rename(dst)
        store = Store(path)
        already_moved = store.list("archive", {})
        self.assertEqual([r["title"] for r in already_moved], ["已更名"])
        request = dict(kind="archive", date="2026-12-02", company="旧客户", title="未更名")
        retried = store.create(request, "未更名")
        self.assertEqual(retried["contract_number"], "")
        self.assertTrue(Path(retried["path"]).is_dir())
        self.assertEqual(len(store.list("archive", {})), 2)
        with self.assertRaisesRegex(StoreError, "合同编号"):
            store.create(request, "全新请求")

        # Old updates use the same durable rename protocol without a contract_number.
        old_path = Path(retried["path"])
        renamed = old_path.with_name("2026-12-02-旧客户-更正")
        updated = {**request, "title":"更正", "contract_type":None, "amount":None, "sales":""}
        op = dict(id=retried["id"], src=str(old_path), dst=str(renamed), folder=renamed.name, external=None,
                  identity=module._identity(old_path), data=updated)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO pending VALUES(?,?)", ("u:" + str(retried["id"]), json.dumps(op)))
        old_path.rename(renamed)
        completed = Store(path).get(retried["id"])
        self.assertEqual((completed["contract_number"], completed["title"], completed["path"]), ("", "更正", str(renamed)))

    def test_recursive_search_open_and_missing_directories(self):
        items = [self.store.create({**self.contract,"title":t}, t) for t in ("甲合同", "乙合同")]
        for item in items:
            folder = Path(item["path"]) / "子 目录"
            folder.mkdir()
            (folder / "合同定稿.docx").write_text(item["title"], encoding="utf-8")
        self.store.refresh("contract")
        matches = self.store.list("contract", {"q":"定稿.DOCX"})
        self.assertEqual(len(matches), 2)
        self.assertTrue(all(m["matched_files"] == ["子 目录/合同定稿.docx"] for m in matches))
        for item in items:
            file = self.store.get(item["id"])["files"][0]
            path = self.store.open_path(item["id"], file["id"])
            self.assertEqual(path.read_text(encoding="utf-8"), item["title"])
        with self.assertRaises(StoreError):
            self.store.open_path(items[0]["id"], file["id"])
        path.unlink()
        self.assertFalse(self.store.get(items[1]["id"])["files"][0]["available"])
        moved = self.base / "外部位置"
        Path(items[0]["path"]).rename(moved)
        offline = self.store.get(items[0]["id"])
        self.assertFalse(offline["available"])
        self.assertFalse(offline["files"][0]["available"])
        self.assertIn("子 目录/合同定稿.docx", self.store.list("contract", {"q":"定稿"})[1]["matched_files"])
        fixed = self.store.relocate(items[0]["id"], str(moved))
        self.assertTrue(fixed["files"][0]["available"])
        payload = {**self.contract, "title":"甲合同"}
        self.assertEqual(self.store.preview(payload, fixed["id"])["path"], str(moved))
        changed = {**payload, "title":"甲合同二期"}
        preview = self.store.preview(changed, fixed["id"])
        self.assertEqual(Path(preview["path"]).parent, moved.parent)
        self.assertEqual(self.store.update(fixed["id"], changed)["path"], preview["path"])

    def test_deduplication_and_concurrent_delivery(self):
        def create(_):
            return Store(self.store.db_path).create(self.contract, "repeated")["id"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(create, range(12)))
        self.assertEqual(len(set(ids)), 1)
        with self.assertRaises(StoreError):
            self.store.create({**self.contract, "company":"更改"}, "repeated")
        with self.assertRaises(StoreError):
            self.store.create(self.contract, "another")
        candidate = self.store.preview(self.contract, allow_suffix=True)
        extra = self.store.create(self.contract, "another", allow_suffix=True)
        self.assertTrue(extra["folder_name"].endswith("（2）"))
        self.assertEqual(candidate, {"folder_name": extra["folder_name"], "path": extra["path"]})
        next_candidate = self.store.preview(self.contract, allow_suffix=True)
        self.assertTrue(next_candidate["folder_name"].endswith("（3）"))
        self.assertFalse(Path(next_candidate["path"]).exists())
        self.assertEqual(self.store.preview(self.contract, extra["id"])["path"], extra["path"])

    def test_collision_and_permission_failure_preserve_original(self):
        r = self.store.create(self.contract, "key")
        changed = {**self.contract, "title":"新名称"}
        target = Path(self.store.preview(changed)["path"])
        target.mkdir()
        with self.assertRaises(StoreError):
            self.store.update(r["id"], changed)
        self.assertTrue(target.is_dir())
        self.assertEqual(self.store.get(r["id"])["title"], self.contract["title"])
        target.rmdir()
        with patch.object(module, "_rename", side_effect=PermissionError("目录正被占用")), self.assertRaises(StoreError):
            self.store.update(r["id"], changed)
        self.assertTrue(Path(r["path"]).is_dir())
        self.assertEqual(self.store.update(r["id"], changed)["path"], str(target))

    def test_interruption_after_directory_creation_or_rename(self):
        real_rename = module._rename

        def interrupt(src, dst):
            real_rename(src, dst)
            raise KeyboardInterrupt

        with patch.object(module, "_rename", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            self.store.create(self.contract, "key")
        reopened = Store(self.store.db_path)
        result = reopened.create(self.contract, "key")
        self.assertEqual(len(reopened.list("contract", {})), 1)
        self.assertEqual(len(list((self.root / "合同审核").iterdir())), 1)
        changed = {**self.contract, "company":"另一家公司"}
        with patch.object(module, "_rename", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            reopened.update(result["id"], changed)
        self.assertEqual(Store(reopened.db_path).get(result["id"])["company"], changed["company"])

    def test_foreign_folder_appearing_during_save_needs_explicit_suffix(self):
        original = module._rename

        def external_create(src, dst):
            dst.mkdir()
            (dst / "既有.txt").write_text("保留", encoding="utf-8")
            original(src, dst)

        with patch.object(module, "_rename", side_effect=external_create), self.assertRaises(StoreError):
            self.store.create(self.contract, "race")
        self.assertEqual(self.store.list("contract", {}), [])
        result = self.store.create(self.contract, "race", allow_suffix=True)
        self.assertTrue(result["folder_name"].endswith("（2）"))
        self.assertEqual((Path(self.store.preview(self.contract)["path"]) / "既有.txt").read_text(encoding="utf-8"), "保留")

    def test_snapshot_rejects_external_change_since_database_capture(self):
        record = self.store.create(self.contract, "a")
        with self.assertRaises(SnapshotChanged), self.store.backup_snapshot(self.base / "snapshot.db"):
            (Path(record["path"]) / "稍后添加.txt").write_text("new", encoding="utf-8")

    def test_backup_rebases_external_projects_and_creates_both_categories(self):
        record = self.store.create(self.archive, "a")
        external = self.base / "外移动"
        Path(record["path"]).rename(external)
        self.store.relocate(record["id"], str(external))
        (external / "归档.txt").write_text("原件", encoding="utf-8")
        snapshot = self.base / "snapshot.db"
        restored = self.base / "新电脑"
        restored.mkdir()
        with self.store.backup_snapshot(snapshot) as entries:
            self.assertEqual(len(entries), 1)
            relative, original = entries[0]
            shutil.copytree(original, restored / relative)
        copy = Store(snapshot)
        copy.restore_workspace(restored)
        info = copy.get(record["id"])
        self.assertTrue(Path(info["path"]).is_relative_to(restored))
        self.assertEqual(copy.open_path(info["id"], info["files"][0]["id"]).read_text(encoding="utf-8"), "原件")
        self.assertTrue(Path(copy.create(self.contract, "fresh")["path"]).is_dir())
        external.rename(self.base / "unplugged")
        with self.assertRaises(StoreError), self.store.backup_snapshot(self.base / "offline.db"):
            self.fail("offline project should abort backup")

    def test_symlink_swap_and_directory_escape_are_rejected(self):
        r = self.store.create(self.archive, "record")
        inside = Path(r["path"])
        real = inside / "原件.txt"
        real.write_text("inside", encoding="utf-8")
        secret = self.base / "外部文件"
        secret.write_text("outside", encoding="utf-8")
        file = self.store.get(r["id"])["files"][0]
        real.unlink()
        try:
            real.symlink_to(secret)
        except OSError as error:
            if getattr(error, "winerror", None) in (50, 1314):
                self.skipTest("该账户或文件系统不支持创建符号链接")
            raise
        with self.assertRaises(StoreError):
            self.store.open_path(r["id"], file["id"])
        self.assertFalse(self.store.get(r["id"])["files"][0]["available"])
        target = self.base / "other"
        inside.rename(target)
        inside.symlink_to(target, target_is_directory=True)
        with self.assertRaises(StoreError):
            self.store.open_path(r["id"])
        with self.assertRaises(StoreError):
            self.store.relocate(r["id"], str(self.root))
        with closing(sqlite3.connect(self.store.db_path)) as db, db:
            db.execute("UPDATE records SET folder='../越界' WHERE id=?", (r["id"],))
        with self.assertRaises(StoreError):
            self.store.restore_workspace(self.root)


if __name__ == "__main__":
    unittest.main()
