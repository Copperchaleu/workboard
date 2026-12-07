"""Contract review history with independent copies of selected originals."""

import os
from pathlib import Path
import shutil
import tempfile
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from . import desktop
from .imports import _portable_name
from .store import CONTRACT_VERSIONS_DIR, StoreError, _date, _record_timeline_addition, _rename, _request_hash, _safe


Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
BodyIdentifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
METADATA_FIELDS = ("title", "note", "date", "status")


class VersionForm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=200)
    note: str = Field(default="", max_length=10000)
    date: str | None = None
    status: Literal["draft", "approved", "signed"] = "draft"


class CreateVersionForm(VersionForm):
    file_id: BodyIdentifier | None = None
    request_id: str = Field(min_length=1, max_length=128)


def _metadata(form):
    if not form.title.strip():
        raise StoreError("请填写版本名称。")
    return {"title": form.title.strip(), "note": form.note.strip(),
            "date": _date(form.date) if form.date else "", "status": form.status}


def _view(row):
    snapshot = row["snapshot_path"]
    return {"id": row["id"], "record_id": row["record_id"], "number": row["number"],
            **{key: row[key] for key in METADATA_FIELDS},
            "file_name": Path(snapshot).name if snapshot else None}


def _version(db, record_id, version_id):
    row = db.execute("""SELECT * FROM contract_versions
                        WHERE record_id=? AND id=? AND deleted=0""", (record_id, version_id)).fetchone()
    if row is None:
        raise StoreError("未找到这条合同版本。", 404)
    return row


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _snapshot(store, db, record_id, file_id, key):
    file = db.execute("""SELECT relative_path FROM files
                         WHERE record_id=? AND id=?""", (record_id, file_id)).fetchone()
    if file is None:
        raise StoreError("此合同中没有该文件。", 404)
    root = store._required_root(db)
    folder = _safe(store._path(root, store._row(db, record_id)))
    relative = Path(file["relative_path"])
    if not relative.parts or relative.parts[0] == CONTRACT_VERSIONS_DIR:
        raise StoreError("文件不可用，请刷新合同文件清单。", 404)
    target_name = _portable_name(relative.name)
    versions = _safe(folder / CONTRACT_VERSIONS_DIR)
    destination = _safe(versions / key)
    snapshot = _safe(destination / target_name)
    if not snapshot.is_file():
        source = _safe(folder / relative)
        if folder not in source.parents or not source.is_file():
            raise StoreError("文件不可用，请刷新合同文件清单。", 404)
        versions.mkdir(exist_ok=True)
        stage_parent = folder.parent if folder.parent.stat().st_dev == versions.stat().st_dev else versions
        try:
            stage = tempfile.TemporaryDirectory(dir=stage_parent, prefix=".workboard-version-")
        except PermissionError:
            stage = tempfile.TemporaryDirectory(dir=versions, prefix=".workboard-version-")
        with stage as temporary:
            staged = Path(temporary)
            original = _stamp(source.lstat())
            with source.open("rb") as reader, (staged / target_name).open("xb") as writer:
                shutil.copyfileobj(reader, writer)
                writer.flush()
                os.fsync(writer.fileno())
                if original != _stamp(os.fstat(reader.fileno())) or original != _stamp(source.lstat()):
                    raise StoreError("原件在保存过程中发生变化，请核对后重试。", 409)
            _rename(staged, destination)
    return snapshot.relative_to(folder).as_posix()


def contract_versions_router(store):
    router = APIRouter(prefix="/api/records/{record_id}/versions")

    @router.get("")
    def list_versions(record_id: Identifier):
        with store._session() as db:
            store._settle(db)
            store._require_record_kind(db, record_id, "contract")
            return [_view(row) for row in db.execute("""SELECT * FROM contract_versions
                WHERE record_id=? AND deleted=0 ORDER BY number DESC""", (record_id,))]

    @router.post("")
    def create_version(record_id: Identifier, form: CreateVersionForm):
        data = _metadata(form)
        request_id = form.request_id.strip()
        if not request_id:
            raise StoreError("缺少有效的版本请求编号。")
        fingerprint = _request_hash({**data, "file_id": form.file_id})
        with store._session() as db:
            store._settle(db)
            store._require_record_kind(db, record_id, "contract")
            existing = db.execute("""SELECT * FROM contract_versions
                                     WHERE record_id=? AND request_key=?""", (record_id, request_id)).fetchone()
            if existing is not None:
                if existing["deleted"]:
                    raise StoreError("该请求对应的合同版本已删除。", 410)
                if existing["initial_hash"] != fingerprint:
                    raise StoreError("此请求编号已用于另一条合同版本。", 409)
                return _view(existing)
            snapshot = None
            if form.file_id is not None:
                key = _request_hash({"request_id": request_id, "version": fingerprint})
                snapshot = _snapshot(store, db, record_id, form.file_id, key)
            number = db.execute("SELECT COALESCE(MAX(number),0)+1 FROM contract_versions WHERE record_id=?",
                                (record_id,)).fetchone()[0]
            version_id = db.execute("""INSERT INTO contract_versions
                (record_id,number,title,note,date,status,snapshot_path,request_key,initial_hash)
                VALUES(?,?,?,?,?,?,?,?,?)""", (record_id, number, *(data[key] for key in METADATA_FIELDS),
                                                snapshot, request_id, fingerprint)).lastrowid
            _record_timeline_addition(db, "contract_versions", version_id)
            return _view(_version(db, record_id, version_id))

    @router.put("/{version_id}")
    def edit_version(record_id: Identifier, version_id: Identifier, form: VersionForm):
        data = _metadata(form)
        with store._session() as db:
            _version(db, record_id, version_id)
            db.execute("""UPDATE contract_versions SET title=?,note=?,date=?,status=?
                          WHERE id=?""", (*(data[key] for key in METADATA_FIELDS), version_id))
            return _view(_version(db, record_id, version_id))

    @router.delete("/{version_id}")
    def delete_version(record_id: Identifier, version_id: Identifier):
        with store._session() as db:
            updated = db.execute("""UPDATE contract_versions SET deleted=1
                                    WHERE record_id=? AND id=?""", (record_id, version_id))
            if not updated.rowcount:
                raise StoreError("未找到这条合同版本。", 404)
            return {"deleted": True}

    @router.post("/{version_id}/open")
    def open_version(record_id: Identifier, version_id: Identifier):
        with store._session() as db:
            store._settle(db)
            version = _version(db, record_id, version_id)
            if not version["snapshot_path"]:
                raise StoreError("此版本没有原件。", 404)
            row = store._row(db, record_id)
            folder = _safe(store._path(store._required_root(db), row))
            snapshot = _safe(folder / version["snapshot_path"])
            if folder not in snapshot.parents or not snapshot.is_file():
                raise StoreError("此版本原件不可用，请检查合同目录。", 404)
            desktop.open_native(snapshot)
            return {"opened": True}

    return router
