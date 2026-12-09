"""Company records, explicit relationships, and dated changes in the local workbench."""

import datetime as dt
from decimal import Decimal
import json
import re
import unicodedata
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .store import StoreError, _date, _request_hash, _subject_name

Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
BodyId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Short = Annotated[str, Field(max_length=200)]
EntityKind = Literal["company", "person"]
RelationType = Literal["shareholding", "legal_representative", "position", "supplier", "partner", "branch", "other"]


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Change(Form):
    effective_date: str | None = None
    source: Short = ""
    note: str = Field(default="", max_length=4000)
    file_version_ids: list[BodyId] = Field(default_factory=list, max_length=32)


class EntityFields(Form):
    name: Short = ""
    aliases: list[Short] = Field(default_factory=list, max_length=50)
    managed: StrictBool = False
    archived: StrictBool = False
    credit_code: str = Field(default="", max_length=18)
    status: Short = ""
    organization_type: Short = ""
    registered_capital: Short = ""
    currency: Short = ""
    founded_on: str | None = None
    approved_on: str | None = None
    term_start: str | None = None
    term_end: str | None = None
    authority: Short = ""
    address: str = Field(default="", max_length=1000)
    business_scope: str = Field(default="", max_length=10000)
    note: str = Field(default="", max_length=4000)
    custom_fields: dict[Annotated[str, Field(min_length=1, max_length=80)], Annotated[str, Field(max_length=1000)]] = Field(
        default_factory=dict, max_length=50)


class EntityEdit(Form):
    fields: EntityFields
    change: Change = Field(default_factory=Change)


class EntityCreate(EntityEdit):
    kind: EntityKind = "company"
    request_id: str = Field(min_length=1, max_length=128)


class RelationFields(Form):
    from_id: BodyId | None = None
    to_id: BodyId | None = None
    type: RelationType | None = None
    label: Short = ""
    ratio: str = Field(default="", max_length=16)
    subscribed: Short = ""
    paid: Short = ""
    starts_on: str | None = None
    ends_on: str | None = None
    project_id: BodyId | None = None
    note: str = Field(default="", max_length=4000)
    archived: StrictBool = False


class RelationEdit(Form):
    fields: RelationFields
    change: Change = Field(default_factory=Change)


class RelationCreate(RelationEdit):
    request_id: str = Field(min_length=1, max_length=128)


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _key(name):
    return unicodedata.normalize("NFC", name.strip()).casefold()


def _dates(fields, names):
    for name in names:
        if name in fields:
            fields[name] = _date(fields[name]) if fields[name] else None


def _patches(db, *, as_of=None, entry_id=None):
    params = {"day": as_of or dt.date.today().isoformat(), "entry_id": entry_id}
    day = "c.effective_date" if as_of else "COALESCE(c.effective_date,substr(c.recorded_at,1,10))"
    visible = f"{day}<=:day" if as_of else f"({day}<=:day OR c.action='create')"
    condition = " AND i.id=:entry_id" if entry_id is not None else ""
    rows = db.execute(f"""
        SELECT i.id,i.kind,c.fields,c.action,c.effective_date
        FROM registry_changes AS c JOIN registry_entries AS i ON i.id=c.entry_id
        WHERE {visible}{condition}
        ORDER BY CASE WHEN c.action='create' THEN 0 ELSE 1 END,{day},c.id
    """, params)
    entries = {}
    for row in rows:
        item = entries.setdefault(row["id"], {"id": row["id"], "kind": row["kind"]})
        item.update(json.loads(row["fields"]))
        if row["action"] == "create":
            item["created_effective_date"] = row["effective_date"]
    return entries


def _active_relation(relation, day):
    return (not relation.get("archived")
            and (not relation.get("created_effective_date") or relation["created_effective_date"] <= day)
            and (not relation.get("starts_on") or relation["starts_on"] <= day)
            and (not relation.get("ends_on") or day <= relation["ends_on"]))


def _entry(db, entry_id, kinds):
    item = _patches(db, entry_id=entry_id).get(entry_id)
    if not item or item["kind"] not in kinds:
        raise StoreError("未找到这条工商档案记录。", 404)
    return item


def _version(db, version_id):
    row = db.execute("""SELECT v.id,v.file_id,v.number,v.filename,v.company_id
        FROM registry_file_versions AS v WHERE v.id=?""", (version_id,)).fetchone()
    if row is None:
        raise StoreError("未找到这份变更依据。", 404)
    return {"version_id": row["id"], **{key: row[key] for key in ("file_id", "number", "filename", "company_id")}}


def record_change(db, entry_id, fields, owners, change, *, action="edit", before=None):
    """Store the changed fields and the before/after values seen for this effective date."""
    effective = _date(change.effective_date) if change.effective_date else None
    evidence = [_version(db, version_id) for version_id in dict.fromkeys(change.file_version_ids)]
    if any(version["company_id"] not in owners for version in evidence):
        raise StoreError("请选择本次变更涉及主体的留档文件。", 422)
    if before is None:
        before = _patches(db, as_of=effective, entry_id=entry_id).get(entry_id)
        if before is None:
            first = db.execute("SELECT fields FROM registry_changes WHERE entry_id=? ORDER BY id LIMIT 1",
                               (entry_id,)).fetchone()
            before = json.loads(first["fields"]) if first else {}
    diff = {key: {"before": before.get(key), "after": value} for key, value in fields.items()
            if before.get(key) != value}
    if not diff:
        return
    row = db.execute("""INSERT INTO registry_changes(entry_id,action,effective_date,recorded_at,source,note,fields,diff,evidence)
        VALUES(?,?,?,?,?,?,?,?,?)""", (entry_id, action, effective, _now(), change.source, change.note,
                                       encode({key: diff[key]["after"] for key in diff}), encode(diff), encode(evidence)))
    db.executemany("INSERT INTO registry_change_entities(change_id,entity_id) VALUES(?,?)",
                   ((row.lastrowid, owner) for owner in dict.fromkeys(owners)))


def _action(fields):
    if "archived" in fields:
        return "archive" if fields["archived"] else "restore"
    return "edit"


def create_entry(db, kind, request_id, fingerprint):
    existing = db.execute("SELECT id,kind,fingerprint FROM registry_entries WHERE request_id=?", (request_id,)).fetchone()
    if existing:
        if existing["kind"] != kind or existing["fingerprint"] != fingerprint:
            raise StoreError("此请求编号已用于另一条工商记录。", 409)
        return existing["id"], False
    row = db.execute("INSERT INTO registry_entries(kind,request_id,fingerprint) VALUES(?,?,?)",
                     (kind, request_id, fingerprint))
    return row.lastrowid, True


class Registry:
    def __init__(self, store):
        self.store = store
        with store._session() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS registry_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL CHECK(kind IN ('company','person','relation','file')),
                    request_id TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS registry_subject_names (
                    name_key TEXT PRIMARY KEY, name TEXT NOT NULL,
                    entity_id INTEGER NOT NULL REFERENCES registry_entries(id));
                CREATE TABLE IF NOT EXISTS registry_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, entry_id INTEGER NOT NULL REFERENCES registry_entries(id),
                    action TEXT NOT NULL, effective_date TEXT, recorded_at TEXT NOT NULL,
                    source TEXT NOT NULL, note TEXT NOT NULL, fields TEXT NOT NULL, diff TEXT NOT NULL, evidence TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS registry_changes_entry ON registry_changes(entry_id,effective_date,id);
                CREATE TABLE IF NOT EXISTS registry_change_entities (
                    change_id INTEGER NOT NULL REFERENCES registry_changes(id),
                    entity_id INTEGER NOT NULL REFERENCES registry_entries(id), PRIMARY KEY(change_id,entity_id));
                CREATE INDEX IF NOT EXISTS registry_changes_entity ON registry_change_entities(entity_id,change_id);
                CREATE TABLE IF NOT EXISTS registry_file_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id INTEGER NOT NULL REFERENCES registry_entries(id),
                    file_id INTEGER NOT NULL REFERENCES registry_entries(id),
                    number INTEGER NOT NULL, filename TEXT NOT NULL, relative_path TEXT NOT NULL UNIQUE, size INTEGER NOT NULL,
                    digest TEXT NOT NULL, uploaded_at TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
                    UNIQUE(file_id,number));
                CREATE INDEX IF NOT EXISTS registry_versions_company ON registry_file_versions(company_id,file_id);
            """)

    def _seed_subjects(self, db):
        registered = {row[0] for row in db.execute("SELECT name_key FROM registry_subject_names")}
        missing = [name for name in self.store._subjects(db) if _key(name) not in registered]
        if not missing:
            return
        companies = [item for item in _patches(db).values() if item["kind"] == "company"]
        for name in missing:
            matched = [item for item in companies if _key(item.get("name", "")) == _key(name)]
            if len(matched) == 1:
                entry_id = matched[0]["id"]
                if not matched[0].get("managed"):
                    record_change(db, entry_id, {"managed": True}, [entry_id], Change(source="所属主体设置"))
            else:
                entry_id, _ = create_entry(db, "company", "subject:" + _key(name), "")
                record_change(db, entry_id, {"name": name, "managed": True}, [entry_id],
                              Change(source="所属主体设置"), action="create")
            self._map_subject(db, entry_id, name)

    @staticmethod
    def _map_subject(db, entity_id, name):
        key = _key(name)
        row = db.execute("SELECT entity_id FROM registry_subject_names WHERE name_key=?", (key,)).fetchone()
        if row and row["entity_id"] != entity_id:
            raise StoreError("这个所属主体名称已关联另一家公司，请核对名称和曾用名。", 409)
        db.execute("INSERT OR IGNORE INTO registry_subject_names(name_key,name,entity_id) VALUES(?,?,?)", (key, name, entity_id))

    def _save_subject(self, db, entity):
        if entity["kind"] != "company" or not entity.get("managed"):
            return
        name = _subject_name(entity["name"])
        self._map_subject(db, entity["id"], name)
        subjects = self.store._subjects(db)
        if all(_key(existing) != _key(name) for existing in subjects):
            db.execute("INSERT OR REPLACE INTO settings VALUES('subjects',?)", (encode([*subjects, name]),))

    def overview(self, as_of):
        if as_of:
            as_of = _date(as_of)
        day = as_of or dt.date.today().isoformat()
        with self.store._session() as db:
            self._seed_subjects(db)
            items = _patches(db, as_of=as_of)
            relations = [{**item, "active": _active_relation(item, day)} for item in items.values()
                         if item["kind"] == "relation" and item.get("from_id") and item.get("to_id")]
            if as_of:
                # A dated edge can establish which entity to display even when imported names were undated.
                # Keep that identity label separate from the historical field values.
                historical_ids = {item["id"] for item in items.values() if item["kind"] in ("company", "person")}
                related_ids = {relation[endpoint] for relation in relations for endpoint in ("from_id", "to_id")}
                current_items = _patches(db)
                for entity_id in historical_ids | related_ids:
                    historical = items.get(entity_id, {})
                    if historical.get("name") and "managed" in historical:
                        continue
                    current = current_items.get(entity_id, {})
                    if current.get("name"):
                        items[entity_id] = {"id": entity_id, "kind": current["kind"], "managed": current.get("managed", False),
                                            "name": current["name"], "name_from_current": not historical.get("name"), **historical}
            entities = [item for item in items.values() if item["kind"] in ("company", "person") and item.get("name")]
            return {"entities": entities, "relations": relations, "as_of": as_of}

    def save_entity(self, form, entity_id=None):
        updates = form.fields.model_dump(exclude_unset=entity_id is not None)
        _dates(updates, ("founded_on", "approved_on", "term_start", "term_end"))
        if "credit_code" in updates:
            updates["credit_code"] = updates["credit_code"].upper()
            if updates["credit_code"] and not re.fullmatch(r"[0-9A-Z]{18}", updates["credit_code"]):
                raise StoreError("统一社会信用代码须为 18 位数字或字母。", 422)
        if "aliases" in updates:
            updates["aliases"] = list(dict.fromkeys(alias.strip() for alias in updates["aliases"] if alias.strip()))
        with self.store._session() as db:
            self._seed_subjects(db)
            exists = entity_id is not None
            if exists:
                previous = _entry(db, entity_id, ("company", "person"))
                kind = previous["kind"]
                if "name" in updates and updates["name"] != previous["name"]:
                    aliases = updates.get("aliases", previous.get("aliases", []))
                    updates["aliases"] = list(dict.fromkeys([*aliases, previous["name"]]))
            else:
                previous, kind = {}, form.kind
                entity_id, created = create_entry(db, kind, form.request_id,
                                                  _request_hash({"fields": updates, "change": form.change.model_dump()}))
                if not created:
                    return _entry(db, entity_id, (kind,))
            merged = {**previous, **updates}
            if not merged.get("name"):
                raise StoreError("请填写公司或人员名称。", 422)
            if kind == "person" and (merged.get("managed") or merged.get("credit_code")):
                raise StoreError("管理主体与统一社会信用代码适用于公司。", 422)
            if merged.get("term_start") and merged.get("term_end") and merged["term_end"] < merged["term_start"]:
                raise StoreError("营业期限结束日期不能早于开始日期。", 422)
            if kind == "company" and merged.get("credit_code"):
                if any(item["id"] != entity_id and item.get("credit_code") == merged["credit_code"]
                       for item in _patches(db).values()):
                    raise StoreError("该信用代码已登记在另一家公司。", 409)
            if kind == "company" and merged.get("managed"):
                self._map_subject(db, entity_id, _subject_name(merged["name"]))
            record_change(db, entity_id, updates, [entity_id], form.change,
                          action=_action(updates) if exists else "create")
            stored = _entry(db, entity_id, (kind,))
            self._save_subject(db, stored)
            return stored

    def save_relation(self, form, entry_id=None):
        updates = form.fields.model_dump(exclude_unset=entry_id is not None)
        _dates(updates, ("starts_on", "ends_on"))
        if updates.get("ratio"):
            value = updates["ratio"]
            if not re.fullmatch(r"\d{1,3}(?:\.\d{1,8})?", value) or Decimal(value) > 100:
                raise StoreError("持股比例须在 0 至 100 之间，最多八位小数。", 422)
            updates["ratio"] = format(Decimal(value).normalize(), "f")
        with self.store._session() as db:
            self._seed_subjects(db)
            exists = entry_id is not None
            if exists:
                previous = _entry(db, entry_id, ("relation",))
            else:
                previous = {}
                entry_id, created = create_entry(db, "relation", form.request_id,
                                                 _request_hash({"fields": updates, "change": form.change.model_dump()}))
                if not created:
                    return _entry(db, entry_id, ("relation",))
            fields = {**RelationFields().model_dump(), **previous, **updates}
            source_id, target_id, relation_type = fields["from_id"], fields["to_id"], fields["type"]
            if not source_id or not target_id or source_id == target_id or not relation_type:
                raise StoreError("请选择两个不同的主体和关系类型。", 422)
            source = _entry(db, source_id, ("company", "person"))
            target = _entry(db, target_id, ("company",))
            if relation_type in ("legal_representative", "position") and source["kind"] != "person":
                raise StoreError("任职关系的任职方应为人员。", 422)
            if relation_type in ("supplier", "partner", "branch", "other") and source["kind"] != "company":
                raise StoreError("企业业务关系应关联两家公司。", 422)
            if relation_type in ("position", "other") and not fields["label"]:
                raise StoreError("请填写职务或关系名称。", 422)
            if fields["ratio"] and relation_type != "shareholding":
                raise StoreError("持股比例适用于股权关系。", 422)
            if fields["starts_on"] and fields["ends_on"] and fields["ends_on"] < fields["starts_on"]:
                raise StoreError("关系结束日期不能早于开始日期。", 422)
            if fields["project_id"]:
                project = self.store._project_row(db, fields["project_id"])
                owner = db.execute("SELECT entity_id FROM registry_subject_names WHERE name_key=?",
                                   (_key(project["subject"]),)).fetchone()
                if owner and owner["entity_id"] not in (source_id, target_id):
                    raise StoreError("关联项目的所属主体应是此关系的一方。", 422)
            owners = [source["id"], target["id"]]
            if previous:
                owners.extend((previous["from_id"], previous["to_id"]))
            change = form.change
            if not exists and not change.effective_date and fields["starts_on"]:
                change = change.model_copy(update={"effective_date": fields["starts_on"]})
            record_change(db, entry_id, updates, owners, change, action=_action(updates) if exists else "create")
            return _entry(db, entry_id, ("relation",))

    def history(self, entity_id):
        with self.store._session() as db:
            _entry(db, entity_id, ("company", "person"))
            rows = db.execute("""SELECT c.id,c.entry_id,i.kind,c.action,c.effective_date,c.recorded_at,c.source,c.note,c.diff,c.evidence
                FROM registry_change_entities AS member JOIN registry_changes AS c ON c.id=member.change_id
                JOIN registry_entries AS i ON i.id=c.entry_id WHERE member.entity_id=?
                ORDER BY COALESCE(c.effective_date,substr(c.recorded_at,1,10)) DESC,c.id DESC""", (entity_id,))
            return [{**dict(row), "diff": json.loads(row["diff"]), "evidence": json.loads(row["evidence"])} for row in rows]

    def projects(self, entity_id):
        with self.store._session() as db:
            _entry(db, entity_id, ("company",))
            names = {row[0] for row in db.execute("SELECT name_key FROM registry_subject_names WHERE entity_id=?", (entity_id,))}
            involved = {item["project_id"] for item in _patches(db).values() if item["kind"] == "relation"
                        and item.get("project_id") and not item.get("archived") and entity_id in (item["from_id"], item["to_id"])}
            return [{**dict(row), "role": "所属主体" if _key(row["subject"]) in names else "关联项目"}
                    for row in db.execute("""SELECT id,title,subject,company,project_number FROM projects
                        WHERE deleted_at IS NULL ORDER BY id DESC""")
                    if _key(row["subject"]) in names or row["id"] in involved]


def registry_router(registry):
    router = APIRouter(prefix="/api/registry")

    @router.get("")
    def overview(as_of: str | None = None):
        return registry.overview(as_of)

    @router.post("/entities")
    def add_entity(data: EntityCreate):
        return registry.save_entity(data)

    @router.patch("/entities/{entity_id}")
    def update_entity(entity_id: Identifier, data: EntityEdit):
        return registry.save_entity(data, entity_id)

    @router.post("/relations")
    def add_relation(data: RelationCreate):
        return registry.save_relation(data)

    @router.patch("/relations/{entry_id}")
    def update_relation(entry_id: Identifier, data: RelationEdit):
        return registry.save_relation(data, entry_id)

    @router.get("/entities/{entity_id}/history")
    def history(entity_id: Identifier):
        return registry.history(entity_id)

    @router.get("/entities/{entity_id}/projects")
    def projects(entity_id: Identifier):
        return registry.projects(entity_id)

    return router
