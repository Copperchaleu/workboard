"""Personal tasks stored with the local registers and their backups."""

from .store import StoreError, _date, _request_hash


FIELDS = ("title", "note", "due_date", "done", "record_id")
PROJECT_SEARCH_FIELDS = ("title", "subject", "contract_number", "company")
PROJECT_FIELDS = ("id", "kind", *PROJECT_SEARCH_FIELDS)
PROJECT_PAGE_SIZE = 12
SELECT_TODOS = """SELECT t.id,t.title,t.note,t.due_date,t.done,
    r.id AS project_id,r.kind AS project_kind,r.title AS project_title,r.subject AS project_subject,
    r.contract_number AS project_contract_number,r.company AS project_company
    FROM todos AS t LEFT JOIN records AS r ON r.id=t.record_id"""


def _changes(payload):
    if payload.keys() - set(FIELDS):
        raise StoreError("待办包含未知字段。")
    result = dict(payload)
    for key, label, limit in (("title", "标题", 200), ("note", "备注", 10000)):
        if key in result:
            value = result[key]
            if not isinstance(value, str) or len(value.strip()) > limit:
                raise StoreError(f"待办{label}须为不超过 {limit} 个字符的文本。")
            result[key] = value.strip()
    if result.get("title") == "":
        raise StoreError("请填写待办标题。")
    if "due_date" in result:
        due = result["due_date"]
        result["due_date"] = None if due in (None, "") else _date(due)
    if "done" in result and type(result["done"]) is not bool:
        raise StoreError("请选择待办是否已完成。")
    project_id = result.get("record_id")
    if project_id is not None and (type(project_id) is not int or not 0 < project_id < 2**63):
        raise StoreError("请选择有效的关联项目。")
    return result


def _view(row):
    project = None
    if row["project_id"] is not None:
        project = {key: row["project_" + key] for key in PROJECT_FIELDS}
    return {"id": row["id"], "title": row["title"], "note": row["note"],
            "due_date": row["due_date"], "done": bool(row["done"]), "project": project}


def _get(db, todo_id):
    row = db.execute(SELECT_TODOS + " WHERE t.id=?", (todo_id,)).fetchone()
    if row is None:
        raise StoreError("未找到这条待办。", 404)
    return _view(row)


def _check_project(db, changes):
    record_id = changes.get("record_id")
    if record_id is not None and not db.execute("SELECT 1 FROM records WHERE id=?", (record_id,)).fetchone():
        raise StoreError("关联项目已删除或不存在。", 404)


def _insert(db, data, request_key, fingerprint):
    _check_project(db, data)
    row = db.execute("""INSERT INTO todos(title,note,due_date,done,record_id,request_key,initial_hash)
        VALUES(?,?,?,?,?,?,?)""", (*(data[key] for key in FIELDS), request_key, fingerprint))
    return row.lastrowid


def create_promise_todo(db, record_id, event_id, event):
    data = _changes({"title": "跟进客户承诺", "note": event["note"], "due_date": event["promise_date"],
                     "done": False, "record_id": record_id})
    # Internal SQLite BLOB keys cannot collide with a client's TEXT request key.
    key = f"promise:{event_id}".encode("ascii")
    _insert(db, data, key, _request_hash(data))


class Todos:
    def __init__(self, store):
        self.store = store

    def projects(self, kind, q="", subject="", no_subject=False, page=1):
        filters = ["kind=:kind"]
        params = {"kind": kind, "limit": PROJECT_PAGE_SIZE + 1,
                  "offset": min((page - 1) * PROJECT_PAGE_SIZE, 2**63 - 1)}
        if subject:
            filters.append("subject=:subject")
            params["subject"] = subject
        if no_subject:
            filters.append("COALESCE(subject, '')=''")
        keyword = q.strip().casefold()
        if keyword:
            matches = " OR ".join(f"instr(casefold({field}), :keyword)>0" for field in PROJECT_SEARCH_FIELDS)
            filters.append(f"({matches})")
            params["keyword"] = keyword

        # The picker only needs committed metadata, even when a project volume is offline.
        with self.store._session() as db:
            if keyword:
                db.create_function("casefold", 1, lambda value: (value or "").casefold(), deterministic=True)
            rows = db.execute(f"""
                SELECT {', '.join(PROJECT_FIELDS)} FROM records WHERE {' AND '.join(filters)}
                ORDER BY date DESC, id DESC LIMIT :limit OFFSET :offset
            """, params).fetchall()
        return {"items": [dict(row) for row in rows[:PROJECT_PAGE_SIZE]], "has_more": len(rows) > PROJECT_PAGE_SIZE}

    def list(self, q="", status=None, kind=None, record_id=None):
        filters = []
        params = []
        for column, value in (("t.done", None if status is None else status == "done"),
                              ("r.kind", kind), ("t.record_id", record_id)):
            if value is not None:
                filters.append(f"{column}=?")
                params.append(value)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        order = " ORDER BY t.done,t.due_date IS NULL,t.due_date,t.id DESC"
        text = q.strip().casefold()
        with self.store._session() as db:
            self.store._settle(db)
            results = []
            for row in db.execute(SELECT_TODOS + where + order, params):
                if text and not any(text in (row[key] or "").casefold() for key in (
                    "title", "note", "project_title", "project_contract_number", "project_subject", "project_company"
                )):
                    continue
                results.append(_view(row))
            return results

    def get(self, todo_id):
        with self.store._session() as db:
            self.store._settle(db)
            return _get(db, todo_id)

    def create(self, payload, request_id):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise StoreError("缺少有效的待办请求编号。")
        data = _changes({"title": "", "note": "", "due_date": None, "done": False, "record_id": None, **payload})
        fingerprint = _request_hash(data)
        with self.store._session() as db:
            self.store._settle(db)
            if db.execute("SELECT 1 FROM deleted_todos WHERE request_key=?", (request_id,)).fetchone():
                raise StoreError("这次请求创建的待办已删除。", 410)
            existing = db.execute("SELECT id,initial_hash FROM todos WHERE request_key=?", (request_id,)).fetchone()
            if existing:
                if existing["initial_hash"] != fingerprint:
                    raise StoreError("此请求编号已用于其他待办。", 409)
                return _get(db, existing["id"])
            return _get(db, _insert(db, data, request_id, fingerprint))

    def update(self, todo_id, payload):
        changes = _changes(payload)
        with self.store._session() as db:
            self.store._settle(db)
            if changes:
                _check_project(db, changes)
                assignments = ", ".join(f"{field}=?" for field in changes)
                db.execute(f"UPDATE todos SET {assignments} WHERE id=?", (*changes.values(), todo_id))
            return _get(db, todo_id)

    def delete(self, todo_id):
        with self.store._session() as db:
            if not db.execute("SELECT 1 FROM deleted_todos WHERE id=?", (todo_id,)).fetchone():
                saved = db.execute("""INSERT INTO deleted_todos(id,request_key)
                    SELECT id,request_key FROM todos WHERE id=?""", (todo_id,))
                if not saved.rowcount:
                    raise StoreError("未找到这条待办。", 404)
                db.execute("DELETE FROM todos WHERE id=?", (todo_id,))
            return {"deleted": True}
