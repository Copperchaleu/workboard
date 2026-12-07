"""Receivable schedules, actual receipts, and follow-ups within a project."""

import datetime as dt
from collections import defaultdict
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .store import StoreError, _date, _display_money, _money, _record_timeline_addition, _request_hash


Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
BodyIdentifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
RequestId = Annotated[str, Field(min_length=1, max_length=128)]

INSTALLMENTS = "project_finance_installments"
RECEIPTS = "project_finance_receipts"


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InstallmentForm(Form):
    title: str = Field(max_length=200)
    amount: str
    due_date: str | None = None
    condition: str = Field(default="", max_length=10000)
    contract_id: BodyIdentifier | None = None


class CreateInstallment(InstallmentForm):
    request_id: RequestId


class AllocationForm(Form):
    installment_id: BodyIdentifier
    amount: str


class ReceiptForm(Form):
    received_date: str
    amount: str
    note: str = Field(default="", max_length=10000)
    proof: str = Field(default="", max_length=10000)
    allocations: list[AllocationForm] = Field(default_factory=list)


class CreateReceipt(ReceiptForm):
    legacy_event_id: BodyIdentifier | None = None
    request_id: RequestId


class FollowUpForm(Form):
    record_id: BodyIdentifier | None


def _init_tables(store):
    with store._session() as db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS project_finance_installments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                title TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0),
                due_date TEXT, condition TEXT NOT NULL,
                contract_id INTEGER REFERENCES records(id) ON DELETE SET NULL);
            CREATE INDEX IF NOT EXISTS project_finance_installments_project
                ON project_finance_installments(project_id);
            CREATE INDEX IF NOT EXISTS project_finance_installments_contract
                ON project_finance_installments(contract_id);
            -- A booked receipt keeps its source number even if the original event is deleted.
            CREATE TABLE IF NOT EXISTS project_finance_receipts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                received_date TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0),
                note TEXT NOT NULL, proof TEXT NOT NULL,
                legacy_event_id INTEGER UNIQUE);
            CREATE INDEX IF NOT EXISTS project_finance_receipts_project
                ON project_finance_receipts(project_id);
            CREATE TABLE IF NOT EXISTS project_finance_allocations (
                receipt_id INTEGER NOT NULL REFERENCES project_finance_receipts(id) ON DELETE CASCADE,
                installment_id INTEGER NOT NULL REFERENCES project_finance_installments(id) ON DELETE CASCADE,
                amount INTEGER NOT NULL CHECK(amount > 0), PRIMARY KEY(receipt_id,installment_id));
            CREATE INDEX IF NOT EXISTS project_finance_allocations_installment
                ON project_finance_allocations(installment_id);
            CREATE TABLE IF NOT EXISTS project_finance_follow_ups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                installment_id INTEGER NOT NULL REFERENCES project_finance_installments(id) ON DELETE CASCADE,
                record_id INTEGER REFERENCES records(id) ON DELETE SET NULL,
                kind TEXT NOT NULL CHECK(kind IN ('collection','litigation')),
                title TEXT NOT NULL, record_number TEXT NOT NULL,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, ended_at TEXT);
            CREATE INDEX IF NOT EXISTS project_finance_follow_ups_installment
                ON project_finance_follow_ups(installment_id);
            CREATE INDEX IF NOT EXISTS project_finance_follow_ups_record
                ON project_finance_follow_ups(record_id);
            CREATE UNIQUE INDEX IF NOT EXISTS project_finance_follow_ups_current
                ON project_finance_follow_ups(installment_id) WHERE ended_at IS NULL;
            CREATE TABLE IF NOT EXISTS project_finance_requests (
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                resource TEXT NOT NULL, request_key TEXT NOT NULL, initial_hash TEXT NOT NULL,
                entry_id INTEGER NOT NULL, PRIMARY KEY(project_id, resource, request_key),
                UNIQUE(project_id, resource, entry_id));

            DROP TRIGGER IF EXISTS project_finance_unlink_record;
            DROP TRIGGER IF EXISTS project_finance_remove_follow_up_record;
        """)


def _finance_initialized(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (INSTALLMENTS,)).fetchone() is not None


def require_unbooked_legacy_event(db, event_id):
    if _finance_initialized(db) and db.execute(
        "SELECT 1 FROM project_finance_receipts WHERE legacy_event_id=?", (event_id,)
    ).fetchone():
        raise StoreError("该笔历史收款已经登记到账。请先在应收与回款中删除对应到账记录，再修改原收款日期或金额。", 409)


def detach_finance_record(db, record_id, *, project_id=None):
    """Close the current assignment while keeping the ledger reference in history."""
    if not _finance_initialized(db):
        return
    db.execute("""UPDATE project_finance_installments SET contract_id=NULL
        WHERE contract_id=:record_id AND (:project_id IS NULL OR project_id=:project_id)""",
        {"record_id": record_id, "project_id": project_id})
    db.execute("""UPDATE project_finance_follow_ups SET ended_at=CURRENT_TIMESTAMP
        WHERE record_id=:record_id AND ended_at IS NULL AND (:project_id IS NULL OR installment_id IN (
            SELECT id FROM project_finance_installments WHERE project_id=:project_id))""",
        {"record_id": record_id, "project_id": project_id})


def matter_finance_totals(db, project_id=None):
    """Summarize allocations for the current case or collection matter on each installment."""
    if not _finance_initialized(db):
        return {}
    today = dt.date.today().isoformat()
    totals = defaultdict(lambda: {"amount": 0, "paid": 0, "outstanding": 0, "overdue": 0})
    for row in db.execute("""SELECT f.record_id,i.amount,i.due_date,
          COALESCE(SUM(a.amount),0) AS paid
        FROM project_finance_follow_ups AS f
        JOIN project_finance_installments AS i ON i.id=f.installment_id
        LEFT JOIN project_finance_allocations AS a ON a.installment_id=i.id
        WHERE f.ended_at IS NULL AND f.record_id IS NOT NULL AND (? IS NULL OR i.project_id=?)
        GROUP BY i.id,f.record_id""", (project_id, project_id)):
        total = totals[row["record_id"]]
        outstanding = max(row["amount"] - row["paid"], 0)
        total["amount"] += row["amount"]
        total["paid"] += row["paid"]
        total["outstanding"] += outstanding
        if row["due_date"] is not None and row["due_date"] < today:
            total["overdue"] += outstanding
    return {record_id: {field: _display_money(value) for field, value in total.items()}
            for record_id, total in totals.items()}


def _receipt_rows(db, project_id=None):
    # A registered receipt replaces the linked historical payment in the project totals.
    return db.execute("""WITH active_projects AS (
        SELECT id FROM projects WHERE deleted_at IS NULL AND (:project_id IS NULL OR id=:project_id)
    )
    SELECT r.project_id,r.id AS receipt_id,r.received_date,r.amount,r.note,r.proof,r.legacy_event_id,
        NULL AS event_id,NULL AS record_id,NULL AS record_kind,NULL AS record_title
    FROM project_finance_receipts AS r WHERE r.project_id IN (SELECT id FROM active_projects)
    UNION ALL
    SELECT link.project_id,NULL,e.event_date,e.payment,e.note,'',NULL,e.id,r.id,r.kind,
        COALESCE(NULLIF(r.title,''),NULLIF(r.contract_type,''),NULLIF(r.contract_number,''),'未命名记录')
    FROM project_record_links AS link JOIN matter_events AS e ON e.record_id=link.record_id
    JOIN records AS r ON r.id=e.record_id
    WHERE link.project_id IN (SELECT id FROM active_projects) AND e.payment>0 AND NOT EXISTS (
        SELECT 1 FROM project_finance_receipts AS receipt WHERE receipt.legacy_event_id=e.id)
    ORDER BY received_date DESC,receipt_id DESC,event_id DESC""", {"project_id": project_id})


def _project_totals(db):
    today = dt.date.today().isoformat()
    totals = defaultdict(lambda: {"total_overdue": 0, "total_outstanding": 0, "collection_outstanding": 0})
    scheduled = defaultdict(int)
    earliest_due = {}
    for row in db.execute("""SELECT p.id AS project_id,i.due_date,COALESCE(i.amount,0) AS amount,
          COALESCE(SUM(a.amount),0) AS paid,
          f.kind='collection' AND f.record_id IS NOT NULL AND COALESCE(s.status,'active')='active' AS collecting
        FROM projects AS p
        LEFT JOIN project_finance_installments AS i ON i.project_id=p.id
        LEFT JOIN project_finance_allocations AS a ON a.installment_id=i.id
        LEFT JOIN project_finance_follow_ups AS f ON f.installment_id=i.id AND f.ended_at IS NULL
        LEFT JOIN project_record_status AS s ON s.record_id=f.record_id
        WHERE p.deleted_at IS NULL
        GROUP BY p.id,i.id ORDER BY p.id,i.due_date IS NULL,i.due_date"""):
        project_id = row["project_id"]
        total = totals[project_id]
        remaining = max(row["amount"] - row["paid"], 0)
        scheduled[project_id] += row["amount"]
        earliest_due.setdefault(project_id, row["due_date"])
        total["total_outstanding"] += remaining
        if row["due_date"] is not None and row["due_date"] < today:
            total["total_overdue"] += remaining
        if row["collecting"]:
            total["collection_outstanding"] += remaining
    received = defaultdict(int)
    for row in _receipt_rows(db):
        received[row["project_id"]] += row["amount"]
    return [{
        "project_id": project_id,
        **{field: _display_money(value) for field, value in total.items()},
        "remaining_receivable": _display_money(max(scheduled[project_id] - received[project_id], 0)),
        "earliest_due_date": earliest_due[project_id],
    } for project_id, total in totals.items()]


def _required_text(value, label):
    value = value.strip()
    if not value:
        raise StoreError(f"请填写{label}。")
    return value


def _positive_money(value, label):
    amount = _money(value, label)
    if not amount:
        raise StoreError(f"{label}须大于零。")
    return amount


def _entry(db, table, project_id, entry_id):
    return db.execute(f"SELECT * FROM {table} WHERE project_id=? AND id=?", (project_id, entry_id)).fetchone()


def _require_entry(db, table, project_id, entry_id):
    row = _entry(db, table, project_id, entry_id)
    if row is None:
        raise StoreError("本项目中未找到这条应收款或收款记录。", 404)
    return row


def _new_request(db, project_id, table, request_id, data):
    request_id = _required_text(request_id, "请求编号")
    fingerprint = _request_hash(data)
    previous = db.execute("""SELECT initial_hash,entry_id FROM project_finance_requests
        WHERE project_id=? AND resource=? AND request_key=?""", (project_id, table, request_id)).fetchone()
    if previous is None:
        return request_id, fingerprint
    if previous["initial_hash"] != fingerprint:
        raise StoreError("此请求已用于登记其他收款或应收款。", 409)
    if _entry(db, table, project_id, previous["entry_id"]) is None:
        raise StoreError("此请求登记的记录已删除。", 409)
    return None


def _save_request(db, project_id, table, request, entry_id):
    request_id, fingerprint = request
    db.execute("""INSERT INTO project_finance_requests(project_id,resource,request_key,initial_hash,entry_id)
        VALUES(?,?,?,?,?)""", (project_id, table, request_id, fingerprint, entry_id))


def _linked_record(db, project_id, record_id, kinds, label):
    row = db.execute("""SELECT r.id,r.kind,r.contract_number,
        COALESCE(NULLIF(r.title,''),NULLIF(r.contract_type,''),NULLIF(r.contract_number,''),'未命名记录') AS title
        FROM records AS r JOIN project_record_links AS link ON link.record_id=r.id
        WHERE link.project_id=? AND r.id=?""", (project_id, record_id)).fetchone()
    if row is None or row["kind"] not in kinds:
        raise StoreError(f"请选择本项目已关联的{label}。", 409)
    return row


def _allocated(db, installment_id, excluding_receipt=None):
    return db.execute("""SELECT COALESCE(SUM(amount),0) FROM project_finance_allocations
                         WHERE installment_id=? AND receipt_id IS NOT ?""", (installment_id, excluding_receipt)).fetchone()[0]


def _receipt_allocations(form):
    result = {}
    for row in form.allocations:
        if row.installment_id in result:
            raise StoreError("同一笔收款中，每期应收款只能核销一次。")
        result[row.installment_id] = _positive_money(row.amount, "核销金额")
    return sorted(result.items())


def _validate_legacy(db, project_id, event_id, data):
    source = db.execute("""SELECT e.event_date,e.payment FROM matter_events AS e
        JOIN project_record_links AS link ON link.record_id=e.record_id
        WHERE link.project_id=? AND e.id=? AND e.payment>0""", (project_id, event_id)).fetchone()
    if source is None:
        raise StoreError("本项目中未找到这条历史收款。", 404)
    if db.execute("SELECT 1 FROM project_finance_receipts WHERE legacy_event_id=?", (event_id,)).fetchone():
        raise StoreError("该笔历史收款已登记。", 409)
    if (source["event_date"], source["payment"]) != (data["received_date"], data["amount"]):
        raise StoreError("历史收款日期或金额已变更，请刷新后按原记录登记。", 409)


def _finish_collection_transfer(db, record_id):
    db.execute("""INSERT INTO project_record_status(record_id,status)
        SELECT :id,'transferred' WHERE NOT EXISTS (
            SELECT 1 FROM project_finance_follow_ups WHERE record_id=:id AND ended_at IS NULL)
        ON CONFLICT(record_id) DO UPDATE SET status=excluded.status
        WHERE project_record_status.status='active'""", {"id": record_id})


def _finance_view(db, project_id):
    today = dt.date.today().isoformat()
    allocations = defaultdict(list)
    paid = defaultdict(int)
    for row in db.execute("""SELECT a.receipt_id,a.installment_id,a.amount
        FROM project_finance_allocations AS a JOIN project_finance_receipts AS r ON r.id=a.receipt_id
        WHERE r.project_id=? ORDER BY a.installment_id""", (project_id,)):
        paid[row["installment_id"]] += row["amount"]
        allocations[row["receipt_id"]].append((row["installment_id"], row["amount"]))

    history = defaultdict(list)
    current = {}
    for row in db.execute("""SELECT f.id,f.installment_id,f.record_id,f.kind,f.title,f.record_number,f.started_at,f.ended_at
        FROM project_finance_follow_ups AS f JOIN project_finance_installments AS i ON i.id=f.installment_id
        WHERE i.project_id=? ORDER BY f.id DESC""", (project_id,)):
        follow_up = dict(row)
        installment_id = follow_up.pop("installment_id")
        if row["ended_at"] is None:
            current[installment_id] = follow_up
        else:
            history[installment_id].append(follow_up)

    installments = []
    total_due, total_outstanding, total_overdue = 0, 0, 0
    for row in db.execute("""SELECT id,title,amount,due_date,condition,contract_id FROM project_finance_installments
                              WHERE project_id=? ORDER BY due_date IS NULL,due_date,id""", (project_id,)):
        installment_id = row["id"]
        remaining = max(row["amount"] - paid[installment_id], 0)
        overdue = remaining > 0 and row["due_date"] is not None and row["due_date"] < today
        total_due += row["amount"]
        total_outstanding += remaining
        if overdue:
            total_overdue += remaining
        installments.append({
            **row, "amount": _display_money(row["amount"]), "paid": _display_money(paid[installment_id]),
            "remaining": _display_money(remaining), "overdue": overdue,
            "current_follow_up": current.get(installment_id), "follow_up_history": history[installment_id],
        })

    receipts, legacy_receipts = [], []
    total_received = 0
    for row in _receipt_rows(db, project_id):
        received = row["amount"]
        total_received += received
        amount = _display_money(received)
        if row["receipt_id"] is None:
            legacy_receipts.append({
                "event_id": row["event_id"], "record_id": row["record_id"], "record_kind": row["record_kind"],
                "record_title": row["record_title"], "received_date": row["received_date"],
                "amount": amount, "note": row["note"],
            })
            continue
        receipt_allocations = allocations[row["receipt_id"]]
        allocated = sum(allocation for _, allocation in receipt_allocations)
        receipts.append({
            "id": row["receipt_id"], "received_date": row["received_date"], "amount": amount, "note": row["note"],
            "proof": row["proof"], "legacy_event_id": row["legacy_event_id"], "allocated": _display_money(allocated),
            "unallocated": _display_money(max(received - allocated, 0)), "allocations": [
                {"installment_id": installment_id, "amount": _display_money(allocation)}
                for installment_id, allocation in receipt_allocations
            ],
        })

    return {
        "installments": installments, "receipts": receipts, "legacy_receipts": legacy_receipts,
        "total_due": _display_money(total_due), "total_received": _display_money(total_received),
        "remaining_receivable": _display_money(max(total_due - total_received, 0)),
        "total_paid": _display_money(sum(paid.values())),
        "total_outstanding": _display_money(total_outstanding), "total_overdue": _display_money(total_overdue),
    }


class ProjectFinance:
    def __init__(self, store):
        self.store = store
        _init_tables(store)

    @contextmanager
    def _session(self, project_id, *, write=False):
        with self.store._session() as db:
            self.store._settle(db)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self.store._project_row(db, project_id)
            yield db

    def detail(self, project_id):
        with self._session(project_id) as db:
            return _finance_view(db, project_id)

    def totals(self):
        with self.store._session() as db:
            self.store._settle(db)
            db.execute("BEGIN")
            return _project_totals(db)

    def save_installment(self, project_id, form, installment_id=None):
        data = {
            "title": _required_text(form.title, "应收款名称"), "amount": _positive_money(form.amount, "应收金额"),
            "due_date": _date(form.due_date) if form.due_date else None, "condition": form.condition.strip(),
            "contract_id": form.contract_id,
        }
        with self._session(project_id, write=True) as db:
            if installment_id is None:
                request = _new_request(db, project_id, INSTALLMENTS, form.request_id, data)
                if request is None:
                    return _finance_view(db, project_id)
            else:
                existing = _require_entry(db, INSTALLMENTS, project_id, installment_id)
                if "contract_id" not in form.model_fields_set:
                    data["contract_id"] = existing["contract_id"]
            if form.contract_id is not None:
                _linked_record(db, project_id, form.contract_id, ("contract", "archive"), "合同或档案")
            if installment_id is None:
                installment_id = db.execute("""INSERT INTO project_finance_installments
                    (project_id,title,amount,due_date,condition,contract_id)
                    VALUES(:project_id,:title,:amount,:due_date,:condition,:contract_id)""",
                    {**data, "project_id": project_id}).lastrowid
                _save_request(db, project_id, INSTALLMENTS, request, installment_id)
            else:
                db.execute("""UPDATE project_finance_installments SET title=:title, amount=:amount,
                    due_date=:due_date, condition=:condition, contract_id=:contract_id WHERE id=:id""",
                    {**data, "id": installment_id})
            return _finance_view(db, project_id)

    def save_receipt(self, project_id, form, receipt_id=None):
        data = {
            "received_date": _date(form.received_date), "amount": _positive_money(form.amount, "实收金额"),
            "note": form.note.strip(), "proof": form.proof.strip(),
        }
        allocations = _receipt_allocations(form)
        with self._session(project_id, write=True) as db:
            if receipt_id is None:
                data["legacy_event_id"] = form.legacy_event_id
                request = _new_request(db, project_id, RECEIPTS, form.request_id, {**data, "allocations": allocations})
                if request is None:
                    return _finance_view(db, project_id)
                if form.legacy_event_id is not None:
                    _validate_legacy(db, project_id, form.legacy_event_id, data)
            else:
                existing = _require_entry(db, RECEIPTS, project_id, receipt_id)
                if existing["legacy_event_id"] is not None and any(data[field] != existing[field]
                                                                   for field in ("received_date", "amount")):
                    raise StoreError("历史收款按原记录的日期和金额登记。请先撤销登记，再修改原记录。", 409)
            if sum(amount for _, amount in allocations) > data["amount"]:
                raise StoreError("核销合计不能超过该笔实收金额。", 409)
            for installment_id, amount in allocations:
                installment = _require_entry(db, INSTALLMENTS, project_id, installment_id)
                if _allocated(db, installment_id, receipt_id) + amount > installment["amount"]:
                    raise StoreError(f"「{installment['title']}」的核销金额超过该期应收余额。", 409)
            if receipt_id is None:
                receipt_id = db.execute("""INSERT INTO project_finance_receipts
                    (project_id,received_date,amount,note,proof,legacy_event_id)
                    VALUES(:project_id,:received_date,:amount,:note,:proof,:legacy_event_id)""",
                    {**data, "project_id": project_id}).lastrowid
                _record_timeline_addition(db, RECEIPTS, receipt_id)
                _save_request(db, project_id, RECEIPTS, request, receipt_id)
            else:
                db.execute("""UPDATE project_finance_receipts SET received_date=:received_date, amount=:amount,
                    note=:note, proof=:proof WHERE id=:id""", {**data, "id": receipt_id})
            if "allocations" in form.model_fields_set:
                # Older clients can still submit the allocation list. Recording the payment
                # on its own leaves any allocations from its original entry intact.
                db.execute("DELETE FROM project_finance_allocations WHERE receipt_id=?", (receipt_id,))
                db.executemany("INSERT INTO project_finance_allocations(receipt_id,installment_id,amount) VALUES(?,?,?)",
                               ((receipt_id, installment_id, amount) for installment_id, amount in allocations))
            return _finance_view(db, project_id)

    def remove(self, project_id, entry_id, table):
        with self._session(project_id, write=True) as db:
            if not db.execute("""SELECT 1 FROM project_finance_requests
                WHERE project_id=? AND resource=? AND entry_id=?""", (project_id, table, entry_id)).fetchone():
                raise StoreError("本项目中未找到这条应收款或收款记录。", 404)
            db.execute(f"DELETE FROM {table} WHERE project_id=? AND id=?", (project_id, entry_id))
            return _finance_view(db, project_id)

    def set_follow_up(self, project_id, installment_id, record_id):
        with self._session(project_id, write=True) as db:
            _require_entry(db, INSTALLMENTS, project_id, installment_id)
            current = db.execute("""SELECT id,record_id,kind FROM project_finance_follow_ups
                WHERE installment_id=? AND ended_at IS NULL""", (installment_id,)).fetchone()
            if current is None or current["record_id"] != record_id:
                record = None if record_id is None else _linked_record(
                    db, project_id, record_id, ("collection", "litigation"), "法务催款或诉讼仲裁记录")
                if current is not None:
                    db.execute("UPDATE project_finance_follow_ups SET ended_at=CURRENT_TIMESTAMP WHERE id=?", (current["id"],))
                if record is not None:
                    db.execute("""INSERT INTO project_finance_follow_ups(installment_id,record_id,kind,title,record_number)
                        VALUES(?,?,?,?,?)""", (installment_id, record_id, record["kind"], record["title"], record["contract_number"]))
                    if (current is not None and current["record_id"] is not None
                            and current["kind"] == "collection" and record["kind"] == "litigation"):
                        _finish_collection_transfer(db, current["record_id"])
            return _finance_view(db, project_id)


def finance_router(store):
    router = APIRouter(prefix="/api")
    project_router = APIRouter(prefix="/projects/{project_id}/finance")
    finance = ProjectFinance(store)

    @router.get("/project-finance-totals")
    def totals():
        return finance.totals()

    @project_router.get("")
    def detail(project_id: Identifier):
        return finance.detail(project_id)

    @project_router.post("/installments")
    def create_installment(project_id: Identifier, data: CreateInstallment):
        return finance.save_installment(project_id, data)

    @project_router.put("/installments/{installment_id}")
    def edit_installment(project_id: Identifier, installment_id: Identifier, data: InstallmentForm):
        return finance.save_installment(project_id, data, installment_id)

    @project_router.delete("/installments/{installment_id}")
    def delete_installment(project_id: Identifier, installment_id: Identifier):
        return finance.remove(project_id, installment_id, INSTALLMENTS)

    @project_router.post("/receipts")
    def create_receipt(project_id: Identifier, data: CreateReceipt):
        return finance.save_receipt(project_id, data)

    @project_router.put("/receipts/{receipt_id}")
    def edit_receipt(project_id: Identifier, receipt_id: Identifier, data: ReceiptForm):
        return finance.save_receipt(project_id, data, receipt_id)

    @project_router.delete("/receipts/{receipt_id}")
    def delete_receipt(project_id: Identifier, receipt_id: Identifier):
        return finance.remove(project_id, receipt_id, RECEIPTS)

    @project_router.put("/installments/{installment_id}/follow-up")
    def set_follow_up(project_id: Identifier, installment_id: Identifier, data: FollowUpForm):
        return finance.set_follow_up(project_id, installment_id, data.record_id)

    router.include_router(project_router)
    return router
