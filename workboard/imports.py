"""Receive browser uploads and publish complete originals into a registered folder."""
import asyncio
import errno
import os
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import unquote

import anyio
from starlette.requests import ClientDisconnect

from .store import StoreError, _identity, _rename, _safe


def _filename(header):
    if not header or not header.isascii() or re.search(r"%(?![a-fA-F0-9]{2})", header):
        raise StoreError("上传文件名缺失或编码无效。")
    try:
        name = unicodedata.normalize("NFC", unquote(header, encoding="utf-8", errors="strict"))
    except UnicodeDecodeError as error:
        raise StoreError("上传文件名的 UTF-8 编码无效。") from error
    invalid = re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)
    reserved = re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]",
                            name.partition(".")[0].rstrip(" ").upper())
    if not name or name.endswith((" ", ".")) or invalid or reserved:
        raise StoreError("文件名含路径或系统保留字符，请在电脑上更名后上传。")
    if len(name.encode("utf-8")) > 255:
        raise StoreError("文件名过长，请缩短后重新上传。")
    return name


def _numbered(name, number):
    if number == 1:
        return name
    extension = Path(name).suffix
    stem = name[:-len(extension)] if extension else name
    ending = f"（{number}）{extension}"
    space = 255 - len(ending.encode("utf-8"))
    if space <= 0:
        raise StoreError("同名文件的扩展名过长，请更名后上传。")
    return stem.encode("utf-8")[:space].decode("utf-8", errors="ignore") + ending


def _key(name):
    return unicodedata.normalize("NFC", name).casefold()


def _publish(store, record_id, initial_identity, source, name):
    # The same lock protects record edits, relocation, deletion and backup snapshots.
    with store._session() as db:
        store._settle(db)
        record = store._row(db, record_id)
        root = store._required_root(db)
        folder = _safe(store._path(root, record))
        if _identity(folder) != initial_identity:
            raise StoreError("上传期间项目目录的位置或内容已被替换，请核对目录后重试。", 409)
        occupied = {_key(p.name) for p in folder.iterdir()}
        temporary = None
        target = None
        published_stat = None
        try:
            # A rename on the same volume publishes the completed stream without copying it.
            # On external volumes stage the copy on that volume before exclusive publication.
            staged = source
            number = 1
            while True:
                candidate = _numbered(name, number)
                number += 1
                if _key(candidate) in occupied:
                    continue
                if _identity(_safe(folder)) != initial_identity:
                    raise StoreError("上传期间项目目录已移动，请刷新后重试。", 409)
                output = folder / candidate
                try:
                    file_stat = staged.stat()
                    _rename(staged, output)
                except FileExistsError:
                    continue
                except OSError as error:
                    if error.errno != errno.EXDEV or temporary is not None:
                        raise
                    # Place temporary bytes outside the registered folder where possible.
                    try:
                        stage_parent = folder.parent if folder.parent.stat().st_dev == folder.stat().st_dev else folder
                        fd, path = tempfile.mkstemp(dir=stage_parent, prefix=".workboard-upload-")
                    except PermissionError:
                        fd, path = tempfile.mkstemp(dir=folder, prefix=".workboard-upload-")
                    temporary = Path(path)
                    with os.fdopen(fd, "wb") as dst, source.open("rb") as src:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
                        dst.flush()
                        os.fsync(dst.fileno())
                    staged = temporary
                    number -= 1
                    continue
                target, published_stat = output, file_stat
                break

            issue = store._scan(db, record, root)
            if issue:
                raise StoreError(f"无法更新文件索引：{issue}", 409)
            rows = db.execute("SELECT id,name,relative_path,size FROM files WHERE record_id=? AND available=1",
                              (record_id,))
            # Some filesystems return the decomposed Unicode spelling on enumeration.
            indexed = next((r for r in rows if _key(r["relative_path"]) == _key(target.name)), None)
            if indexed is None or not os.path.samestat(published_stat, target.lstat()):
                raise StoreError("原件在索引期间被移动或替换，请刷新文件清单。", 409)
            db.commit()
            return {**dict(indexed), "record_id": record_id, "available": True}
        except BaseException:
            # Preserve a file the user replaced or edited after publication.
            if target is not None and _safe(folder) == folder and target.exists():
                current = target.lstat()
                if (os.path.samestat(published_stat, current) and
                        (current.st_size, current.st_mtime_ns) == (published_stat.st_size, published_stat.st_mtime_ns)):
                    target.unlink()
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


async def import_file(store, record_id, encoded_name, chunks, *, content_type):
    """Stream one octet-stream body, retaining the user's original filename if available."""
    if (content_type or "").partition(";")[0].strip().lower() != "application/octet-stream":
        raise StoreError("请使用二进制文件上传格式。", 415)
    name = _filename(encoded_name)
    folder = await anyio.to_thread.run_sync(store.open_path, record_id)
    identity = _identity(_safe(folder))
    # The receiving task owns its private staging area: a disconnected or cancelled
    # upload cleans up before publication, and waiting for chunks holds no record lock.
    with tempfile.TemporaryDirectory(dir=store.db_path.parent, prefix=".upload-") as tmp:
        source = Path(tmp) / "original"
        try:
            async with await anyio.open_file(source, "xb") as stream:
                async for chunk in chunks:
                    await stream.write(chunk)
                await stream.flush()
                await anyio.to_thread.run_sync(os.fsync, stream.wrapped.fileno())
        except ClientDisconnect as error:
            raise StoreError("上传已中断，请重新选择文件。", 400) from error
        # Once all bytes arrive, let exclusive publication finish before removing staging.
        publication = asyncio.create_task(anyio.to_thread.run_sync(
            _publish, store, record_id, identity, source, name))
        try:
            return await asyncio.shield(publication)
        except asyncio.CancelledError:
            with anyio.CancelScope(shield=True):
                await publication
            raise
