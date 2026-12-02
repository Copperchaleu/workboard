import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from workboard import backup
from workboard.backup import BackupError, BackupManager
from workboard.store import Store


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "state"
        self.source = self.root / "原始工作目录"
        self.store = Store(self.state / "workboard.sqlite3")
        self.store.set_workspace(str(self.source))
        self.manager = BackupManager(self.store, self.state)
        self.addCleanup(self.manager.stop)
        self.record = self.store.create({
            "kind": "archive", "date": "2026-12-02", "company": "甲公司", "title": "往来函件",
            "contract_number": "HT-2026-12"
        }, "unique")
        self.folder = Path(self.record["path"])

    def test_roundtrip_reindexes_relocated_originals_without_switching_live_store(self):
        moved = self.root / "手工移动的资料"
        self.folder.rename(moved)
        self.store.relocate(self.record["id"], str(moved))
        (moved / "底稿").mkdir()
        (moved / "空目录").mkdir()
        original = moved / "底稿" / "往来函件.txt"
        original.write_text("原文", encoding="utf-8")
        stamp = original.stat().st_mtime_ns
        result = self.manager.run()
        self.assertEqual(result["files"], 1)
        self.assertTrue(Path(result["archive"]).is_file())
        original.write_text("备份以后修改", encoding="utf-8")
        dest = self.root / "恢复目录"
        dest.mkdir()
        info = self.manager.restore(result["archive"], dest)
        restored = Store(Path(info["db_path"]))
        records = restored.list("archive", {"q": "往来函件.txt"})
        self.assertEqual(len(records), 1)
        record = restored.get(records[0]["id"])
        file = restored.open_path(record["id"], record["files"][0]["id"])
        self.assertTrue(file.is_relative_to(dest / "workspace"))
        self.assertTrue((Path(record["path"]) / "空目录").is_dir())
        self.assertTrue((dest / "workspace" / "合同审核").is_dir())
        self.assertEqual(file.read_text(encoding="utf-8"), "原文")
        self.assertEqual(file.stat().st_mtime_ns, stamp)
        self.assertEqual(self.store.open_path(record["id"]), moved)

    def test_offline_and_recursive_targets_preserve_last_good_archive(self):
        result = self.manager.run()
        self.folder.rename(self.root / "离线")
        with self.assertRaises(BackupError):
            self.manager.run()
        self.assertEqual(self.manager.settings()["last_backup"], result["last_backup"])
        self.assertTrue(self.manager.settings()["backup_error"])
        self.assertTrue(Path(result["archive"]).is_file())
        (self.root / "离线").rename(self.folder)
        nested = self.folder / "存档"
        nested.mkdir()
        self.manager.configure({"backup_dir": str(nested)})
        with self.assertRaisesRegex(BackupError, "位于项目目录"):
            self.manager.run()
        self.assertEqual(list(nested.iterdir()), [])

    def test_retry_if_original_modified_while_compressing(self):
        path = self.folder / "原件.txt"
        path.write_text("版本一", encoding="utf-8")
        pack = backup._pack_file
        changes = []

        def packed(archive, key, source, expected=None):
            result = pack(archive, key, source, expected)
            if source == path and not changes:
                changes.append(True)
                path.write_text("修改后的版本二", encoding="utf-8")
            return result

        with mock.patch.object(backup, "_pack_file", side_effect=packed):
            result = self.manager.run()
        with zipfile.ZipFile(result["archive"]) as archive:
            name = next(n for n in archive.namelist() if n.endswith("原件.txt"))
            self.assertEqual(archive.read(name).decode(), "修改后的版本二")

    def test_links_and_disconnected_custom_directory_are_never_followed(self):
        secret = self.root / "外部文件"
        secret.write_bytes(b"outside")
        link = self.folder / "链接"
        try:
            link.symlink_to(secret)
        except OSError:
            self.skipTest("该账户不支持创建符号链接")
        with self.assertRaisesRegex(BackupError, "链接"):
            self.manager.run()
        link.unlink()
        external = self.root / "外接盘"
        external.mkdir()
        self.manager.configure({"backup_dir": str(external)})
        external.rmdir()
        with self.assertRaisesRegex(BackupError, "不可用"):
            self.manager.run()
        self.assertFalse(external.exists())

    def test_retention_and_settings_survive_service_restart(self):
        self.manager.configure({"backup_keep": 1, "backup_time": "17:45"})
        first = self.manager.run()
        unrelated = Path(first["archive"]).with_name("workboard-unrelated.zip")
        unrelated.touch()
        again = BackupManager(self.store, self.state)
        self.assertEqual(again.settings()["backup_time"], "17:45")
        last = again.run()
        self.assertFalse(Path(first["archive"]).exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(Path(last["archive"]).exists())
        self.assertIsNone(again.settings()["backup_error"])
        for changes in ({"backup_keep": 0}, {"backup_dir": str(self.state)}, {"backup_time": "24:19"}):
            with self.assertRaises(BackupError):
                again.configure(changes)

    def test_tampered_and_escaping_archives_never_publish_files(self):
        original = self.folder / "证据.txt"
        original.write_bytes(b"original")
        result = self.manager.run()
        with zipfile.ZipFile(result["archive"]) as src:
            contents = {name: src.read(name) for name in src.namelist()}
        key = next(k for k in contents if k.endswith("证据.txt"))
        dest = self.root / "恢复"
        dest.mkdir()
        bad = self.root / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            for k, value in contents.items():
                z.writestr(k, b"tampered" if k == key else value)
        with self.assertRaisesRegex(BackupError, "校验失败"):
            self.manager.restore(bad, dest)
        self.assertFalse(any(dest.iterdir()))
        manifest = json.loads(contents["manifest.json"])
        manifest["folders"].append("workspace/../../escape")
        contents["manifest.json"] = json.dumps(manifest).encode()
        with zipfile.ZipFile(bad, "w") as z:
            for k, value in contents.items():
                z.writestr(k, value)
        with self.assertRaisesRegex(BackupError, "安全"):
            self.manager.restore(bad, dest)
        self.assertFalse(any(dest.iterdir()))
        existing = dest / "自己的文件"
        existing.touch()
        with self.assertRaisesRegex(BackupError, "空目录"):
            self.manager.restore(result["archive"], dest)
        self.assertTrue(existing.exists())

    def test_missed_schedule_runs_once_and_manual_backup_counts(self):
        now = dt.datetime.now().replace(hour=10, minute=0, second=0, microsecond=0).astimezone()
        before = now - dt.timedelta(days=4)
        config = self.state / "backup.json"
        opts = json.loads(config.read_text(encoding="utf-8"))
        opts["enabled_at"] = before.isoformat()
        config.write_text(json.dumps(opts), encoding="utf-8")
        manager = BackupManager(self.store, self.state)
        self.assertTrue(manager._due(now))
        import threading
        finished = threading.Event()
        real_run = manager.run

        def signal_completion():
            result = real_run()
            finished.set()
            return result

        with mock.patch.object(backup, "_now", return_value=now), mock.patch.object(
                manager, "run", side_effect=signal_completion):
            manager.start()
            try:
                self.assertTrue(finished.wait(5))
            finally:
                manager.stop()
        self.assertFalse(manager._due(now))
        self.assertTrue(manager._due(now.replace(hour=19)))
        self.assertEqual(len(list(manager.default_dir.glob("*.zip"))), 1)
