"""Project-linked notes sharing their original event with the matter timeline."""

import json

from .project_workflows import read_stages, record_stage_snapshot, resolve_stage
from .store import StoreError, _date, _insert_event, _kind, _request_hash
from .todos import PROJECT_FIELDS


PAGE_SIZE = 12
KEY_PREFIX = b"quick-note:"
SELECT_NOTES = f"""SELECT e.id AS event_id, e.event_date, e.note, p.deleted_at AS project_deleted_at,
                    e.stage_project_id,e.stage_snapshot,w.stages AS stage_palette,
                    p.id AS managed_project_id,
                    {', '.join('r.' + key for key in PROJECT_FIELDS)}
                   FROM matter_events AS e JOIN records AS r ON r.id=e.record_id
                   LEFT JOIN project_record_links AS l ON l.record_id=r.id
                   LEFT JOIN projects AS p ON p.id=l.project_id
                   LEFT JOIN project_workflows AS w ON w.project_id=p.id"""
NOTE_FILTER = "typeof(request_key)='blob' AND substr(request_key,1,length(:prefix))=:prefix"


def _view(row):
    note = {"id": row["event_id"], "event_date": row["event_date"], "note": row["note"],
            "project": {key: row[key] for key in PROJECT_FIELDS}}
    if row["project_deleted_at"] is not None:
        note["linked_to_deleted_project"] = True
    elif row["stage_snapshot"] and row["stage_project_id"] == row["managed_project_id"]:
        note["stage"] = resolve_stage(read_stages(row["stage_palette"]), json.loads(row["stage_snapshot"]))
    return note


def _note_text(note):
    if not isinstance(note, str) or not 0 < len(note.strip()) <= 10000:
        raise StoreError("请填写随心记内容，最多 10000 个字符。")
    return note.strip()


class QuickNotes:
    def __init__(self, store):
        self.store = store

    def list(self, page=1, record_id=None):
        where = " WHERE typeof(e.request_key)='blob' AND substr(e.request_key,1,length(:prefix))=:prefix"
        params = {"prefix": KEY_PREFIX, "limit": PAGE_SIZE + 1, "offset": min((page - 1) * PAGE_SIZE, 2**63 - 1)}
        if record_id is not None:
            where += " AND e.record_id=:record_id"
            params["record_id"] = record_id
        with self.store._session() as db:
            rows = db.execute(SELECT_NOTES + where + " ORDER BY e.event_date DESC,e.id DESC LIMIT :limit OFFSET :offset",
                              params).fetchall()
        return {"items": [_view(row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}

    def create(self, record_id, event_date, note, request_id, *, stage_id=None):
        note = _note_text(note)
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise StoreError("随心记请求编号无效。")
        data = {"event_date": _date(event_date), "note": note, "payment": None, "promise_date": None}
        request = {"record_id": record_id, **data}
        if stage_id is not None:
            request["stage_id"] = stage_id
        fingerprint = _request_hash(request)
        # A timeline client's TEXT key cannot collide with this internal BLOB key.
        key = KEY_PREFIX + request_id.encode("utf-8")
        with self.store._session() as db:
            record = self.store._row(db, record_id)
            _kind(record["kind"])
            if db.execute("SELECT 1 FROM deleted_matter_events WHERE request_key=?", (key,)).fetchone():
                raise StoreError("该随心记已删除。", 410)
            existing = db.execute("""SELECT id,initial_hash FROM matter_events
                                     WHERE typeof(request_key)='blob' AND request_key=?""", (key,)).fetchone()
            if existing:
                if existing["initial_hash"] != fingerprint:
                    raise StoreError("此请求编号已用于其他随心记。", 409)
                event_id = existing["id"]
            else:
                if stage_id is not None:
                    stage_project_id, snapshot = record_stage_snapshot(db, record_id, stage_id)
                    data.update(stage_project_id=stage_project_id, stage_snapshot=snapshot)
                event_id = _insert_event(db, record_id, key, fingerprint, data)
            return _view(db.execute(SELECT_NOTES + " WHERE e.id=?", (event_id,)).fetchone())

    def update(self, note_id, event_date, note, *, stage_id=None):
        params = {"id": note_id, "date": _date(event_date), "note": _note_text(note), "prefix": KEY_PREFIX}
        with self.store._session() as db:
            row = db.execute(f"""SELECT record_id,event_date,stage_project_id,stage_snapshot FROM matter_events
                WHERE id=:id AND {NOTE_FILTER}""", params).fetchone()
            if row is None:
                raise StoreError("随心记已删除或不存在。", 404)
            if row["event_date"] != params["date"]:
                from .finance import require_unbooked_legacy_event
                require_unbooked_legacy_event(db, note_id)
            project_id, snapshot = row["stage_project_id"], row["stage_snapshot"]
            if stage_id is not None:
                project_id, snapshot = record_stage_snapshot(db, row["record_id"], stage_id, row)
            db.execute("""UPDATE matter_events SET event_date=:date,note=:note,stage_project_id=:project_id,
                stage_snapshot=:snapshot WHERE id=:id""", {**params, "project_id": project_id, "snapshot": snapshot})
            db.execute("UPDATE records SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (row["record_id"],))
            return _view(db.execute(SELECT_NOTES + " WHERE e.id=?", (note_id,)).fetchone())

    def delete(self, note_id):
        params = {"id": note_id, "prefix": KEY_PREFIX}
        with self.store._session() as db:
            if db.execute(f"SELECT 1 FROM deleted_matter_events WHERE id=:id AND {NOTE_FILTER}", params).fetchone():
                return {"deleted": True}
            row = db.execute(f"""INSERT INTO deleted_matter_events(id,record_id,request_key)
                SELECT id,record_id,request_key FROM matter_events WHERE id=:id AND {NOTE_FILTER}
                RETURNING record_id""", params).fetchone()
            if row is None:
                raise StoreError("随心记已删除或不存在。", 404)
            db.execute("DELETE FROM matter_events WHERE id=?", (note_id,))
            db.execute("UPDATE records SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (row["record_id"],))
            return {"deleted": True}
