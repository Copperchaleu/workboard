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
from typing import Literal, get_args
import unicodedata

Priority = Literal["优先级1", "优先级2", "优先级3", "优先级4"]
PRIORITIES = get_args(Priority)

MATTER_KINDS = {"collection": "法务催款", "litigation": "诉讼仲裁"}
KINDS = {"contract": "合同审核", "archive": "档案库", **MATTER_KINDS}
LEDGER_RECORDS_ONLY = "records.id NOT IN (SELECT record_id FROM project_file_roots)"
_PREVIOUS_NAVIGATION = ("todos", *KINDS)
_ACCOUNT_NAVIGATION = (*_PREVIOUS_NAVIGATION, "accounts")
_PROJECT_NAVIGATION = ("todos", "projects", *KINDS, "accounts")
DEFAULT_NAVIGATION = (*_PROJECT_NAVIGATION, "registry")
REGISTRY_DIRECTORY = "工商管理"
TYPES = ("采购合同", "销售合同", "其他合同")
FIELDS = ("kind", "date", "contract_type", "company", "title", "amount", "sales", "contract_number", "subject")
RECORD_PROJECT_FIELDS = {"title": "title", "subject": "subject", "company": "company",
                         "amount": "contract_amount", "sales": "owner_name"}
CONTACT_FIELDS = ("sales_name", "sales_contact", "client_name", "client_contact")
INSTITUTION_FIELDS = ("court_name", "court_contact_name", "court_contact")
PROJECT_CONTACT_FIELDS = ("owner_name", "owner_contact", "counterparty_contact_name", "counterparty_contact", *INSTITUTION_FIELDS)
LITIGATION_FIELDS = (*INSTITUTION_FIELDS, "hearing_date")
PROJECT_DETAILS = CONTACT_FIELDS + LITIGATION_FIELDS
EVENT_FIELDS = ("event_date", "note", "payment", "promise_date", "category", "appointment_date")
LEGACY_EVENT_DEFAULTS = {field: None if field == "hearing_date" else "" for field in PROJECT_DETAILS}
CONTRACT_VERSIONS_DIR = ".workboard-contract-versions"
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


def _valid_navigation_order(value, keys=DEFAULT_NAVIGATION):
    return isinstance(value, list) and len(value) == len(keys) and all(key in value for key in keys)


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


def _contract_type_name(value):
    if not isinstance(value, str) or not value.strip():
        raise StoreError("请选择或输入合同类型。")
    name = unicodedata.normalize("NFC", value.strip())
    if len(name) > 80 or re.search(r"[\x00-\x1f\x7f-\x9f]", name):
        raise StoreError("合同类型须为 1 至 80 个字符，且不能包含控制字符。")
    return name


def _require_review_subject(payload, data):
    if data["kind"] != "contract" or data["subject"]:
        return
    # Preserve the complete payload accepted by clients that predate subjects.
    legacy = ("subject" not in payload and data["amount"] is not None and
              all(data[key] for key in ("contract_number", "company", "title", "sales")))
    if not legacy:
        raise StoreError("请选择所属主体。")


def _fields(payload, *, subjects, require_number=True, project_registration=False, require_project_title=True):
    kind = _kind(payload.get("kind"))
    date = payload.get("date", "" if project_registration else dt.date.today().isoformat())
    data = {"kind": kind, "date": "" if project_registration and date in (None, "") else _date(date)}
    number_label = "项目编号" if kind in MATTER_KINDS else "合同编号"
    number = payload.get("contract_number")
    if number is None:
        number = ""
    if not isinstance(number, str) or len(number) > 1024:
        raise StoreError(f"{number_label}须为文本且不超过 1024 个字符。")
    if not number.strip():
        if require_number and not project_registration and kind != "contract":
            raise StoreError(f"请填写{number_label}。")
        number = ""
    data["contract_number"] = number
    subject = payload.get("subject", "")
    if project_registration:
        if subject is None:
            subject = ""
        elif isinstance(subject, str):
            subject = subject.strip()
    data["subject"] = ""
    if subject != "":
        key = _subject_name(subject).casefold()
        data["subject"] = next((name for name in subjects if name.casefold() == key), "")
        if not data["subject"]:
            raise StoreError("请从主体设置中选择已配置的所属主体。")
    for name, label in (("company", "单位名称"), ("title", "项目名称"), ("sales", "对接人")):
        value = payload.get(name)
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > 1024:
            raise StoreError(f"{label}格式不正确或过长。")
        value = value.strip()
        if not value and not project_registration and kind != "contract" and name != "sales":
            raise StoreError(f"请填写{label}。")
        data[name] = value
    if project_registration and require_project_title and not data["title"]:
        raise StoreError("请填写项目名称。")
    contract_type = payload.get("contract_type")
    if project_registration and isinstance(contract_type, str):
        contract_type = contract_type.strip()
    data["contract_type"] = None
    if kind == "contract" and (not project_registration or contract_type not in (None, "")):
        data["contract_type"] = _contract_type_name(contract_type)
    amount = payload.get("amount")
    if kind == "contract" and isinstance(amount, str):
        amount = amount.strip()
    data["amount"] = _money(amount)
    if kind in MATTER_KINDS:
        progress = str(payload.get("progress") or "0")
        if not re.fullmatch(r"[0-9]{1,3}", progress) or int(progress) > 100:
            raise StoreError("完成进度须为 0 到 100 的整数百分比。")
        priority = payload.get("priority") or "优先级3"
        if priority not in PRIORITIES:
            raise StoreError("请选择优先级1至优先级4。")
        data.update(progress=str(int(progress)), priority=priority)
    if "parent_contract_id" in payload:
        parent = payload["parent_contract_id"]
        if parent is not None and (kind != "contract" or type(parent) is not int or not 0 < parent < 2**63):
            raise StoreError("请选择有效的主合同。")
        if kind == "contract":
            data["parent_contract_id"] = parent
    if "case_number" in payload:
        number = payload["case_number"]
        if number is not None and (not isinstance(number, str) or len(number) > 200):
            raise StoreError("案号须为文本且不超过 200 个字符。")
        number = (number or "").strip()
        if number and kind != "litigation":
            raise StoreError("案号只适用于诉讼仲裁记录。")
        if kind == "litigation":
            data["case_number"] = number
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


def _registration_project_changes(payload, data, fields, project_id):
    if not fields:
        return {}
    if project_id is None or data["kind"] not in ("contract", "archive"):
        raise StoreError("只有关联项目的合同或档案登记可以同步项目信息。", 422)
    if any(field not in RECORD_PROJECT_FIELDS or field not in payload for field in fields):
        raise StoreError("请填写需要同步的项目字段。", 422)
    if any(len(data[field]) > 200 for field in ("title", "company", "sales") if field in fields):
        raise StoreError("项目名称、对方单位和对接人须在 200 个字符以内。", 422)
    return {RECORD_PROJECT_FIELDS[field]: data[field] for field in fields}


def _folder_parts(data):
    parts = [data["date"], data["company"], data["title"]]
    if data["kind"] == "contract":
        parts = [data["date"].replace("-", ""), data["contract_type"], data["company"],
                 data["title"], _display_money(data["amount"]), data["sales"]]
    elif data["kind"] in MATTER_KINDS:
        parts = [data["company"], data["title"]]
    if data["contract_number"]:
        parts.insert(0, data["contract_number"])
    return [part for part in parts if part]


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


def _edited_fields(row, payload, subjects, *, project_registration):
    old = {f: row[f] for f in FIELDS}
    if row["kind"] in MATTER_KINDS:
        old.update(progress=row["progress"], priority=row["priority"])
    data = _fields({**old, "amount": _display_money(old["amount"]), **payload}, subjects=subjects,
                   require_number=bool(old["contract_number"]), project_registration=project_registration)
    if data["kind"] != row["kind"]:
        raise StoreError("不能改变记录所属页面。")
    if not project_registration and row["subject"] and not data["subject"]:
        raise StoreError("已有所属主体的记录请选择其他主体，不能清空。")
    return data


def _edited_path(row, data, old_path, *, project_registration):
    if not project_registration and not data["contract_number"] and not data["subject"]:
        return old_path
    if row["subject"] != data["subject"] and _folder_parts(row) == _folder_parts(data):
        # Keep suffixes such as （2） and historical names frozen on unnumbered records.
        # A relocated original still uses its registered portable name when renamed.
        basename = row["folder"]
        if row["subject"]:
            basename = basename.removeprefix(row["subject"] + "-")
        return old_path.with_name(_prefixed_folder(data["subject"], basename))
    name = _folder(data)
    if (project_registration or row["contract_number"] or row["subject"]) and _folder(row) == name:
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
    category = payload.get("category", "")
    if not isinstance(category, str) or len(category.strip()) > 100:
        raise StoreError("跟进类型须为不超过 100 个字符的文本。")
    appointment = payload.get("appointment_date")
    data = {"event_date": _date(payload.get("event_date")),
            "note": (note or "").strip(),
            "payment": _money(payload.get("payment"), "本次回款"),
            "promise_date": None if promise in (None, "") else _date(promise),
            "category": category.strip(),
            "appointment_date": None if appointment in (None, "") else _date(appointment)}
    if not allow_empty and data["payment"] is None and not any(data[field] for field in (
            "note", "promise_date", "category", "appointment_date")):
        raise StoreError("请填写跟进事项、类别、日期、回款或关联原件。")
    return data


def _request_hash(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _record_timeline_addition(db, source_table, source_id):
    # Each source table has independent IDs. Allocate one shared order on insertion.
    db.execute("""INSERT INTO project_timeline_order(source_table,source_id) VALUES(?,?)
        ON CONFLICT(source_table,source_id) DO UPDATE SET position=excluded.position""", (source_table, source_id))


def _link_project_record(db, record_id, project_id):
    linked = db.execute("""INSERT INTO project_record_links(record_id,project_id)
        SELECT ?,id FROM projects WHERE id=? ON CONFLICT(record_id) DO NOTHING""", (record_id, project_id))
    if linked.rowcount:
        _record_timeline_addition(db, "project_record_links", record_id)


def _insert_event(db, record_id, request_key, fingerprint, data):
    # The retained contact columns are NOT NULL in older releases.
    values = {**data, **LEGACY_EVENT_DEFAULTS}
    columns = ("record_id", "request_key", "initial_hash", *values)
    event = db.execute(f"INSERT INTO matter_events({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                       (record_id, request_key, fingerprint, *values.values()))
    _record_timeline_addition(db, "matter_events", event.lastrowid)
    db.execute("UPDATE records SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (record_id,))
    return event.lastrowid


def _event_file_ids(values):
    if not isinstance(values, list) or any(type(value) is not int or not 0 < value < 2**63 for value in values):
        raise StoreError("请选择有效的原件。")
    return list(dict.fromkeys(values))


def _link_event_files(db, record_id, event_id, file_ids):
    available = {row[0] for row in db.execute("""SELECT id FROM files WHERE record_id=? AND (available OR id IN (
        SELECT file_id FROM matter_event_files WHERE event_id=?))""", (record_id, event_id))}
    if not available.issuperset(file_ids):
        raise StoreError("请选择本台账文件清单中的可用原件。")
    db.execute("DELETE FROM matter_event_files WHERE event_id=?", (event_id,))
    db.executemany("INSERT INTO matter_event_files(event_id,file_id,position) VALUES(?,?,?)",
                   ((event_id, file_id, position) for position, file_id in enumerate(file_ids)))


def _event_files(db, event_ids):
    attachments = {}
    event_ids = list(event_ids)
    for start in range(0, len(event_ids), 500):
        batch = event_ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        for row in db.execute(f"""SELECT a.event_id,f.id,f.name,f.relative_path,f.size,(f.available AND r.available) AS available
            FROM matter_event_files AS a JOIN files AS f ON f.id=a.file_id JOIN records AS r ON r.id=f.record_id
            WHERE a.event_id IN ({placeholders}) ORDER BY a.event_id,a.position""", batch):
            file = dict(row)
            file["available"] = bool(file["available"])
            attachments.setdefault(file.pop("event_id"), []).append(file)
    return attachments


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


def _registry_originals(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registry_file_versions'").fetchone():
        return db.execute("SELECT relative_path,size FROM registry_file_versions").fetchall()
    return []


def _check_registry_originals(root, originals):
    base = root / REGISTRY_DIRECTORY
    for original, size in originals:
        parts = original.split("/")
        if parts[0] != REGISTRY_DIRECTORY or any(part in ("", ".", "..") or "\\" in part for part in parts):
            raise StoreError("工商档案中有无效的文件路径。", 409)
        path = _safe(root.joinpath(*parts))
        if base not in path.parents or not path.is_file():
            raise StoreError(f"工商档案原件不可用：{path}", 409)
        if path.stat().st_size != size:
            raise StoreError(f"工商档案原件大小与留档记录不一致：{path}", 409)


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
                    parent_contract_id INTEGER REFERENCES records(id) ON DELETE SET NULL,
                    case_number TEXT NOT NULL DEFAULT '',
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
                CREATE TABLE IF NOT EXISTS contract_types (type_key TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS contract_archives (
                    contract_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    archive_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    PRIMARY KEY(contract_id,archive_id), CHECK(contract_id != archive_id));
                CREATE INDEX IF NOT EXISTS contract_archives_archive ON contract_archives(archive_id);
                CREATE TABLE IF NOT EXISTS contract_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    number INTEGER NOT NULL, title TEXT NOT NULL, note TEXT NOT NULL, date TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('draft','approved','signed')),
                    snapshot_path TEXT, request_key TEXT NOT NULL, initial_hash TEXT NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0 CHECK(deleted IN (0,1)),
                    UNIQUE(record_id,number), UNIQUE(record_id,request_key));
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, company TEXT NOT NULL,
                    title TEXT NOT NULL, project_number TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
                    owner_name TEXT NOT NULL DEFAULT '', owner_contact TEXT NOT NULL DEFAULT '',
                    counterparty_contact_name TEXT NOT NULL DEFAULT '', counterparty_contact TEXT NOT NULL DEFAULT '',
                    court_name TEXT NOT NULL DEFAULT '', court_contact_name TEXT NOT NULL DEFAULT '',
                    court_contact TEXT NOT NULL DEFAULT '', priority TEXT NOT NULL DEFAULT '',
                    starred INTEGER NOT NULL DEFAULT 0 CHECK(starred IN (0,1)),
                    request_key TEXT NOT NULL UNIQUE, initial_hash TEXT NOT NULL, deleted_at TEXT, contract_amount INTEGER);
                CREATE TABLE IF NOT EXISTS project_record_links (
                    record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
                    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE);
                CREATE INDEX IF NOT EXISTS project_records_project ON project_record_links(project_id);
                CREATE TABLE IF NOT EXISTS project_timeline_order (
                    position INTEGER PRIMARY KEY AUTOINCREMENT, source_table TEXT NOT NULL,
                    source_id INTEGER NOT NULL, UNIQUE(source_table,source_id));
                CREATE TABLE IF NOT EXISTS project_file_roots (
                    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK(kind IN ('collection','litigation')),
                    record_id INTEGER NOT NULL UNIQUE REFERENCES records(id) ON DELETE CASCADE,
                    PRIMARY KEY(project_id,kind));
                CREATE TABLE IF NOT EXISTS matter_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    request_key TEXT NOT NULL, initial_hash TEXT NOT NULL, event_date TEXT NOT NULL, payment INTEGER, promise_date TEXT,
                    hearing_date TEXT, note TEXT NOT NULL, sales_name TEXT NOT NULL, sales_contact TEXT NOT NULL,
                    client_name TEXT NOT NULL, client_contact TEXT NOT NULL, court_name TEXT NOT NULL,
                    court_contact_name TEXT NOT NULL, court_contact TEXT NOT NULL, UNIQUE(record_id,request_key));
                CREATE INDEX IF NOT EXISTS matter_events_date ON matter_events(record_id,event_date DESC,id DESC);
                CREATE TABLE IF NOT EXISTS matter_event_files (
                    event_id INTEGER NOT NULL REFERENCES matter_events(id) ON DELETE CASCADE,
                    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL, PRIMARY KEY(event_id,file_id));
                CREATE INDEX IF NOT EXISTS matter_event_files_file ON matter_event_files(file_id);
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
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_collection_roots'").fetchone():
                db.execute("""INSERT INTO project_file_roots(project_id,kind,record_id)
                    SELECT project_id,'collection',record_id FROM project_collection_roots""")
                db.execute("DROP TABLE project_collection_roots")
            project_columns = {column["name"] for column in db.execute("PRAGMA table_info(projects)")}
            for field in PROJECT_CONTACT_FIELDS:
                if field not in project_columns:
                    db.execute(f"ALTER TABLE projects ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
            if "deleted_at" not in project_columns:
                db.execute("ALTER TABLE projects ADD COLUMN deleted_at TEXT")
            if "contract_amount" not in project_columns:
                db.execute("ALTER TABLE projects ADD COLUMN contract_amount INTEGER")
            if "starred" not in project_columns:
                db.execute("ALTER TABLE projects ADD COLUMN starred INTEGER NOT NULL DEFAULT 0 CHECK(starred IN (0,1))")
            event_columns = {column["name"] for column in db.execute("PRAGMA table_info(matter_events)")}
            for field, definition in (("promise_date", "TEXT"), ("category", "TEXT NOT NULL DEFAULT ''"),
                                      ("appointment_date", "TEXT"), ("stage_snapshot", "TEXT"),
                                      ("stage_project_id", "INTEGER REFERENCES projects(id) ON DELETE SET NULL")):
                if field not in event_columns:
                    db.execute(f"ALTER TABLE matter_events ADD COLUMN {field} {definition}")
            columns = {column["name"] for column in db.execute("PRAGMA table_info(records)")}
            for column in ("contract_number", "progress", "priority", "subject", "case_number"):
                if column not in columns:
                    db.execute(f"ALTER TABLE records ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if "priority" not in project_columns:
                db.execute("ALTER TABLE projects ADD COLUMN priority TEXT NOT NULL DEFAULT ''")
                choices = ",".join("?" for _ in PRIORITIES)
                # Lower numbers have higher priority. Only copy linked legacy values on upgrade.
                db.execute(f"""WITH inherited AS (
                    SELECT link.project_id, MIN(records.priority) AS priority
                    FROM project_record_links AS link JOIN records ON records.id=link.record_id
                    WHERE records.kind IN ('collection','litigation') AND records.priority IN ({choices})
                    GROUP BY link.project_id
                )
                UPDATE projects SET priority=(SELECT priority FROM inherited WHERE project_id=projects.id)
                WHERE deleted_at IS NULL AND id IN (SELECT project_id FROM inherited)""", PRIORITIES)
            if "parent_contract_id" not in columns:
                db.execute("ALTER TABLE records ADD COLUMN parent_contract_id INTEGER REFERENCES records(id) ON DELETE SET NULL")
            db.execute("CREATE INDEX IF NOT EXISTS records_parent_contract ON records(parent_contract_id)")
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
            if not set(INSTITUTION_FIELDS).issubset(project_columns):
                # Copy a single unambiguous set of details on upgrade. Keep all
                # original case information available as historical data.
                db.execute("""WITH details AS (
                    SELECT DISTINCT l.project_id,r.court_name,r.court_contact_name,r.court_contact
                    FROM project_record_links AS l JOIN records AS r ON r.id=l.record_id
                    WHERE r.kind='litigation' AND (r.court_name!='' OR r.court_contact_name!='' OR r.court_contact!='')
                ), unambiguous AS (
                    SELECT project_id,MIN(court_name) AS court_name,MIN(court_contact_name) AS court_contact_name,
                        MIN(court_contact) AS court_contact
                    FROM details GROUP BY project_id HAVING COUNT(*)=1
                        AND length(court_name)<=200 AND length(court_contact_name)<=200 AND length(court_contact)<=500
                )
                UPDATE projects SET (court_name,court_contact_name,court_contact)=(
                    SELECT u.court_name,u.court_contact_name,u.court_contact FROM unambiguous AS u WHERE u.project_id=projects.id)
                WHERE deleted_at IS NULL AND court_name='' AND court_contact_name='' AND court_contact=''
                    AND id IN (SELECT project_id FROM unambiguous)""")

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

    def navigation_order(self):
        with self._session() as db:
            row = db.execute("SELECT value FROM settings WHERE key='navigation_order'").fetchone()
        if row:
            try:
                order = json.loads(row[0])
            except (TypeError, ValueError, RecursionError):
                order = None
            if _valid_navigation_order(order):
                return order
            if any(_valid_navigation_order(order, keys) for keys in (
                    _PROJECT_NAVIGATION, _ACCOUNT_NAVIGATION, _PREVIOUS_NAVIGATION)):
                return [*order, *(key for key in DEFAULT_NAVIGATION if key not in order)]
        return list(DEFAULT_NAVIGATION)

    def set_navigation_order(self, order):
        if not _valid_navigation_order(order):
            raise StoreError("请保留全部导航入口，每个入口只能出现一次。", 422)
        with self._session() as db:
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('navigation_order',?)",
                       (json.dumps(order),))
        return order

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
            if self._root(db) != root:
                occupied = db.execute("SELECT 1 FROM records UNION ALL SELECT 1 FROM pending LIMIT 1").fetchone()
                if occupied or _registry_originals(db):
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
            _check_registry_originals(root, _registry_originals(db))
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
    def _row(db, record_id, *, file_access=False):
        # Project file storage participates in indexing and backups without a ledger entry.
        scope = LEDGER_RECORDS_ONLY
        if file_access:
            scope = """NOT EXISTS (SELECT 1 FROM project_file_roots AS c
                JOIN projects AS p ON p.id=c.project_id WHERE c.record_id=records.id AND p.deleted_at IS NOT NULL)"""
        row = db.execute(f"SELECT * FROM records WHERE id=? AND {scope}", (record_id,)).fetchone()
        if row is None:
            raise StoreError("未找到这条记录。", 404)
        return row

    def contract_types(self):
        with self._session() as db:
            return [*TYPES, *(row[0] for row in db.execute("SELECT name FROM contract_types ORDER BY rowid"))]

    @staticmethod
    def _use_saved_contract_type(db, data):
        name = data["contract_type"]
        if data["kind"] == "contract" and name and name not in TYPES:
            saved = db.execute("SELECT name FROM contract_types WHERE type_key=?", (name.casefold(),)).fetchone()
            if saved is not None:
                data["contract_type"] = saved["name"]

    @staticmethod
    def _remember_contract_type(db, data):
        name = data["contract_type"]
        if data["kind"] == "contract" and name and name not in TYPES:
            db.execute("INSERT OR IGNORE INTO contract_types(type_key,name) VALUES(?,?)", (name.casefold(), name))

    def _require_record_kind(self, db, record_id, kind):
        if self._row(db, record_id)["kind"] != kind:
            raise StoreError(f"请选择{KINDS[kind]}中的记录。")

    @staticmethod
    def _project_row(db, project_id):
        row = db.execute("SELECT * FROM projects WHERE id=? AND deleted_at IS NULL", (project_id,)).fetchone()
        if row is None:
            raise StoreError("项目管理中的项目不存在。", 404)
        return row

    @staticmethod
    def _record_project(db, record_id):
        row = db.execute("SELECT project_id FROM project_record_links WHERE record_id=?", (record_id,)).fetchone()
        return row["project_id"] if row is not None else None

    def _uses_project_registration(self, db, row):
        if self._record_project(db, row["id"]) is not None:
            return True
        try:
            original = json.loads(row["initial"])
        except (TypeError, ValueError):
            return False
        return isinstance(original, dict) and bool(original.get("project_id") or original.get("source_contract_id"))

    def _archive_project(self, db, source_contract_id, project_id):
        if source_contract_id is None:
            return project_id
        self._require_record_kind(db, source_contract_id, "contract")
        inherited = self._record_project(db, source_contract_id)
        if inherited is not None and project_id not in (None, inherited):
            raise StoreError("合同和档案须归属同一项目。", 409)
        return inherited if inherited is not None else project_id

    @staticmethod
    def _check_archive_projects(db, project_id, *, contract_id=None, archive_id=None):
        conflict = db.execute("""WITH related_archives(id) AS (
            SELECT archive_id FROM contract_archives WHERE contract_id=:contract_id
            UNION ALL SELECT :archive_id WHERE :archive_id IS NOT NULL
        ), related_records(id) AS (
            SELECT id FROM related_archives
            UNION SELECT a.contract_id FROM contract_archives AS a JOIN related_archives AS r ON r.id=a.archive_id
        ) SELECT 1 FROM project_record_links AS l JOIN related_records AS r ON r.id=l.record_id
            WHERE l.project_id!=:project_id LIMIT 1""", {"project_id": project_id, "contract_id": contract_id,
                                                        "archive_id": archive_id}).fetchone()
        if conflict:
            raise StoreError("合同和档案须归属同一项目。请先处理原项目关联。", 409)

    def _validate_parent_contract(self, db, parent_contract_id, project_id=None, *, record_id=None):
        if parent_contract_id is None:
            return
        if record_id is not None:
            project_id = self._record_project(db, record_id)
        self._require_record_kind(db, parent_contract_id, "contract")
        if project_id is None or self._record_project(db, parent_contract_id) != project_id:
            raise StoreError("补充协议与主合同须归属同一项目。", 409)
        if record_id is not None and db.execute("""WITH RECURSIVE ancestry(id) AS (
                SELECT ? UNION SELECT r.parent_contract_id FROM records AS r JOIN ancestry ON r.id=ancestry.id
                WHERE r.parent_contract_id IS NOT NULL
            ) SELECT 1 FROM ancestry WHERE id=?""", (parent_contract_id, record_id)).fetchone():
            raise StoreError("主合同不能指向当前合同或形成循环关联。", 409)

    def linked_archives(self, contract_id):
        with self._session() as db:
            self._settle(db)
            self._require_record_kind(db, contract_id, "contract")
            return [dict(row) for row in db.execute("""
                SELECT r.id, r.title, r.subject, r.company, r.contract_number, r.date
                FROM contract_archives AS a JOIN records AS r ON r.id=a.archive_id
                WHERE a.contract_id=? ORDER BY r.date DESC,r.id DESC
                """, (contract_id,))]

    def set_archive_link(self, contract_id, archive_id, linked):
        with self._session() as db:
            self._settle(db)
            self._require_record_kind(db, contract_id, "contract")
            self._require_record_kind(db, archive_id, "archive")
            if linked:
                archive_project = self._record_project(db, archive_id)
                project_id = self._archive_project(db, contract_id, archive_project)
                if project_id is not None:
                    self._check_archive_projects(db, project_id, contract_id=contract_id, archive_id=archive_id)
                if project_id is not None and archive_project is None:
                    self._project_row(db, project_id)
                    _link_project_record(db, archive_id, project_id)
                db.execute("INSERT OR IGNORE INTO contract_archives(contract_id,archive_id) VALUES(?,?)",
                           (contract_id, archive_id))
            else:
                db.execute("DELETE FROM contract_archives WHERE contract_id=? AND archive_id=?", (contract_id, archive_id))
            return {"linked": linked}

    def preview(self, payload, record_id=None, allow_suffix=False, *, project_id=None, source_contract_id=None,
                draft_project=False):
        with self._session() as db:
            root = self._required_root(db)
            if record_id is not None:
                row = self._row(db, record_id)
                project_registration = self._uses_project_registration(db, row)
                data = _edited_fields(row, payload, self._subjects(db), project_registration=project_registration)
                self._validate_parent_contract(db, data.get("parent_contract_id"), record_id=record_id)
                self._use_saved_contract_type(db, data)
                path = _edited_path(row, data, self._path(root, row), project_registration=project_registration)
            else:
                if source_contract_id is not None and payload.get("kind") != "archive":
                    raise StoreError("只有档案库记录可从合同审核建档。")
                project_id = self._archive_project(db, source_contract_id, project_id)
                if project_id is not None:
                    self._project_row(db, project_id)
                project_registration = draft_project or project_id is not None
                data = _fields(payload, subjects=self._subjects(db), project_registration=project_registration)
                self._validate_parent_contract(db, data.get("parent_contract_id"), project_id)
                if not project_registration:
                    _require_review_subject(payload, data)
                self._use_saved_contract_type(db, data)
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
        fields = [key for key in (*_detail_fields(data["kind"]), "case_number") if key in data]
        if fields:
            assignments = ", ".join(f"{key}=?" for key in fields)
            db.execute(f"UPDATE records SET {assignments} WHERE id=?",
                       (*(data[key] for key in fields), record_id))
        if "parent_contract_id" in data:
            # A pending disk rename may outlive either contract's project link.
            db.execute("""UPDATE records SET parent_contract_id=(
                SELECT p.record_id FROM project_record_links AS p
                JOIN project_record_links AS c ON c.project_id=p.project_id
                WHERE p.record_id=? AND c.record_id=?)
                WHERE id=?""", (data["parent_contract_id"], record_id, record_id))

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
            file_project_id = op.get("file_project_id", op.get("collection_project_id"))
            # SQLite BLOB keys avoid collisions with normal creation requests.
            request_key = token.encode("ascii") if file_project_id is not None else token[2:]
            db.execute("""
                INSERT INTO records(id,kind,date,contract_type,company,title,amount,sales,contract_number,subject,
                                    progress,priority,folder,external,request_key,initial)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (record_id, *values, op["folder"], op["external"], request_key, op["initial"]))
            if file_project_id is not None:
                db.execute("INSERT INTO project_file_roots(project_id,kind,record_id) VALUES(?,?,?)",
                           (file_project_id, data["kind"], record_id))
            if (source := op.get("source_contract_id")) is not None:
                # If the contract was removed after the folder rename, recover the archive anyway.
                db.execute("""INSERT INTO contract_archives(contract_id,archive_id)
                              SELECT id,? FROM records WHERE id=? AND kind='contract'""", (record_id, source))
            if (project_id := op.get("project_id")) is not None:
                _link_project_record(db, record_id, project_id)
                if changes := op.get("project_changes"):
                    columns = [field for field in RECORD_PROJECT_FIELDS.values() if field in changes]
                    assignments = ", ".join(f"{field}=?" for field in columns)
                    db.execute(f"UPDATE projects SET {assignments} WHERE id=? AND deleted_at IS NULL",
                               (*(changes[field] for field in columns), project_id))
                if (legacy_milestone := op.get("milestone_id")) is not None:
                    # An older journal and its original database retain the former relationship.
                    db.execute("""UPDATE project_record_links SET milestone_id=(
                        SELECT id FROM project_milestones WHERE id=? AND project_id=?) WHERE record_id=?""",
                        (legacy_milestone, project_id, record_id))
        else:
            record_id = op["id"]
            db.execute("""UPDATE records SET kind=?,date=?,contract_type=?,company=?,title=?,amount=?,sales=?,contract_number=?,subject=?,progress=?,priority=?,
                folder=?,external=?,available=1,issue=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                       (*values, op["folder"], op["external"], record_id))
        self._save_project_details(db, record_id, data)
        self._remember_contract_type(db, data)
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

    def _stage_create(self, db, root, token, data, initial, allow_suffix, **metadata):
        base = _safe(root / KINDS[data["kind"]])
        if data["kind"] in MATTER_KINDS:
            # Older workspaces only contain the original two category directories.
            base.mkdir(exist_ok=True)
        name = self._available_name(db, data, base, allow_suffix)
        staging = Path(tempfile.mkdtemp(prefix=".workboard-", dir=base))
        try:
            op = dict(id=None, src=str(staging), dst=str(base / name), folder=name, external=None,
                      identity=_identity(staging), data=data, initial=initial, **metadata)
            self._save_operation(db, token, op)
        except Exception:
            staging.rmdir()
            raise
        return op

    def _retry_create(self, db, root, token, op, allow_suffix):
        if allow_suffix and os.path.lexists(op["dst"]):
            base = _safe(root / KINDS[op["data"]["kind"]])
            name = self._available_name(db, op["data"], base, True)
            op.update(folder=name, dst=str(base / name))
            db.execute("UPDATE pending SET details=? WHERE token=?", (json.dumps(op), token))
            db.commit()

    def create(self, payload, request_id, allow_suffix=False, *, source_contract_id=None,
               project_id=None, legacy_milestone_id=None, sync_project_fields=()):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
            raise StoreError("缺少有效的建档请求编号。")
        if legacy_milestone_id is not None and project_id is None:
            raise StoreError("请指定台账的所属项目。")
        token = "c:" + request_id
        with self._session() as db:
            if db.execute("SELECT 1 FROM deleted_records WHERE request_key=?", (request_id,)).fetchone():
                raise StoreError("这次建档请求对应的记录已删除。", 410)
            self._settle(db)
            existing = db.execute("SELECT * FROM records WHERE request_key=?", (request_id,)).fetchone()
            pending = db.execute("SELECT details FROM pending WHERE token=?", (token,)).fetchone()
            op = json.loads(pending[0]) if pending else None
            if existing is None and op is None:
                linked_project_id = self._archive_project(db, source_contract_id, project_id)
                if linked_project_id is not None:
                    self._project_row(db, linked_project_id)
                project_registration = linked_project_id is not None
            else:
                linked_project_id = None
                project_registration = project_id is not None or (
                    source_contract_id is not None and (existing is not None or bool(op.get("project_id"))))
            data = _fields(payload, subjects=self._subjects(db), require_number=False,
                           project_registration=project_registration, require_project_title=existing is None and op is None)
            # Exact replay of pre-upgrade requests uses the original fingerprint format.
            optional = (*PROJECT_DETAILS, "contract_number", "subject", "parent_contract_id", "case_number")
            fingerprint = {k: v for k, v in data.items() if v or k not in optional}
            project_changes = _registration_project_changes(payload, data, sync_project_fields, project_id)
            if project_changes:
                fingerprint["project_changes"] = project_changes
            if source_contract_id is not None:
                if data["kind"] != "archive":
                    raise StoreError("只有档案库记录可从合同审核建档。")
                fingerprint["source_contract_id"] = source_contract_id
            if project_id is not None:
                fingerprint.update(project_id=project_id, milestone_id=legacy_milestone_id)
            initial = json.dumps(fingerprint, ensure_ascii=False, sort_keys=True)
            root = self._required_root(db)
            if existing:
                if existing["initial"] != initial:
                    raise StoreError("此请求编号已用于另一份登记。", 409)
                return self._view(db, existing, root)
            if op is not None:
                if op["initial"] != initial:
                    raise StoreError("此请求编号已用于另一份登记。", 409)
                self._retry_create(db, root, token, op, allow_suffix)
            else:
                self._validate_parent_contract(db, data.get("parent_contract_id"), linked_project_id)
                if not project_registration:
                    if data["kind"] != "contract" and not data["contract_number"]:
                        raise StoreError("请填写项目编号。" if data["kind"] in MATTER_KINDS else "请填写合同编号。")
                    _require_review_subject(payload, data)
                self._use_saved_contract_type(db, data)
                op = self._stage_create(db, root, token, data, initial, allow_suffix,
                                        source_contract_id=source_contract_id, project_id=linked_project_id,
                                        project_changes=project_changes)
            rid = self._finish(db, token, op, True)
            return self._view(db, self._row(db, rid), root)

    def update(self, record_id, payload):
        with self._session() as db:
            self._settle(db)
            root = self._required_root(db)
            row = self._row(db, record_id)
            project_registration = self._uses_project_registration(db, row)
            data = _edited_fields(row, payload, self._subjects(db), project_registration=project_registration)
            self._validate_parent_contract(db, data.get("parent_contract_id"), record_id=record_id)
            self._use_saved_contract_type(db, data)
            src = self._path(root, row)
            target = _edited_path(row, data, src, project_registration=project_registration)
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
                self._remember_contract_type(db, data)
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
            from .finance import detach_finance_record
            detach_finance_record(db, record_id)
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

    def _file_view(self, db, row, root):
        path = self._path(root, row)
        files = db.execute("""SELECT id,name,relative_path,size,available FROM files
            WHERE record_id=? AND NOT EXISTS (SELECT 1 FROM contract_versions AS v
                WHERE v.record_id=files.record_id AND v.snapshot_path=files.relative_path)
            ORDER BY relative_path""", (row["id"],)).fetchall()
        available = bool(row["available"])
        try:
            available = available and _safe(path).is_dir()
        except (OSError, StoreError, RuntimeError):
            available = False
        return {"folder_name": path.name, "path": str(path), "available": available, "issue": row["issue"],
                "files": [{**dict(f), "available": bool(f["available"] and available)} for f in files],
                "file_count": sum(bool(f["available"]) for f in files)}

    def _view(self, db, row, root, *, include_events=True):
        originals = self._file_view(db, row, root)
        available = originals["available"]
        view = {**{f: row[f] for f in FIELDS}, "amount": _display_money(row["amount"]), "id": row["id"],
                **originals, "matched_files": []}
        if row["kind"] == "contract":
            view["parent_contract_id"] = row["parent_contract_id"]
        if row["kind"] == "litigation":
            view["case_number"] = row["case_number"]
        project = db.execute("""SELECT p.id,p.title,p.deleted_at
            FROM project_record_links AS l JOIN projects AS p ON p.id=l.project_id
            WHERE l.record_id=?""", (row["id"],)).fetchone()
        if project is not None:
            if project["deleted_at"] is not None:
                view["linked_to_deleted_project"] = True
            elif include_events:
                view["managed_project"] = {"id": project["id"], "title": project["title"]}
        if row["kind"] in MATTER_KINDS:
            view.update({f: row[f] for f in _detail_fields(row["kind"])})
            columns = ", ".join(("id", *EVENT_FIELDS, "stage_snapshot", "stage_project_id")) if include_events else "payment"
            events = db.execute(f"""SELECT {columns} FROM matter_events WHERE record_id=?
                                ORDER BY event_date DESC,id DESC""", (row["id"],))
            total = 0
            timeline = []
            palette = None
            for event in events:
                total += event["payment"] or 0
                if include_events:
                    entry = {**dict(event), "payment": _display_money(event["payment"])}
                    stage_snapshot = entry.pop("stage_snapshot")
                    stage_project_id = entry.pop("stage_project_id")
                    if stage_snapshot and project is not None and not project["deleted_at"] and project["id"] == stage_project_id:
                        from .project_workflows import read_stages, resolve_stage
                        if palette is None:
                            stages = db.execute("SELECT stages FROM project_workflows WHERE project_id=?", (stage_project_id,)).fetchone()
                            palette = read_stages(stages["stages"]) if stages else []
                        entry["stage"] = resolve_stage(palette, json.loads(stage_snapshot))
                    if row["kind"] != "collection" or entry["promise_date"] is None:
                        del entry["promise_date"]
                    for field in ("category", "appointment_date"):
                        if not entry[field]:
                            del entry[field]
                    timeline.append(entry)
            view.update(progress=row["progress"], priority=row["priority"], recovered_amount=_display_money(total))
            if include_events:
                files_by_event = _event_files(db, (entry["id"] for entry in timeline))
                for entry in timeline:
                    if entry["id"] in files_by_event:
                        entry["attachments"] = files_by_event[entry["id"]]
                        for attachment in entry["attachments"]:
                            attachment["available"] = attachment["available"] and available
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
            stage_id = event_fields.pop("stage_id", None)
            add_to_todos = event_fields.pop("add_to_todos", False)
            file_ids = _event_file_ids(event_fields.pop("file_ids", []))
            if type(add_to_todos) is not bool:
                raise StoreError("请选择是否同步至待办。")
            if add_to_todos and (row["kind"] != "collection" or not event_fields.get("promise_date")):
                raise StoreError("同步至待办需要填写法务催款项目的客户承诺日期。")
            data = _event_fields(row["kind"], event_fields, allow_empty=existing is not None or bool(file_ids))
            # Absent optional values keep the fingerprint used by older clients.
            optional = {"promise_date", "category", "appointment_date"}
            request = {k: v for k, v in data.items() if k not in optional or v}
            if file_ids:
                request["file_ids"] = file_ids
            if add_to_todos:
                request["add_to_todos"] = True
            if stage_id is not None:
                request["stage_id"] = stage_id
            fingerprint = _request_hash(request)
            if existing:
                # The old fingerprint also covered contact details. Replay using the
                # archived values (or their original defaults), without rewriting them.
                historical = {k: existing[k] for k in PROJECT_DETAILS}
                if existing["initial_hash"] not in (fingerprint, _request_hash({**request, **historical}),
                                                    _request_hash({**request, **LEGACY_EVENT_DEFAULTS})):
                    raise StoreError("此请求编号已用于不同的跟进记录。", 409)
                event_id = existing["id"]
            else:
                if stage_id is not None:
                    from .project_workflows import record_stage_snapshot
                    stage_project_id, stage_snapshot = record_stage_snapshot(db, record_id, stage_id)
                    data.update(stage_project_id=stage_project_id, stage_snapshot=stage_snapshot)
                event_id = _insert_event(db, row["id"], request_id, fingerprint, data)
                if file_ids:
                    _link_event_files(db, row["id"], event_id, file_ids)
                if add_to_todos:
                    from .todos import create_promise_todo
                    create_promise_todo(db, row["id"], event_id, data)
            view = self._view(db, row, self._required_root(db))
            if stage_id is not None:
                view["saved_event_id"] = event_id
            return view

    def update_event(self, record_id, event_id, payload):
        with self._session() as db:
            row = self._matter(db, record_id)
            args = (row["id"], event_id)
            existing = db.execute("SELECT * FROM matter_events WHERE record_id=? AND id=?", args).fetchone()
            if existing is None:
                raise StoreError("此项目中未找到这条跟进记录。", 404)
            previous = {f: existing[f] for f in EVENT_FIELDS}
            previous["payment"] = _display_money(existing["payment"])
            event_fields = dict(payload)
            stage_id = event_fields.pop("stage_id", None)
            file_ids = _event_file_ids(event_fields.pop("file_ids")) if "file_ids" in event_fields else None
            had_files = db.execute("SELECT 1 FROM matter_event_files WHERE event_id=?", (event_id,)).fetchone() is not None
            empty_legacy = not had_files and previous["payment"] is None and not any(
                previous[field] for field in ("note", "promise_date", "category", "appointment_date"))
            has_files = had_files if file_ids is None else bool(file_ids)
            data = _event_fields(row["kind"], {**previous, **event_fields}, allow_empty=empty_legacy or has_files)
            if data["event_date"] != existing["event_date"] or data["payment"] != existing["payment"]:
                from .finance import require_unbooked_legacy_event
                require_unbooked_legacy_event(db, event_id)
            if stage_id is not None:
                from .project_workflows import record_stage_snapshot
                stage_project_id, stage_snapshot = record_stage_snapshot(db, record_id, stage_id, existing)
                data.update(stage_project_id=stage_project_id, stage_snapshot=stage_snapshot)
            changes = ", ".join(f"{field}=?" for field in data)
            db.execute(f"UPDATE matter_events SET {changes} WHERE record_id=? AND id=?",
                       (*data.values(), *args))
            if file_ids is not None:
                _link_event_files(db, row["id"], event_id, file_ids)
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
            rows = db.execute(f"SELECT * FROM records WHERE kind=? AND {LEDGER_RECORDS_ONLY}",
                              (_kind(kind),)).fetchall()
            issues = []
            for row in rows:
                issue = self._scan(db, row, self._required_root(db))
                if issue:
                    issues.append(issue)
            return {"count": len(rows), "errors": issues}

    def list(self, kind, filters):
        params = [_kind(kind)]
        where = ["kind=?", LEDGER_RECORDS_ONLY]
        if filters.get("date_from") or filters.get("date_to"):
            where.append("date!=''")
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
        company = str(filters.get("company") or "").strip().casefold()
        liaison = str(filters.get("sales") or "").strip().casefold()
        liaison_fields = ("sales", "sales_name") if kind in MATTER_KINDS else ("sales",)
        search_fields = ("contract_number", "title", "company", *liaison_fields, "subject", "contract_type", "case_number")
        with self._session() as db:
            self._settle(db)
            rows = db.execute("SELECT * FROM records WHERE " + " AND ".join(where) + " ORDER BY date DESC,id DESC", params)
            result = []
            for row in rows:
                if company not in row["company"].casefold() or (
                    liaison and all(liaison not in row[field].casefold() for field in liaison_fields)
                ):
                    continue
                item = self._view(db, row, self._required_root(db), include_events=False)
                files = item.pop("files")
                if query:
                    item["matched_files"] = [f["relative_path"] for f in files if query in f["name"].casefold()]
                    if not item["matched_files"] and all(query not in (row[f] or "").casefold() for f in search_fields):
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
            row = self._row(db, record_id, file_access=True)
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
            row = self._row(db, record_id, file_access=True)
            self._scan(db, row, root)
            return self._view(db, self._row(db, record_id, file_access=True), root)

    def open_path(self, record_id, file_id=None):
        with self._session() as db:
            self._settle(db)
            row = self._row(db, record_id, file_access=True)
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
            originals = _registry_originals(db)
            # Standalone notes and company metadata can exist before choosing a workspace.
            root = self._required_root(db) if rows or originals else None
            for row in rows:
                issue = self._scan(db, row, root)
                if issue:
                    raise StoreError(f"目录未能完整备份：{issue}", 409)
                entries.append((f'{KINDS[row["kind"]]}/{row["folder"]}', self._path(root, row)))
            if originals:
                _check_registry_originals(root, originals)
                entries.append((REGISTRY_DIRECTORY, _safe(root / REGISTRY_DIRECTORY)))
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
