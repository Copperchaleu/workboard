from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from workboard import desktop, store
from workboard.app import create_app


class CollectionFilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "state"
        self.workspace = self.root / "原件"
        self.category = self.workspace / "法务催款"
        self.client = self.connect(self.state)

    def connect(self, state):
        client = TestClient(create_app(state, schedule=False), base_url="http://localhost")
        self.addCleanup(client.close)
        client.headers["X-Workboard-Token"] = client.get("/api/settings").json()["token"]
        return client

    def request(self, method, path, *, client=None, status=200, **options):
        response = (self.client if client is None else client).request(method, "/api" + path, **options)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def configure_workspace(self):
        self.request("PUT", "/settings", json={"workspace": str(self.workspace)})

    def project(self, request_id="project", **fields):
        return self.request("POST", "/projects", json={"title": "设备采购", "company": "甲公司",
                            "project_number": "P-245", "request_id": request_id, **fields})["id"]

    def legacy(self, project_id, key, kind="collection"):
        return self.request("POST", "/records", json={"kind": kind, "date": "2025-05-02", "title": key,
                            "company": "甲公司", "project_id": project_id, "request_id": key})

    def folders(self, project_id, **options):
        return self.request("GET", f"/projects/{project_id}/collection-files", **options)

    def primary(self, project_id, **options):
        return self.request("POST", f"/projects/{project_id}/collection-files/primary", **options)

    def upload(self, record_id, name, data):
        return self.request("POST", f"/records/{record_id}/files", content=data, headers={
            "Content-Type": "application/octet-stream", "X-Workboard-Filename": quote(name),
        })

    def test_listing_empty_project_creates_no_file_directory(self):
        project = self.project()
        empty = {"primary_record_id": None, "folders": []}
        self.assertEqual(self.folders(project), empty)
        self.primary(project, status=409)
        self.assertFalse(self.workspace.exists())

        self.configure_workspace()
        self.assertEqual(self.folders(project), empty)
        self.assertEqual(list(self.category.iterdir()), [])

    def test_only_legacy_folder_remains_primary_and_indexes_local_originals(self):
        self.configure_workspace()
        project = self.project()
        legacy = self.legacy(project, "原有事项")
        path = Path(legacy["path"])
        original = path / "原函.txt"
        original.write_bytes(b"original")

        files = self.folders(project)
        self.assertEqual(files["primary_record_id"], legacy["id"])
        self.assertEqual(self.primary(project), {"record_id": legacy["id"]})
        folder, = files["folders"]
        self.assertEqual(folder["path"], legacy["path"])
        self.assertTrue(folder["available"])
        file, = folder["files"]
        self.assertEqual(file["relative_path"], "原函.txt")
        with patch.object(desktop, "open_native") as opened:
            self.request("POST", f"/records/{legacy['id']}/open", json={"file_id": file["id"]})
            opened.assert_called_once_with(original)
        self.assertEqual(list(self.category.iterdir()), [path])

        path.rename(self.root / "手工移走")
        unavailable, = self.folders(project)["folders"]
        self.assertFalse(unavailable["available"])
        self.assertTrue(unavailable["issue"])
        self.assertFalse(unavailable["files"][0]["available"])

    def test_multiple_legacy_folders_stay_put_and_uploads_use_only_the_new_main_folder(self):
        self.configure_workspace()
        project = self.project()
        old = [self.legacy(project, title) for title in ("一号事项", "二号事项")]
        for entry in old:
            (Path(entry["path"]) / "催款函.txt").write_bytes(b"old")
        occupied = self.category / "P-245-甲公司-设备采购"
        occupied.mkdir()
        (occupied / "保留.txt").write_bytes(b"unregistered")

        files = self.folders(project)
        self.assertIsNone(files["primary_record_id"])
        self.assertEqual({folder["path"] for folder in files["folders"]}, {entry["path"] for entry in old})
        main = self.primary(project)["record_id"]
        self.assertNotIn(main, {entry["id"] for entry in old})
        self.assertEqual(self.upload(main, "催款函.txt", b"first")["name"], "催款函.txt")
        self.assertEqual(self.upload(main, "催款函.txt", b"second")["name"], "催款函（2）.txt")
        files = self.folders(project)
        self.assertEqual(files["primary_record_id"], main)
        main_path = Path(next(folder["path"] for folder in files["folders"] if folder["record_id"] == main))
        self.assertEqual(main_path, occupied.with_name(occupied.name + "（2）"))
        self.assertEqual((main_path / "催款函.txt").read_bytes(), b"first")
        self.assertEqual((main_path / "催款函（2）.txt").read_bytes(), b"second")
        self.assertEqual((occupied / "保留.txt").read_bytes(), b"unregistered")
        for entry in old:
            self.assertEqual((Path(entry["path"]) / "催款函.txt").read_bytes(), b"old")

    def test_legacy_folder_is_visible_only_to_its_current_project(self):
        self.configure_workspace()
        project = self.project()
        other = self.project("other", title="其他项目")
        legacy = self.legacy(project, "移交事项")
        self.legacy(project, "诉讼事项", "litigation")
        self.assertEqual(self.primary(project), {"record_id": legacy["id"]})
        self.assertEqual(self.folders(other)["folders"], [])

        self.request("DELETE", f"/projects/{project}/records/{legacy['id']}")
        self.request("PUT", f"/projects/{other}/records/{legacy['id']}")
        self.assertEqual(self.folders(project)["folders"], [])
        self.assertNotEqual(self.primary(project)["record_id"], legacy["id"])
        self.assertEqual(self.primary(other), {"record_id": legacy["id"]})
        self.assertEqual([folder["path"] for folder in self.folders(other)["folders"]], [legacy["path"]])

    def test_concurrent_requests_create_one_private_main_directory_without_a_ledger(self):
        self.configure_workspace()
        project = self.project(title="长" * 200)
        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.map(self.primary, [project, project])
        self.assertEqual(first, second)
        main = first["record_id"]
        folder, = self.folders(project)["folders"]
        self.assertEqual(folder["record_id"], main)
        self.assertEqual(list(self.category.iterdir()), [Path(folder["path"])])

        self.assertEqual(self.request("GET", "/records?kind=collection"), [])
        self.assertEqual(self.request("POST", "/refresh", json={"kind": "collection"})["count"], 0)
        self.assertEqual(self.request("GET", f"/projects/{project}")["records"], [])
        self.assertEqual(self.request("GET", "/todos/projects?kind=collection")["items"], [])
        self.request("POST", "/todos", json={"title": "引用文件目录", "record_id": main,
                     "request_id": "invalid-todo"}, status=404)
        self.request("GET", f"/records/{main}", status=404)
        self.request("DELETE", f"/records/{main}", status=404)
        self.request("PUT", f"/projects/{project}/records/{main}", status=404)

    def test_commissioning_retries_after_a_permission_error_and_keeps_a_newly_occupied_name(self):
        self.configure_workspace()
        project = self.project()

        def denied(src, dst):
            raise PermissionError(errno.EACCES, "denied", str(dst))

        with patch.object(store, "_rename", side_effect=denied):
            self.primary(project, status=403)
        self.assertIsNone(self.folders(project)["primary_record_id"])
        occupied = self.category / "P-245-甲公司-设备采购"
        occupied.mkdir()
        (occupied / "现有文件.txt").write_bytes(b"keep")

        main = self.primary(project)["record_id"]
        folder, = self.folders(project)["folders"]
        self.assertEqual(folder["record_id"], main)
        self.assertEqual(Path(folder["path"]), occupied.with_name(occupied.name + "（2）"))
        self.assertEqual((occupied / "现有文件.txt").read_bytes(), b"keep")
        self.assertEqual(len(list(self.category.iterdir())), 2)

    def test_commissioning_recovers_a_folder_published_before_the_index_commit(self):
        self.configure_workspace()
        project = self.project()
        rename = store._rename

        def stop_after_publish(src, dst):
            rename(src, dst)
            raise InterruptedError("interrupted after directory publication")

        with patch.object(store, "_rename", side_effect=stop_after_publish):
            self.primary(project, status=503)

        restarted = self.connect(self.state)
        files = self.folders(project, client=restarted)
        main, = files["folders"]
        self.assertIsNotNone(files["primary_record_id"])
        self.assertEqual(self.primary(project, client=restarted), {"record_id": main["record_id"]})
        self.assertEqual(list(self.category.iterdir()), [Path(main["path"])])

    def test_backup_restores_uploaded_tree_and_relocated_main_folder(self):
        self.configure_workspace()
        project = self.project()
        main = self.primary(project)["record_id"]
        manifest = json.dumps([{"path": "收函.txt", "size": 3}, {"path": "空子目录", "size": None}]).encode()
        self.request("POST", f"/records/{main}/folders", content=manifest + b"abc", headers={
            "Content-Type": "application/octet-stream", "X-Workboard-Filename": quote("客户回函"),
            "X-Workboard-Manifest-Size": str(len(manifest)),
        })
        original, = self.folders(project)["folders"]
        moved = self.root / "手工移走"
        Path(original["path"]).rename(moved)
        self.request("POST", f"/records/{main}/relocate", json={"path": str(moved)})
        self.assertEqual(self.folders(project)["folders"][0]["path"], str(moved))

        archive = self.request("POST", "/backup")["archive"]
        result = self.request("POST", "/restore", json={"archive": archive, "destination": str(self.root / "恢复")})
        restored = self.connect(Path(result["state_dir"]))
        files = self.folders(project, client=restored)
        self.assertEqual(files["primary_record_id"], main)
        restored_folder, = files["folders"]
        restored_path = Path(restored_folder["path"])
        self.assertEqual(restored_path.parent, Path(result["workspace_root"]) / "法务催款")
        self.assertEqual((restored_path / "客户回函" / "收函.txt").read_bytes(), b"abc")
        self.assertTrue((restored_path / "客户回函" / "空子目录").is_dir())
        self.assertEqual(self.folders(project)["folders"][0]["path"], str(moved))

    def test_litigation_upload_has_a_project_directory_before_any_case_is_registered(self):
        self.configure_workspace()
        project = self.project()
        endpoint = f"/projects/{project}/litigation-files"
        self.assertEqual(self.request("GET", endpoint), {"primary_record_id": None, "folders": []})
        main = self.request("POST", endpoint + "/primary")["record_id"]
        self.upload(main, "起诉状.docx", b"draft")
        self.assertEqual(self.request("GET", f"/projects/{project}")["records"], [])
        self.assertEqual(self.request("GET", "/records?kind=litigation"), [])

        case = self.legacy(project, "后来登记的案件", "litigation")
        self.request("DELETE", f"/records/{case['id']}")
        files = self.request("GET", endpoint)
        folder, = files["folders"]
        self.assertEqual(files["primary_record_id"], main)
        self.assertEqual(Path(folder["path"]), self.workspace / "诉讼仲裁" / "P-245-甲公司-设备采购")
        self.assertEqual((Path(folder["path"]) / "起诉状.docx").read_bytes(), b"draft")

    def test_litigation_folder_is_independent_of_old_case_folders_and_migrated_collection_root(self):
        self.configure_workspace()
        project = self.project()
        collection = self.primary(project)["record_id"]
        self.upload(collection, "催款函.pdf", b"collection")
        with closing(sqlite3.connect(self.state / "workboard.sqlite3")) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS project_collection_roots (
                project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                record_id INTEGER NOT NULL UNIQUE REFERENCES records(id) ON DELETE CASCADE)""")
            db.execute("INSERT OR IGNORE INTO project_collection_roots VALUES(?,?)", (project, collection))
            db.execute("DROP TABLE IF EXISTS project_file_roots")
        self.client = self.connect(self.state)
        self.assertEqual(self.primary(project)["record_id"], collection)

        first = self.legacy(project, "一审", "litigation")
        (Path(first["path"]) / "证据目录.pdf").write_bytes(b"first case")
        endpoint = f"/projects/{project}/litigation-files"
        listing = self.request("GET", endpoint)
        self.assertIsNone(listing["primary_record_id"])
        self.assertEqual([folder["path"] for folder in listing["folders"]], [first["path"]])
        main = self.request("POST", endpoint + "/primary")["record_id"]
        self.assertNotIn(main, (collection, first["id"]))

        second = self.legacy(project, "二审", "litigation")
        (Path(second["path"]) / "证据目录.pdf").write_bytes(b"second case")
        self.upload(main, "证据目录.pdf", b"project copy")
        folders = self.request("GET", endpoint)["folders"]
        content = {main: b"project copy", first["id"]: b"first case", second["id"]: b"second case"}
        self.assertEqual({folder["record_id"] for folder in folders}, {main, first["id"], second["id"]})
        for folder in folders:
            original = Path(folder["path"]) / "证据目录.pdf"
            self.assertEqual(original.read_bytes(), content[folder["record_id"]])
            with patch.object(desktop, "open_native") as opened:
                self.request("POST", f"/records/{folder['record_id']}/open",
                             json={"file_id": folder["files"][0]["id"]})
                opened.assert_called_once_with(original)
        self.assertEqual([folder["record_id"] for folder in self.folders(project)["folders"]], [collection])
        other = self.project("other", title="另一个项目")
        self.assertEqual(self.request("GET", f"/projects/{other}/litigation-files")["folders"], [])
