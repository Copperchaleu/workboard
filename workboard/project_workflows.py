"""Local persistence for project stages, workflow history and project-only notes."""

import datetime as dt
import json

from .store import StoreError, _record_timeline_addition


DEFAULT_STAGES = [
    {"id": "review", "name": "合同审核", "color": "#2563EB"},
    {"id": "performance", "name": "业务执行", "color": "#0891B2"},
    {"id": "collection", "name": "法务催款", "color": "#D97706"},
    {"id": "litigation", "name": "诉讼仲裁", "color": "#7C3AED"},
    {"id": "archive", "name": "结项归档", "color": "#15803D"},
]
DEFAULT_STAGE_COLORS = {stage["id"]: stage["color"] for stage in DEFAULT_STAGES}
NEUTRAL_STAGE_COLOR = "#64748B"


def init_project_workflows(store):
    with store._session() as db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS project_workflows (
                project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                stages TEXT NOT NULL, current_stage_id TEXT, archived_at TEXT);
            CREATE TABLE IF NOT EXISTS project_stage_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                event_date TEXT NOT NULL, from_id TEXT, from_name TEXT, to_id TEXT, to_name TEXT,
                from_color TEXT, to_color TEXT);
            CREATE INDEX IF NOT EXISTS project_stage_history_project ON project_stage_history(project_id);
            CREATE TABLE IF NOT EXISTS project_hidden_timeline (
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                activity_type TEXT NOT NULL, source_id INTEGER NOT NULL,
                PRIMARY KEY(project_id,activity_type,source_id));
            CREATE TABLE IF NOT EXISTS project_record_status (
                record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
                status TEXT NOT NULL CHECK(status IN ('active','closed','transferred')));
            CREATE TABLE IF NOT EXISTS project_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                event_date TEXT NOT NULL, note TEXT NOT NULL,
                request_key TEXT NOT NULL UNIQUE, initial_hash TEXT NOT NULL, stage_snapshot TEXT,
                record_kind TEXT, category TEXT, promise_date TEXT, appointment_date TEXT,
                deleted INTEGER NOT NULL DEFAULT 0 CHECK(deleted IN (0,1)));
            CREATE INDEX IF NOT EXISTS project_notes_project ON project_notes(project_id,event_date DESC,id DESC);
        """)
        for table, fields in (("project_workflows", ("archived_at",)),
                              ("project_stage_history", ("from_color", "to_color")),
                              ("project_notes", ("stage_snapshot", "record_kind", "category", "promise_date", "appointment_date"))):
            columns = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
            for field in fields:
                if field not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT")
        # Older forms fell back to a project note when no case was registered.
        notes = db.execute("""SELECT id,stage_snapshot FROM project_notes
            WHERE record_kind IS NULL AND stage_snapshot IS NOT NULL""").fetchall()
        db.executemany("UPDATE project_notes SET record_kind='litigation' WHERE id=?",
                       ((row["id"],) for row in notes if json.loads(row["stage_snapshot"])["id"] == "litigation"))
        stages = stage_template(db)
        db.execute("""INSERT INTO project_workflows(project_id,stages,current_stage_id)
            SELECT id,?,? FROM projects WHERE id NOT IN (SELECT project_id FROM project_workflows)""",
                   initial_workflow(stages))


def stage_data(stage_id, name, color=None):
    return {"id": stage_id, "name": name, "color": color or DEFAULT_STAGE_COLORS.get(stage_id, NEUTRAL_STAGE_COLOR)}


def normalize_stages(stages, previous):
    previous_colors = {stage["id"]: stage["color"] for stage in previous}
    values = [stage_data(stage.id.strip(), stage.name.strip(),
                         stage.color.upper() if stage.color else previous_colors.get(stage.id.strip()))
              for stage in stages]
    if any(not stage["id"] or not stage["name"] for stage in values):
        raise StoreError("项目阶段须填写编号和名称。")
    if len({stage["id"] for stage in values}) != len(values):
        raise StoreError("项目阶段编号不能重复。")
    return values


def stage_template(db):
    saved = db.execute("SELECT value FROM settings WHERE key='project_stage_template'").fetchone()
    return read_stages(saved[0]) if saved else DEFAULT_STAGES


def save_stage_template(db, stages):
    db.execute("""INSERT INTO settings(key,value) VALUES('project_stage_template', ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (json.dumps(stages, ensure_ascii=False),))


def initial_workflow(stages):
    return json.dumps(stages, ensure_ascii=False), stages[0]["id"] if stages else None


def read_stages(stages_json):
    return [stage_data(stage["id"], stage["name"], stage.get("color")) for stage in json.loads(stages_json)]


def workflow(row):
    stages = read_stages(row["stages"])
    selected_id = row["current_stage_id"]
    current = next((stage for stage in stages if stage["id"] == selected_id), None)
    return {"stages": stages, "current_stage": current, "current_stage_id": selected_id}


def save_workflow(db, project_id, stages, selected_id, *, preserve_selection):
    previous = workflow(db.execute("SELECT * FROM project_workflows WHERE project_id=?", (project_id,)).fetchone())
    stages = normalize_stages(stages, previous["stages"])
    previous_stage = previous["current_stage"]
    if preserve_selection:
        selected_id = previous["current_stage_id"]
    selected = next((stage for stage in stages if stage["id"] == selected_id), None)
    if selected_id is not None and selected is None and not preserve_selection:
        raise StoreError("当前阶段须在项目阶段列表中。")
    db.execute("UPDATE project_workflows SET stages=?,current_stage_id=? WHERE project_id=?",
               (json.dumps(stages, ensure_ascii=False), selected["id"] if selected else None, project_id))
    before, after = previous_stage or {}, selected or {}
    if (before.get("id"), before.get("name")) != (after.get("id"), after.get("name")):
        history = db.execute("""INSERT INTO project_stage_history(project_id,event_date,from_id,from_name,to_id,to_name,
            from_color,to_color) VALUES(?,?,?,?,?,?,?,?)""",
                   (project_id, dt.date.today().isoformat(), before.get("id"), before.get("name"),
                    after.get("id"), after.get("name"), before.get("color"), after.get("color")))
        _record_timeline_addition(db, "project_stage_history", history.lastrowid)


def resolve_stage(stages, snapshot):
    return next((stage for stage in stages if stage["id"] == snapshot["id"]), snapshot)


def stage_snapshot(stages_json, stage_id, previous_snapshot=None):
    stages = read_stages(stages_json) if stages_json is not None else ()
    stage = next((stage for stage in stages if stage["id"] == stage_id), None)
    if stage is not None:
        return json.dumps(stage, ensure_ascii=False)
    if previous_snapshot and json.loads(previous_snapshot)["id"] == stage_id:
        return previous_snapshot
    raise StoreError("所选阶段须在此项目的阶段列表中。")


def record_stage_snapshot(db, record_id, stage_id, previous=None):
    row = db.execute("""SELECT w.project_id,w.stages FROM project_record_links AS link
        JOIN project_workflows AS w ON w.project_id=link.project_id
        JOIN projects AS p ON p.id=w.project_id
        WHERE link.record_id=? AND p.deleted_at IS NULL""", (record_id,)).fetchone()
    if row is None:
        raise StoreError("关联项目后方可设置进展阶段。")
    previous_snapshot = previous["stage_snapshot"] if previous and previous["stage_project_id"] == row["project_id"] else None
    return row["project_id"], stage_snapshot(row["stages"], stage_id, previous_snapshot)
