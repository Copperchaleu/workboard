"""Personal tasks stored with the local registers and their backups."""

from .store import LEDGER_RECORDS_ONLY, StoreError, _date, _request_hash


FIELDS = ("title", "note", "due_date", "done", "record_id", "project_id")
PROJECT_SEARCH_FIELDS = ("title", "subject", "contract_number", "company")
PROJECT_FIELDS = ("id", "kind", *PROJECT_SEARCH_FIELDS)
PROJECT_PAGE_SIZE = 12
SELECT_TODOS = """SELECT t.id,t.title,t.note,t.due_date,t.done,t.parent_id,
    r.id AS project_id,r.kind AS project_kind,r.title AS project_title,r.subject AS project_subject,
    r.contract_number AS project_contract_number,r.company AS project_company,
    p.id AS managed_project_id,p.title AS managed_project_title,
    p.subject AS managed_project_subject,p.company AS managed_project_company
    FROM todos AS t
    LEFT JOIN todos AS parent ON parent.id=t.parent_id
    LEFT JOIN records AS r ON r.id=COALESCE(parent.record_id,t.record_id)
    LEFT JOIN project_record_links AS l ON l.record_id=r.id
    LEFT JOIN projects AS p ON p.id=COALESCE(parent.project_id,t.project_id,l.project_id) AND p.deleted_at IS NULL"""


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
    for field in ("record_id", "project_id"):
        linked_id = result.get(field)
        if linked_id is not None and (type(linked_id) is not int or not 0 < linked_id < 2**63):
            raise StoreError("请选择有效的关联项目或台账。")
    return result


def _view(row):
    project = None
    if row["project_id"] is not None:
        project = {key: row["project_" + key] for key in PROJECT_FIELDS}
    result = {"id": row["id"], "title": row["title"], "note": row["note"],
              "due_date": row["due_date"], "done": bool(row["done"]), "project": project}
    if row["parent_id"] is not None:
        result["parent_id"] = row["parent_id"]
    if row["managed_project_id"] is not None:
        result["managed_project"] = {key: row["managed_project_" + key] for key in ("id", "title", "subject", "company")}
    return result


def _attach_subtasks(db, tasks):
    parents = {task["id"]: task for task in tasks if "parent_id" not in task}
    ids = tuple(parents)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        slots = ",".join("?" for _ in batch)
        for row in db.execute(SELECT_TODOS + f" WHERE t.parent_id IN ({slots}) ORDER BY t.parent_id,t.id", batch):
            parents[row["parent_id"]].setdefault("subtasks", []).append(_view(row))


def _get(db, todo_id):
    row = db.execute(SELECT_TODOS + " WHERE t.id=?", (todo_id,)).fetchone()
    if row is None:
        raise StoreError("未找到这条待办。", 404)
    task = _view(row)
    _attach_subtasks(db, [task])
    return task


def _check_project(db, changes):
    record_id = changes.get("record_id")
    project_id = changes.get("project_id")
    if changes.get("parent_id") is not None and (record_id is not None or project_id is not None):
        raise StoreError("子项沿用父待办的关联项目和台账。", 422)
    if record_id is not None and not db.execute(
            f"SELECT 1 FROM records WHERE id=? AND {LEDGER_RECORDS_ONLY}", (record_id,)).fetchone():
        raise StoreError("关联台账已删除或不存在。", 404)
    if project_id is not None and not db.execute(
            "SELECT 1 FROM projects WHERE id=? AND deleted_at IS NULL", (project_id,)).fetchone():
        raise StoreError("关联项目已删除或不存在。", 404)
    if record_id is not None and project_id is not None and not db.execute(
            "SELECT 1 FROM project_record_links WHERE record_id=? AND project_id=?", (record_id, project_id)).fetchone():
        raise StoreError("关联台账不属于所选项目。", 409)


def _insert(db, data, request_key, fingerprint):
    _check_project(db, data)
    values = {**data, "request_key": request_key, "initial_hash": fingerprint}
    fields = ",".join(values)
    params = ",".join("?" for _ in values)
    row = db.execute(f"INSERT INTO todos({fields}) VALUES({params})", tuple(values.values()))
    return row.lastrowid


def _sync_parent_completion(db, parent_id):
    done = db.execute("SELECT MIN(done) FROM todos WHERE parent_id=?", (parent_id,)).fetchone()[0]
    if done is not None:
        db.execute("UPDATE todos SET done=? WHERE id=?", (done, parent_id))


def create_promise_todo(db, record_id, event_id, event):
    data = _changes({"title": "跟进客户承诺", "note": event["note"], "due_date": event["promise_date"],
                     "done": False, "record_id": record_id})
    # Internal SQLite BLOB keys cannot collide with a client's TEXT request key.
    key = f"promise:{event_id}".encode("ascii")
    _insert(db, data, key, _request_hash(data))


def project_note_todo(project_id, note, title, due_date):
    return _changes({"title": title if title is not None else "跟进项目", "note": note, "due_date": due_date,
                     "done": False, "record_id": None, "project_id": project_id})


def create_project_note_todo(db, note_id, data):
    key = f"project-note:{note_id}".encode("ascii")
    return _insert(db, data, key, _request_hash(data))


class Todos:
    def __init__(self, store):
        self.store = store
        with self.store._session() as db:
            columns = {column["name"] for column in db.execute("PRAGMA table_info(todos)")}
            if "project_id" not in columns:
                db.execute("ALTER TABLE todos ADD COLUMN project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL")
            if "parent_id" not in columns:
                db.execute("ALTER TABLE todos ADD COLUMN parent_id INTEGER REFERENCES todos(id) ON DELETE CASCADE")
            db.execute("CREATE INDEX IF NOT EXISTS todos_managed_project ON todos(project_id)")
            db.execute("CREATE INDEX IF NOT EXISTS todos_parent ON todos(parent_id)")

    def projects(self, kind, q="", subject="", no_subject=False, page=1):
        filters = ["kind=:kind", LEDGER_RECORDS_ONLY]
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

    def list(self, q="", status=None, kind=None, record_id=None, project_id=None):
        filters = ["t.parent_id IS NULL"]
        params = []
        for column, value in (("t.done", None if status is None else status == "done"),
                              ("r.kind", kind), ("t.record_id", record_id), ("p.id", project_id)):
            if value is not None:
                filters.append(f"{column}=?")
                params.append(value)
        where = " WHERE " + " AND ".join(filters)
        order = " ORDER BY t.done,t.due_date IS NULL,t.due_date,t.id DESC"
        text = q.strip().casefold()
        with self.store._session() as db:
            self.store._settle(db)
            rows = db.execute(SELECT_TODOS + where + order, params).fetchall()
            results = [_view(row) for row in rows]
            _attach_subtasks(db, results)
            if text:
                fields = ("title", "note", "project_title", "project_contract_number", "project_subject", "project_company",
                          "managed_project_title", "managed_project_subject", "managed_project_company")
                results = [task for row, task in zip(rows, results)
                           if any(text in (row[field] or "").casefold() for field in fields)
                           or any(text in child[field].casefold() for child in task.get("subtasks", ())
                                  for field in ("title", "note"))]
            return results

    def get(self, todo_id):
        with self.store._session() as db:
            self.store._settle(db)
            return _get(db, todo_id)

    def create(self, payload, request_id, parent_id=None):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise StoreError("缺少有效的待办请求编号。")
        data = _changes({"title": "", "note": "", "due_date": None, "done": False, "record_id": None, **payload})
        if data.get("project_id") is None:
            data.pop("project_id", None)  # Preserve request fingerprints for existing record-linked todos.
        if parent_id is not None:
            data["parent_id"] = parent_id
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
            if parent_id is not None:
                parent = db.execute("SELECT parent_id FROM todos WHERE id=?", (parent_id,)).fetchone()
                if parent is None:
                    raise StoreError("父待办已删除或不存在。", 404)
                if parent["parent_id"] is not None:
                    raise StoreError("只能在父待办下添加子项。", 409)
            todo_id = _insert(db, data, request_id, fingerprint)
            if parent_id is not None:
                _sync_parent_completion(db, parent_id)
            return _get(db, todo_id)

    def update(self, todo_id, payload):
        changes = _changes(payload)
        with self.store._session() as db:
            self.store._settle(db)
            current = db.execute("SELECT record_id,project_id,parent_id,done FROM todos WHERE id=?", (todo_id,)).fetchone()
            if current is None:
                raise StoreError("未找到这条待办。", 404)
            if changes:
                if {"record_id", "project_id"} & changes.keys():
                    _check_project(db, {**dict(current), **changes})
                if ("done" in changes and changes["done"] != current["done"]
                        and db.execute("SELECT 1 FROM todos WHERE parent_id=? LIMIT 1", (todo_id,)).fetchone()):
                    raise StoreError("父待办的完成状态由子项自动更新。", 409)
                assignments = ", ".join(f"{field}=?" for field in changes)
                db.execute(f"UPDATE todos SET {assignments} WHERE id=?", (*changes.values(), todo_id))
                if "done" in changes and current["parent_id"] is not None:
                    _sync_parent_completion(db, current["parent_id"])
            return _get(db, todo_id)

    def delete(self, todo_id):
        with self.store._session() as db:
            if db.execute("SELECT 1 FROM deleted_todos WHERE id=?", (todo_id,)).fetchone():
                return {"deleted": True}
            current = db.execute("SELECT parent_id FROM todos WHERE id=?", (todo_id,)).fetchone()
            if current is None:
                raise StoreError("未找到这条待办。", 404)
            db.execute("""INSERT INTO deleted_todos(id,request_key)
                SELECT id,request_key FROM todos WHERE id=? OR parent_id=?""", (todo_id, todo_id))
            db.execute("DELETE FROM todos WHERE id=?", (todo_id,))
            if current["parent_id"] is not None:
                _sync_parent_completion(db, current["parent_id"])
            return {"deleted": True}
