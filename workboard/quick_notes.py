"""Project-linked notes sharing their original event with the matter timeline."""

from .store import StoreError, _date, _insert_event, _kind, _request_hash
from .todos import PROJECT_FIELDS


PAGE_SIZE = 12
KEY_PREFIX = b"quick-note:"
SELECT_NOTES = f"""SELECT e.id AS event_id, e.event_date, e.note, {', '.join('r.' + key for key in PROJECT_FIELDS)}
                   FROM matter_events AS e JOIN records AS r ON r.id=e.record_id"""


def _view(row):
    return {"id": row["event_id"], "event_date": row["event_date"], "note": row["note"],
            "project": {key: row[key] for key in PROJECT_FIELDS}}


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

    def create(self, record_id, event_date, note, request_id):
        if not isinstance(note, str) or not 0 < len(note.strip()) <= 10000:
            raise StoreError("请填写随心记内容，最多 10000 个字符。")
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise StoreError("随心记请求编号无效。")
        data = {"event_date": _date(event_date), "note": note.strip(), "payment": None, "promise_date": None}
        fingerprint = _request_hash({"record_id": record_id, **data})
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
                event_id = _insert_event(db, record_id, key, fingerprint, data)
            return _view(db.execute(SELECT_NOTES + " WHERE e.id=?", (event_id,)).fetchone())
