"""Validate the SQL design against SQLite. These are contract tests, not production B11 tests."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sqlite3
import unittest

ROOT = Path(__file__).resolve().parents[6]
SPEC = importlib.util.spec_from_file_location("capture_schema", ROOT / "app/backend/src/rp_app/store/schema.py")
assert SPEC is not None and SPEC.loader is not None
SCHEMA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SCHEMA)
BLOCKS = re.findall(r"```sql\n(.*?)```", (ROOT / "app/backend/docs/tasks.md").read_text(), re.S)
MIGRATION, PROGRESS = BLOCKS
TASKS = SCHEMA.TASKS_MIGRATION


class DocumentedStorageTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        # Production ships the documented migration as v6; apply everything before it so the doc SQL is what gets tested.
        for version, sql in SCHEMA.MIGRATIONS:
            if version < TASKS:
                self.db.executescript(sql)
        self.db.execute("INSERT INTO tasks(id,name,target,base_done,created_at) VALUES('t_pick_cup','pick_cup',60,24,'2026-12-14')")
        self.db.execute("INSERT INTO batches(id,name,task_id,state,started_at) VALUES('legacy_batch','旧批次','t_pick_cup','closed','2026-12-14')")
        for i in range(4):
            self.db.execute("INSERT INTO segments(session_id,batch_id,seq,origin,status,created_at) VALUES(?,'legacy_batch',?,'app','accepted','2026-12-14')", (str(i), i))
        self.db.executescript(MIGRATION)
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def progress(self, task_id):
        return next(dict(row) for row in self.db.execute(PROGRESS, {"account_id": "operator"}) if row["id"] == task_id)

    def add_platform_task(self):
        # External IDs may match legacy IDs. Only the platform identity index is used for upsert.
        self.db.execute("""INSERT INTO tasks(id,name,target,created_at,source,account_id,platform_task_id,platform_done,remote_revision)
            VALUES('new-local-uuid','pick_cup',60,'2026-12-15','platform','operator','t_pick_cup',24,1)
            ON CONFLICT(account_id,platform_task_id) WHERE source='platform'
            DO UPDATE SET platform_done=excluded.platform_done, remote_revision=excluded.remote_revision""")

    def add_report(self, report_id="report-1", batch_id="platform_batch"):
        self.db.execute("""INSERT INTO task_reports(report_id,task_id,batch_id,account_id,valid_count,payload_json,state,created_at)
            VALUES(?, 'new-local-uuid', ?, 'operator',4,'{}','pending','2026-12-15')""", (report_id, batch_id))

    def test_migration_and_first_sync_preserve_legacy_progress(self):
        old = self.progress("t_pick_cup")
        self.assertEqual(old["platform_done"] + old["pending"], 28)
        self.add_platform_task()
        self.add_platform_task()
        old = self.progress("t_pick_cup")
        self.assertEqual(old["source"], "local")
        self.assertEqual(old["platform_done"] + old["pending"], 28)
        self.assertEqual(self.progress("new-local-uuid")["platform_done"], 24)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM task_reports").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT task_id FROM batches WHERE id='legacy_batch'").fetchone()[0], "t_pick_cup")

    def test_pending_uses_frozen_report_count(self):
        self.add_platform_task()
        self.db.execute("INSERT INTO batches(id,name,task_id,state,started_at) VALUES('platform_batch','平台批次','new-local-uuid','closed','2026-12-15')")
        self.add_report()
        self.assertEqual(self.progress("new-local-uuid")["pending"], 4)
        self.db.execute("UPDATE task_reports SET state='rejected'")
        self.assertEqual(self.progress("new-local-uuid")["pending"], 0)
        self.assertEqual(self.progress("new-local-uuid")["rejected"], 4)
        self.db.execute("UPDATE task_reports SET state='acked'")
        self.assertEqual(self.progress("new-local-uuid")["pending"], 0)
        self.assertEqual(self.progress("new-local-uuid")["rejected"], 0)

    def test_close_and_report_roll_back_together(self):
        self.add_platform_task()
        self.db.execute("INSERT INTO batches(id,name,task_id,state,started_at) VALUES('platform_batch','平台批次','new-local-uuid','ending','2026-12-15')")
        self.db.execute("INSERT INTO wizard_state(batch_id,updated_at) VALUES('platform_batch','2026-12-15')")
        self.add_report()
        self.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                self.db.execute("UPDATE batches SET state='closed', ended_at='2026-12-15' WHERE id='platform_batch'")
                self.db.execute("DELETE FROM wizard_state WHERE batch_id='platform_batch'")
                self.add_report()  # Deliberate unique-key failure after the close statement.
        self.assertEqual(self.db.execute("SELECT state FROM batches WHERE id='platform_batch'").fetchone()[0], "ending")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM wizard_state").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM task_reports").fetchone()[0], 1)

    def test_successful_close_commits_report_and_clears_wizard(self):
        self.add_platform_task()
        self.db.execute("INSERT INTO batches(id,name,task_id,state,started_at) VALUES('platform_batch','平台批次','new-local-uuid','ending','2026-12-15')")
        self.db.execute("INSERT INTO wizard_state(batch_id,updated_at) VALUES('platform_batch','2026-12-15')")
        self.db.commit()
        with self.db:
            self.db.execute("UPDATE batches SET state='closed', ended_at='2026-12-15' WHERE id='platform_batch'")
            self.db.execute("DELETE FROM wizard_state WHERE batch_id='platform_batch'")
            self.add_report()
        self.assertEqual(self.progress("new-local-uuid")["pending"], 4)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM wizard_state").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM task_reports").fetchone()[0], 1)

    def test_new_database_accepts_documented_migration(self):
        fresh = sqlite3.connect(":memory:")
        try:
            for version, sql in SCHEMA.MIGRATIONS:
                if version < TASKS:
                    fresh.executescript(sql)
            fresh.executescript(MIGRATION)
            self.assertEqual(fresh.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
            columns = {row[1] for row in fresh.execute("PRAGMA table_info(tasks)")}
            self.assertTrue({"platform_task_id", "remote_revision"}.issubset(columns))
        finally:
            fresh.close()


    def test_production_tasks_migration_matches_documented_schema(self):
        def shape(apply_v3):
            db = sqlite3.connect(":memory:")
            try:
                for version, sql in SCHEMA.MIGRATIONS:
                    if version < TASKS:
                        db.executescript(sql)
                apply_v3(db)
                tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
                return {t: sorted(r[1] for r in db.execute(f"PRAGMA table_info({t})")) for t in tables}
            finally:
                db.close()

        production = dict(SCHEMA.MIGRATIONS)[TASKS]
        self.assertEqual(shape(lambda db: db.executescript(production)), shape(lambda db: db.executescript(MIGRATION)))

if __name__ == "__main__":
    unittest.main()
