"""STEP 22-C 1. Real login, SQLite v9->v10 and the public service, no live files."""
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app.database.connection import get_connection
from app.database.admin_roles_migration import MigrationError
from app.database.schema_versions import supports_attendance_schema
from app.database.substitution_migration import migrate, check_migration
from app.models.auth import SessionRequired
from app.models.substitution import SubstitutionInput
from app.models.work_schedule import (WorkScheduleConflict as Conflict, WorkScheduleNotFound,
                                     WorkScheduleUnavailable, WorkScheduleValidationError as Invalid)
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.substitution_service import SubstitutionService
from scripts.windows_autostart import check_config
from test_admin_overall_schedule_calendar import Fixture, DATA, Q, ts

DAY = "2027-01-04"
B = SubstitutionInput("b","SS_GN1","PERSONAL","비공개상세")
C = replace(B,employee_id="c")


class MigrationTests(Fixture):
    def test_preserves_existing_links_backup_idempotence(self):
        self.populate()
        before = self.query("SELECT * FROM work_schedule_substitutions")
        with self.assertRaises(WorkScheduleUnavailable):
            SubstitutionService(self.access).load("normal")
        self.assertEqual(check_migration(self.db),(9,1))
        result = migrate(self.db)
        with closing(get_connection(result.backup,read_only=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],9)
            self.assertEqual([tuple(r) for r in conn.execute("SELECT * FROM work_schedule_substitutions")],before)
        self.assertEqual(self.query("SELECT * FROM work_schedule_substitutions"),[before[0]+(None,)*4])
        self.assertFalse(migrate(self.db).migrated)
        self.assertEqual(check_migration(self.db),(10,1))
        self.assertEqual(SubstitutionService(self.access).load("normal").coverage.substitute_net_seconds,3600)
        self.assertEqual(check_config(self.db,"BR","DEV"),Path(self.db).resolve())

    def test_ddl_failure_rolls_back(self):
        def broken(conn):
            conn.execute("ALTER TABLE work_schedule_substitutions ADD COLUMN reason_code TEXT")
            raise RuntimeError("injected")
        with patch("app.database.substitution_migration._apply_schema",broken), self.assertRaises(RuntimeError):
            migrate(self.db)
        self.assertEqual(check_migration(self.db),(9,0))
        self.assertEqual(len(list(Path(self.db).parent.glob("*.pre_v10_*.db"))),1)

    def test_partial_schema_rejected(self):
        self.write("ALTER TABLE work_schedule_substitutions ADD COLUMN reason_code TEXT")
        with self.assertRaises(MigrationError):
            migrate(self.db)

    def test_missing_trigger_rejected(self):
        migrate(self.db)
        self.write("DROP TRIGGER tr_substitution_cancel")
        with self.assertRaises(MigrationError):
            check_migration(self.db)

    def test_empty_schema_matches_migration(self):
        migrate(self.db)
        sql = Path(__file__).resolve().parents[1]/"app/database/schema_v10.sql"
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.executescript(sql.read_text(encoding="utf-8"))
            self.assertTrue(supports_attendance_schema(conn))
            query = "SELECT name,type,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
            self.assertEqual(conn.execute(query).fetchall(),self.query(query))


class ServiceTests(Fixture):
    def setUp(self):
        super().setUp()
        migrate(self.db)
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for emp in ("b","c"):
                EmploymentTermRepository(conn).insert("b",emp,emp+"-term",DATA)
            conn.commit()
        self.s = SubstitutionService(self.access)
        self.orig = self.shift("o","a",DAY,"09:00","15:00",kind="CONTRACTED",minutes=60,
                               bounds=(ts(DAY+" 12:00"),ts(DAY+" 13:00")))
        self.initial = self.s.load("o")

    def test_full_preview_zero_break_and_audit_privacy(self):
        plan = self.s.preview(self.initial,B)
        self.assertTrue(plan.full_interval)
        self.assertEqual(plan.net_seconds,21600)
        self.assertEqual(self.s.search(),())
        state = self.s.register(self.initial,B)
        self.assertEqual(state.coverage,plan.coverage)
        self.assertEqual(state.coverage.remaining_net_seconds,0)
        self.assertEqual(state.original,self.orig)
        self.assertEqual(state.active[0].created_by,self.owner.admin_id)
        audit = self.query("SELECT * FROM audit_logs WHERE target_table='work_schedule_substitutions'")
        self.assertEqual(len(audit),1)
        self.assertIn("SS_GN1",str(audit))
        self.assertNotIn(B.detail,str(audit)+repr(state)+repr(B))
        self.assertEqual(self.query("SELECT reason FROM work_schedule_substitutions"),[(B.detail,)])
        self.assertEqual(self.query("SELECT * FROM work_day_status"),[])

    def test_split_adjacent_cancel_only_one(self):
        a = self.s.register(self.initial,replace(B,start="09:00",end="12:00"))
        b = self.s.register(a,replace(C,start="12:00",end="15:00"))
        self.assertEqual(b.coverage.mode,"FULL")
        c = self.s.cancel(b,a.active[0].substitution_id,reason="변경요청")
        self.assertEqual(c.coverage.mode,"PARTIAL")
        self.assertEqual(c.coverage.remaining_net_seconds,10800)
        self.assertEqual(c.active[0].employee_id,"c")
        self.assertEqual(c.original,self.orig)
        self.assertEqual(self.s.search(employee_id="a",start_date=DAY,end_date=DAY),c.history)
        self.assertEqual(self.s.search(employee_id="b",status="CANCELLED"),(c.history[0],))
        self.assertNotIn("변경요청",str(self.query("SELECT * FROM audit_logs")))

    def test_transfer_within_break(self):
        cmd = replace(B,start="12:15",end="12:45")
        plan = self.s.register(self.initial,cmd)
        self.assertEqual(plan.coverage.remaining_net_seconds,18000)
        self.assertEqual(len(plan.coverage.remaining_breaks),2)
        self.assertEqual(plan.coverage.substitute_net_seconds,1800)

    def test_duration_only_unknown(self):
        self.shift("legacy","a","2027-01-05","09:00","15:00",kind="CONTRACTED",minutes=30)
        part = self.s.register(self.s.load("legacy"),replace(B,start="10:00",end="11:00"))
        self.assertIsNone(part.coverage.remaining_net_seconds)

    def test_overnight_and_next_day(self):
        self.shift("n","a",DAY,"22:00","04:00",kind="CONTRACTED")
        night = self.s.load("n")
        plan = self.s.preview(night,replace(B,pause="00:00",resume="00:30"))
        self.assertEqual(plan.net_seconds,19800)
        part = self.s.register(night,replace(B,work_date="2027-01-05",start="01:00",end="03:00"))
        self.assertEqual(part.coverage.remaining_net_seconds,14400)
        self.assertEqual(part.active[0].work_date,"2027-01-05")

    def test_normal_plus_substitute_and_extra(self):
        self.shift("own","b",DAY,"07:00","09:00",kind="CONTRACTED")
        self.shift("add","b",DAY,"15:00","16:00")
        self.s.register(self.initial,replace(B,pause="10:00",resume="10:30"))
        stats = self.cal.month(Q(2027,1,employee_id="b")).statistics
        self.assertEqual((stats.normal_net_seconds,stats.extra_net_seconds,
                          stats.substitute_net_seconds,stats.net_seconds),(7200,3600,19800,30600))

    def test_modify_replace_cancel_chain(self):
        one = self.s.register(self.initial,B)
        two = self.s.modify(one,one.active[0].substitution_id,replace(B,end="13:00",start="09:00"),reason="단축")
        three = self.s.replace(two,two.active[0].substitution_id,C,reason="교체")
        self.assertEqual(three.active[0].previous_substitution_id,two.active[0].substitution_id)
        final = self.s.cancel(three,three.active[0].substitution_id,reason="원복")
        self.assertEqual(final.coverage,self.initial.coverage)
        self.assertEqual(len(final.history),3)
        self.assertEqual(self.query("SELECT schedule_id FROM work_schedules WHERE status='PLANNED'"),[("o",)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE target_table='work_schedule_substitutions'"),[(6,)])

    def test_audit_failure_rolls_back_replacement(self):
        one = self.s.register(self.initial,B)
        self.write("""CREATE TRIGGER injected BEFORE INSERT ON audit_logs
          WHEN NEW.target_table='work_schedule_substitutions' AND NEW.action='CREATE'
          BEGIN SELECT RAISE(ABORT,'audit'); END""")
        before = self.query("SELECT * FROM audit_logs")
        with self.assertRaises(WorkScheduleUnavailable):
            self.s.replace(one,one.active[0].substitution_id,C,reason="교체")
        self.assertEqual(one,self.s.load("o"))
        self.assertEqual(before,self.query("SELECT * FROM audit_logs"))
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(2,)])

    def test_stale_snapshot_including_cancelled_history(self):
        a = self.s.register(self.initial,B)
        self.s.cancel(a,a.active[0].substitution_id,reason="취소")
        with self.assertRaises(Conflict):
            self.s.register(self.initial,C)
        with self.assertRaises(Conflict):
            self.s.cancel(a,a.active[0].substitution_id,reason="취소")

    def test_duplicate_coverage(self):
        snap = self.s.register(self.initial,replace(B,start="09:00",end="11:00"))
        with self.assertRaises(Conflict):
            self.s.register(snap,replace(C,start="10:59",end="12:00"))

    def test_cross_workplace_and_midnight_conflict(self):
        self.shift("prev","b","2027-01-03","23:00","09:01")
        with self.assertRaises(Conflict):
            self.s.register(self.initial,replace(B,workplace_code="BT_GN2"))

    def test_validation(self):
        for fields in (dict(employee_id="a"),dict(workplace_code="bad"),dict(reason_code="bad"),
                       dict(reason_code="OTHER",detail=" "),dict(detail="line\nbreak"),dict(detail="a"*501),
                       dict(start="08:59",end="10:00"),dict(start="10:00"),dict(end="15:01",start="10:00"),
                       dict(pause="10:00",resume="17:00"),dict(pause="11:00"),dict(start="11:00",end="11:00")):
            with self.subTest(fields=fields),self.assertRaises(Invalid):
                self.s.register(self.initial,replace(B,**fields))
        self.assertFalse(self.s.search())

    def test_missing_contract_and_inactive_employee(self):
        self.employee("d")
        with self.assertRaises(Conflict):
            self.s.register(self.initial,replace(B,employee_id="d"))
        self.write("UPDATE employees SET status='INACTIVE', revision=revision+1 WHERE employee_id='b'")
        with self.assertRaises(Conflict):
            self.s.register(self.initial,B)

    def test_scope_and_logout(self):
        self.second_branch()
        with self.assertRaises(WorkScheduleNotFound):
            self.s.register(self.initial,replace(B,employee_id="foreign"))
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.s.register(self.initial,B)

    def test_attendance_blocks_cancel(self):
        snap = self.s.register(self.initial,B)
        self.record("r","b",ts(DAY+" 09:00"),ts(DAY+" 15:00"),confirmed=True)
        before = self.query("SELECT * FROM attendance_records")
        with self.assertRaisesRegex(Conflict,"ATTENDANCE_EXISTS"):
            self.s.cancel(snap,snap.active[0].substitution_id,reason="취소")
        self.assertEqual(before,self.query("SELECT * FROM attendance_records"))
        self.assertEqual(snap,self.s.load("o"))

    def test_final_payroll(self):
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
          calc_rule_version,input_snapshot_json) VALUES('p','b','a','2027-01-01','2027-02-01','x','{}')""")
        self.write("UPDATE payroll SET status='FINAL', finalized_at=1, finalized_by=?",(self.owner.admin_id,))
        with self.assertRaisesRegex(Conflict,"FINAL_PAYROLL"):
            self.s.register(self.initial,B)

    def test_cannot_edit_linked_shift_or_mark_off(self):
        snap = self.s.register(self.initial,B)
        for emp in ("a","b"):
            day = self.s.editor.load_day(emp,DAY)
            with self.assertRaises(Conflict):
                self.s.editor.change(day,"OFF","휴무")
        self.assertEqual(self.s.load("o"),snap)

    def test_generated_schedule(self):
        day = "2027-01-11"
        self.batch.apply("a",day,day,expected=self.batch.preview("a",day,day))
        key = self.query("SELECT schedule_id FROM work_schedules WHERE work_date=?",(day,))[0][0]
        snap = self.s.register(self.s.load(key),B)
        self.batch.apply("a",day,day,expected=self.batch.preview("a",day,day))
        self.assertEqual(self.s.load(key),snap)

    def test_invalid_action_change_reason_and_direct_sql(self):
        snap = self.s.register(self.initial,B)
        ident = snap.active[0].substitution_id
        with self.assertRaises(Invalid):
            self.s.modify(snap,ident,C,reason="교체")
        with self.assertRaises(Invalid):
            self.s.replace(snap,ident,B,reason="교체")
        with self.assertRaises(Invalid):
            self.s.cancel(snap,ident,reason=" ")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE work_schedule_substitutions SET status='CANCELLED',cancelled_at=unixepoch(),cancelled_by=?",(self.owner.admin_id,))

    def test_off_and_reviewed_dates(self):
        editor = self.s.editor
        editor.change(editor.load_day("b",DAY),"OFF","휴무 요청")
        with self.assertRaises(Conflict):
            self.s.register(self.initial,B)
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,attendance_status)
                      VALUES('day','a',?,'OFF','REVIEW')""",(DAY,))
        with self.assertRaises(Conflict):
            self.s.register(self.initial,C)

    def test_db_overlap_guard_even_for_direct_insert(self):
        self.s.register(self.initial,B)
        self.shift("extra","c",DAY,"11:00","12:00")
        with self.assertRaisesRegex(sqlite3.IntegrityError,"overlapping"):
            self.write("""INSERT INTO work_schedule_substitutions(substitution_id,original_schedule_id,
                replacement_schedule_id,reason,created_by,reason_code,workplace_code)
                VALUES('test','o','extra','test',?,'OTHER','SS_GN1')""",(self.owner.admin_id,))

    def test_successor_cannot_point_to_a_different_original(self):
        state = self.s.register(self.initial,B)
        prior = state.active[0].substitution_id
        self.s.cancel(state,prior,reason="취소")
        self.shift("other","a",DAY,"15:00","17:00",kind="CONTRACTED")
        self.shift("extra","b",DAY,"15:00","17:00")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("""INSERT INTO work_schedule_substitutions(substitution_id,original_schedule_id,
                replacement_schedule_id,reason,created_by,reason_code,workplace_code,previous_substitution_id)
                VALUES('test','other','extra','test',?,'OTHER','SS_GN1',?)""",(self.owner.admin_id,prior))

    def test_post_midnight_requires_valid_contract_on_new_day(self):
        self.shift("month","a","2027-01-31","22:00","02:00",kind="CONTRACTED")
        snap = self.s.load("month")
        with self.assertRaises(Conflict):
            self.s.register(snap,replace(B,start="00:00",end="02:00",work_date="2027-02-01"))
        self.assertEqual(self.s.register(snap,B).coverage.mode,"FULL")

    def test_changed_original_rejected_and_cancelled_original_not_eligible(self):
        editor = self.s.editor
        editor.change(editor.load_day("a",DAY),"EDIT","시간 변경",schedule_id="o",
                      start="09:30",end="15:00",pause="12:00",resume="13:00")
        with self.assertRaises(Conflict):
            self.s.register(self.initial,B)
        editor.change(editor.load_day("a",DAY),"CANCEL","일정 취소",schedule_id="o")
        with self.assertRaises(Conflict):
            self.s.load("o")

    def test_search_conditions(self):
        self.s.register(self.initial,B)
        self.assertEqual(self.s.search(start_date="2027-01-05"),())
        with self.assertRaises(Invalid):
            self.s.search(start_date="2027-02-01",end_date=DAY)
        with self.assertRaises(Invalid):
            self.s.search(status="UNKNOWN")

    def test_two_sessions_race_for_same_interval(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from app.services.admin_session_access import AdminSessionAccess
        from test_admin_login import PASSWORD
        import gc
        gc.collect()  # dispose any Tk cycles from earlier GUI modules on the main thread
        auth = self.auth()
        second = SubstitutionService(AdminSessionAccess(auth,auth.login("owner",PASSWORD)))
        barrier = Barrier(2)
        def attempt(service, command):
            barrier.wait(timeout=10)
            try:
                service.register(self.initial,command)
                return True
            except Conflict:
                return False
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(attempt,[self.s,second],[B,C]))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(len(self.s.search()),1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_schedules"),[(2,)])

    def test_v10_employee_rfid_and_protected_replacement(self):
        snap = self.s.register(self.initial,B)
        self.assign("b",self.owner.admin_id)
        at = ts(DAY+" 09:00")
        self.assertEqual(self.tag(at,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(at+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        before = self.query("SELECT * FROM attendance_events")
        with self.assertRaisesRegex(Conflict,"ATTENDANCE_EXISTS"):
            self.s.replace(snap,snap.active[0].substitution_id,C,reason="교체")
        self.assertEqual(self.query("SELECT * FROM attendance_events"),before)
        self.assertEqual(len(before),2)
