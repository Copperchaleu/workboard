"""Work accounts in the local SQLite database. Credential values are returned only on an explicit reveal."""

import re
import sqlite3
import unicodedata
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .store import StoreError


OptionKind = Literal["subject", "platform", "category"]
Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
BodyIdentifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
OPTION_COLUMNS = {"subject": "subject_id", "platform": "platform_id", "category": "category_id"}
ACCOUNT_FIELDS = ("title", "subject_id", "platform_id", "category_id", "purpose", "contact_name",
                  "contact_info", "notes", "status")
PATH_FIELDS = ("channel", "identity", "method", "username", "agent_name", "contact_name", "contact_info", "notes")
PATH_SELECT = f"""SELECT account_id,id,{','.join(PATH_FIELDS)},
                   password != '' AS has_password, pin != '' AS has_pin FROM work_account_paths"""


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccountPath(Form):
    id: UUID
    channel: Literal["self", "agent"]
    identity: str = ""
    method: str = ""
    username: str = ""
    agent_name: str = ""
    contact_name: str = ""
    contact_info: str = ""
    notes: str = ""
    password: str = Field(default="", repr=False)
    pin: str = Field(default="", repr=False)


class AccountForm(Form):
    title: str
    subject_id: BodyIdentifier | None = None
    platform_id: BodyIdentifier | None = None
    category_id: BodyIdentifier | None = None
    purpose: str = ""
    contact_name: str = ""
    contact_info: str = ""
    notes: str = ""
    status: Literal["incomplete", "pending", "verified"] = "incomplete"
    paths: list[AccountPath] = Field(default_factory=list)


class OptionForm(Form):
    name: str
    website: str = ""
    mobile_entry: str = ""


class RevealForm(Form):
    path_id: UUID
    field: Literal["password", "pin"]


class AccountRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def checked(request):
            try:
                return await handler(request)
            except (RequestValidationError, UnicodeError):
                # FastAPI normally includes the rejected input (possibly a whole path or account).
                return JSONResponse({"detail": "工作账号请求格式有误，请检查字段、选项和办理路径。"}, status_code=422)
        return checked


def _init_tables(store):
    with store._session() as db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS work_account_options (
                id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL,
                name_key TEXT NOT NULL, website TEXT NOT NULL DEFAULT '', mobile_entry TEXT NOT NULL DEFAULT '',
                UNIQUE(kind,name_key));
            CREATE TABLE IF NOT EXISTS work_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                subject_id INTEGER REFERENCES work_account_options(id) ON DELETE SET NULL,
                platform_id INTEGER REFERENCES work_account_options(id) ON DELETE SET NULL,
                category_id INTEGER REFERENCES work_account_options(id) ON DELETE SET NULL,
                purpose TEXT NOT NULL, contact_name TEXT NOT NULL, contact_info TEXT NOT NULL,
                notes TEXT NOT NULL, status TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS work_account_paths (
                account_id INTEGER NOT NULL REFERENCES work_accounts(id) ON DELETE CASCADE,
                id TEXT NOT NULL, position INTEGER NOT NULL, channel TEXT NOT NULL, identity TEXT NOT NULL,
                method TEXT NOT NULL, username TEXT NOT NULL, agent_name TEXT NOT NULL, contact_name TEXT NOT NULL,
                contact_info TEXT NOT NULL, notes TEXT NOT NULL, password TEXT NOT NULL, pin TEXT NOT NULL,
                PRIMARY KEY(account_id,id));
        """)


def _accounts(db, account_id=None):
    condition = " WHERE id=?" if account_id is not None else ""
    params = (account_id,) if account_id is not None else ()
    rows = db.execute(f"SELECT id,{','.join(ACCOUNT_FIELDS)} FROM work_accounts{condition} ORDER BY id DESC", params)
    result = {row["id"]: {**row, "paths": []} for row in rows}
    if account_id is not None and not result:
        raise StoreError("该工作账号已删除或不存在。", 404)
    path_condition = " WHERE account_id=?" if account_id is not None else ""
    for row in db.execute(PATH_SELECT + path_condition + " ORDER BY account_id,position", params):
        path = dict(row)
        paths = result[path.pop("account_id")]["paths"]
        path["has_password"] = bool(path["has_password"])
        path["has_pin"] = bool(path["has_pin"])
        paths.append(path)
    return list(result.values())


def _option(db, kind, option_id):
    row = db.execute("SELECT id,name,website,mobile_entry FROM work_account_options WHERE kind=? AND id=?",
                     (kind, option_id)).fetchone()
    if row is None:
        raise StoreError("该选项不存在或不属于所选类型。", 404)
    return dict(row)


def _save_paths(db, account_id, paths):
    identifiers = {str(path.id) for path in paths}
    if len(identifiers) != len(paths):
        raise StoreError("办理路径编号重复。", 422)
    existing = db.execute("SELECT id FROM work_account_paths WHERE account_id=?", (account_id,)).fetchall()
    db.executemany("DELETE FROM work_account_paths WHERE account_id=? AND id=?",
                   ((account_id, row["id"]) for row in existing if row["id"] not in identifiers))
    columns = ("account_id", "id", "position", *PATH_FIELDS, "password", "pin")
    update = [f"{key}=excluded.{key}" for key in ("position", *PATH_FIELDS)]
    update.extend(f"{key}=CASE WHEN :write_{key} THEN excluded.{key} ELSE work_account_paths.{key} END"
                  for key in ("password", "pin"))
    sql = (f"INSERT INTO work_account_paths({','.join(columns)}) VALUES({','.join(':' + key for key in columns)}) "
           f"ON CONFLICT(account_id,id) DO UPDATE SET {','.join(update)}")
    for index, path in enumerate(paths):
        db.execute(sql, {**path.model_dump(), "id": str(path.id), "account_id": account_id, "position": index,
                         "write_password": "password" in path.model_fields_set, "write_pin": "pin" in path.model_fields_set})


def _save_account(db, data, account_id=None):
    account = data.model_dump(exclude={"paths"})
    account["title"] = account["title"].strip()
    if not account["title"]:
        raise StoreError("请填写事项名称。", 422)
    for kind, column in OPTION_COLUMNS.items():
        if account[column] is not None:
            _option(db, kind, account[column])
    if account_id is None:
        columns = ",".join(ACCOUNT_FIELDS)
        placeholders = ",".join(":" + key for key in ACCOUNT_FIELDS)
        account_id = db.execute(f"INSERT INTO work_accounts({columns}) VALUES({placeholders})", account).lastrowid
    else:
        updates = ",".join(f"{key}=:{key}" for key in ACCOUNT_FIELDS)
        if not db.execute(f"UPDATE work_accounts SET {updates} WHERE id=:id", {**account, "id": account_id}).rowcount:
            raise StoreError("该工作账号已删除或不存在。", 404)
    _save_paths(db, account_id, data.paths)
    return _accounts(db, account_id)[0]


def _web_address(value):
    try:
        parsed = urlsplit(value)
        if parsed.username is not None or parsed.password is not None:
            raise StoreError("网址中不能包含账号或密码，请在办理路径中分别填写。", 422)
        if (parsed.scheme in ("http", "https") and parsed.hostname and parsed.port != 0
                and "\\" not in value and not re.search(r"[\s\x00-\x1f\x7f]", value)):
            return value
    except ValueError:
        pass
    raise StoreError("网址须为完整的 http:// 或 https:// 地址。", 422)


def _save_option(db, kind, data, option_id=None):
    name = unicodedata.normalize("NFC", data.name.strip())
    if not name:
        raise StoreError("请填写选项名称。", 422)
    website = data.website.strip() if kind == "platform" else ""
    mobile = data.mobile_entry.strip() if kind == "platform" else ""
    if website:
        _web_address(website)
    if re.match(r"^(?:[a-z][a-z0-9.+-]*://|//|https?:|javascript:|data:|file:|mailto:|tel:)", mobile, re.I):
        _web_address(mobile)
    values = (name, name.casefold(), website, mobile)
    try:
        if option_id is None:
            option_id = db.execute("""INSERT INTO work_account_options(name,name_key,website,mobile_entry,kind)
                                      VALUES(?,?,?,?,?)""", (*values, kind)).lastrowid
        else:
            _option(db, kind, option_id)
            db.execute("UPDATE work_account_options SET name=?,name_key=?,website=?,mobile_entry=? WHERE id=?",
                       (*values, option_id))
    except sqlite3.IntegrityError:
        raise StoreError("此类型中已经有同名选项。", 409) from None
    return _option(db, kind, option_id)


def work_accounts_router(store):
    _init_tables(store)
    router = APIRouter(prefix="/api/work-accounts", route_class=AccountRoute)

    @router.get("")
    def list_accounts():
        with store._session() as db:
            options = {kind: [] for kind in OPTION_COLUMNS}
            rows = db.execute("SELECT id,kind,name,website,mobile_entry FROM work_account_options ORDER BY name_key,id")
            for row in rows:
                option = dict(row)
                options[option.pop("kind")].append(option)
            return {"accounts": _accounts(db), "options": options}

    @router.post("")
    def create_account(data: AccountForm):
        with store._session() as db:
            return _save_account(db, data)

    @router.post("/options/subject/import")
    def import_subjects():
        with store._session() as db:
            for existing in store._subjects(db):
                name = unicodedata.normalize("NFC", existing.strip())
                db.execute("""INSERT INTO work_account_options(kind,name,name_key) VALUES('subject',?,?)
                              ON CONFLICT(kind,name_key) DO NOTHING""", (name, name.casefold()))
            return {"imported": True}

    @router.post("/options/{kind}")
    def create_option(kind: OptionKind, data: OptionForm):
        with store._session() as db:
            return _save_option(db, kind, data)

    @router.put("/options/{kind}/{option_id}")
    def edit_option(kind: OptionKind, option_id: Identifier, data: OptionForm):
        with store._session() as db:
            return _save_option(db, kind, data, option_id)

    @router.delete("/options/{kind}/{option_id}")
    def delete_option(kind: OptionKind, option_id: Identifier, replacement_id: Identifier | None = None):
        with store._session() as db:
            _option(db, kind, option_id)
            if replacement_id == option_id:
                raise StoreError("请选择其他替换选项。", 422)
            if replacement_id is not None:
                _option(db, kind, replacement_id)
            column = OPTION_COLUMNS[kind]
            db.execute(f"UPDATE work_accounts SET {column}=? WHERE {column}=?", (replacement_id, option_id))
            db.execute("DELETE FROM work_account_options WHERE id=?", (option_id,))
            return {"deleted": True}

    @router.put("/{account_id}")
    def edit_account(account_id: Identifier, data: AccountForm):
        with store._session() as db:
            return _save_account(db, data, account_id)

    @router.delete("/{account_id}")
    def delete_account(account_id: Identifier):
        with store._session() as db:
            if not db.execute("DELETE FROM work_accounts WHERE id=?", (account_id,)).rowcount:
                raise StoreError("该工作账号已删除或不存在。", 404)
            return {"deleted": True}

    @router.post("/{account_id}/reveal")
    def reveal(account_id: Identifier, data: RevealForm):
        with store._session() as db:
            row = db.execute(f"SELECT {data.field} FROM work_account_paths WHERE account_id=? AND id=?",
                             (account_id, str(data.path_id))).fetchone()
            if row is None:
                raise StoreError("该办理路径已删除或不存在。", 404)
            return {"value": row[0]}

    return router
