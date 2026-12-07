import concurrent.futures
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from workboard.backup import BackupManager
from workboard.store import Store, StoreError


def create_two_register_schema(db):
    db.executescript("""
        CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE records(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,date TEXT NOT NULL,contract_type TEXT,
            company TEXT NOT NULL,title TEXT NOT NULL,contract_number TEXT NOT NULL DEFAULT '',amount INTEGER,
            sales TEXT NOT NULL,folder TEXT NOT NULL,external TEXT,available INTEGER NOT NULL DEFAULT 1,issue TEXT,
            request_key TEXT NOT NULL UNIQUE,initial TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(kind,folder));
        CREATE TABLE files(id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id),
            relative_path TEXT NOT NULL,name TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,
            available INTEGER NOT NULL,UNIQUE(record_id,relative_path));
        CREATE TABLE pending(token TEXT PRIMARY KEY,details TEXT NOT NULL);
        CREATE TABLE deleted_records(id INTEGER PRIMARY KEY, request_key TEXT NOT NULL UNIQUE);
    """)


class MatterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / "工作目录"
        self.store = Store(self.root / "state" / "workboard.sqlite3")
        self.store.set_workspace(self.workspace)
        self.project = {"date": "2026-12-01", "contract_number": "001/法", "company": "甲方",
                        "title": "设备款", "amount": "10.80"}

    def new(self, kind="collection", key="first", **fields):
        return self.store.create({**self.project, "kind": kind, **fields}, key)

    def test_four_registers_and_old_workspace_directories(self):
        folders = {"collection": "法务催款", "litigation": "诉讼仲裁"}
        for directory in folders.values():
            (self.workspace / directory).rmdir()  # Already configured under the two-register release.
        self.store = Store(self.store.db_path)
        for kind, directory in folders.items():
            with self.subTest(kind=kind):
                payload = {**self.project, "kind": kind}
                expected = self.workspace / directory / "001_法-甲方-设备款"
                self.assertEqual(self.store.preview(payload)["path"], str(expected))
                item = self.new(kind, kind)
                self.assertEqual(Path(item["path"]), expected)
                self.assertTrue(expected.is_dir())
                self.assertEqual((item["timeline"], item["recovered_amount"], item["progress"], item["priority"]),
                                 ([], "0", "0", "优先级3"))
                self.assertEqual(item["amount"], "10.8")
                self.assertEqual(self.store.create(payload, kind)["id"], item["id"])
                edits = {"progress": "68", "priority": "优先级1", "date": "2026-12-07", "amount": "11"}
                updated = self.store.update(item["id"], edits)
                self.assertEqual(updated["path"], item["path"])
                self.assertEqual(len(self.store.list(kind, {"q": "001/法", "progress": "68", "priority": "优先级1"})), 1)
                self.assertFalse(self.store.list(kind, {"priority": "优先级4"}))
                self.assertFalse(self.store.list(kind, {"progress": "0"}))
                changed = self.store.update(item["id"], {"title": "改名项目"})
                self.assertEqual(Path(changed["path"]).name, "001_法-甲方-改名项目")
                self.assertEqual((changed["progress"], changed["priority"]), ("68", "优先级1"))
        for fields in ({"progress": "-1"}, {"progress":"100.1"}, {"progress":"101"}, {"priority": "最高"}):
            with self.assertRaises(StoreError):
                self.new("litigation", "invalid", **fields)

    def test_exact_payments_retry_order_and_corrections(self):
        case = self.new(sales_name="示例销售甲", sales_contact="00123", client_name="示例客户联系人乙", client_contact="分机6")
        rid = case["id"]
        visit = {"event_date": "2026-11-29", "note": "已联系", "payment": "0.000001"}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            snapshots = list(pool.map(lambda _: self.store.add_event(rid, visit, "same-action"), range(8)))
        self.assertTrue(all(len(snapshot["timeline"]) == 1 for snapshot in snapshots))
        self.assertEqual(snapshots[0]["sales_contact"], "00123")
        self.assertEqual(set(snapshots[0]["timeline"][0]), {"id", "event_date", "note", "payment"})
        paid = self.store.add_event(rid, {"event_date":"2026-12-02", "payment":"0.30"}, "payment-two")
        self.assertEqual(paid["recovered_amount"], "0.300001")
        self.assertEqual([e["event_date"] for e in paid["timeline"]], ["2026-12-02", "2026-11-29"])
        first = paid["timeline"][-1]["id"]
        amount_corrected = self.store.update_event(rid, first, {"payment":"0.1", "event_date":"2026-12-03"})
        self.assertEqual((amount_corrected["timeline"][0]["id"], amount_corrected["recovered_amount"]), (first, "0.4"))
        self.assertEqual(self.store.list("collection", {})[0]["recovered_amount"], "0.4")
        replay = self.store.add_event(rid, {**visit, "payment":"0.0000010"}, "same-action")
        self.assertEqual((replay["recovered_amount"], replay["timeline"][0]["payment"]), ("0.4", "0.1"))
        with self.assertRaises(StoreError) as changed_request:
            self.store.add_event(rid, {**visit, "payment":"2"}, "same-action")
        self.assertEqual(changed_request.exception.status, 409)
        for _ in range(2):
            deleted = self.store.delete_event(rid, first)
            self.assertEqual((len(deleted["timeline"]), deleted["recovered_amount"]), (1, "0.3"))
        with self.assertRaises(StoreError) as removed:
            self.store.add_event(rid, visit, "same-action")
        self.assertEqual(removed.exception.status, 410)
        with self.assertRaisesRegex(StoreError, "本次回款"):
            self.store.add_event(rid, {**visit, "payment":"0.0000001"}, "invalid")
        self.assertEqual(self.store.get(rid)["recovered_amount"], "0.3")

    def test_matter_search_finds_either_legacy_liaison_name(self):
        record = self.new(sales="姜甲", sales_name="孙乙")
        self.new(key="other", contract_number="002", sales="陈丙")
        for field in ("q", "sales"):
            for name in ("姜甲", "孙乙"):
                with self.subTest(field=field, name=name):
                    self.assertEqual([row["id"] for row in self.store.list("collection", {field: name})],
                                     [record["id"]])

    def test_totals_above_sqlite_integer_limit(self):
        rid = self.new()["id"]
        event = {"event_date":"2026-12-03", "payment":"9223372036854.775807"}
        self.store.add_event(rid, event, "one")
        result = self.store.add_event(rid, event, "two")
        self.assertEqual(result["recovered_amount"], "18446744073709.551614")

    def test_lists_show_each_matters_latest_dated_note(self):
        first = self.new()["id"]
        other = self.new(key="other", title="另一催款项目")["id"]
        litigation = self.new("litigation", "case")["id"]

        def summaries(kind="collection"):
            return {row["id"]: row["latest_communication"] for row in self.store.list(kind, {})}

        self.assertEqual(summaries(), {first: None, other: None})
        self.assertEqual(summaries("litigation"), {litigation: None})
        day = "2026-12-02"
        earlier = {"event_date": day, "note": "上午商定了付款日期"}
        later = {"event_date": day, "note": "下午核对了付款金额"}
        separate = {"event_date": "2026-12-06", "note": "另一个项目的沟通"}
        self.store.add_event(other, separate, "other-note")
        self.store.add_event(litigation, separate, "court-note")
        first_saved = self.store.add_event(first, earlier, "morning")
        first_id = first_saved["timeline"][0]["id"]
        second_saved = self.store.add_event(first, later, "afternoon")
        second_id = second_saved["timeline"][0]["id"]
        self.store.add_event(first, {"event_date": "2026-12-04", "payment": "0.5"}, "payment")
        backdated = {"event_date": "2026-11-29", "note": "事后补录的旧沟通"}
        self.store.add_event(first, backdated, "backdated")
        self.assertEqual(summaries(), {first: later, other: separate})
        self.assertEqual(summaries("litigation"), {litigation: separate})

        corrected = {"event_date": day, "note": "修正后的付款安排"}
        self.store.update_event(first, second_id, corrected)
        self.assertEqual(summaries()[first], corrected)
        self.store.update_event(first, second_id, {"note": "", "payment": "2"})
        self.assertEqual(summaries()[first], earlier)
        self.store.delete_event(first, first_id)
        self.assertEqual(summaries()[first], backdated)
        self.assertEqual(summaries()[other], separate)

        for kind in ("contract", "archive"):
            self.store.create({**self.project, "kind": kind, "sales": "演示销售", "contract_type": "采购合同"}, kind)
            self.assertNotIn("latest_communication", self.store.list(kind, {})[0])

    def test_hearing_contacts_parent_ownership_and_full_backup(self):
        court = {"court_name":"示例法院", "court_contact_name":"示例机构对接人", "court_contact":"021-0000",
                 "hearing_date":"2026-12-21"}
        litigation = self.new("litigation", "litigation", **court)
        rid = litigation["id"]
        collection = self.new("collection", "collection")
        file = Path(litigation["path"]) / "开庭通知.txt"
        file.write_text("材料原件", encoding="utf-8")
        payment = {"event_date":"2026-12-02", "payment":"1.250001"}
        result = self.store.add_event(rid, payment, "payment")
        event_id = result["timeline"][0]["id"]
        for operation in (lambda: self.store.update_event(collection["id"], event_id, {"note":"错误项目"}),
                          lambda: self.store.delete_event(collection["id"], event_id)):
            with self.assertRaises(StoreError) as caught:
                operation()
            self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(StoreError):
            self.store.update(collection["id"], court)
        self.store.update(rid, {"progress":"72", "priority":"优先级2", "hearing_date":"2026-12-24",
                                "title":"更正项目名称"})
        manager = BackupManager(self.store, self.store.db_path.parent)
        backup = manager.run()
        dest = manager.restore(backup["archive"], str(self.root / "恢复"))
        reopened = Store(Path(dest["db_path"]))
        restored = reopened.get(rid)
        self.assertEqual((restored["recovered_amount"], restored["progress"], restored["priority"]),
                         ("1.250001", "72", "优先级2"))
        self.assertEqual(restored["hearing_date"], "2026-12-24")
        self.assertEqual(restored["court_name"], "示例法院")
        self.assertEqual(restored["court_contact_name"], "示例机构对接人")
        self.assertEqual(restored["court_contact"], "021-0000")
        self.assertEqual(reopened.open_path(rid, restored["files"][0]["id"]).read_text(encoding="utf-8"), "材料原件")
        self.assertTrue(Path(restored["path"]).is_relative_to(Path(dest["workspace_root"])))
        self.assertEqual(len(reopened.add_event(rid, payment, "payment")["timeline"]), 1)
        reopened.delete(rid)
        self.assertTrue((Path(restored["path"]) / file.name).is_file())
        with closing(sqlite3.connect(reopened.db_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM matter_events WHERE record_id=?", (rid,)).fetchone()[0], 0)

    def test_contact_migration_preserves_history_and_respects_manual_clears(self):
        legacy_db = self.root / "旧数据" / "workboard.sqlite3"
        legacy_db.parent.mkdir()
        fields = ("sales_name", "sales_contact", "client_name", "client_contact",
                  "court_name", "court_contact_name", "court_contact", "hearing_date")
        with closing(sqlite3.connect(legacy_db)) as db, db:
            create_two_register_schema(db)
            db.executescript("""
                ALTER TABLE records ADD COLUMN progress TEXT NOT NULL DEFAULT '';
                ALTER TABLE records ADD COLUMN priority TEXT NOT NULL DEFAULT '';
                CREATE TABLE matter_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                    request_key TEXT NOT NULL, initial_hash TEXT NOT NULL, event_date TEXT NOT NULL, payment INTEGER,
                    hearing_date TEXT, note TEXT NOT NULL, sales_name TEXT NOT NULL, sales_contact TEXT NOT NULL,
                    client_name TEXT NOT NULL, client_contact TEXT NOT NULL, court_name TEXT NOT NULL,
                    court_contact_name TEXT NOT NULL, court_contact TEXT NOT NULL, UNIQUE(record_id, request_key));
            """)
            db.execute("INSERT INTO settings VALUES('workspace',?)", (str(self.workspace),))
            for kind, category in (("litigation", "诉讼仲裁"), ("collection", "法务催款")):
                old_form = {**self.project, "amount":10_800_000, "kind":kind, "contract_type":None,
                            "sales":"", "progress":"0", "priority":"优先级3"}
                folder = self.workspace / category / "001_法-甲方-设备款"
                folder.mkdir()
                params = dict(old_form, folder=folder.name, request_key=kind,
                              initial=json.dumps(old_form, ensure_ascii=False, sort_keys=True))
                db.execute("""INSERT INTO records(kind,date,contract_number,company,title,amount,sales,progress,priority,
                       folder,request_key,initial) VALUES(:kind,:date,:contract_number,:company,:title,:amount,:sales,
                       :progress,:priority,:folder,:request_key,:initial)""", params)

            def old_event(record_id, day, **values):
                event = {**dict.fromkeys(fields, ""), "hearing_date":None, "payment":None, "note":"",
                         "event_date":day, **values}
                encoded = json.dumps(event, ensure_ascii=False, sort_keys=True).encode("utf-8")
                digest = hashlib.sha256(encoded).hexdigest()
                args = {**event, "record_id":record_id, "request_key":digest, "initial_hash":digest}
                columns = ",".join(args)
                placeholders = ",".join(":" + key for key in args)
                return db.execute(f"INSERT INTO matter_events({columns}) VALUES({placeholders})", args).lastrowid

            old_event(1, "2026-11-29", note="最早进展", payment=1_000_000, sales_name="最早销售",
                      client_name="最早客户", client_contact="客户原分机", court_contact="原庭务分机",
                      hearing_date="2027-02-15")
            contact_only = old_event(1, "2026-12-02", sales_name="同日第一条", sales_contact="001-022",
                                     court_name="示例机构", hearing_date="2027-01-19")
            old_event(1, "2026-12-02", note="同日更正", payment=2300, sales_name="同日第二条",
                      client_name="新客户代表", court_contact_name="新对接人", hearing_date="2027-01-09")
            old_event(1, "2026-11-30", note="事后补录较早进展", sales_name="早于同日记录",
                      court_contact_name="旧对接人")
            old_event(2, "2026-12-03", sales_name="另一个项目销售", sales_contact="另一个分机")
            physical_query = f"SELECT id,{','.join(fields)} FROM matter_events ORDER BY id"
            source_columns = db.execute(physical_query).fetchall()

        migrated = Store(legacy_db)
        expected = ("同日第二条", "001-022", "新客户代表", "客户原分机", "示例机构", "新对接人", "原庭务分机", "2027-01-09")
        litigation = migrated.create({**self.project, "kind":"litigation"}, "litigation")
        self.assertEqual(tuple(litigation[k] for k in fields), expected)
        self.assertEqual(litigation["recovered_amount"], "1.0023")
        self.assertEqual(len(litigation["timeline"]), 4)
        legacy_event = next(e for e in litigation["timeline"] if e["id"] == contact_only)
        self.assertEqual(legacy_event, {"id":contact_only, "event_date":"2026-12-02", "note":"", "payment":None})
        collection = migrated.get(2)
        self.assertEqual((collection["sales_name"], collection["sales_contact"]), ("另一个项目销售", "另一个分机"))
        self.assertFalse(set(fields[4:]).intersection(collection))
        self.assertIsNone(migrated.list("collection", {})[0]["latest_communication"])

        migrated.update_event(1, contact_only, {"note":"补充跟进备注"})
        cleared = {**dict.fromkeys(fields, ""), "hearing_date":None}
        migrated.update(1, cleared)
        reopened = Store(legacy_db)
        after_restart = reopened.get(1)
        self.assertEqual({k: after_restart[k] for k in fields}, cleared)
        manager = BackupManager(reopened, legacy_db.parent)
        backup = manager.run()["archive"]
        restored = manager.restore(backup, str(self.root / "联系人迁移恢复"))
        recovered = Store(Path(restored["db_path"])).get(1)
        self.assertEqual({k: recovered[k] for k in fields}, cleared)
        self.assertEqual(next(e["note"] for e in recovered["timeline"] if e["id"] == contact_only), "补充跟进备注")
        for path in (legacy_db, restored["db_path"]):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute(physical_query).fetchall(), source_columns)

    def test_pre_case_numbered_register_fingerprints_and_backup_upgrade(self):
        # Construct an actual two-register SQLite schema as stored in the previous backup format.
        source = self.root / "previous.sqlite3"
        legacy_workspace = self.root / "原工作台"
        folders = []
        with closing(sqlite3.connect(source)) as db, db:
            create_two_register_schema(db)
            db.execute("INSERT INTO settings VALUES('workspace',?)", (str(legacy_workspace),))
            for kind, category in (("contract", "合同审核"), ("archive", "档案库")):
                row = {**self.project, "amount":10_800_000, "kind":kind,
                       "contract_type":"采购合同" if kind == "contract" else None, "sales":"赵某"}
                name = ("001_法-20261201-采购合同-甲方-设备款-10.8-赵某" if kind == "contract"
                        else "001_法-2026-12-01-甲方-设备款")
                physical = legacy_workspace / category / name
                physical.mkdir(parents=True)
                (physical / "原件.txt").write_text(kind, encoding="utf-8")
                folders.append((f"{category}/{name}", physical))
                data = dict(row, folder=name, request_key=kind, initial=json.dumps(row, ensure_ascii=False, sort_keys=True))
                db.execute("""INSERT INTO records(kind,date,contract_type,company,title,contract_number,amount,sales,folder,request_key,initial)
                    VALUES(:kind,:date,:contract_type,:company,:title,:contract_number,:amount,:sales,:folder,:request_key,:initial)""", data)
        manager = BackupManager(self.store, self.store.db_path.parent)
        archive = self.root / "升级前.zip"
        manager._pack(source, folders, archive, manager.default_dir)
        restored = manager.restore(str(archive), str(self.root / "旧备份恢复"))
        store = Store(Path(restored["db_path"]))
        for kind in ("contract", "archive"):
            payload = {**self.project, "kind":kind, "contract_type":"采购合同" if kind == "contract" else None, "sales":"赵某"}
            record = store.create(payload, kind)
            self.assertEqual(len(store.list(kind, {})), 1)
            self.assertNotIn("timeline", record)
            self.assertEqual(store.open_path(record["id"], store.get(record["id"])["files"][0]["id"]).read_text(encoding="utf-8"), kind)
        case = store.create({**self.project, "kind":"collection"}, "new-kind")
        self.assertTrue(Path(case["path"]).is_dir())
        self.assertEqual(case["recovered_amount"], "0")


if __name__ == "__main__":
    unittest.main()
