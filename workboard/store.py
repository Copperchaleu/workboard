"""SQLite register and the original documents kept in user-owned folders."""

import contextlib
import ctypes
import datetime as dt
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
import threading
import unicodedata

MATTER_KINDS = {"collection": "法务催款", "litigation": "诉讼仲裁"}
KINDS = {"contract": "合同审核", "archive": "档案库", **MATTER_KINDS}
TYPES = {"采购合同", "销售合同", "其他合同"}
FIELDS = ("kind", "date", "contract_type", "company", "title", "amount", "sales", "contract_number", "subject")
CONTACT_FIELDS = ("sales_name", "sales_contact", "client_name", "client_contact")
LITIGATION_FIELDS = ("court_name", "court_contact_name", "court_contact", "hearing_date")
PROJECT_DETAILS = CONTACT_FIELDS + LITIGATION_FIELDS
EVENT_FIELDS = ("event_date", "note", "payment", "promise_date")
LEGACY_EVENT_DEFAULTS = {field: None if field == "hearing_date" else "" for field in PROJECT_DETAILS}
WINDOWS_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", re.I)
_LOCK = threading.RLock()


class StoreError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class SnapshotChanged(StoreError):
    """The file tree changed after the index used for a backup was captured."""


def _kind(value):
    if value not in KINDS:
        raise StoreError("未知的业务台账类型。")
    return value


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise StoreError("请使用 YYYY-MM-DD 格式输入日期。")
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise StoreError("请输入有效日期。") from error


def _money(value, label="合同金额"):
    if value is None or value == "":
        return None
    value = str(value).strip()
    if len(value) > 64 or not re.fullmatch(r"\d+(\.\d+)?", value):
        raise StoreError(f"{label}须为非负万元数值。")
    whole, _, fraction = value.partition(".")
    if len(fraction.rstrip("0")) > 6:
        raise StoreError(f"{label}最小精度为人民币一分。")
    cents = int(whole) * 1_000_000 + int((fraction[:6] + "000000")[:6])
    if cents > 2**63 - 1:
        raise StoreError(f"{label}超出可登记范围。")
    return cents


def _display_money(cents):
    if cents is None:
        return None
    whole, fraction = divmod(cents, 1_000_000)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".")


def _detail_fields(kind):
    if kind == "litigation":
        return PROJECT_DETAILS
    return CONTACT_FIELDS if kind == "collection" else ()


def _subject_name(value):
    if not isinstance(value, str) or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]', value):
        raise StoreError("主体名称不能包含文件名禁用字符或控制字符。")
    name = unicodedata.normalize("NFC", value.strip())
    if not name or len(name) > 80:
        raise StoreError("主体名称须为 1 至 80 个字符。")
    if name.endswith(".") or WINDOWS_DEVICE.fullmatch(name.partition(".")[0].rstrip(" ")):
        raise StoreError("主体名称不能以英文句点结尾或使用系统保留名称。")
    return name


def _fields(payload, *, subjects, require_number=True):
    kind = _kind(payload.get("kind"))
    data = {"kind": kind, "date": _date(payload.get("date", dt.date.today().isoformat()))}
    number_label = "项目编号" if kind in MATTER_KINDS else "合同编号"
    number = payload.get("contract_number")
    if number is None:
        number = ""
    if not isinstance(number, str) or len(number) > 1024:
        raise StoreError(f"{number_label}须为文本且不超过 1024 个字符。")
    if not number.strip():
        if require_number:
            raise StoreError(f"请填写{number_label}。")
        number = ""
    data["contract_number"] = number
    subject = payload.get("subject", "")
    data["subject"] = ""
    if subject != "":
        key = _subject_name(subject).casefold()
        data["subject"] = next((name for name in subjects if name.casefold() == key), "")
        if not data["subject"]:
            raise StoreError("请从主体设置中选择已配置的所属主体。")
    for name, label in (("company", "单位名称"), ("title", "项目名称"), ("sales", "销售人员")):
        value = payload.get(name)
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > 1024:
            raise StoreError(f"{label}格式不正确或过长。")
        value = value.strip()
        if not value and (name != "sales" or kind == "contract"):
            raise StoreError(f"请填写{label}。")
        data[name] = value
    data["contract_type"] = payload.get("contract_type") if kind == "contract" else None
    if kind == "contract" and data["contract_type"] not in TYPES:
        raise StoreError("请选择采购合同、销售合同或其他合同。")
    data["amount"] = _money(payload.get("amount"))
    if kind == "contract" and data["amount"] is None:
        raise StoreError("请填写合同金额（万元）。")
    if kind in MATTER_KINDS:
        progress = str(payload.get("progress") or "0")
        if not re.fullmatch(r"[0-9]{1,3}", progress) or int(progress) > 100:
            raise StoreError("完成进度须为 0 到 100 的整数百分比。")
        priority = payload.get("priority") or "优先级3"
        if priority not in ("优先级1", "优先级2", "优先级3", "优先级4"):
            raise StoreError("请选择优先级1至优先级4。")
        data.update(progress=str(int(progress)), priority=priority)
    allowed = _detail_fields(kind)
    for field in PROJECT_DETAILS:
        if field not in payload:
            continue
        value = payload[field]
        if field not in allowed:
            if value not in (None, ""):
                if field in LITIGATION_FIELDS:
                    raise StoreError("法院、仲裁机构及开庭或仲裁日期只适用于诉讼仲裁项目。")
                raise StoreError("项目联系人只适用于法务催款或诉讼仲裁项目。")
            continue
        if field == "hearing_date":
            data[field] = None if value in (None, "") else _date(value)
        else:
            if value is not None and not isinstance(value, str):
                raise StoreError("项目联系人、机构及联系方式须为文本。")
            data[field] = (value or "").strip()
    return data


def _folder_parts(data):
    parts = [data["date"], data["company"], data["title"]]
    if data["kind"] == "contract":
        parts = [data["date"].replace("-", ""), data["contract_type"], data["company"],
                 data["title"], _display_money(data["amount"]), data["sales"]]
    elif data["kind"] in MATTER_KINDS:
        parts = [data["company"], data["title"]]
    if data["contract_number"]:
        parts.insert(0, data["contract_number"])
    return parts


def _prefixed_folder(subject, basename):
    name = f"{subject}-{basename}" if subject else basename
    if len(name.encode("utf-8")) > 244:
        raise StoreError("目录名称过长，请缩短所属主体、编号、单位名称或项目名称。")
    return name


def _folder(data):
    # Preserve original business text in SQLite. Reserve bytes for collision suffixes.
    parts = [re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", part).strip(" .") or "_" for part in _folder_parts(data)]
    name = unicodedata.normalize("NFC", "-".join(parts))
    device_name = name.partition(".")[0].rstrip(" ")
    if WINDOWS_DEVICE.fullmatch(device_name):
        name = "_" + name
    return _prefixed_folder(data["subject"], name)


def _edited_fields(row, payload, subjects):
    old = {f: row[f] for f in FIELDS}
    if row["kind"] in MATTER_KINDS:
        old.update(progress=row["progress"], priority=row["priority"])
    data = _fields({**old, "amount": _display_money(old["amount"]), **payload}, subjects=subjects,
                   require_number=bool(old["contract_number"]))
    if data["kind"] != row["kind"]:
        raise StoreError("不能改变记录所属页面。")
    if row["subject"] and not data["subject"]:
        raise StoreError("已有所属主体的记录请选择其他主体，不能清空。")
    return data


def _edited_path(row, data, old_path):
    if not data["contract_number"] and not data["subject"]:
        return old_path
    if row["subject"] != data["subject"] and _folder_parts(row) == _folder_parts(data):
        # Keep suffixes such as （2） and historical names frozen on unnumbered records.
        # A relocated original still uses its registered portable name when renamed.
        basename = row["folder"]
        if row["subject"]:
            basename = basename.removeprefix(row["subject"] + "-")
        return old_path.with_name(_prefixed_folder(data["subject"], basename))
    name = _folder(data)
    if (row["contract_number"] or row["subject"]) and _folder(row) == name:
        return old_path  # Keep the user's relocated or suffixed directory.
    return old_path.with_name(name)


def _event_fields(kind, payload, *, allow_empty=False):
    if payload.keys() - set(EVENT_FIELDS):
        raise StoreError("进展包含未知字段。联系人和开庭信息请在项目中填写。")
    note = payload.get("note")
    if note is not None and not isinstance(note, str):
        raise StoreError("跟进事项须为文本。")
    promise = payload.get("promise_date")
    if promise not in (None, "") and kind != "collection":
        raise StoreError("客户承诺日期只适用于法务催款项目。")
    data = {"event_date": _date(payload.get("event_date")),
            "note": (note or "").strip(),
            "payment": _money(payload.get("payment"), "本次回款"),
            "promise_date": None if promise in (None, "") else _date(promise)}
    if not allow_empty and data["payment"] is None and not data["note"] and not data["promise_date"]:
        raise StoreError("请填写跟进事项、本次回款或客户承诺日期。" if kind == "collection" else "请填写跟进事项或本次回款。")
    return data


def _request_hash(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _insert_event(db, record_id, request_key, fingerprint, data):
    # The retained contact columns are NOT NULL in older releases.
    values = {**data, **LEGACY_EVENT_DEFAULTS}
    columns = ("record_id", "request_key", "initial_hash", *values)
    event = db.execute(f"INSERT INTO matter_events({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                       (record_id, request_key, fingerprint, *values.values()))
    db.execute("UPDATE records SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (record_id,))
    return event.lastrowid


def _absolute(value):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise StoreError("请选择本机绝对目录路径。")
    path = Path(value).expanduser()
    if not path.is_absolute() or "\0" in str(path):
        raise StoreError("请选择本机绝对目录路径。")
    return path


def _safe(path):
    # Workspace paths are canonicalized at enrollment. Reject subsequent link swaps.
    try:
        resolved = path.resolve(strict=False)
    except RuntimeError as error:
        raise StoreError(f"目录路径中的链接无法解析：{path}", 409) from error
    if resolved != path:
        raise StoreError(f"路径经过符号链接，无法访问：{path}", 409)
    return path


def _identity(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise StoreError(f"该路径不是项目目录：{path}", 409)
    return f"{info.st_dev}:{info.st_ino}"


def _rename(src, dst):
    """Use native exclusive rename; ordinary POSIX rename can replace an empty directory."""
    if os.name == "nt":
        os.rename(src, dst)
        return
    lib = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = lib.renamex_np(os.fsencode(src), os.fsencode(dst), 4)  # RENAME_EXCL
    elif hasattr(lib, "renameat2"):
        result = lib.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1)
    else:
        raise StoreError("当前文件系统环境无法保证安全更名。", 409)
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(dst))


def _walk(root):
    _safe(root)
    if not root.is_dir():
        raise FileNotFoundError(errno.ENOENT, "目录不存在或所在盘未连接", str(root))
    found = []
    stack = [root]
    while stack:
        parent = stack.pop()
        _safe(parent)
        with os.scandir(parent) as entries:
            for entry in entries:
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    stack.append(path)
                elif stat.S_ISREG(info.st_mode):
                    found.append((path.relative_to(root).as_posix(), entry.name, info.st_size, info.st_mtime_ns))
    return found


class Store:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as db:
            # executescript can commit a preceding transaction. Begin in the script
            # so the session commits or rolls back both the DDL and the backfills.
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, date TEXT NOT NULL,
                    contract_type TEXT, company TEXT NOT NULL, title TEXT NOT NULL,
                    contract_number TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '',
                    progress TEXT NOT NULL DEFAULT '', priority TEXT NOT NULL DEFAULT '',
                    amount INTEGER, sales TEXT NOT NULL, folder TEXT NOT NULL,
                    external TEXT, available INTEGER NOT NULL DEFAULT 1, issue TEXT,
                    request_key TEXT NOT NULL UNIQUE, initial TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(kind,folder));
                CREATE TABLE IF NOT EXISTS files (
                    id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id),
                    relative_path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL, available INTEGER NOT NULL,
                    UNIQUE(record_id, relative_path));
                CREATE TABLE IF NOT EXISTS pending (token TEXT PRIMARY KEY, details TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS deleted_records (id INTEGER PRIMARY KEY, request_key TEXT NOT NULL UNIQUE);
                CREATE INDEX IF NOT EXISTS records_date ON records(kind,date DESC);
                CREATE TABLE IF NOT EXISTS matter_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    request_key TEXT NOT NULL, initial_hash TEXT NOT NULL, event_date TEXT NOT NULL, payment INTEGER, promise_date TEXT,
                    hearing_date TEXT, note TEXT NOT NULL, sales_name TEXT NOT NULL, sales_contact TEXT NOT NULL,
                    client_name TEXT NOT NULL, client_contact TEXT NOT NULL, court_name TEXT NOT NULL,
                    court_contact_name TEXT NOT NULL, court_contact TEXT NOT NULL, UNIQUE(record_id,request_key));
                CREATE INDEX IF NOT EXISTS matter_events_date ON matter_events(record_id,event_date DESC,id DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS quick_notes_key ON matter_events(request_key)
                    WHERE typeof(request_key)='blob';
                CREATE INDEX IF NOT EXISTS quick_notes_date ON matter_events(event_date DESC,id DESC)
                    WHERE typeof(request_key)='blob';
                CREATE TABLE IF NOT EXISTS deleted_matter_events (
                    id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    request_key TEXT NOT NULL, UNIQUE(record_id,request_key));
                CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL, note TEXT NOT NULL, due_date TEXT,
                    done INTEGER NOT NULL CHECK(done IN (0,1)),
                    record_id INTEGER REFERENCES records(id) ON DELETE SET NULL,
                    request_key TEXT NOT NULL UNIQUE, initial_hash TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS todos_project ON todos(record_id);
                CREATE TABLE IF NOT EXISTS deleted_todos (
                    id INTEGER PRIMARY KEY, request_key TEXT NOT NULL UNIQUE);
            """)
            if "promise_date" not in {column["name"] for column in db.execute("PRAGMA table_info(matter_events)")}:
                db.execute("ALTER TABLE matter_events ADD COLUMN promise_date TEXT")
            columns = {column["name"] for column in db.execute("PRAGMA table_info(records)")}
            for column in ("contract_number", "progress", "priority", "subject"):
                if column not in columns:
                    db.execute(f"ALTER TABLE records ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            for field in PROJECT_DETAILS:
                if field in columns:
                    continue
                definition = "TEXT" if field == "hearing_date" else "TEXT NOT NULL DEFAULT ''"
                db.execute(f"ALTER TABLE records ADD COLUMN {field} {definition}")
                kinds = ("litigation",) if field in LITIGATION_FIELDS else tuple(MATTER_KINDS)
                slots = ",".join("?" for _ in kinds)
                db.execute(f"""UPDATE records SET {field}=COALESCE((
                    SELECT e.{field} FROM matter_events e WHERE e.record_id=records.id
                    AND trim(e.{field}, char(9,10,11,12,13,32,160,12288)) != ''
                    ORDER BY e.event_date DESC, e.id DESC LIMIT 1), {field})
                    WHERE kind IN ({slots})""", kinds)

    @contextlib.contextmanager
    def _session(self):
        # A durable journal spans two SQLite commits and an OS rename. Serialize that
        # sequence across threads and application processes. OS releases locks on crash.
        try:
            with _LOCK, self.db_path.with_name(self.db_path.name + ".lock").open("a+b") as lock:
                if os.name == "nt":
                    import msvcrt
                    if lock.seek(0, os.SEEK_END) == 0:
                        lock.write(b"0")
                        lock.flush()
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX)
                with contextlib.closing(sqlite3.connect(self.db_path, timeout=30)) as db:
                    db.row_factory = sqlite3.Row
                    db.execute("PRAGMA foreign_keys=ON")
                    with db:
                        yield db
        except PermissionError as error:
            raise StoreError(f"没有访问权限：{error.filename or error}", 403) from error
        except (FileExistsError, FileNotFoundError) as error:
            raise StoreError(f"目录或文件已存在、已移动或不可用：{error.filename or error}", 409) from error
        except (OSError, sqlite3.Error) as error:
            raise StoreError(f"本机读写失败：{error}", 503) from error

    @staticmethod
    def _root(db):
        row = db.execute("SELECT value FROM settings WHERE key='workspace'").fetchone()
        return Path(row[0]) if row else None

    def workspace(self):
        with self._session() as db:
            root = self._root(db)
            return str(root) if root else None

    @staticmethod
    def _subjects(db):
        row = db.execute("SELECT value FROM settings WHERE key='subjects'").fetchone()
        return json.loads(row[0]) if row else []

    def subjects(self):
        with self._session() as db:
            return self._subjects(db)

    def add_subject(self, name):
        name = _subject_name(name)
        with self._session() as db:
            subjects = self._subjects(db)
            if all(existing.casefold() != name.casefold() for existing in subjects):
                subjects.append(name)
                db.execute("INSERT OR REPLACE INTO settings VALUES('subjects',?)",
                           (json.dumps(subjects, ensure_ascii=False),))
            return subjects

    def set_workspace(self, path):
        root = _absolute(path).resolve()
        with self._session() as db:
            if self._root(db) != root and db.execute("SELECT 1 FROM records UNION ALL SELECT 1 FROM pending LIMIT 1").fetchone():
                raise StoreError("已有登记，迁移工作目录请使用备份恢复。", 409)
            for category in KINDS.values():
                _safe(root / category).mkdir(parents=True, exist_ok=True)
            db.execute("INSERT OR REPLACE INTO settings VALUES('workspace', ?)", (str(root),))
        return str(root)

    def restore_workspace(self, new_root):
        root = _absolute(new_root).resolve()
        if not root.is_dir():
            raise StoreError("恢复工作目录不存在。")
        with self._session() as db:
            db.execute("DELETE FROM pending")
            for row in db.execute("SELECT * FROM records").fetchall():
                self._path(root, {**dict(row), "external": None})
            for category in KINDS.values():
                _safe(root / category).mkdir(exist_ok=True)
            db.execute("UPDATE records SET external=NULL")
            db.execute("INSERT OR REPLACE INTO settings VALUES('workspace', ?)", (str(root),))
        return str(root)

    def _required_root(self, db):
        root = self._root(db)
        if root is None:
            raise StoreError("请先在设置中选择本机工作目录。", 409)
        return root

    @staticmethod
    def _path(root, record):
        folder = record["folder"]
        if not folder or folder in {".", ".."} or re.search(r'[<>:"/\\|?*\x00-\x1f]', folder):
            raise StoreError("登记的目录名无效。", 409)
        if record["external"]:
            return _absolute(record["external"])
        return root / KINDS[_kind(record["kind"])] / folder

    @staticmethod
    def _row(db, record_id):
        row = db.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
        if row is None:
            raise StoreError("未找到这条记录。", 404)
        return row

    def preview(self, payload, record_id=None, allow_suffix=False):
        with self._session() as db:
            root = self._required_root(db)
            if record_id is not None:
                row = self._row(db, record_id)
                data = _edited_fields(row, payload, self._subjects(db))
                path = _edited_path(row, data, self._path(root, row))
            else:
                data = _fields(payload, subjects=self._subjects(db))
                base = _safe(root / KINDS[data["kind"]])
                name = self._available_name(db, data, base, True) if allow_suffix else _folder(data)
                path = base / name
            return {"folder_name": path.name, "path": str(path)}

    @staticmethod
    def _save_operation(db, token, operation):
        db.execute("INSERT INTO pending VALUES(?,?)", (token, json.dumps(operation, ensure_ascii=False)))
        db.commit()

    @staticmethod
    def _save_project_details(db, record_id, data):
        # Old pending directory operations contain no contact details. An omitted
        # field must retain the value already migrated or previously saved.
        fields = [key for key in _detail_fields(data["kind"]) if key in data]
        if fields:
            assignments = ", ".join(f"{key}=?" for key in fields)
            db.execute(f"UPDATE records SET {assignments} WHERE id=?",
                       (*(data[key] for key in fields), record_id))

    def _finish(self, db, token, op, perform):
        src, dst = Path(op["src"]), Path(op["dst"])
        _safe(src.parent)
        _safe(dst.parent)
        def owned(path):
            try:
                return _identity(path) == op["identity"]
            except (FileNotFoundError, StoreError):
                return False

        if not owned(dst):
            if not perform:
                return None
            if os.path.lexists(dst):
                raise StoreError(f"目标目录已存在：{dst}", 409)
            if not owned(src):
                raise StoreError(f"原目录已移动或不可用：{src}", 409)
            _rename(src, dst)
        # Pre-upgrade journals retain the destination they recorded on disk.
        data = {"contract_number": "", **op["data"]}
        if "subject" not in data:
            data["subject"] = "" if op["id"] is None else self._row(db, op["id"])["subject"]
        values = [*(data[f] for f in FIELDS), data.get("progress", ""), data.get("priority", "")]
        if op["id"] is None:
            # Old schemas use INTEGER PRIMARY KEY; choose an id that stale tabs have never used.
            record_id = db.execute("""SELECT COALESCE(MAX(id),0)+1 FROM
                (SELECT MAX(id) AS id FROM records UNION ALL SELECT MAX(id) FROM deleted_records)""").fetchone()[0]
            db.execute("""
                INSERT INTO records(id,kind,date,contract_type,company,title,amount,sales,contract_number,subject,
                                    progress,priority,folder,external,request_key,initial)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (record_id, *values, op["folder"], op["external"], token[2:], op["initial"]))
        else:
            record_id = op["id"]
            db.execute("""UPDATE records SET kind=?,date=?,contract_type=?,company=?,title=?,amount=?,sales=?,contract_number=?,subject=?,progress=?,priority=?,
                folder=?,external=?,available=1,issue=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                       (*values, op["folder"], op["external"], record_id))
        self._save_project_details(db, record_id, data)
        db.execute("DELETE FROM pending WHERE token=?", (token,))
        db.commit()
        return record_id

    def _settle(self, db):
        # A process may have stopped after renaming but before committing its index.
        for entry in db.execute("SELECT token,details FROM pending").fetchall():
            op = json.loads(entry["details"])
            try:
                self._finish(db, entry["token"], op, False)
            except (OSError, StoreError):
                continue  # An offline volume can be reconciled when it returns.

    def _reserved(self, db, kind, name, skip_id=None):
        # Registered folders must also remain distinguishable on case-insensitive volumes.
        registered = db.execute("SELECT folder FROM records WHERE kind=? AND id IS NOT ?", (kind, skip_id))
        return any(row[0].casefold() == name.casefold() for row in registered) or any(
            op["data"]["kind"] == kind and op["folder"].casefold() == name.casefold() and (skip_id is None or op["id"] != skip_id)
            for op in (json.loads(row[0]) for row in db.execute("SELECT details FROM pending")))

    def _available_name(self, db, data, base, allow_suffix):
        original = name = _folder(data)
        index = 1
        while os.path.lexists(base / name) or self._reserved(db, data["kind"], name):
            if not allow_suffix:
                raise StoreError(f"目录名称已存在，可选择添加序号：{base / name}", 409)
            index += 1
            name = f"{original}（{index}）"
        return name

    def create(self, payload, request_id, allow_suffix=False):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
            raise StoreError("缺少有效的建档请求编号。")
        token = "c:" + request_id
        with self._session() as db:
            data = _fields(payload, subjects=self._subjects(db), require_number=False)
            # Exact replay of pre-upgrade requests uses the original fingerprint format.
            fingerprint = {k: v for k, v in data.items() if v or k not in (*PROJECT_DETAILS, "contract_number", "subject")}
            initial = json.dumps(fingerprint, ensure_ascii=False, sort_keys=True)
            if db.execute("SELECT 1 FROM deleted_records WHERE request_key=?", (request_id,)).fetchone():
                raise StoreError("这次建档请求对应的记录已删除。", 410)
            self._settle(db)
            root = self._required_root(db)
            existing = db.execute("SELECT * FROM records WHERE request_key=?", (request_id,)).fetchone()
            if existing:
                if existing["initial"] != initial:
                    raise StoreError("此请求编号已用于另一份登记。", 409)
                return self._view(db, existing, root)
            pending = db.execute("SELECT details FROM pending WHERE token=?", (token,)).fetchone()
            if pending:
                op = json.loads(pending[0])
                if op["initial"] != initial:
                    raise StoreError("此请求编号已用于另一份登记。", 409)
                if allow_suffix and os.path.lexists(op["dst"]):
                    base = _safe(root / KINDS[data["kind"]])
                    name = self._available_name(db, data, base, True)
                    op.update(folder=name, dst=str(base / name))
                    db.execute("UPDATE pending SET details=? WHERE token=?", (json.dumps(op), token))
                    db.commit()
            else:
                if not data["contract_number"]:
                    raise StoreError("请填写项目编号。" if data["kind"] in MATTER_KINDS else "请填写合同编号。")
                base = _safe(root / KINDS[data["kind"]])
                if data["kind"] in MATTER_KINDS:
                    # Older workspaces only contain the original two category directories.
                    base.mkdir(exist_ok=True)
                name = self._available_name(db, data, base, allow_suffix)
                staging = Path(tempfile.mkdtemp(prefix=".workboard-", dir=base))
                op = dict(id=None, src=str(staging), dst=str(base / name), folder=name, external=None,
                          identity=_identity(staging), data=data, initial=initial)
                try:
                    self._save_operation(db, token, op)
                except Exception:
                    staging.rmdir()
                    raise
            rid = self._finish(db, token, op, True)
            return self._view(db, self._row(db, rid), root)

    def update(self, record_id, payload):
        with self._session() as db:
            self._settle(db)
            root = self._required_root(db)
            row = self._row(db, record_id)
            data = _edited_fields(row, payload, self._subjects(db))
            src = self._path(root, row)
            target = _edited_path(row, data, src)
            token = "u:" + str(row["id"])
            # If the old directory still owns its recorded identity, an unexecuted
            # rename can be safely replaced by this newly confirmed edit.
            pending = db.execute("SELECT details FROM pending WHERE token=?", (token,)).fetchone()
            if pending:
                previous = json.loads(pending[0])
                if _identity(_safe(src)) != previous["identity"]:
                    raise StoreError("此前更名尚未完成，请先核对或重新定位目录。", 409)
                db.execute("DELETE FROM pending WHERE token=?", (token,))
            if target == src:
                db.execute("""UPDATE records SET date=?,contract_type=?,company=?,title=?,amount=?,sales=?,contract_number=?,subject=?,progress=?,priority=?,
                              updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                           (data["date"], data["contract_type"], data["company"], data["title"],
                            data["amount"], data["sales"], data["contract_number"], data["subject"],
                            data.get("progress", ""), data.get("priority", ""), row["id"]))
                self._save_project_details(db, row["id"], data)
            else:
                dst = _safe(target)
                if os.path.lexists(dst) or self._reserved(db, data["kind"], dst.name, row["id"]):
                    raise StoreError(f"目标目录已存在：{dst}", 409)
                op = dict(id=row["id"], src=str(src), dst=str(dst), folder=dst.name,
                          external=str(dst) if row["external"] else None, identity=_identity(_safe(src)), data=data)
                self._save_operation(db, token, op)
                self._finish(db, token, op, True)
            return self._view(db, self._row(db, record_id), root)

    def delete(self, record_id):
        # Forget the register entry only. Its folder may be offline or in mid-rename.
        with self._session() as db:
            deleted = db.execute("SELECT id FROM deleted_records WHERE id=?", (record_id,)).fetchone()
            if deleted:
                return {"deleted": True, "id": deleted["id"]}
            row = self._row(db, record_id)
            db.execute("INSERT INTO deleted_records(id,request_key) VALUES(?,?)", (row["id"], row["request_key"]))
            db.execute("DELETE FROM pending WHERE token IN (?,?)", ("u:" + str(row["id"]), "c:" + row["request_key"]))
            db.execute("DELETE FROM files WHERE record_id=?", (row["id"],))
            db.execute("DELETE FROM records WHERE id=?", (row["id"],))
            return {"deleted": True, "id": row["id"]}

    def _scan(self, db, row, root):
        path = self._path(root, row)
        try:
            found = _walk(path)
        except (OSError, StoreError, RuntimeError) as error:
            db.execute("UPDATE records SET available=0,issue=? WHERE id=?", (str(error), row["id"]))
            return str(error)
        db.execute("UPDATE records SET available=1,issue=NULL WHERE id=?", (row["id"],))
        db.execute("UPDATE files SET available=0 WHERE record_id=?", (row["id"],))
        db.executemany("""INSERT INTO files(record_id, relative_path,name,size,mtime_ns,available) VALUES(?,?,?,?,?,1)
            ON CONFLICT(record_id,relative_path) DO UPDATE SET name=excluded.name,size=excluded.size,
            mtime_ns=excluded.mtime_ns,available=1""", ((row["id"], *item) for item in found))
        return None

    def _view(self, db, row, root, *, include_events=True):
        path = self._path(root, row)
        files = db.execute("""SELECT id,name,relative_path,size,available FROM files
                            WHERE record_id=? ORDER BY relative_path""", (row["id"],)).fetchall()
        available = bool(row["available"])
        try:
            available = available and _safe(path).is_dir()
        except (OSError, StoreError, RuntimeError):
            available = False
        view = {**{f: row[f] for f in FIELDS}, "amount": _display_money(row["amount"]), "id": row["id"],
                "folder_name": path.name, "path": str(path), "available": available, "issue": row["issue"],
                "files": [{**dict(f), "available": bool(f["available"] and available)} for f in files],
                "file_count": sum(bool(f["available"]) for f in files), "matched_files": []}
        if row["kind"] in MATTER_KINDS:
            view.update({f: row[f] for f in _detail_fields(row["kind"])})
            columns = ", ".join(("id", *EVENT_FIELDS)) if include_events else "payment"
            events = db.execute(f"""SELECT {columns} FROM matter_events WHERE record_id=?
                                ORDER BY event_date DESC,id DESC""", (row["id"],))
            total = 0
            timeline = []
            for event in events:
                total += event["payment"] or 0
                if include_events:
                    entry = {**dict(event), "payment": _display_money(event["payment"])}
                    if row["kind"] != "collection" or entry["promise_date"] is None:
                        del entry["promise_date"]
                    timeline.append(entry)
            view.update(progress=row["progress"], priority=row["priority"], recovered_amount=_display_money(total))
            if include_events:
                view["timeline"] = timeline
            else:
                latest = db.execute("""SELECT event_date,note FROM matter_events
                    WHERE record_id=? AND trim(note,char(9,10,11,12,13,32,160,12288))!=''
                    ORDER BY event_date DESC,id DESC LIMIT 1""", (row["id"],)).fetchone()
                view["latest_communication"] = dict(latest) if latest is not None else None
        return view

    def _matter(self, db, record_id):
        self._settle(db)
        row = self._row(db, record_id)
        if row["kind"] not in MATTER_KINDS:
            raise StoreError("请选择法务催款或诉讼仲裁项目。")
        return row

    def add_event(self, record_id, payload, request_id):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
            raise StoreError("缺少有效的跟进记录请求编号。")
        with self._session() as db:
            row = self._matter(db, record_id)
            args = (row["id"], request_id)
            if db.execute("SELECT 1 FROM deleted_matter_events WHERE record_id=? AND request_key=?", args).fetchone():
                raise StoreError("该请求对应的跟进记录已删除。", 410)
            existing = db.execute("SELECT * FROM matter_events WHERE record_id=? AND request_key=?", args).fetchone()
            event_fields = dict(payload)
            add_to_todos = event_fields.pop("add_to_todos", False)
            if type(add_to_todos) is not bool:
                raise StoreError("请选择是否同步至待办。")
            if add_to_todos and (row["kind"] != "collection" or not event_fields.get("promise_date")):
                raise StoreError("同步至待办需要填写法务催款项目的客户承诺日期。")
            data = _event_fields(row["kind"], event_fields, allow_empty=existing is not None)
            # An absent promise keeps the fingerprint used by older clients.
            request = {k: v for k, v in data.items() if k != "promise_date" or v is not None}
            if add_to_todos:
                request["add_to_todos"] = True
            fingerprint = _request_hash(request)
            if existing:
                # The old fingerprint also covered contact details. Replay using the
                # archived values (or their original defaults), without rewriting them.
                historical = {k: existing[k] for k in PROJECT_DETAILS}
                if existing["initial_hash"] not in (fingerprint, _request_hash({**request, **historical}),
                                                    _request_hash({**request, **LEGACY_EVENT_DEFAULTS})):
                    raise StoreError("此请求编号已用于不同的跟进记录。", 409)
            else:
                event_id = _insert_event(db, row["id"], request_id, fingerprint, data)
                if add_to_todos:
                    from .todos import create_promise_todo
                    create_promise_todo(db, row["id"], event_id, data)
            return self._view(db, row, self._required_root(db))

    def update_event(self, record_id, event_id, payload):
        with self._session() as db:
            row = self._matter(db, record_id)
            args = (row["id"], event_id)
            existing = db.execute("SELECT * FROM matter_events WHERE record_id=? AND id=?", args).fetchone()
            if existing is None:
                raise StoreError("此项目中未找到这条跟进记录。", 404)
            previous = {f: existing[f] for f in EVENT_FIELDS}
            previous["payment"] = _display_money(existing["payment"])
            empty_legacy = not previous["note"] and previous["payment"] is None and not previous["promise_date"]
            data = _event_fields(row["kind"], {**previous, **payload}, allow_empty=empty_legacy)
            changes = ", ".join(f"{field}=?" for field in EVENT_FIELDS)
            db.execute(f"UPDATE matter_events SET {changes} WHERE record_id=? AND id=?",
                       (*(data[f] for f in EVENT_FIELDS), *args))
            db.execute("UPDATE records SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
            return self._view(db, row, self._required_root(db))

    def delete_event(self, record_id, event_id):
        with self._session() as db:
            row = self._matter(db, record_id)
            args = (row["id"], event_id)
            deleted = db.execute("SELECT 1 FROM deleted_matter_events WHERE record_id=? AND id=?", args).fetchone()
            if not deleted:
                found = db.execute("""INSERT INTO deleted_matter_events(id,record_id,request_key)
                    SELECT id,record_id,request_key FROM matter_events WHERE record_id=? AND id=?""", args)
                if not found.rowcount:
                    raise StoreError("此项目中未找到这条跟进记录。", 404)
                db.execute("DELETE FROM matter_events WHERE record_id=? AND id=?", args)
                db.execute("UPDATE records SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
            return self._view(db, row, self._required_root(db))

    def get(self, record_id, refresh=True):
        with self._session() as db:
            self._settle(db)
            root = self._required_root(db)
            row = self._row(db, record_id)
            if refresh:
                self._scan(db, row, root)
            return self._view(db, self._row(db, record_id), root)

    def refresh(self, kind):
        with self._session() as db:
            self._settle(db)
            rows = db.execute("SELECT * FROM records WHERE kind=?", (_kind(kind),)).fetchall()
            issues = []
            for row in rows:
                issue = self._scan(db, row, self._required_root(db))
                if issue:
                    issues.append(issue)
            return {"count": len(rows), "errors": issues}

    def list(self, kind, filters):
        params = [_kind(kind)]
        where = ["kind=?"]
        for field, column, op, validate in (("date_from", "date", ">=", _date), ("date_to", "date", "<=", _date),
                                           ("amount_min", "amount", ">=", _money), ("amount_max", "amount", "<=", _money)):
            if filters.get(field) not in (None, ""):
                where.append(f"{column}{op}?")
                params.append(validate(filters[field]))
        if str(filters.get("no_amount", "")).lower() in {"1", "true", "yes", "on"}:
            where.append("amount IS NULL")
        if filters.get("subject"):
            where.append("subject=?")
            params.append(filters["subject"])
        if str(filters.get("no_subject", "")).lower() in {"1", "true", "yes", "on"}:
            where.append("subject=''")
        if filters.get("contract_type"):
            where.append("contract_type=?")
            params.append(filters["contract_type"])
        if kind in MATTER_KINDS:
            for field in ("progress", "priority"):
                if filters.get(field) not in ("", None):
                    where.append(f"{field}=?")
                    params.append(str(filters[field]))
        query = str(filters.get("q") or "").strip().casefold()
        with self._session() as db:
            self._settle(db)
            rows = db.execute("SELECT * FROM records WHERE " + " AND ".join(where) + " ORDER BY date DESC,id DESC", params)
            result = []
            for row in rows:
                if any(str(filters.get(f) or "").strip().casefold() not in row[f].casefold() for f in ("company","sales")):
                    continue
                item = self._view(db, row, self._required_root(db), include_events=False)
                files = item.pop("files")
                if query:
                    item["matched_files"] = [f["relative_path"] for f in files if query in f["name"].casefold()]
                    if not item["matched_files"] and all(query not in row[f].casefold() for f in ("contract_number","title","company","sales","subject")):
                        continue
                result.append(item)
            return result

    def relocate(self, record_id, path):
        with self._session() as db:
            target = _absolute(path).resolve(strict=True)
            if not target.is_dir():
                raise StoreError(f"请选择可读取的项目目录：{target}")
            self._settle(db)
            root = self._required_root(db)
            row = self._row(db, record_id)
            if any(target == p or target in p.parents for p in (self.db_path, root, *(root / c for c in KINDS.values()))):
                raise StoreError("请选择单个项目的目录。")
            for other in db.execute("SELECT * FROM records WHERE id!=?", (record_id,)):
                other_path = self._path(root, other)
                if other_path == target or other_path in target.parents or target in other_path.parents:
                    raise StoreError("该目录已关联其他记录或与其重叠。", 409)
            try:
                _walk(target)
            except OSError as error:
                raise StoreError(f"无法读取所选目录：{error}", 409) from error
            external = None if target == root / KINDS[row["kind"]] / row["folder"] else str(target)
            db.execute("DELETE FROM pending WHERE token=?", ("u:" + str(row["id"]),))
            db.execute("UPDATE records SET external=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (external, record_id))
            row = self._row(db, record_id)
            self._scan(db, row, root)
            return self._view(db, self._row(db, record_id), root)

    def open_path(self, record_id, file_id=None):
        with self._session() as db:
            self._settle(db)
            row = self._row(db, record_id)
            base = _safe(self._path(self._required_root(db), row))
            path = base
            if file_id is not None:
                file = db.execute("SELECT relative_path FROM files WHERE id=? AND record_id=?", (file_id, record_id)).fetchone()
                if file is None:
                    raise StoreError("此记录中没有该文件。", 404)
                path = _safe(base / file[0])
                if base not in path.parents:
                    raise StoreError(f"文件已超出登记目录：{path}", 409)
            if not (path.is_dir() if file_id is None else path.is_file()):
                raise StoreError(f"路径不可用，文件或目录可能已移动：{path}", 404)
            return path

    @contextlib.contextmanager
    def backup_snapshot(self, snapshot_path):
        with self._session() as db:
            self._settle(db)
            entries = []
            rows = db.execute("SELECT * FROM records ORDER BY id").fetchall()
            # Standalone todos can be registered before a workspace is selected.
            root = self._required_root(db) if rows else None
            for row in rows:
                issue = self._scan(db, row, root)
                if issue:
                    raise StoreError(f"目录未能完整备份：{issue}", 409)
                entries.append((f'{KINDS[row["kind"]]}/{row["folder"]}', self._path(root, row)))
            db.commit()
            with contextlib.closing(sqlite3.connect(snapshot_path)) as destination:
                db.backup(destination)
                with destination:
                    destination.execute("DELETE FROM pending")
            yield entries
            # External editors are independent of our lock. The file packer's own
            # before/after check starts later, so bridge that window to the SQLite snapshot.
            for row, (_, path) in zip(rows, entries):
                indexed = db.execute("""SELECT relative_path,name,size,mtime_ns FROM files
                    WHERE record_id=? AND available=1""", (row["id"],))
                try:
                    consistent = set(map(tuple, indexed)) == set(_walk(path))
                except (OSError, StoreError) as error:
                    raise SnapshotChanged(f"备份期间项目目录无法读取：{path}", 409) from error
                if not consistent:
                    raise SnapshotChanged(f"备份期间项目文件已更改：{path}", 409)
