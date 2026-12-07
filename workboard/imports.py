"""Stream browser uploads and publish complete files or directory trees."""
import asyncio
import errno
import json
import os
import re
import shutil
import stat
import tempfile
import unicodedata
from contextlib import ExitStack, suppress
from pathlib import Path
from urllib.parse import unquote

import anyio
from starlette.requests import ClientDisconnect

from .store import StoreError, _identity, _rename, _safe

_BLOCK = 1024 * 1024
_MANIFEST_LIMIT = 16 * _BLOCK


def _filename(header):
    if not header or not header.isascii() or re.search(r"%(?![a-fA-F0-9]{2})", header):
        raise StoreError("上传文件名缺失或编码无效。")
    try:
        name = unquote(header, encoding="utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise StoreError("上传文件名的 UTF-8 编码无效。") from error
    return _portable_name(name)


def _portable_name(name):
    name = unicodedata.normalize("NFC", name)
    invalid = re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)
    reserved = re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]",
                            name.partition(".")[0].rstrip(" ").upper())
    if not name or name.endswith((" ", ".")) or invalid or reserved:
        raise StoreError("文件名含路径或系统保留字符，请在电脑上更名后上传。")
    try:
        length = len(name.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise StoreError("文件名的 UTF-8 编码无效。") from error
    if length > 255:
        raise StoreError("文件名过长，请缩短后重新上传。")
    return name


def _numbered(name, number, is_directory=False):
    if number == 1:
        return name
    extension = "" if is_directory else Path(name).suffix
    stem = name[:-len(extension)] if extension else name
    ending = f"（{number}）{extension}"
    space = 255 - len(ending.encode("utf-8"))
    if space <= 0:
        raise StoreError("同名文件的扩展名过长，请更名后上传。")
    return stem.encode("utf-8")[:space].decode("utf-8", errors="ignore") + ending


def _key(name):
    return unicodedata.normalize("NFC", name).casefold()


def _durable_copy(source, target):
    with open(source, "rb") as src, open(target, "xb") as dst:
        shutil.copyfileobj(src, dst, length=_BLOCK)
        dst.flush()
        os.fsync(dst.fileno())


def _stage_on_destination(source, folder, is_directory, cleanup):
    try:
        parent = folder.parent if folder.parent.stat().st_dev == folder.stat().st_dev else folder
        scratch = tempfile.TemporaryDirectory(dir=parent, prefix=".workboard-upload-")
    except PermissionError:
        scratch = tempfile.TemporaryDirectory(dir=folder, prefix=".workboard-upload-")
    staged = Path(cleanup.enter_context(scratch)) / "original"
    if is_directory:
        shutil.copytree(source, staged, copy_function=_durable_copy)
    else:
        _durable_copy(source, staged)
    return staged


def _tree_stamp(root):
    """Capture enough metadata to keep an externally edited tree during rollback."""
    entries = {}
    remaining = [root]
    while remaining:
        path = remaining.pop()
        info = path.lstat()
        entries[path.relative_to(root)] = (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)
        if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            remaining.extend(path.iterdir())
    return entries


def _indexed_import(db, record_id, target, published_stat, directory_files):
    rows = db.execute("SELECT id,name,relative_path,size FROM files WHERE record_id=? AND available=1", (record_id,))
    target_key = _key(target.name)
    if os.path.samestat(published_stat, target.lstat()):
        if directory_files is not None:
            prefix = target_key + "/"
            indexed = {key[len(prefix):] for row in rows if (key := _key(row["relative_path"])).startswith(prefix)}
            if directory_files <= indexed:
                return {"name": target.name, "file_count": len(directory_files)}
        else:
            # Enumeration may use a decomposed Unicode spelling.
            indexed = next((row for row in rows if _key(row["relative_path"]) == target_key), None)
            if indexed is not None:
                return {**dict(indexed), "record_id": record_id, "available": True}
    raise StoreError("原件在索引期间被移动或替换，请刷新文件清单。", 409)


def _publish(store, record_id, initial_identity, source, name, directory_files=None):
    # The same lock protects record edits, relocation, deletion and backup snapshots.
    with store._session() as db, ExitStack() as cleanup:
        store._settle(db)
        record = store._row(db, record_id, file_access=True)
        root = store._required_root(db)
        folder = _safe(store._path(root, record))
        if _identity(folder) != initial_identity:
            raise StoreError("上传期间项目目录的位置或内容已被替换，请核对目录后重试。", 409)
        occupied = {_key(p.name) for p in folder.iterdir()}
        is_directory = directory_files is not None
        target = None
        tree_stamp = None
        try:
            staged = source
            number = 1
            while True:
                candidate = _numbered(name, number, is_directory)
                number += 1
                if _key(candidate) in occupied:
                    continue
                if _identity(_safe(folder)) != initial_identity:
                    raise StoreError("上传期间项目目录已移动，请刷新后重试。", 409)
                output = folder / candidate
                try:
                    file_stat = staged.lstat()
                    if is_directory and tree_stamp is None:
                        tree_stamp = _tree_stamp(staged)
                    _rename(staged, output)
                except FileExistsError:
                    continue
                except OSError as error:
                    if error.errno != errno.EXDEV or staged != source:
                        raise
                    staged = _stage_on_destination(source, folder, is_directory, cleanup)
                    tree_stamp = None
                    number -= 1
                    continue
                target, published_stat = output, file_stat
                break

            issue = store._scan(db, record, root)
            if issue:
                raise StoreError(f"无法更新文件索引：{issue}", 409)
            result = _indexed_import(db, record_id, target, published_stat, directory_files)
            db.commit()
            return result
        except BaseException:
            # Keep originals added or edited externally after publication.
            if target is not None:
                with suppress(OSError, StoreError):
                    _safe(folder)
                    current = target.lstat()
                    if os.path.samestat(published_stat, current):
                        if is_directory and _tree_stamp(target) == tree_stamp:
                            shutil.rmtree(target)
                        elif not is_directory and (current.st_size, current.st_mtime_ns) == (
                                published_stat.st_size, published_stat.st_mtime_ns):
                            target.unlink()
            raise


def _require_binary(content_type):
    if (content_type or "").partition(";")[0].strip().lower() != "application/octet-stream":
        raise StoreError("请使用二进制文件上传格式。", 415)


async def _write_file(path, chunks):
    async with await anyio.open_file(path, "xb") as stream:
        async for chunk in chunks:
            await stream.write(chunk)
        await stream.flush()
        await anyio.to_thread.run_sync(os.fsync, stream.wrapped.fileno())


async def _complete_upload(store, record_id, identity, source, name, directory_files=None):
    # Once all bytes arrive, complete the exclusive rename before removing staging.
    publication = asyncio.create_task(anyio.to_thread.run_sync(
        _publish, store, record_id, identity, source, name, directory_files))
    try:
        return await asyncio.shield(publication)
    except asyncio.CancelledError:
        with anyio.CancelScope(shield=True):
            await publication
        raise


async def import_file(store, record_id, encoded_name, chunks, *, content_type):
    """Stream one octet-stream body, retaining the user's original filename if available."""
    _require_binary(content_type)
    name = _filename(encoded_name)
    folder = await anyio.to_thread.run_sync(store.open_path, record_id)
    identity = _identity(_safe(folder))
    # The receiving task owns its private staging area: a disconnected or cancelled
    # upload cleans up before publication, and waiting for chunks holds no record lock.
    with tempfile.TemporaryDirectory(dir=store.db_path.parent, prefix=".upload-") as tmp:
        source = Path(tmp) / "original"
        try:
            await _write_file(source, chunks)
        except ClientDisconnect as error:
            raise StoreError("上传已中断，请重新选择文件。", 400) from error
        return await _complete_upload(store, record_id, identity, source, name)


class _FolderStream:
    def __init__(self, chunks):
        self.chunks = aiter(chunks)
        self.pending = memoryview(b"")

    async def take(self, length):
        while length:
            if not self.pending:
                chunk = await anext(self.chunks, None)
                if chunk is None:
                    raise StoreError("文件夹上传内容不完整，请重新拖入。")
                self.pending = memoryview(chunk)
                continue
            count = min(length, len(self.pending))
            block, self.pending = self.pending[:count], self.pending[count:]
            length -= count
            yield block

    async def finish(self):
        if self.pending:
            raise StoreError("文件夹上传内容与目录清单不符。")
        async for chunk in self.chunks:
            if chunk:
                raise StoreError("文件夹上传内容与目录清单不符。")


def _prepare_folder(source, manifest):
    try:
        entries = json.loads(manifest.decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise StoreError("上传文件夹的目录清单无效。") from error
    if not isinstance(entries, list):
        raise StoreError("上传文件夹的目录清单无效。")
    paths = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or "size" not in entry:
            raise StoreError("上传文件夹的目录清单无效。")
        size = entry["size"]
        if size is not None and (type(size) is not int or not 0 <= size <= 2**63 - 1):
            raise StoreError("上传文件夹的文件大小无效。")
        parts = tuple(_portable_name(part) for part in entry["path"].split("/"))
        if len(parts) > 128:
            raise StoreError("文件夹层级过深，请缩短目录后上传。")
        key = tuple(_key(part) for part in parts)
        if key in paths:
            raise StoreError("文件夹内存在跨平台同名文件或目录，请更名后上传。")
        paths[key] = (parts, size)

    source.mkdir()
    files = []
    for key, (parts, size) in paths.items():
        if len(key) > 1 and paths.get(key[:-1]) != (parts[:-1], None):
            raise StoreError("上传文件夹的父目录缺失或不一致。")
        path = Path(*parts)
        if size is None:
            (source / path).mkdir(parents=True, exist_ok=True)
        else:
            files.append((path, size))
    return files


async def import_folder(store, record_id, encoded_name, manifest_size, chunks, *, content_type):
    """Receive a UTF-8 tree manifest followed by the file bodies in manifest order."""
    _require_binary(content_type)
    name = _filename(encoded_name)
    if not manifest_size or not re.fullmatch(r"[0-9]{1,8}", manifest_size) or not 2 <= int(manifest_size) <= _MANIFEST_LIMIT:
        raise StoreError("上传文件夹的目录清单缺失或超出大小限制。")
    folder = await anyio.to_thread.run_sync(store.open_path, record_id)
    identity = _identity(_safe(folder))
    body = _FolderStream(chunks)
    with tempfile.TemporaryDirectory(dir=store.db_path.parent, prefix=".upload-") as tmp:
        source = Path(tmp) / "original"
        try:
            manifest = b"".join([block async for block in body.take(int(manifest_size))])
            files = await anyio.to_thread.run_sync(_prepare_folder, source, manifest)
            for path, size in files:
                await _write_file(source / path, body.take(size))
            await body.finish()
        except ClientDisconnect as error:
            raise StoreError("上传已中断，请重新拖入文件夹。") from error
        return await _complete_upload(store, record_id, identity, source, name,
                                      {_key(path.as_posix()) for path, _ in files})
