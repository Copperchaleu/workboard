"""Consistent SQLite and project-directory backups for a single local workbench."""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import unicodedata
import uuid
import zipfile
from contextlib import closing
from pathlib import Path


class BackupError(ValueError):
    pass


_DATABASE = "state/workboard.sqlite3"
_FORMAT = "workboard-backup-v1"
_BLOCK = 1024 * 1024
_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I)


def _now():
    return dt.datetime.now().astimezone()


def _name(name):
    if not isinstance(name, str) or not name:
        raise BackupError("备份中存在空路径")
    for part in name.split("/"):
        if (part in ("", ".", "..") or part.endswith((" ", ".")) or _RESERVED.match(part)
                or any(ord(c) < 32 or c in '<>:"\\|?*' for c in part)):
            raise BackupError(f"文件名无法安全跨平台恢复：{name}")
    return name


def _inspect(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise BackupError(f"请将链接替换为原件后再备份：{path}")
    return info


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class _Changed(BackupError):
    pass


def _scan(entries, backup_dir, state_dir):
    items = {}
    names = set()

    def add(name, path):
        _name(name)
        key = unicodedata.normalize("NFC", name).casefold()
        if key in names:
            raise BackupError(f"存在跨平台同名文件或登记目录重叠：{name}")
        names.add(key)
        info = _inspect(path)
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise BackupError(f"项目目录中存在特殊文件：{path}")
        items[name] = path, _stamp(info)
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(path.iterdir()):
                add(f"{name}/{child.name}", child)

    for relative, root in entries:
        root = Path(root)
        if not stat.S_ISDIR(_inspect(root).st_mode):
            raise BackupError(f"项目目录不可用：{root}")
        canonical = root.resolve()
        if backup_dir.is_relative_to(canonical) or state_dir.is_relative_to(canonical):
            raise BackupError(f"备份或数据目录位于项目目录中：{root}")
        if canonical.is_relative_to(backup_dir) or canonical.is_relative_to(state_dir):
            raise BackupError(f"项目目录与备份或数据目录重叠：{root}")
        add(_name(relative), root)
    return items


def _copy(source, target):
    digest = hashlib.sha256()
    size = 0
    while block := source.read(_BLOCK):
        target.write(block)
        digest.update(block)
        size += len(block)
    return {"size": size, "sha256": digest.hexdigest()}


def _integrity(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        schema = db.execute("SELECT name,type,sql FROM sqlite_master").fetchall()
        if any(kind == "trigger" or (sql or "").lstrip().upper().startswith("CREATE VIRTUAL TABLE")
               for _, kind, sql in schema):
            raise BackupError("备份不是此版本工作台的普通数据表")
        tables = {name for name, kind, _ in schema if kind == "table"}
        if not {"records", "settings", "files", "pending"}.issubset(tables):
            raise BackupError("备份数据库缺少工作台台账")
        if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("PRAGMA foreign_key_check").fetchone()):
            raise BackupError("数据库完整性校验失败")
        for (folder,) in db.execute("SELECT folder FROM records"):
            if "/" in _name(folder):
                raise BackupError("台账中存在不安全的项目目录")


def _pack_file(archive, key, path, expected=None):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as src:
        if expected and _stamp(os.fstat(src.fileno())) != expected:
            raise _Changed(f"文件正在变化：{path}")
        with archive.open(key, "w", force_zip64=True) as target:
            result = _copy(src, target)
        if expected and _stamp(os.fstat(src.fileno())) != expected:
            raise _Changed(f"文件正在变化：{path}")
    if expected:
        result["mtime_ns"] = expected[4]
    return result


def _read_archive(archive_path, output=None):
    """Validate member names and all content digests, optionally reconstructing files."""
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        if len({i.filename for i in members}) != len(members):
            raise BackupError("备份包含重复文件名")
        meta = archive.getinfo("manifest.json")
        if meta.file_size > 64 * _BLOCK:
            raise BackupError("备份清单过大")
        manifest = json.loads(archive.read(meta))
        if not isinstance(manifest, dict) or manifest.get("format") != _FORMAT:
            raise BackupError("备份格式无法识别")
        files, folders = manifest.get("files"), manifest.get("folders")
        if not isinstance(files, dict) or _DATABASE not in files or not isinstance(folders, list):
            raise BackupError("备份清单缺少数据库或目录")
        if set(files) | {"manifest.json"} != {m.filename for m in members}:
            raise BackupError("备份内容与清单不一致")
        keys = set()
        kinds = {}
        # Compare normalized paths, including implicit parents, before creating anything.
        for name, is_dir in [(f, True) for f in folders] + [(f, False) for f in files]:
            _name(name)
            if name != _DATABASE and not name.startswith("workspace/"):
                raise BackupError(f"备份路径越界：{name}")
            if is_dir and name == _DATABASE:
                raise BackupError("数据库类型无效")
            if name in keys:
                raise BackupError(f"备份路径重复：{name}")
            keys.add(name)
            parts = name.split("/")
            for end in range(1, len(parts) + 1):
                path = "/".join(parts[:end])
                kind = (path, is_dir or end < len(parts))
                folded = unicodedata.normalize("NFC", path).casefold()
                if kinds.setdefault(folded, kind) != kind:
                    raise BackupError(f"备份有冲突的路径：{name}")
        if output:
            if sum(m.file_size for m in members) > shutil.disk_usage(output).free:
                raise BackupError("恢复位置的可用空间不足")
            (output / "workspace").mkdir()
            for folder in folders:
                (output / folder).mkdir(parents=True, exist_ok=True)
        for key, expected in files.items():
            member = archive.getinfo(key)
            filetype = stat.S_IFMT(member.external_attr >> 16)
            if (member.is_dir() or filetype not in (0, stat.S_IFREG)
                    or not isinstance(expected, dict) or member.file_size != expected.get("size")):
                raise BackupError(f"备份文件信息无效：{key}")
            if output:
                target = output / key
                target.parent.mkdir(parents=True, exist_ok=True)
                stream = target.open("xb")
            else:
                stream = open(os.devnull, "wb")
            with stream, archive.open(member) as src:
                actual = _copy(src, stream)
                if actual["sha256"] != expected.get("sha256") or actual["size"] != expected.get("size"):
                    raise BackupError(f"备份校验失败：{key}")
            stamp = expected.get("mtime_ns")
            if output and stamp is not None:
                if type(stamp) is not int or abs(stamp) >= 2**63:
                    raise BackupError(f"备份文件时间无效：{key}")
                os.utime(target, ns=(stamp, stamp))
        return len(files) - 1


class BackupManager:
    def __init__(self, store, state_dir: Path):
        self.store = store
        self.state_dir = Path(state_dir).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._config = self.state_dir / "backup.json"
        self._lock = threading.RLock()
        self._job = threading.Lock()
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._thread = None
        self.default_dir = self.state_dir.with_name(self.state_dir.name + "-backups")
        if self._config.exists():
            with self._config.open(encoding="utf-8") as f:
                self._options = json.load(f)
        else:
            self._options = dict(backup_dir=str(self.default_dir), backup_time="18:00",
                                 backup_keep=30, last_backup=None, backup_error=None,
                                 enabled_at=_now().isoformat(), instance=uuid.uuid4().hex)
            self._save()

    def _save(self):
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False,
                                         dir=self.state_dir, prefix=".backup-settings-") as tmp:
            filename = Path(tmp.name)
            try:
                json.dump(self._options, tmp, ensure_ascii=False)
                tmp.flush()
                os.fsync(tmp.fileno())
            except BaseException:
                tmp.close()
                filename.unlink(missing_ok=True)
                raise
        try:
            filename.replace(self._config)
        finally:
            filename.unlink(missing_ok=True)

    def settings(self):
        with self._lock:
            return {k: self._options[k] for k in
                    ("backup_dir", "backup_time", "backup_keep", "last_backup", "backup_error")}

    def configure(self, changes):
        if not isinstance(changes, dict):
            raise BackupError("备份设置格式不正确")
        allowed = {"backup_dir", "backup_time", "backup_keep"}
        if changes.keys() - allowed:
            raise BackupError("备份设置含有未知字段")
        with self._lock:
            opts = {**self._options, **changes}
            if not isinstance(opts["backup_time"], str) or not re.fullmatch(
                    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", opts["backup_time"]):
                raise BackupError("备份时间请填写 HH:MM")
            if type(opts["backup_keep"]) is not int or opts["backup_keep"] < 1:
                raise BackupError("备份保留数量应为正整数")
            if not isinstance(opts["backup_dir"], str) or not opts["backup_dir"].strip():
                raise BackupError("请选择备份目录")
            path = Path(opts["backup_dir"]).expanduser()
            if not path.is_absolute():
                raise BackupError("备份目录须为绝对路径")
            path = path.resolve()
            if path.is_relative_to(self.state_dir) or self.state_dir.is_relative_to(path):
                raise BackupError("请在工作台数据目录以外保存备份")
            if "backup_dir" in changes and path != self.default_dir and not path.is_dir():
                raise BackupError("请选择已连接、可访问的备份目录")
            opts["backup_dir"] = str(path)
            self._options = opts
            self._save()
            self._wake.set()
            return self.settings()

    def _pack(self, snapshot, entries, temporary, target):
        before = _scan(entries, target, self.state_dir)
        folders = []
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            files = {_DATABASE: _pack_file(archive, _DATABASE, snapshot)}
            for name, (src, stamp) in before.items():
                key = "workspace/" + name
                if stat.S_ISDIR(stamp[2]):
                    folders.append(key)
                else:
                    files[key] = _pack_file(archive, key, src, stamp)
            manifest = dict(format=_FORMAT, created_at=_now().isoformat(), folders=folders, files=files)
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        if _scan(entries, target, self.state_dir) != before:
            raise _Changed("项目目录内容在备份期间改变")
        return len(files) - 1

    def run(self):
        from .store import SnapshotChanged

        with self._job:
            try:
                settings = self.settings()
                target = Path(settings["backup_dir"])
                if target == self.default_dir:
                    target.mkdir(exist_ok=True)
                if not target.is_dir() or target.resolve() != target:
                    raise BackupError("备份目录不可用，请检查外接盘或目录设置")
                with tempfile.TemporaryDirectory(dir=target, prefix=".workboard-") as scratch:
                    temporary = Path(scratch) / "backup.partial"
                    for attempt in range(3):
                        snapshot = Path(scratch) / f"snapshot-{attempt}.sqlite3"
                        try:
                            with self.store.backup_snapshot(snapshot) as entries:
                                _integrity(snapshot)
                                try:
                                    files = self._pack(snapshot, list(entries), temporary, target)
                                except FileNotFoundError as exc:
                                    raise _Changed(f"项目原件不再可用：{exc}") from exc
                            break
                        except (_Changed, SnapshotChanged) as exc:
                            if attempt == 2:
                                raise BackupError(f"项目原件持续变化，请稍后重试：{exc}") from exc
                    _read_archive(temporary)
                    now = _now()
                    prefix = "workboard-" + self._options["instance"] + "-"
                    filename = prefix + now.strftime("%Y%m%dT%H%M%S%f") + "-" + uuid.uuid4().hex[:8] + ".zip"
                    archive = target / filename
                    temporary.rename(archive)
                with self._lock:
                    self._options.update(last_backup=now.isoformat(), backup_error=None)
                    self._save()
                owned = re.compile(re.escape(prefix) + r"\d{8}T\d{12}-[0-9a-f]{8}\.zip")
                previous = sorted(p for p in target.iterdir() if owned.fullmatch(p.name)
                                  and p.is_file() and not p.is_symlink())
                for old in previous[:-settings["backup_keep"]]:
                    old.unlink()
                return {**self.settings(), "archive": str(archive), "files": files}
            except Exception as exc:
                with self._lock:
                    self._options["backup_error"] = str(exc)
                    self._save()
                raise BackupError(f"备份未完成：{exc}") from exc

    def restore(self, archive, destination):
        from .store import KINDS, Store

        archive_path = Path(archive).expanduser()
        requested = Path(destination).expanduser()
        if not archive_path.is_absolute() or not requested.is_absolute():
            raise BackupError("备份文件和恢复位置须为绝对路径")
        if archive_path.is_symlink() or requested.is_symlink():
            raise BackupError("请选择实际备份文件及恢复目录")
        dest = requested.resolve()
        target = Path(self.settings()["backup_dir"])
        if any(dest.is_relative_to(p) or p.is_relative_to(dest) for p in (self.state_dir, target)):
            raise BackupError("请选择工作数据和备份目录之外的新目录")
        try:
            with self._job, tempfile.TemporaryDirectory(dir=dest.parent, prefix=".workboard-restore-") as tmp:
                stage = Path(tmp)
                if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
                    raise BackupError("恢复位置应为空目录")
                files = _read_archive(archive_path, stage)
                restored_db = stage / _DATABASE
                _integrity(restored_db)
                created = not dest.exists()
                dest.mkdir(exist_ok=True)
                workspace = dest / "workspace"
                if any(dest.iterdir()):
                    raise BackupError("恢复位置已被其他程序占用")
                (stage / "workspace").rename(workspace)
                try:
                    restored_store = Store(restored_db)
                    restored_store.restore_workspace(workspace)
                    restored_store.set_workspace(str(workspace))
                    for kind in KINDS:
                        issues = restored_store.refresh(kind)["errors"]
                        if issues:
                            raise BackupError(f"恢复后的项目目录不可用：{issues[0]}")
                    _integrity(restored_db)
                    (stage / "state").rename(dest / "state")
                except BaseException:
                    workspace.rename(stage / "workspace")
                    if created and not any(dest.iterdir()):
                        dest.rmdir()
                    raise
            return {"archive": str(archive_path), "destination": str(dest),
                    "state_dir": str(dest / "state"), "db_path": str(dest / _DATABASE),
                    "workspace_root": str(workspace), "files": files}
        except Exception as exc:
            raise BackupError(f"恢复未完成：{exc}") from exc

    def _due(self, now):
        with self._lock:
            baseline = self._options["last_backup"] or self._options["enabled_at"]
            hour, minute = map(int, self._options["backup_time"].split(":"))
        # Build the scheduled instant from local wall time each day, including DST.
        local = now.astimezone().replace(tzinfo=None)
        scheduled = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if scheduled > local:
            scheduled -= dt.timedelta(days=1)
        return scheduled.astimezone() > dt.datetime.fromisoformat(baseline)

    def _schedule(self):
        while not self._halt.is_set():
            self._wake.clear()
            delay = 30
            if self._due(_now()):
                try:
                    self.run()
                except BackupError:
                    delay = 300
            if not self._halt.is_set():
                self._wake.wait(delay)

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._halt.clear()
            self._thread = threading.Thread(target=self._schedule, name="workboard-backup", daemon=True)
            self._thread.start()

    def stop(self):
        self._halt.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join()
