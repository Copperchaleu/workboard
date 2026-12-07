from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from workboard.app import create_app


class ProjectFinanceTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.client = TestClient(create_app(self.root / "state", schedule=False), base_url="http://localhost")
        self.addCleanup(self.client.close)
        self.client.headers["X-Workboard-Token"] = self.client.get("/api/settings").json()["token"]
        self.call("PUT", "/settings", {"workspace": str(self.root / "documents")})
        self.call("POST", "/settings/subjects", {"name": "虚构主体"})
        self.project_id = self.project("p1")
        self.finance = f"/projects/{self.project_id}/finance"

    def call(self, method, path, payload=None, status=200):
        response = self.client.request(method, "/api" + path, json=payload)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def project(self, key):
        return self.call("POST", "/projects", {"title": key, "subject": "虚构主体", "request_id": key})["id"]

    def record(self, key, kind, project_id=None):
        return self.call("POST", "/records", {
            "kind": kind, "subject": "虚构主体", "company": "虚构客户", "title": key,
            "contract_number": key, "date": "2025-01-01", "request_id": key,
            "project_id": self.project_id if project_id is None else project_id,
        })["id"]

    def installment(self, title, amount, **fields):
        result = self.call("POST", self.finance + "/installments", {
            "title": title, "amount": amount, "request_id": title, **fields,
        })
        return next(row["id"] for row in result["installments"] if row["title"] == title)

    @staticmethod
    def allocation(installment_id, amount):
        return {"installment_id": installment_id, "amount": amount}

    def test_deleted_project_exits_finance_totals_without_removing_entries(self):
        installment_id = self.installment("尾款", "5")
        result = self.call("POST", self.finance + "/receipts", {
            "received_date": "2025-01-10", "amount": "2", "request_id": "retained-receipt",
            "allocations": [self.allocation(installment_id, "2")],
        })
        receipt_id = result["receipts"][0]["id"]
        retained = self.project("p2")
        self.assertEqual([row["total_outstanding"] for row in self.call("GET", "/project-finance-totals")], ["3", "0"])

        self.call("DELETE", f"/projects/{self.project_id}")
        self.assertEqual(self.call("GET", "/project-finance-totals"), [{
            "project_id": retained, "total_overdue": "0", "total_outstanding": "0", "collection_outstanding": "0",
            "remaining_receivable": "0", "earliest_due_date": None,
        }])
        self.call("GET", self.finance, status=404)
        self.call("DELETE", self.finance + f"/receipts/{receipt_id}", status=404)
        with closing(sqlite3.connect(self.root / "state" / "workboard.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT receipt_id,installment_id,amount FROM project_finance_allocations").fetchall(),
                             [(receipt_id, installment_id, 2_000_000)])

    def test_allocates_receipts_across_installments_and_updates_balances_atomically(self):
        initial = self.call("GET", self.finance)
        self.assertEqual(initial["total_outstanding"], "0")
        first = self.installment("首期", "8.000001", due_date="2025-01-05")
        second = self.installment("尾款", "10", condition="验收后付款")
        receipt = {
            "received_date": "2025-01-10", "amount": "10", "proof": "银行回单 208", "request_id": "receipt",
            "allocations": [self.allocation(first, "8"), self.allocation(second, "1")],
        }
        result = self.call("POST", self.finance + "/receipts", receipt)
        receipt_id = result["receipts"][0]["id"]
        self.assertEqual(self.call("POST", self.finance + "/receipts", receipt), result)
        self.assertEqual([result[key] for key in ("total_due", "total_paid", "total_outstanding", "total_overdue")],
                         ["18.000001", "9", "9.000001", "0.000001"])
        self.assertEqual(result["receipts"][0]["unallocated"], "1")
        self.assertEqual(result["receipts"][0]["proof"], "银行回单 208")
        overdue = {row["id"]: row["overdue"] for row in result["installments"]}
        self.assertEqual(overdue, {first: True, second: False})

        installment_url = self.finance + f"/installments/{first}"
        receipt_url = self.finance + f"/receipts/{receipt_id}"
        invalid = {"received_date": "2025-01-10", "amount": "10.5", "allocations": [self.allocation(second, "10.5")]}
        self.call("PUT", receipt_url, invalid, status=409)
        self.call("PUT", receipt_url, {**invalid, "amount": "1"}, status=409)
        self.call("POST", self.finance + "/receipts", {
            "request_id": "another-receipt", "received_date": "2025-01-11", "amount": "2",
            "allocations": [self.allocation(first, "0.000002")],
        }, status=409)
        self.assertEqual(self.call("GET", self.finance), result)

        moved = self.call("PUT", receipt_url, {**invalid, "allocations": [self.allocation(second, "10")]})
        self.assertEqual(moved["total_paid"], "10")
        self.assertEqual(moved["total_overdue"], "8.000001")
        self.assertEqual(moved["receipts"][0]["unallocated"], "0.5")
        self.call("DELETE", installment_url)
        reversed_ = self.call("DELETE", receipt_url)
        self.assertEqual(reversed_["total_outstanding"], "10")
        self.assertEqual(reversed_["total_paid"], "0")
        self.assertEqual(self.call("DELETE", receipt_url), reversed_)
        self.call("POST", self.finance + "/receipts", receipt, status=409)

    def test_legacy_payments_remain_separate_until_reconciled_once(self):
        collection = self.record("原催款", "collection")
        events = f"/records/{collection}/events"
        result = self.call("POST", events, {
            "event_date": "2025-01-07", "note": "原跟进", "request_id": "old-payment",
        })
        event_id = result["timeline"][0]["id"]
        # Older application versions stored actual payments on matter events.
        with closing(sqlite3.connect(self.root / "state" / "workboard.sqlite3")) as db, db:
            db.execute("UPDATE matter_events SET payment=? WHERE id=?", (4_000_000, event_id))
        pending = self.call("GET", self.finance)
        self.assertEqual(pending["total_paid"], "0")
        self.assertEqual([(row["event_id"], row["amount"]) for row in pending["legacy_receipts"]], [(event_id, "4")])

        installment = self.installment("首期", "5")
        booked = {
            "legacy_event_id": event_id, "amount": "4", "received_date": "2025-01-07", "request_id": "reconcile",
            "allocations": [self.allocation(installment, "3")],
        }
        result = self.call("POST", self.finance + "/receipts", booked)
        self.assertEqual((result["total_paid"], result["legacy_receipts"]), ("3", []))
        self.assertEqual(result["receipts"][0]["legacy_event_id"], event_id)
        self.assertEqual(self.call("POST", self.finance + "/receipts", booked), result)
        self.call("POST", self.finance + "/receipts", {**booked, "request_id": "duplicate"}, status=409)
        timeline = self.call("GET", f"/records/{collection}")["timeline"]
        self.assertEqual([(event["id"], event["payment"]) for event in timeline], [(event_id, "4")])
        event_url = events + f"/{event_id}"
        receipt_url = self.finance + f"/receipts/{result['receipts'][0]['id']}"
        self.call("PUT", event_url, {"event_date": "2025-01-08", "note": "原跟进"}, status=409)
        self.call("PUT", event_url, {"event_date": "2025-01-07", "payment": "6", "note": "原跟进"}, status=409)
        self.call("PUT", receipt_url, {"received_date": "2025-01-07", "amount": "6"}, status=409)
        self.call("PUT", receipt_url, {"received_date": "2025-01-08", "amount": "4"}, status=409)
        edited = self.call("PUT", event_url, {"event_date": "2025-01-07", "note": "补充原跟进"})
        self.assertEqual(edited["timeline"][0]["payment"], "4")
        restored = self.call("DELETE", receipt_url)
        self.assertEqual(restored["legacy_receipts"], [{**pending["legacy_receipts"][0], "note": "补充原跟进"}])
        self.assertEqual(restored["total_paid"], "0")
        corrected = self.call("PUT", event_url, {"event_date": "2025-01-08", "payment": "6"})
        self.assertEqual(corrected["timeline"][0]["payment"], "6")
        pending = self.call("GET", self.finance)
        self.assertEqual(pending["legacy_receipts"][0]["received_date"], "2025-01-08")

    def test_project_received_amount_includes_unallocated_and_unbooked_payments_once(self):
        project_url = f"/projects/{self.project_id}"
        self.assertEqual(self.call("GET", project_url).get("received_amount"), "0")
        installment = self.installment("首期", "10", due_date="2025-01-05")
        self.call("POST", self.finance + "/receipts", {
            "received_date": "2025-01-10", "amount": "4.000001", "request_id": "partially-allocated",
            "allocations": [self.allocation(installment, "2")],
        })
        self.call("POST", self.finance + "/receipts", {
            "received_date": "2025-01-11", "amount": "1", "request_id": "unallocated",
        })
        collection = self.record("旧催款", "collection")
        result = self.call("POST", f"/records/{collection}/events", {
            "event_date": "2025-01-07", "note": "历史回款", "payment": "0.5", "request_id": "historical-payment",
        })
        event, = result["timeline"]
        self.assertEqual(self.call("GET", project_url)["received_amount"], "5.500001")
        detail = self.call("GET", self.finance)
        self.assertEqual((detail["total_received"], detail["remaining_receivable"]), ("5.500001", "4.499999"))
        self.assertEqual([row["event_id"] for row in detail["legacy_receipts"]], [event["id"]])
        totals, = self.call("GET", "/project-finance-totals")
        self.assertEqual((totals["remaining_receivable"], totals["earliest_due_date"]), ("4.499999", "2025-01-05"))
        booked = self.call("POST", self.finance + "/receipts", {
            "received_date": "2025-01-07", "amount": "0.5", "legacy_event_id": event["id"],
            "request_id": "book-historical-payment",
        })
        self.assertEqual(booked["total_paid"], "2")
        self.assertEqual(self.call("GET", project_url)["received_amount"], "5.500001")
        self.assertEqual((booked["total_received"], booked["remaining_receivable"]), ("5.500001", "4.499999"))
        self.assertEqual(booked["legacy_receipts"], [])

    def test_date_and_amount_corrections_do_not_require_reallocating_historical_payments(self):
        installment = self.installment("首期", "5")
        allocations = [self.allocation(installment, "4")]
        original = self.call("POST", self.finance + "/receipts", {
            "received_date": "2025-01-10", "amount": "5", "allocations": allocations,
            "request_id": "original-receipt",
        })["receipts"][0]
        receipt_url = self.finance + f"/receipts/{original['id']}"
        result = self.call("PUT", receipt_url, {"received_date": "2025-01-11", "amount": "3", "note": "更正到账"})
        self.assertEqual((result["total_received"], result["remaining_receivable"]), ("3", "2"))
        self.assertEqual(result["receipts"][0]["allocations"], allocations)
        self.assertEqual(result["receipts"][0]["received_date"], "2025-01-11")

        installment_url = self.finance + f"/installments/{installment}"
        result = self.call("PUT", installment_url, {"title": "调整应收计划", "amount": "2"})
        self.assertEqual((result["total_received"], result["remaining_receivable"]), ("3", "0"))
        result = self.call("DELETE", installment_url)
        self.assertEqual(result["installments"], [])
        self.assertEqual((result["total_received"], result["remaining_receivable"]), ("3", "0"))
        self.assertEqual(result["receipts"][0]["id"], original["id"])
        self.assertEqual(self.call("DELETE", receipt_url)["total_received"], "0")

    def test_follow_up_switch_is_idempotent_and_history_survives_record_deletion(self):
        installment = self.installment("尾款", "8")
        collection = self.record("催款", "collection")
        litigation = self.record("诉讼", "litigation")
        other = self.record("其他项目", "collection", self.project("p2"))
        follow_url = self.finance + f"/installments/{installment}/follow-up"
        self.call("PUT", follow_url, {"record_id": other}, status=409)

        initial = self.call("PUT", follow_url, {"record_id": collection})["installments"][0]
        self.assertEqual(initial["current_follow_up"]["kind"], "collection")
        self.assertEqual(self.call("PUT", follow_url, {"record_id": collection})["installments"][0], initial)
        switched = self.call("PUT", follow_url, {"record_id": litigation})["installments"][0]
        self.assertEqual(switched["current_follow_up"]["record_id"], litigation)
        self.assertEqual([item["record_id"] for item in switched["follow_up_history"]], [collection])
        self.assertIsNotNone(switched["follow_up_history"][0]["ended_at"])

        self.call("DELETE", f"/projects/{self.project_id}/records/{litigation}")
        detached = self.call("GET", self.finance)["installments"][0]
        self.assertIsNone(detached["current_follow_up"])
        self.assertEqual([row["record_id"] for row in detached["follow_up_history"]], [litigation, collection])
        self.call("DELETE", f"/records/{litigation}")
        history = self.call("GET", self.finance)["installments"][0]["follow_up_history"]
        self.assertEqual([(row["kind"], row["record_id"]) for row in history], [("litigation", None), ("collection", collection)])
        self.call("PUT", follow_url, {"record_id": collection})
        self.call("DELETE", f"/records/{collection}")
        deleted = self.call("GET", self.finance)["installments"][0]
        self.assertIsNone(deleted["current_follow_up"])
        self.assertTrue(all(row["ended_at"] is not None for row in deleted["follow_up_history"]))

    def test_quick_note_route_cannot_move_a_booked_historical_payment_date(self):
        collection = self.record("原催款", "collection")
        quick_note = self.call("POST", "/quick-notes", {
            "record_id": collection, "event_date": "2025-01-07", "note": "历史笔记", "request_id": "quick-note",
        })
        event_id = quick_note["id"]
        self.call("PUT", f"/records/{collection}/events/{event_id}", {"event_date": "2025-01-07", "payment": "4"})
        self.call("POST", self.finance + "/receipts", {
            "legacy_event_id": event_id, "amount": "4", "received_date": "2025-01-07", "request_id": "reconcile-note",
        })
        self.call("PUT", f"/quick-notes/{event_id}", {"event_date": "2025-01-08", "note": "日期错误"}, status=409)
        saved = self.call("PUT", f"/quick-notes/{event_id}", {"event_date": "2025-01-07", "note": "补充说明"})
        self.assertEqual(saved["note"], "补充说明")

    def test_allocations_and_contract_references_cannot_cross_projects(self):
        installment = self.installment("首期", "5")
        contract = self.record("合同原件", "archive")
        installment_url = self.finance + f"/installments/{installment}"
        data = {"title": "首期", "amount": "5", "contract_id": contract}
        updated = self.call("PUT", installment_url, data)
        self.assertEqual(updated["installments"][0]["contract_id"], contract)
        edited = self.call("PUT", installment_url, {"title": "首期调整", "amount": "5"})
        self.assertEqual(edited["installments"][0]["title"], "首期调整")
        self.assertEqual(edited["installments"][0]["contract_id"], contract)
        self.call("DELETE", f"/projects/{self.project_id}/records/{contract}")
        other_id = self.project("p2")
        self.call("PUT", f"/projects/{other_id}/records/{contract}")
        self.call("PUT", installment_url, data, status=409)
        result = self.call("GET", self.finance)
        self.assertIsNone(result["installments"][0]["contract_id"])
        self.assertEqual(result["total_due"], "5")
        self.call("POST", f"/projects/{other_id}/finance/receipts", {
            "amount": "3", "received_date": "2025-01-07", "request_id": "wrong-project",
            "allocations": [self.allocation(installment, "2")],
        }, status=404)

    def test_collection_status_changes_only_after_its_last_installment_moves_to_a_case(self):
        first = self.installment("首期", "3")
        second = self.installment("尾款", "5")
        collection = self.record("催款事项", "collection")
        litigation = self.record("诉讼案件", "litigation")
        first_follow = self.finance + f"/installments/{first}/follow-up"
        second_follow = self.finance + f"/installments/{second}/follow-up"
        for url in (first_follow, second_follow):
            self.call("PUT", url, {"record_id": collection})
        self.call("PUT", first_follow, {"record_id": litigation})
        active = self.call("GET", f"/projects/{self.project_id}")
        self.assertEqual(next(row for row in active["records"] if row["id"] == collection)["status"], "active")
        self.assertEqual(self.call("GET", "/project-finance-totals")[0]["collection_outstanding"], "5")

        self.call("PUT", second_follow, {"record_id": litigation})
        transferred = self.call("GET", f"/projects/{self.project_id}")
        self.assertEqual(next(row for row in transferred["records"] if row["id"] == collection)["status"], "transferred")
        self.assertEqual(self.call("GET", "/project-finance-totals")[0]["collection_outstanding"], "0")

    def test_totals_distinguish_active_collection_and_survive_backup_restore(self):
        installment = self.installment("尾款", "5.000001", due_date="2025-01-05")
        collection = self.record("催款", "collection")
        self.call("PUT", self.finance + f"/installments/{installment}/follow-up", {"record_id": collection})
        self.call("POST", self.finance + "/receipts", {
            "request_id": "partial", "received_date": "2025-01-07", "amount": "3",
            "allocations": [self.allocation(installment, "3")],
        })
        totals = {"project_id": self.project_id, "total_overdue": "2.000001", "total_outstanding": "2.000001",
                  "collection_outstanding": "2.000001", "remaining_receivable": "2.000001", "earliest_due_date": "2025-01-05"}
        self.assertEqual(self.call("GET", "/project-finance-totals"), [totals])
        self.call("PUT", f"/projects/{self.project_id}/records/{collection}/status", {"status": "closed"})
        self.assertEqual(self.call("GET", "/project-finance-totals"), [{**totals, "collection_outstanding": "0"}])

        expected = self.call("GET", self.finance)
        archive = self.call("POST", "/backup", {})["archive"]
        restored = self.call("POST", "/restore", {"archive": archive, "destination": str(self.root / "restored")})
        self.client = TestClient(create_app(Path(restored["state_dir"]), schedule=False), base_url="http://localhost")
        self.addCleanup(self.client.close)
        self.assertEqual(self.call("GET", self.finance), expected)
