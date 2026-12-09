"""Original versions and file history for company archives."""

from contextlib import suppress
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

import anyio
from fastapi import APIRouter, Request
from pydantic import Field, StrictBool
from starlette.requests import ClientDisconnect

from .desktop import open_native
from .imports import _durable_copy, _filename, _portable_name
from .registry import (Change, Form, Identifier, Short,
                       _action, _entry, _now, _patches, create_entry, record_change)
from .store import REGISTRY_DIRECTORY, StoreError, _rename, _request_hash, _safe


class FileFields(Form):
    title: Short = ""
    category: Short = ""
    note: str = Field(default="", max_length=4000)
    archived: StrictBool = False


class FileEdit(Form):
    fields: FileFields
    change: Change = Field(default_factory=Change)


class RegistryFiles:
    def __init__(self, store):
        self.store = store

    def _folder(self, db, company_id):
        _entry(db, company_id, ("company",))
        root = self.store._required_root(db)
        first = db.execute("SELECT fields FROM registry_changes WHERE entry_id=? AND action='create' ORDER BY id LIMIT 1",
                           (company_id,)).fetchone()
        initial_name = json.loads(first["fields"]).get("name", "") if first else ""
        try:
            name = _portable_name(f"{initial_name[:48]}-{company_id}") if initial_name else f"主体-{company_id}"
        except StoreError:
            name = f"主体-{company_id}"
        return _safe(root / REGISTRY_DIRECTORY / name)

    def _get(self, db, company_id, file_id):
        row = _entry(db, file_id, ("file",))
        if row.get("company_id") != company_id:
            raise StoreError("该公司档案中没有这份文件。", 404)
        return row

    @staticmethod
    def _versions(db, company_id, file_id=None):
        return db.execute("""SELECT id,file_id,number,filename,size,uploaded_at
            FROM registry_file_versions WHERE company_id=:company AND (:file IS NULL OR file_id=:file)
            ORDER BY number DESC""", {"company": company_id, "file": file_id})

    def list(self, company_id):
        with self.store._session() as db:
            _entry(db, company_id, ("company",))
            files = {row["id"]: {**row, "versions": []} for row in _patches(db).values()
                     if row["kind"] == "file" and row.get("company_id") == company_id}
            for version in self._versions(db, company_id):
                files[version["file_id"]]["versions"].append(dict(version))
            return list(reversed(files.values()))

    def update(self, company_id, file_id, form):
        with self.store._session() as db:
            self._get(db, company_id, file_id)
            fields = form.fields.model_dump(exclude_unset=True)
            if fields.get("title") == "":
                raise StoreError("请填写档案名称。", 422)
            record_change(db, file_id, fields, [company_id], form.change, action=_action(fields))
            return {**self._get(db, company_id, file_id), "versions": [
                dict(version) for version in self._versions(db, company_id, file_id)]}

    def upload(self, company_id, file_id, staged, filename, category, request_id, digest, size):
        published = None
        try:
            with self.store._session() as db:
                folder = self._folder(db, company_id)
                retry = db.execute("SELECT * FROM registry_file_versions WHERE request_id=?", (request_id,)).fetchone()
                if retry:
                    if (retry["company_id"] != company_id or retry["filename"] != filename or retry["digest"] != digest
                            or (file_id is None and retry["number"] != 1)
                            or (file_id is not None and retry["file_id"] != file_id)):
                        raise StoreError("此请求编号已用于另一份文件。", 409)
                    return {**self._get(db, company_id, retry["file_id"]), "versions": [
                        dict(version) for version in self._versions(db, company_id, retry["file_id"])]}
                initial = file_id is None
                if initial:
                    file_id, _ = create_entry(db, "file", "file:" + request_id, _request_hash([company_id, filename, digest]))
                    fields = {"title": filename, "category": category, "company_id": company_id, "archived": False,
                              "note": ""}
                else:
                    item = self._get(db, company_id, file_id)
                    if item.get("archived"):
                        raise StoreError("请先恢复这份档案，再上传新版本。", 409)
                    fields = {}
                number = db.execute("SELECT COALESCE(MAX(number),0)+1 FROM registry_file_versions WHERE file_id=?",
                                    (file_id,)).fetchone()[0]
                directory = _safe(folder / f"文件-{file_id}" / f"V{number}-{uuid4().hex[:12]}")
                directory.mkdir(parents=True)
                target = directory / filename
                with tempfile.TemporaryDirectory(dir=directory) as temporary:
                    copy = Path(temporary) / "original"
                    _durable_copy(staged, copy)
                    _rename(copy, target)
                    published = target
                relative = target.relative_to(self.store._required_root(db)).as_posix()
                db.execute("""INSERT INTO registry_file_versions
                    (company_id,file_id,number,filename,relative_path,size,digest,uploaded_at,request_id)
                    VALUES(?,?,?,?,?,?,?,?,?)""", (company_id, file_id, number, filename, relative, size, digest, _now(), request_id))
                record_change(db, file_id, {**fields, "version": number, "filename": filename}, [company_id], Change(),
                              action="create" if initial else "version")
                return {**self._get(db, company_id, file_id), "versions": [
                    dict(version) for version in self._versions(db, company_id, file_id)]}
        except Exception:
            if published is not None:
                with suppress(OSError):
                    published.unlink(missing_ok=True)
                    published.parent.rmdir()
            raise

    def open(self, company_id, file_id, version_id):
        with self.store._session() as db:
            folder = self._folder(db, company_id)
            row = db.execute("""SELECT relative_path,filename,digest FROM registry_file_versions
                WHERE company_id=? AND file_id=? AND id=?""", (company_id, file_id, version_id)).fetchone()
            if row is None:
                raise StoreError("未找到这个档案版本。", 404)
            original = _safe(self.store._required_root(db) / row["relative_path"])
            if folder not in original.parents or not original.is_file():
                raise StoreError("此档案原件已移动或不可读取。", 404)
            preview_dir = _safe(self.store.db_path.parent / "registry-previews" / str(version_id))
            preview_dir.mkdir(parents=True, exist_ok=True)
            preview = _safe(preview_dir / _portable_name(row["filename"]))
            with tempfile.TemporaryDirectory(dir=preview_dir) as temporary:
                copy = Path(temporary) / "original"
                _durable_copy(original, copy)
                digest = hashlib.sha256()
                with copy.open("rb") as file:
                    for block in iter(lambda: file.read(1024 * 1024), b""):
                        digest.update(block)
                if digest.hexdigest() != row["digest"]:
                    raise StoreError("留档的原件内容已变化，请核对原件或从完整备份恢复。", 409)
                os.replace(copy, preview)
        open_native(preview)
        return {"opened": True}

    def open_folder(self, company_id):
        with self.store._session() as db:
            folder = self._folder(db, company_id)
            folder.mkdir(parents=True, exist_ok=True)
        open_native(folder)
        return {"opened": True}


async def _upload(files, request, company_id, file_id, category):
    filename = _filename(request.headers.get("x-workboard-filename"))
    request_id = request.headers.get("x-workboard-request-id", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", request_id):
        raise StoreError("缺少有效的文件上传编号。", 422)
    if request.headers.get("content-type") != "application/octet-stream":
        raise StoreError("请上传本机文件。", 415)
    if len(category) > 200:
        raise StoreError("文件类别不能超过 200 个字符。", 422)
    with tempfile.TemporaryDirectory(prefix="workboard-registry-") as staging:
        path = Path(staging) / "original"
        digest = hashlib.sha256()
        size = 0
        try:
            async with await anyio.open_file(path, "wb") as out:
                async for block in request.stream():
                    digest.update(block)
                    size += len(block)
                    await out.write(block)
        except ClientDisconnect as error:
            raise StoreError("上传中断，请重试。", 400) from error
        return await anyio.to_thread.run_sync(partial(files.upload, company_id, file_id, path, filename, category.strip(),
                                                        request_id, digest.hexdigest(), size))


def registry_files_router(store):
    router = APIRouter(prefix="/api/registry/entities/{company_id}/files")
    files = RegistryFiles(store)

    @router.get("")
    def list_files(company_id: Identifier):
        return files.list(company_id)

    @router.post("")
    async def add_file(company_id: Identifier, request: Request, category: str = ""):
        return await _upload(files, request, company_id, None, category)

    @router.patch("/{file_id}")
    def edit_file(company_id: Identifier, file_id: Identifier, data: FileEdit):
        return files.update(company_id, file_id, data)

    @router.post("/{file_id}/versions")
    async def add_version(company_id: Identifier, file_id: Identifier, request: Request):
        return await _upload(files, request, company_id, file_id, "")

    @router.post("/{file_id}/versions/{version_id}/open")
    def open_version(company_id: Identifier, file_id: Identifier, version_id: Identifier):
        return files.open(company_id, file_id, version_id)

    @router.post("/open-folder")
    def open_folder(company_id: Identifier):
        return files.open_folder(company_id)

    return router
