"""Project management over the original ledger records and their dated activities."""

import datetime as dt
import json
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .project_workflows import (init_project_workflows, initial_workflow, normalize_stages, read_stages,
                                resolve_stage, save_stage_template, save_workflow, stage_data, stage_snapshot,
                                stage_template, workflow)
from .quick_notes import KEY_PREFIX
from .store import (INSTITUTION_FIELDS, MATTER_KINDS, PROJECT_CONTACT_FIELDS, Priority, StoreError, _date, _display_money,
                    _event_files, _link_project_record, _money, _record_timeline_addition, _request_hash, _subject_name)
from .todos import create_project_note_todo, project_note_todo


Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
BodyIdentifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
StageIdentifier = Annotated[str, Field(min_length=1, max_length=128)]
ProjectStatus = Literal["pending", "active", "paused", "done"]
RecordStatus = Literal["active", "closed", "transferred"]
MatterKind = Literal["collection", "litigation"]
GeneratedCard = Literal["stage_change", "milestone", "contract_version", "hearing", "appointment", "project_appointment", "receipt"]
PROJECT_FIELDS = ("subject", "company", "title", "project_number", "status", "note")
RECORD_FIELDS = ("id", "kind", "title", "subject", "company", "contract_number", "contract_type", "date",
                 "hearing_date", "progress", "priority", "status", "sales", "sales_name", "sales_contact")
ACTIVITY_TYPES = "('event','quick_note','project_note')"

LINKED_RECORDS = """
WITH active_projects AS (
    SELECT id FROM projects WHERE deleted_at IS NULL AND (:project_id IS NULL OR id=:project_id)
), linked AS (
    SELECT l.project_id,r.id,r.kind,r.date,r.hearing_date,r.contract_number,r.contract_type,
        COALESCE(NULLIF(r.title,''),NULLIF(r.contract_type,''),NULLIF(r.contract_number,''),'未命名记录') AS title,
        r.subject,r.company,r.amount,r.progress,r.priority,r.parent_contract_id,r.case_number,
        r.sales,r.sales_name,r.sales_contact,r.court_name,r.court_contact_name,r.court_contact,
        CASE WHEN r.kind IN ('litigation','collection') THEN COALESCE(s.status,'active') END AS status
    FROM project_record_links AS l JOIN records AS r ON r.id=l.record_id
    LEFT JOIN project_record_status AS s ON s.record_id=r.id
    WHERE l.project_id IN (SELECT id FROM active_projects)
)
"""
TIMELINE = LINKED_RECORDS + """
, activities(project_id,date,type,source_id,record_id,record_kind,record_number,title,note,payment,
           promise_date,precedence,from_id,from_name,to_id,to_name,category,appointment_date,version_status) AS (
    SELECT project_id,date,'milestone',id,id,kind,contract_number,title,'',NULL,NULL,2,NULL,NULL,NULL,NULL,NULL,NULL,NULL
        FROM linked
    UNION ALL
    SELECT project_id,hearing_date,'hearing',id,id,kind,contract_number,title,'',NULL,NULL,1,NULL,NULL,NULL,NULL,NULL,NULL,NULL
        FROM linked WHERE kind='litigation' AND hearing_date IS NOT NULL AND hearing_date!=''
    UNION ALL
    SELECT r.project_id,e.event_date,
        CASE WHEN typeof(e.request_key)='blob' AND substr(e.request_key,1,length(:note_prefix))=:note_prefix
             THEN 'quick_note' ELSE 'event' END,
        e.id,r.id,r.kind,r.contract_number,r.title,e.note,CASE WHEN f.id IS NULL THEN e.payment END,
        e.promise_date,3,NULL,NULL,NULL,NULL,
        e.category,e.appointment_date,NULL
        FROM linked AS r JOIN matter_events AS e ON e.record_id=r.id
        LEFT JOIN project_finance_receipts AS f ON f.legacy_event_id=e.id
        WHERE f.id IS NULL OR e.note!='' OR e.promise_date IS NOT NULL OR e.category!='' OR e.appointment_date IS NOT NULL
            OR EXISTS(SELECT 1 FROM matter_event_files AS file WHERE file.event_id=e.id)
    UNION ALL
    SELECT r.project_id,e.appointment_date,'appointment',e.id,r.id,r.kind,r.contract_number,r.title,'',
        NULL,NULL,1,NULL,NULL,NULL,NULL,e.category,e.appointment_date,NULL
        FROM linked AS r JOIN matter_events AS e ON e.record_id=r.id
        WHERE r.kind='litigation' AND e.appointment_date IS NOT NULL
    UNION ALL
    SELECT r.project_id,v.date,'contract_version',v.id,r.id,r.kind,r.contract_number,v.title,v.note,
        NULL,NULL,3,NULL,NULL,NULL,NULL,NULL,NULL,v.status
        FROM linked AS r JOIN contract_versions AS v ON v.record_id=r.id WHERE NOT v.deleted
    UNION ALL
    SELECT f.project_id,f.received_date,'receipt',f.id,NULL,NULL,NULL,'到账登记',f.note,
        f.amount,NULL,5,NULL,NULL,NULL,NULL,NULL,NULL,NULL
        FROM project_finance_receipts AS f WHERE f.project_id IN (SELECT id FROM active_projects)
    UNION ALL
    SELECT project_id,event_date,'project_note',id,NULL,record_kind,NULL,
        CASE record_kind WHEN 'collection' THEN '法催记录' WHEN 'litigation' THEN '案件进展' ELSE '项目随心记' END,
        note,NULL,promise_date,4,NULL,NULL,NULL,NULL,category,appointment_date,NULL
        FROM project_notes WHERE NOT deleted AND project_id IN (SELECT id FROM active_projects)
    UNION ALL
    SELECT project_id,appointment_date,'project_appointment',id,NULL,record_kind,NULL,'开庭或仲裁',
        '',NULL,NULL,1,NULL,NULL,NULL,NULL,category,appointment_date,NULL
        FROM project_notes WHERE NOT deleted AND record_kind='litigation' AND appointment_date IS NOT NULL
            AND project_id IN (SELECT id FROM active_projects)
    UNION ALL
    SELECT project_id,event_date,'stage_change',id,NULL,NULL,NULL,'项目阶段变更',
        COALESCE(from_name,'未设置') || ' → ' || COALESCE(to_name,'未设置'),NULL,NULL,5,
        from_id,from_name,to_id,to_name,NULL,NULL,NULL
        FROM project_stage_history WHERE project_id IN (SELECT id FROM active_projects)
), timeline AS (
    SELECT a.*,w.stages AS stage_palette,COALESCE(n.stage_snapshot,e.stage_snapshot) AS stage_snapshot,
        h.from_color,h.to_color,added.position AS added_order
    FROM activities AS a JOIN project_workflows AS w ON w.project_id=a.project_id
    LEFT JOIN project_stage_history AS h ON a.type='stage_change' AND a.source_id=h.id
    LEFT JOIN project_notes AS n ON a.type IN ('project_note','project_appointment') AND a.source_id=n.id
    LEFT JOIN matter_events AS e ON a.type IN ('event','quick_note','appointment')
        AND a.source_id=e.id AND e.stage_project_id=a.project_id
    LEFT JOIN project_timeline_order AS added ON added.source_id=a.source_id AND added.source_table=CASE
        WHEN a.type IN ('milestone','hearing') THEN 'project_record_links'
        WHEN a.type IN ('event','quick_note','appointment') THEN 'matter_events'
        WHEN a.type IN ('project_note','project_appointment') THEN 'project_notes'
        WHEN a.type='stage_change' THEN 'project_stage_history'
        WHEN a.type='contract_version' THEN 'contract_versions'
        WHEN a.type='receipt' THEN 'project_finance_receipts'
    END
)
"""
TIMELINE_ORDER = "date DESC,precedence DESC,source_id DESC,type"
HIDDEN_CARD = """EXISTS(
    SELECT 1 FROM project_hidden_timeline AS hidden WHERE hidden.project_id=timeline.project_id
        AND hidden.activity_type=timeline.type AND hidden.source_id=timeline.source_id
)"""
PROJECT_SELECT = """SELECT p.*,w.stages,w.current_stage_id,w.archived_at
    FROM projects AS p JOIN project_workflows AS w ON w.project_id=p.id WHERE p.deleted_at IS NULL"""


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectForm(Form):
    subject: str = ""
    title: str = Field(max_length=200)
    company: str = Field(default="", max_length=200)
    project_number: str = Field(default="", max_length=100)
    status: ProjectStatus = "pending"
    note: str = Field(default="", max_length=10000)
    contract_amount: str | None = None
    priority: Priority | Literal[""] | None = None
    owner_name: str = Field(default="", max_length=200)
    owner_contact: str = Field(default="", max_length=500)
    counterparty_contact_name: str = Field(default="", max_length=200)
    counterparty_contact: str = Field(default="", max_length=500)
    court_name: str = Field(default="", max_length=200)
    court_contact_name: str = Field(default="", max_length=200)
    court_contact: str = Field(default="", max_length=500)


class CreateProject(ProjectForm):
    request_id: str = Field(min_length=1, max_length=128)


class ProjectStar(Form):
    starred: StrictBool


class ProgressExport(Form):
    project_ids: list[BodyIdentifier] = Field(min_length=1)
    start_date: str
    end_date: str


class Stage(Form):
    id: str = Field(max_length=128)
    name: str = Field(max_length=200)
    color: str | None = Field(default=None, min_length=7, max_length=7, pattern=r"^#[0-9A-Fa-f]{6}$")


class StageTemplate(Form):
    stages: list[Stage]


class ProjectStages(StageTemplate):
    current_stage_id: str | None = Field(default=None, max_length=128)


class ProjectRecordStatus(Form):
    status: RecordStatus


class ProjectArchive(Form):
    archived: StrictBool


class ProjectNoteForm(Form):
    event_date: str
    note: str = Field(max_length=10000)
    stage_id: StageIdentifier | None = None
    category: str = Field(default="", max_length=100)
    promise_date: str | None = None
    appointment_date: str | None = None


class ProjectNoteEdit(ProjectNoteForm):
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    add_to_todos: Literal[False] = False


class ProjectNoteCreate(ProjectNoteForm):
    request_id: str = Field(min_length=1, max_length=128)
    record_kind: MatterKind | None = None
    add_to_todos: StrictBool = False
    todo_title: str | None = Field(default=None, max_length=200)
    todo_due_date: str | None = None


def _project(row):
    return {"id": row["id"], **{key: row[key] for key in (*PROJECT_FIELDS, *PROJECT_CONTACT_FIELDS)},
            "contract_amount": _display_money(row["contract_amount"]), "priority": row["priority"],
            "starred": bool(row["starred"])}


def _timeline_item(row):
    item = {
        "id": f"{row['type']}:{row['source_id']}",
        "date": row["date"], "type": row["type"], "title": row["title"],
        "note": row["note"], "payment": _display_money(row["payment"]),
        "promise_date": row["promise_date"], "record_id": row["record_id"],
        "record_kind": row["record_kind"], "record_number": row["record_number"],
    }
    if item["type"] == "project_note":
        item["note_id"] = row["source_id"]
    if row["added_order"] is not None:
        item["added_order"] = row["added_order"]
    if item["type"] == "contract_version":
        item.update(version_id=row["source_id"], version_status=row["version_status"])
    for key in ("category", "appointment_date"):
        if row[key]:
            item[key] = row[key]
    if item["type"] == "stage_change":
        stages = read_stages(row["stage_palette"])
        for key in ("from", "to"):
            stage_id = row[f"{key}_id"]
            if not stage_id:
                item[f"{key}_stage"] = None
                continue
            snapshot = stage_data(stage_id, row[f"{key}_name"], row[f"{key}_color"])
            item[f"{key}_stage"] = {**snapshot, "color": resolve_stage(stages, snapshot)["color"]}
        item["stage"] = item["to_stage"]
    elif row["stage_snapshot"]:
        item["stage"] = resolve_stage(read_stages(row["stage_palette"]), json.loads(row["stage_snapshot"]))
    return item


def _timeline_items(db, rows):
    attachments = _event_files(db, (row["source_id"] for row in rows if row["type"] in ("event", "quick_note")))
    result = []
    for row in rows:
        item = _timeline_item(row)
        if row["type"] in ("event", "quick_note") and row["source_id"] in attachments:
            item["attachments"] = attachments[row["source_id"]]
        result.append(item)
    return result


def _legacy_plans(db, project_id):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_milestones'").fetchone():
        return []
    return [dict(row) for row in db.execute("""SELECT id,title,planned_date,completed_date,status
        FROM project_milestones WHERE project_id=? ORDER BY position,id""", (project_id,))]


def _title(value, label):
    title = value.strip()
    if not title:
        raise StoreError(f"请填写{label}。")
    return title


def _summary_order(project):
    milestone = (project["latest_milestone"] or {}).get("date", "")
    activity = (project["latest_activity"] or {}).get("date", "")
    return max(milestone, activity), project["id"]


def _parameters(project_id):
    return {"project_id": project_id, "note_prefix": KEY_PREFIX, "today": dt.date.today().isoformat()}


def _fill_project_records(db, projects, params):
    from .finance import matter_finance_totals

    finance = matter_finance_totals(db, params["project_id"])
    payments = {}
    # Sum in Python, as on the original ledger, to preserve integer precision even
    # when a series of individually valid payments exceed SQLite's integer range.
    for row in db.execute(LINKED_RECORDS + """
        SELECT r.id,e.payment FROM linked AS r JOIN matter_events AS e ON e.record_id=r.id
        WHERE r.status IS NOT NULL AND e.payment IS NOT NULL""", params):
        payments[row["id"]] = payments.get(row["id"], 0) + row["payment"]

    rows = db.execute(LINKED_RECORDS + """SELECT r.*,e.event_date AS communication_date,e.note AS communication_note,
        v.status AS version_status,v.number AS version_number,NULLIF(v.date,'') AS version_date,
        (SELECT COUNT(*) FROM contract_archives WHERE contract_id=r.id) AS archive_count,
        (SELECT m.promise_date FROM matter_events AS m WHERE r.kind='collection' AND m.record_id=r.id
         AND m.promise_date IS NOT NULL AND m.event_date<=:today ORDER BY m.event_date DESC,m.id DESC LIMIT 1) AS next_promise_date
        FROM linked AS r LEFT JOIN matter_events AS e ON r.status IS NOT NULL AND e.id=(
            SELECT m.id FROM matter_events AS m WHERE m.record_id=r.id
            AND trim(m.note,char(9,10,11,12,13,32,160,12288))!=''
            ORDER BY event_date DESC,id DESC LIMIT 1)
        LEFT JOIN contract_versions AS v ON r.kind='contract' AND v.id=(
            SELECT c.id FROM contract_versions AS c WHERE c.record_id=r.id AND NOT c.deleted ORDER BY c.number DESC LIMIT 1)
        ORDER BY r.date DESC,r.id DESC""", params)
    for row in rows:
        record = {field: row[field] for field in RECORD_FIELDS}
        communication = ({"event_date": row["communication_date"], "note": row["communication_note"]}
                         if row["communication_date"] is not None else None)
        record.update(amount=_display_money(row["amount"]), latest_communication=communication,
                      recovered_amount=_display_money(payments.get(row["id"], 0)) if row["status"] else None,
                      finance=finance.get(row["id"]))
        if row["kind"] == "contract":
            record.update({field: row[field] for field in (
                "version_status", "version_number", "version_date", "archive_count", "parent_contract_id")})
        if row["kind"] == "litigation":
            record.update({field: row[field] for field in ("case_number", *INSTITUTION_FIELDS)})
        if row["kind"] == "collection":
            record["next_promise_date"] = row["next_promise_date"]
        projects[row["project_id"]]["records"].append(record)


def _fill_project_todos(db, projects, params):
    next_todos = db.execute("""
        WITH open_todos AS (
            SELECT t.id,t.title,t.due_date,t.done,t.record_id,COALESCE(t.project_id,l.project_id) AS project_id
            FROM todos AS t LEFT JOIN project_record_links AS l ON l.record_id=t.record_id
            WHERE NOT t.done AND t.parent_id IS NULL
        ), ranked AS (
            SELECT *,ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY due_date IS NULL,due_date,id DESC) AS rank
            FROM open_todos WHERE project_id IN (
                SELECT id FROM projects WHERE deleted_at IS NULL AND (:project_id IS NULL OR id=:project_id)
            )
        ) SELECT id,title,due_date,done,record_id,project_id FROM ranked WHERE rank=1
    """, params)
    for row in next_todos:
        task = dict(row)
        task["done"] = bool(task["done"])
        projects[task.pop("project_id")]["next_todo"] = task


def _fill_project_activity(db, projects, params):
    rows = db.execute(TIMELINE + f""", matter_activity AS (
        SELECT * FROM timeline WHERE record_kind IN ('collection','litigation') AND type IN {ACTIVITY_TYPES}
            AND date<=:today AND (note!='' OR category!='' OR promise_date IS NOT NULL OR appointment_date IS NOT NULL)
    ), summary_activity AS (
        SELECT *,CASE WHEN type IN ('hearing','appointment','project_appointment') THEN 'next_hearing'
                      WHEN type='milestone' THEN 'latest_milestone' ELSE 'latest_activity' END AS field
        FROM timeline
        WHERE (type='milestone' AND date!='') OR (type IN {ACTIVITY_TYPES} AND date<=:today)
            OR (type IN ('contract_version','receipt') AND date!='' AND date<=:today)
            OR (type IN ('hearing','appointment') AND date>=:today
                AND record_id IN (SELECT id FROM linked WHERE status='active'))
            OR (type='project_appointment' AND date>=:today)
        UNION ALL SELECT *, 'latest_' || record_kind || '_activity' FROM matter_activity
        UNION ALL SELECT *, 'next_collection_promise_date' FROM matter_activity
            WHERE record_kind='collection' AND promise_date IS NOT NULL
                AND (record_id IS NULL OR record_id IN (SELECT id FROM linked WHERE status='active'))
    ), ranked AS (
        SELECT *,ROW_NUMBER() OVER (PARTITION BY project_id,field
                   ORDER BY CASE WHEN field='next_hearing' THEN date END,{TIMELINE_ORDER}) AS rank
        FROM summary_activity
    ) SELECT * FROM ranked WHERE rank=1""", params).fetchall()
    for row, activity in zip(rows, _timeline_items(db, rows)):
        field = row["field"]
        projects[row["project_id"]][field] = activity["promise_date"] if field == "next_collection_promise_date" else activity


def _project_views(db, project_id=None):
    params = _parameters(project_id)
    condition = " AND p.id=:project_id" if project_id is not None else ""
    projects = {}
    for row in db.execute(PROJECT_SELECT + condition, params):
        state = workflow(row)
        project = {**_project(row), "current_stage": state["current_stage"], "records": [], "latest_milestone": None,
                   "latest_activity": None, "latest_collection_activity": None, "latest_litigation_activity": None,
                   "next_collection_promise_date": None,
                   "next_todo": None, "next_hearing": None, "archived_at": row["archived_at"]}
        if project_id is not None:
            project.update(state)
        projects[row["id"]] = project
    if projects:
        _fill_project_records(db, projects, params)
        _fill_project_todos(db, projects, params)
        _fill_project_activity(db, projects, params)
    return projects


def _project_detail(db, project_id):
    project = _project_views(db, project_id).get(project_id)
    if project is None:
        raise StoreError("项目管理中的项目不存在。", 404)
    rows = db.execute(TIMELINE + f"""SELECT timeline.*, {HIDDEN_CARD} AS hidden
        FROM timeline ORDER BY {TIMELINE_ORDER}""", _parameters(project_id)).fetchall()
    # Use every underlying receipt, including those removed from the display.
    displayed = [row for row in rows if not row["hidden"]]
    received = sum(row["payment"] for row in rows if row["payment"] is not None)
    return {**project, "received_amount": _display_money(received), "timeline": _timeline_items(db, displayed),
            "legacy_plans": _legacy_plans(db, project_id)}


def _project_note(db, project_id, note_id):
    row = db.execute(TIMELINE + " SELECT * FROM timeline WHERE type='project_note' AND source_id=:note_id",
                     {**_parameters(project_id), "note_id": note_id}).fetchone()
    if row is None:
        raise StoreError("随心记已删除或不存在。", 404)
    return _timeline_item(row)


def _project_note_fields(form, kind, previous=None):
    category = form.category.strip()
    promise_date = _date(form.promise_date) if form.promise_date else None
    appointment_date = _date(form.appointment_date) if form.appointment_date else None
    if previous is not None:
        if "category" not in form.model_fields_set:
            category = previous["category"] or ""
        if "promise_date" not in form.model_fields_set:
            promise_date = previous["promise_date"]
        if "appointment_date" not in form.model_fields_set:
            appointment_date = previous["appointment_date"]
    if category and kind not in MATTER_KINDS:
        raise StoreError("业务节点适用于法催记录和案件进展。", 422)
    if promise_date and kind != "collection":
        raise StoreError("承诺付款日期适用于法催记录。", 422)
    if appointment_date and kind != "litigation":
        raise StoreError("庭期用于诉讼仲裁进展。", 422)
    return category, promise_date, appointment_date


class Projects:
    def __init__(self, store):
        self.store = store

    def list(self):
        with self.store._session() as db:
            self.store._settle(db)
            return sorted(_project_views(db).values(), key=_summary_order, reverse=True)

    def detail(self, project_id):
        with self.store._session() as db:
            self.store._settle(db)
            return _project_detail(db, project_id)

    def gantt(self):
        params = _parameters(None)
        with self.store._session() as db:
            self.store._settle(db)
            items = {row["id"]: {"project_id": row["id"], "first_activity_date": None, "stage_changes": [], "activities": []}
                     for row in db.execute("SELECT id FROM projects WHERE deleted_at IS NULL ORDER BY id")}
            rows = db.execute(TIMELINE + f"""SELECT * FROM timeline WHERE date != '' AND date<=:today
                AND (type='stage_change' OR (NOT {HIDDEN_CARD} AND
                    (type IN {ACTIVITY_TYPES} OR type IN ('milestone','contract_version','receipt'))))
                ORDER BY date,COALESCE(added_order,0),source_id,type""", params)
            for row in rows:
                schedule = items[row["project_id"]]
                activity = _timeline_item(row)
                fields = {"date": activity["date"], "added_order": activity.get("added_order")}
                if activity["type"] == "stage_change":
                    schedule["stage_changes"].append({**fields, "from_stage": activity["from_stage"], "stage": activity["to_stage"]})
                    continue
                if schedule["first_activity_date"] is None:
                    schedule["first_activity_date"] = activity["date"]
                stage = activity.get("stage")
                if stage is None:
                    kind = activity["record_kind"]
                    if kind == "contract":
                        stage_id = "review"
                    elif kind in MATTER_KINDS and activity["type"] != "milestone":
                        stage_id = kind
                    else:
                        stage_id = None
                    if stage_id is not None:
                        stage = next((value for value in read_stages(row["stage_palette"]) if value["id"] == stage_id), None)
                label = activity["note"].strip() or activity.get("category")
                if not label and activity["payment"] is not None:
                    label = f"到账 {activity['payment']} 万元"
                label = label or activity["title"]
                schedule["activities"].append({**fields, "id": activity["id"], "stage": stage,
                                               "label": label if len(label) <= 240 else label[:239] + "…"})
        return {"as_of": params["today"], "items": list(items.values())}

    def set_star(self, project_id, starred):
        with self.store._session() as db:
            updated = db.execute("UPDATE projects SET starred=? WHERE id=? AND deleted_at IS NULL",
                                 (int(starred), project_id))
            if not updated.rowcount:
                raise StoreError("项目管理中的项目不存在。", 404)
            return {"starred": starred}

    def export_progress(self, project_ids, start_date, end_date):
        from .project_exports import build_progress_workbook

        entries = []
        with self.store._session() as db:
            self.store._settle(db)
            for project_id in dict.fromkeys(project_ids):
                row = db.execute(PROJECT_SELECT + " AND p.id=?", (project_id,)).fetchone()
                if row is None:
                    raise StoreError("所选项目已不存在，请刷新列表后重新勾选。", 404)
                project = {**_project(row), "current_stage": workflow(row)["current_stage"]}
                params = {**_parameters(project_id), "start": start_date, "end": end_date}
                cards = db.execute(TIMELINE + f"""SELECT * FROM timeline
                    WHERE date BETWEEN :start AND :end AND NOT {HIDDEN_CARD}
                    ORDER BY {TIMELINE_ORDER}""", params)
                entries.append((project, [_timeline_item(card) for card in cards]))
        return build_progress_workbook(entries, start_date, end_date)

    def recent_progress(self):
        with self.store._session() as db:
            self.store._settle(db)
            rows = db.execute(TIMELINE + f"""
                SELECT t.*,p.title AS project_title FROM timeline AS t JOIN projects AS p ON p.id=t.project_id
                WHERE t.type IN {ACTIVITY_TYPES} AND t.date<=:today
                ORDER BY {TIMELINE_ORDER} LIMIT 12""", _parameters(None)).fetchall()
            return [{**item, "project_id": row["project_id"], "project_title": row["project_title"]}
                    for row, item in zip(rows, _timeline_items(db, rows))]

    def progress_categories(self, kind):
        with self.store._session() as db:
            rows = db.execute("""WITH categories(label,position,event_date) AS (
                SELECT TRIM(n.category), added.position, n.event_date
                FROM project_notes AS n JOIN projects AS p ON p.id=n.project_id
                LEFT JOIN project_timeline_order AS added ON added.source_table='project_notes' AND added.source_id=n.id
                WHERE n.record_kind=:kind AND NOT n.deleted AND p.deleted_at IS NULL
                UNION ALL
                SELECT TRIM(e.category), added.position, e.event_date
                FROM matter_events AS e JOIN records AS r ON r.id=e.record_id
                LEFT JOIN project_timeline_order AS added ON added.source_table='matter_events' AND added.source_id=e.id
                WHERE r.kind=:kind
            ) SELECT label FROM categories WHERE label!='' GROUP BY label
            ORDER BY MAX(position) DESC,MAX(event_date) DESC,label""", {"kind": kind})
            return [row["label"] for row in rows]

    def save(self, form, project_id=None):
        with self.store._session() as db:
            self.store._settle(db)
            data = {field: getattr(form, field).strip() for field in PROJECT_FIELDS}
            contacts = {field: getattr(form, field).strip() for field in PROJECT_CONTACT_FIELDS}
            contract_amount = _money((form.contract_amount or "").strip())
            priority = form.priority or ""
            data["title"] = _title(form.title, "项目名称")
            if data["subject"]:
                subject = _subject_name(form.subject).casefold()
                data["subject"] = next((name for name in self.store._subjects(db) if name.casefold() == subject), "")
                if not data["subject"]:
                    raise StoreError("请从主体设置中选择已配置的所属主体。")
            if project_id is None:
                request_id = _title(form.request_id, "请求编号")
                # Keep request hashes compatible with projects created before optional fields were added.
                request_data = {**data, **{field: value for field, value in contacts.items() if value}}
                if contract_amount is not None:
                    request_data["contract_amount"] = contract_amount
                if priority:
                    request_data["priority"] = priority
                fingerprint = _request_hash(request_data)
                existing = db.execute("SELECT * FROM projects WHERE request_key=?", (request_id,)).fetchone()
                if existing:
                    if existing["deleted_at"] is not None:
                        raise StoreError("这次请求创建的项目已删除。", 410)
                    if existing["initial_hash"] != fingerprint:
                        raise StoreError("此请求已用于其他项目。", 409)
                    return _project(existing)
                project_id = db.execute("""
                    INSERT INTO projects(subject,company,title,project_number,status,note,owner_name,owner_contact,
                        counterparty_contact_name,counterparty_contact,court_name,court_contact_name,court_contact,
                        contract_amount,priority,request_key,initial_hash)
                    VALUES(:subject,:company,:title,:project_number,:status,:note,:owner_name,:owner_contact,
                        :counterparty_contact_name,:counterparty_contact,:court_name,:court_contact_name,:court_contact,
                        :contract_amount,:priority,:request_id,:fingerprint)""",
                    {**data, **contacts, "contract_amount": contract_amount, "priority": priority, "request_id": request_id,
                     "fingerprint": fingerprint}).lastrowid
                db.execute("INSERT INTO project_workflows(project_id,stages,current_stage_id) VALUES(?,?,?)",
                           (project_id, *initial_workflow(stage_template(db))))
            else:
                updates = {field: contacts[field] if field in form.model_fields_set else None
                           for field in PROJECT_CONTACT_FIELDS}
                updates["status"] = data["status"] if "status" in form.model_fields_set else None
                updated = db.execute("""
                    UPDATE projects SET subject=:subject,company=:company,title=:title,project_number=:project_number,
                        status=COALESCE(:status,status),note=:note,owner_name=COALESCE(:owner_name,owner_name),
                        owner_contact=COALESCE(:owner_contact,owner_contact),
                        counterparty_contact_name=COALESCE(:counterparty_contact_name,counterparty_contact_name),
                        counterparty_contact=COALESCE(:counterparty_contact,counterparty_contact),
                        court_name=COALESCE(:court_name,court_name),court_contact_name=COALESCE(:court_contact_name,court_contact_name),
                        court_contact=COALESCE(:court_contact,court_contact),priority=COALESCE(:priority,priority),
                        contract_amount=CASE WHEN :has_contract_amount THEN :contract_amount ELSE contract_amount END
                    WHERE id=:id AND deleted_at IS NULL""",
                    {**data, **updates, "id": project_id, "contract_amount": contract_amount,
                     "priority": priority if "priority" in form.model_fields_set else None,
                     "has_contract_amount": "contract_amount" in form.model_fields_set})
                if not updated.rowcount:
                    raise StoreError("项目管理中的项目不存在。", 404)
            return _project(self.store._project_row(db, project_id))

    def delete(self, project_id):
        with self.store._session() as db:
            updated = db.execute("UPDATE projects SET deleted_at=COALESCE(deleted_at,CURRENT_TIMESTAMP) WHERE id=?",
                                 (project_id,))
            if not updated.rowcount:
                raise StoreError("项目管理中的项目不存在。", 404)
            return {"deleted": True}

    def stage_template(self, form=None):
        with self.store._session() as db:
            if form is not None:
                save_stage_template(db, normalize_stages(form.stages, stage_template(db)))
            return stage_template(db)

    def save_stages(self, project_id, form):
        selected = form.current_stage_id.strip() if form.current_stage_id is not None else None
        with self.store._session() as db:
            self.store._settle(db)
            self.store._project_row(db, project_id)
            save_workflow(db, project_id, form.stages, selected,
                          preserve_selection="current_stage_id" not in form.model_fields_set)
            return _project_detail(db, project_id)

    def save_record_status(self, project_id, record_id, form):
        with self.store._session() as db:
            self.store._settle(db)
            self.store._project_row(db, project_id)
            record = db.execute("""SELECT r.kind FROM records AS r JOIN project_record_links AS l ON l.record_id=r.id
                WHERE l.project_id=? AND l.record_id=?""", (project_id, record_id)).fetchone()
            if record is None:
                raise StoreError("未找到该项目关联的台账记录。", 404)
            if record["kind"] not in MATTER_KINDS:
                raise StoreError("仅催款和诉讼仲裁记录可设置办理状态。")
            db.execute("""INSERT INTO project_record_status(record_id,status) VALUES(?,?)
                ON CONFLICT(record_id) DO UPDATE SET status=excluded.status""", (record_id, form.status))
            return _project_detail(db, project_id)

    def confirm_archive(self, project_id, form):
        with self.store._session() as db:
            self.store._settle(db)
            self.store._project_row(db, project_id)
            if form.archived:
                has_archive = db.execute("""SELECT 1 FROM project_record_links AS l JOIN records AS r ON r.id=l.record_id
                    WHERE l.project_id=? AND r.kind='archive' LIMIT 1""", (project_id,)).fetchone()
                if not has_archive:
                    raise StoreError("请先为项目登记档案，再确认归档。", 409)
                archived_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
                db.execute("UPDATE project_workflows SET archived_at=COALESCE(archived_at,?) WHERE project_id=?",
                           (archived_at, project_id))
            else:
                db.execute("UPDATE project_workflows SET archived_at=NULL WHERE project_id=?", (project_id,))
            return _project_detail(db, project_id)

    def create_note(self, project_id, form):
        event_date, note = _date(form.event_date), _title(form.note, "随心记内容")
        request_id = _title(form.request_id, "请求编号")
        kind = form.record_kind or ("litigation" if form.stage_id == "litigation" else None)
        category, promise_date, appointment_date = _project_note_fields(form, kind)
        if form.record_kind and form.stage_id is None:
            raise StoreError("请选择所属阶段。", 422)
        todo = (project_note_todo(project_id, note, form.todo_title, form.todo_due_date or promise_date)
                if form.add_to_todos else None)
        request = {"project_id": project_id, "event_date": event_date, "note": note, "todo": todo}
        if form.record_kind or category:
            request.update(record_kind=kind, category=category, promise_date=promise_date)
        if appointment_date:
            request["appointment_date"] = appointment_date
        if form.stage_id is not None:
            request["stage_id"] = form.stage_id
        fingerprint = _request_hash(request)
        with self.store._session() as db:
            self.store._project_row(db, project_id)
            existing = db.execute("SELECT id,deleted,initial_hash FROM project_notes WHERE request_key=?",
                                  (request_id,)).fetchone()
            if existing:
                if existing["initial_hash"] != fingerprint:
                    raise StoreError("此请求编号已用于其他随心记。", 409)
                if existing["deleted"]:
                    raise StoreError("该随心记已删除。", 410)
                note_id = existing["id"]
            else:
                snapshot = None
                if form.stage_id is not None:
                    palette = db.execute("SELECT stages FROM project_workflows WHERE project_id=?", (project_id,)).fetchone()
                    snapshot = stage_snapshot(palette["stages"], form.stage_id)
                note_id = db.execute("""INSERT INTO project_notes(
                    project_id,event_date,note,request_key,initial_hash,stage_snapshot,record_kind,category,promise_date,appointment_date)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""", (project_id, event_date, note, request_id, fingerprint, snapshot,
                                                     kind, category, promise_date, appointment_date)).lastrowid
                _record_timeline_addition(db, "project_notes", note_id)
                if todo is not None:
                    create_project_note_todo(db, note_id, todo)
            return _project_note(db, project_id, note_id)

    def update_note(self, project_id, note_id, form):
        event_date, note = _date(form.event_date), _title(form.note, "随心记内容")
        with self.store._session() as db:
            self.store._project_row(db, project_id)
            previous = db.execute("""SELECT stage_snapshot,record_kind,category,promise_date,appointment_date
                FROM project_notes WHERE project_id=? AND id=? AND NOT deleted""", (project_id, note_id)).fetchone()
            if previous is None:
                raise StoreError("随心记已删除或不存在。", 404)
            category, promise_date, appointment_date = _project_note_fields(form, previous["record_kind"], previous)
            snapshot = previous["stage_snapshot"]
            if form.stage_id is not None:
                palette = db.execute("SELECT stages FROM project_workflows WHERE project_id=?", (project_id,)).fetchone()
                snapshot = stage_snapshot(palette["stages"], form.stage_id, snapshot)
            db.execute("""UPDATE project_notes SET event_date=?,note=?,stage_snapshot=?,category=?,promise_date=?,appointment_date=?
                          WHERE project_id=? AND id=?""",
                       (event_date, note, snapshot, category, promise_date, appointment_date, project_id, note_id))
            return _project_note(db, project_id, note_id)

    def delete_note(self, project_id, note_id):
        with self.store._session() as db:
            self.store._project_row(db, project_id)
            deleted = db.execute("""UPDATE project_notes SET deleted=1,event_date='',note='',category=NULL,promise_date=NULL,appointment_date=NULL
                WHERE project_id=? AND id=?""", (project_id, note_id))
            if not deleted.rowcount:
                raise StoreError("随心记已删除或不存在。", 404)
            return {"deleted": True}

    def hide_timeline_card(self, project_id, card_type, source_id):
        with self.store._session() as db:
            self.store._settle(db)
            self.store._project_row(db, project_id)
            entry = db.execute(TIMELINE + " SELECT 1 FROM timeline WHERE type=:card_type AND source_id=:source_id",
                               {**_parameters(project_id), "card_type": card_type, "source_id": source_id}).fetchone()
            if entry is None:
                raise StoreError("此项目中未找到这张时间线卡片。", 404)
            db.execute("""INSERT INTO project_hidden_timeline(project_id,activity_type,source_id) VALUES(?,?,?)
                          ON CONFLICT(project_id,activity_type,source_id) DO NOTHING""",
                       (project_id, card_type, source_id))
            return {"deleted": True}

    def link(self, project_id, record_id):
        with self.store._session() as db:
            self.store._settle(db)
            self.store._project_row(db, project_id)
            record = self.store._row(db, record_id)
            existing = db.execute("""SELECT p.id,p.title FROM project_record_links AS link
                JOIN projects AS p ON p.id=link.project_id WHERE link.record_id=?""", (record_id,)).fetchone()
            if existing and existing["id"] != project_id:
                raise StoreError(f"该台账记录已归属项目「{existing['title']}」。请先解除原关联。", 409)
            if record["kind"] == "contract":
                self.store._check_archive_projects(db, project_id, contract_id=record_id)
                for (archive_id,) in db.execute("SELECT archive_id FROM contract_archives WHERE contract_id=? ORDER BY archive_id",
                                                (record_id,)):
                    _link_project_record(db, archive_id, project_id)
            elif record["kind"] == "archive":
                self.store._check_archive_projects(db, project_id, archive_id=record_id)
            _link_project_record(db, record_id, project_id)
            return {"linked": True}

    def unlink(self, project_id, record_id):
        from .finance import detach_finance_record

        with self.store._session() as db:
            self.store._project_row(db, project_id)
            params = (project_id, record_id)
            if db.execute("DELETE FROM project_record_links WHERE project_id=? AND record_id=?", params).rowcount:
                detach_finance_record(db, record_id, project_id=project_id)
                db.execute("UPDATE todos SET record_id=NULL WHERE project_id=? AND record_id=?", params)
                db.execute("UPDATE records SET parent_contract_id=NULL WHERE id=? OR parent_contract_id=?",
                           (record_id, record_id))
            return {"linked": False}


def projects_router(store):
    router = APIRouter(prefix="/api/projects")
    init_project_workflows(store)
    projects = Projects(store)

    @router.get("")
    def list_projects():
        return projects.list()

    @router.post("")
    def create_project(data: CreateProject):
        return projects.save(data)

    @router.get("/stage-template")
    def get_template():
        return projects.stage_template()

    @router.put("/stage-template")
    def put_template(data: StageTemplate):
        return projects.stage_template(data)

    @router.get("/recent-progress")
    def recent_progress():
        return projects.recent_progress()

    @router.get("/progress-categories")
    def progress_categories(kind: MatterKind):
        return projects.progress_categories(kind)

    @router.get("/gantt")
    def project_gantt():
        return projects.gantt()

    @router.post("/progress-export")
    def export_progress(data: ProgressExport):
        start, end = _date(data.start_date), _date(data.end_date)
        if start > end:
            raise StoreError("结束日期不能早于开始日期。", 422)
        content = projects.export_progress(data.project_ids, start, end)
        filename = quote(f"项目进展-{start}-{end}.xlsx")
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename=project-progress-{start}-{end}.xlsx; filename*=UTF-8''{filename}"})

    @router.get("/{project_id}")
    def project_detail(project_id: Identifier):
        return projects.detail(project_id)

    @router.put("/{project_id}")
    def edit_project(project_id: Identifier, data: ProjectForm):
        return projects.save(data, project_id)

    @router.put("/{project_id}/star")
    def star_project(project_id: Identifier, data: ProjectStar):
        return projects.set_star(project_id, data.starred)

    @router.delete("/{project_id}")
    def remove_project(project_id: Identifier):
        return projects.delete(project_id)

    @router.put("/{project_id}/stages")
    def edit_stages(project_id: Identifier, data: ProjectStages):
        return projects.save_stages(project_id, data)

    @router.put("/{project_id}/archive")
    def confirm_archive(project_id: Identifier, data: ProjectArchive):
        return projects.confirm_archive(project_id, data)

    @router.post("/{project_id}/notes")
    def create_note(project_id: Identifier, data: ProjectNoteCreate):
        return projects.create_note(project_id, data)

    @router.put("/{project_id}/notes/{note_id}")
    def edit_note(project_id: Identifier, note_id: Identifier, data: ProjectNoteEdit):
        return projects.update_note(project_id, note_id, data)

    @router.delete("/{project_id}/notes/{note_id}")
    def remove_note(project_id: Identifier, note_id: Identifier):
        return projects.delete_note(project_id, note_id)

    @router.delete("/{project_id}/timeline/{card_type}/{source_id}")
    def remove_timeline_card(project_id: Identifier, card_type: GeneratedCard, source_id: Identifier):
        return projects.hide_timeline_card(project_id, card_type, source_id)

    @router.put("/{project_id}/records/{record_id}")
    def link_record(project_id: Identifier, record_id: Identifier):
        return projects.link(project_id, record_id)

    @router.delete("/{project_id}/records/{record_id}")
    def unlink_record(project_id: Identifier, record_id: Identifier):
        return projects.unlink(project_id, record_id)

    @router.put("/{project_id}/records/{record_id}/status")
    def edit_record_status(project_id: Identifier, record_id: Identifier, data: ProjectRecordStatus):
        return projects.save_record_status(project_id, record_id, data)

    return router
