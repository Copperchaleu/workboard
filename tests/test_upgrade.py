import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import start
from tests.test_matters import create_two_register_schema
from workboard.app import create_app
from workboard.store import Store, StoreError


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.state = self.base / "独立应用数据"
        self.workspace = self.base / "虚构原件"

    def test_default_state_is_outside_code_on_each_platform(self):
        home = self.base / "用户"
        local_app_data = home / "AppData" / "Local"
        xdg = self.base / "指定数据位置"
        for platform, os_name, env, expected in [
            ("darwin", "posix", {}, home / "Library" / "Application Support"),
            ("win32", "nt", {"LOCALAPPDATA": str(local_app_data)}, local_app_data),
            ("linux", "posix", {}, home / ".local" / "share"),
            ("linux", "posix", {"XDG_DATA_HOME": str(xdg)}, xdg),
        ]:
            with (self.subTest(platform=platform, env=env), patch.object(start.Path, "home", return_value=home),
                  patch.object(start.sys, "platform", platform), patch.object(start, "os", SimpleNamespace(name=os_name, environ=env))):
                self.assertEqual(start.default_state(), expected / "LegalWorkboard")

    def test_interrupted_two_register_upgrade_rolls_back_and_can_be_restarted(self):
        self.state.mkdir()
        path = self.state / "workboard.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            create_two_register_schema(db)
            db.execute("INSERT INTO settings VALUES('workspace',?)", (str(self.workspace),))
            for kind, category in (("contract", "合同审核"), ("archive", "档案库")):
                folder = self.workspace / category / ("旧目录-" + kind)
                folder.mkdir(parents=True)
                (folder / "保留原件.txt").write_bytes(kind.encode())
                db.execute("""INSERT INTO records(kind,date,contract_number,company,title,sales,folder,request_key,initial)
                              VALUES(?, '2026-12-03', '00012', '虚构客户', '虚构旧项目', '', ?, ?, '{}')""",
                           (kind, folder.name, kind))

        def dump():
            with closing(sqlite3.connect(path)) as db:
                return db.execute("PRAGMA schema_version").fetchone()[0], list(db.iterdump())

        original = dump()
        connect = sqlite3.connect
        denied_updates = []

        def fail_during_backfill(*args, **kwargs):
            db = connect(*args, **kwargs)

            def authorize(action, table, column, _database, _trigger):
                if action == sqlite3.SQLITE_UPDATE and table == "records" and column == "sales_name":
                    denied_updates.append(column)
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            db.set_authorizer(authorize)
            return db

        with patch("workboard.store.sqlite3.connect", side_effect=fail_during_backfill), self.assertRaises(StoreError):
            Store(path)
        self.assertIn("sales_name", denied_updates)
        self.assertEqual(dump(), original, "失败的升级必须还原旧库结构和数据")

        for _ in range(2):
            store = Store(path)
            for kind, category in (("contract", "合同审核"), ("archive", "档案库")):
                row, = store.list(kind, {})
                self.assertEqual((row["contract_number"], row["title"], row["subject"]), ("00012", "虚构旧项目", ""))
                file, = store.get(row["id"])["files"]
                original_path = self.workspace / category / ("旧目录-" + kind) / "保留原件.txt"
                self.assertEqual(store.open_path(row["id"], file["id"]), original_path)
                self.assertEqual(original_path.read_bytes(), kind.encode())

    def test_fresh_install_and_redeployment_use_the_same_external_state(self):
        self.assertFalse(self.state.exists())
        with TestClient(create_app(self.state, schedule=False), base_url="http://localhost") as client:
            settings = client.get("/api/settings").json()
            self.assertIsNone(settings["workspace"])
            self.assertEqual(settings["subjects"], [])
            self.assertEqual(client.get("/api/todos").json(), [])
            for kind in ("contract", "archive", "collection", "litigation"):
                self.assertEqual(client.get("/api/records", params={"kind": kind}).json(), [])
            client.headers.update({"X-Workboard-Token": settings["token"]})
            client.put("/api/settings", json={"workspace": str(self.workspace)}).raise_for_status()
            client.post("/api/settings/subjects", json={"name": "虚构主体"}).raise_for_status()
            record = client.post("/api/records", json={
                "kind": "collection", "contract_number": "00037", "subject": "虚构主体",
                "date": "2026-12-03", "company": "虚构客户", "title": "虚构款项", "request_id": "example",
            }).raise_for_status().json()
            route = f"/api/records/{record['id']}"
            attachment = Path(record["path"]) / "核对单.txt"
            attachment.write_text("虚构附件内容", encoding="utf-8")
            client.post(route + "/events", json={
                "event_date": "2026-12-03", "note": "约定反馈", "payment": "2.000001",
                "promise_date": "2026-12-09", "add_to_todos": True, "request_id": "example-event",
            }).raise_for_status()
            expected_record = client.get(route).raise_for_status().json()
            expected_todos = client.get("/api/todos").raise_for_status().json()
            todo, = expected_todos
            self.assertEqual((todo["project"]["id"], todo["due_date"]), (record["id"], "2026-12-09"))
            self.assertEqual(expected_record["recovered_amount"], "2.000001")
            self.assertEqual(expected_record["timeline"][0]["promise_date"], "2026-12-09")

        deployment = self.base / "新版程序"
        package = deployment / "workboard"
        package.mkdir(parents=True)
        for module in (start.PROJECT / "workboard").glob("*.py"):
            shutil.copy2(module, package)
        probe = """
import json, sys
from pathlib import Path
from fastapi.testclient import TestClient
from workboard import app
with TestClient(app.create_app(Path(sys.argv[1]), schedule=False), base_url="http://localhost") as client:
    settings = client.get("/api/settings").raise_for_status().json()
    record = client.get(sys.argv[2]).raise_for_status().json()
    todos = client.get("/api/todos").raise_for_status().json()
    file, = record["files"]
    content = (Path(record["path"]) / file["relative_path"]).read_text(encoding="utf-8")
    print(json.dumps([str(Path(app.__file__).resolve().parent), settings["workspace"], settings["subjects"],
                      record, todos, content]))
"""
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", probe, str(self.state), route],
                                cwd=deployment, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [str(deployment / "workboard"), str(self.workspace),
                         ["虚构主体"], expected_record, expected_todos, "虚构附件内容"])
        self.assertFalse(list(deployment.rglob("*.sqlite3")))


if __name__ == "__main__":
    unittest.main()
