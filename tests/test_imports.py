import asyncio
import errno
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote
import zipfile

from starlette.requests import ClientDisconnect

from workboard import imports
from workboard.backup import BackupManager
from workboard.imports import import_file, import_folder
from workboard.store import Store, StoreError


async def chunks(*data):
    for item in data:
        yield item


class FileImports(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "state"
        self.store = Store(self.state / "workboard.sqlite3")
        self.store.set_workspace(str(self.root / "工作区"))
        self.data = {"kind": "archive", "date": "2026-12-02", "company": "甲公司",
                     "title": "法务归档", "contract_number": "HT-01"}
        row = self.store.create(self.data, "upload-fixture")
        self.record_id = row["id"]
        self.folder = Path(row["path"])

    def upload(self, name, data):
        return import_file(self.store, self.record_id, quote(name, safe=""), data,
                           content_type="application/octet-stream")

    def upload_folder(self, name, entries, content=b""):
        manifest = json.dumps(entries, ensure_ascii=False).encode()
        return import_folder(self.store, self.record_id, quote(name, safe=""), str(len(manifest)),
                             chunks(manifest[:7], b"", manifest[7:] + content[:1], content[1:]),
                             content_type="application/octet-stream")

    async def test_folder_checks_manifest_tree_and_length_before_publication(self):
        for entries, content in (
            ([{"path": "../越界.txt", "size": 3}], b"abc"),
            ([{"path": "/本机.txt", "size": 3}], b"abc"),
            ([{"path": "A", "size": None}, {"path": "a/x.txt", "size": 3}], b"abc"),
            ([{"path": "x.txt", "size": 3}, {"path": "X.txt", "size": 3}], b"abcabc"),
            ([{"path": "x.txt", "size": 3}], b"ab"),
            ([{"path": "x.txt", "size": 3}], b"abcd"),
        ):
            with self.subTest(entries=entries, content=content), self.assertRaises(StoreError):
                await self.upload_folder("证据", entries, content)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(list(self.state.glob(".upload-*")), [])

        empty = await self.upload_folder("空目录", [])
        self.assertEqual(empty, {"name": "空目录", "file_count": 0})
        self.assertTrue((self.folder / "空目录").is_dir())

    async def test_external_volume_folder_publication_and_index_rollback(self):
        rename = imports._rename

        def external_rename(source, target):
            if source.parent.parent == self.state:
                raise OSError(errno.EXDEV, "different volumes")
            return rename(source, target)

        entries = [{"path": "子目录", "size": None}, {"path": "子目录/原件.txt", "size": 3}]
        with mock.patch.object(imports, "_rename", side_effect=external_rename):
            result = await self.upload_folder("已存入", entries, b"abc")
            self.assertEqual(result, {"name": "已存入", "file_count": 1})
            with mock.patch.object(self.store, "_scan", return_value="目录被锁定"):
                with self.assertRaisesRegex(StoreError, "索引"):
                    await self.upload_folder("回滚", entries, b"def")
        self.assertEqual((self.folder / "已存入" / "子目录" / "原件.txt").read_bytes(), b"abc")
        self.assertFalse((self.folder / "回滚").exists())
        self.assertEqual(list(self.folder.parent.glob(".workboard-upload-*")), [])

    async def test_concurrent_same_names_preserve_original_and_searchable_copies(self):
        original = self.folder / "审核函.pdf"
        original.write_bytes(b"original")
        a, b = await asyncio.gather(self.upload(original.name, chunks(b"con", b"tent1")),
                                    self.upload(original.name, chunks(b"con", b"tent2")))
        self.assertEqual({a["name"], b["name"]}, {"审核函（2）.pdf", "审核函（3）.pdf"})
        self.assertEqual(original.read_bytes(), b"original")
        for item, value in ((a, b"content1"), (b, b"content2")):
            self.assertEqual(item["size"], len(value))
            self.assertEqual(self.store.open_path(self.record_id, item["id"]).read_bytes(), value)
            self.assertIn(item["relative_path"], self.store.list("archive", {"q": item["name"]})[0]["matched_files"])
        empty = await self.upload("空.txt", chunks())
        self.assertEqual(empty["size"], 0)

    async def test_incomplete_stream_is_private_and_survives_app_managed_rename(self):
        partial = asyncio.Event()
        resume = asyncio.Event()

        async def receiving():
            yield b"part1"
            partial.set()
            await resume.wait()
            yield b"part2"

        task = asyncio.create_task(self.upload("备份样件.txt", receiving()))
        await asyncio.wait_for(partial.wait(), 5)
        try:
            manager = BackupManager(self.store, self.state)
            result = await asyncio.to_thread(manager.run)
            with zipfile.ZipFile(result["archive"]) as archive:
                self.assertFalse(any("备份样件" in n or ".upload-" in n for n in archive.namelist()))
            self.assertEqual(list(self.folder.iterdir()), [])
            renamed = await asyncio.to_thread(self.store.update, self.record_id, {**self.data, "title": "新名称"})
        finally:
            resume.set()
        uploaded = await asyncio.wait_for(task, 5)
        path = self.store.open_path(self.record_id, uploaded["id"])
        self.assertEqual(path.parent, Path(renamed["path"]))
        self.assertEqual(path.read_bytes(), b"part1part2")

    async def test_disconnect_and_index_failure_leave_no_partial_or_duplicate(self):
        async def broken():
            yield b"partial"
            raise ClientDisconnect()

        with self.assertRaisesRegex(StoreError, "中断"):
            await self.upload("草稿.docx", broken())
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(list(self.state.glob(".upload-*")), [])
        with mock.patch.object(self.store, "_scan", return_value="目录被锁定"):
            with self.assertRaisesRegex(StoreError, "索引"):
                await self.upload("草稿.docx", chunks(b"complete"))
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(list(self.state.glob(".upload-*")), [])

    async def test_cancelled_receiving_task_never_publishes(self):
        started = asyncio.Event()

        async def paused():
            yield b"partial"
            started.set()
            await asyncio.Event().wait()
            yield b"more"

        upload = asyncio.create_task(self.upload("取消上传.txt", paused()))
        await asyncio.wait_for(started.wait(), 5)
        upload.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await upload
        self.assertEqual(list(self.state.glob(".upload-*")), [])
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_removal_from_register_during_upload_leaves_original_folder_intact(self):
        original = self.folder / "现有原件.txt"
        original.write_bytes(b"original")

        async def removed():
            yield b"partial"
            await asyncio.to_thread(self.store.delete, self.record_id)
            yield b"more"

        with self.assertRaises(StoreError) as error:
            await self.upload("待上传.pdf", removed())
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(list(self.folder.iterdir()), [original])
        self.assertEqual(original.read_bytes(), b"original")
        self.assertEqual(list(self.state.glob(".upload-*")), [])

    async def test_external_volume_copy_and_concurrent_native_name_collision(self):
        rename = imports._rename

        def external_rename(source, dst):
            if source.parent.parent == self.state:
                raise OSError(errno.EXDEV, "different volumes")
            if dst.name == "合同.pdf" and not dst.exists():
                dst.write_bytes(b"external")
            return rename(source, dst)

        with mock.patch.object(imports, "_rename", side_effect=external_rename):
            result = await self.upload("合同.pdf", chunks(b"signed"))
        self.assertEqual(result["name"], "合同（2）.pdf")
        self.assertEqual((self.folder / result["name"]).read_bytes(), b"signed")
        self.assertEqual((self.folder / "合同.pdf").read_bytes(), b"external")
        self.assertEqual(list(self.folder.parent.glob(".workboard-upload-*")), [])

    async def test_invalid_or_disjoint_paths_rejected_before_publication(self):
        for header in (None, "%E0%A4", "%ZZ", "C%3Afoo", "..%2fescape", "..%5cescape", "COM1.doc", "."):
            with self.subTest(header=header), self.assertRaises(StoreError):
                await import_file(self.store, self.record_id, header, chunks(b"bad"),
                                  content_type="application/octet-stream")
        with self.assertRaises(StoreError) as result:
            await import_file(self.store, self.record_id, "test.txt", chunks(b"bad"), content_type="text/plain")
        self.assertEqual(result.exception.status, 415)
        async def displaced():
            yield b"part1"
            self.folder.rename(self.root / "已移动")
            self.folder.mkdir()
            yield b"part2"

        with self.assertRaisesRegex(StoreError, "替换"):
            await self.upload("测试.txt", displaced())
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(list((self.root / "已移动").iterdir()), [])
