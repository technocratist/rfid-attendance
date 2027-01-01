"""STEP 23 Part 1, disposable databases only."""
from contextlib import closing
import json
import sqlite3
from unittest.mock import patch

from app.database.attendance_correction_migration import migrate,check_migration,MigrationError
from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.models.auth import AuthError
from app.models.calendar_query import CalendarQueryCriteria
from app.repositories.attendance_correction_repository import AttendanceReviewRepository
from app.services.attendance_correction_service import AttendanceCorrectionService,CorrectionConflict,CorrectionError
from app.services.backup_service import create_snapshot,restore_snapshot
from app.services.schedule_comparison_service import ScheduleComparisonService
from scripts.windows_autostart import check_config
from test_admin_attendance_query import QueryFixture,ts
from test_admin_roles_v2 import create_db
import test_admin_schedule_integration as integration

T=ts("2027-01-04 09:00")
DAY="2027-01-04"


class ExistingWorkflowsV11(integration.WorkflowTests):
    VERSION=11


class Migration(QueryFixture):
    VERSION=10

    def setUp(self):
        super().setUp()
        self.employee("a")
        self.assign("a",self.owner.admin_id)
        self.tag(T,100,"CHECK_IN")
        self.tag(T+3600,3700,"CHECK_OUT")
        self.add_break("b",self.query("SELECT record_id FROM attendance_records")[0][0],600)

    def test_entry_checks_without_hardware(self):
        import attendance_gui_entry
        import cli_entry
        from scripts.migrate_attendance_corrections import main
        config=self.folder/"cli_config.json"
        config.write_text(json.dumps(dict(db_path=self.db.name,branch_code="BR",device_code="DEV",
            mode="HID",log_dir="logs",backup_dir="backups",backup_interval_minutes=60,backup_keep=3,
            no_sound=True,plain=True,restart_limit=0,restart_delay_seconds=5)),encoding="utf-8")
        original=self.query("SELECT * FROM attendance_events")
        for flag in ("--check","--apply","--check"):
            self.assertEqual(main(["--db",str(self.db),flag]),0)
        for entry in (cli_entry,attendance_gui_entry):
            self.assertEqual(entry.main(["--config",str(config),"--check"]),0)
        self.assertEqual(original,self.query("SELECT * FROM attendance_events"))

    def test_migrate_backup_restore_and_startup(self):
        before=self.query("SELECT * FROM attendance_records")
        events=self.query("SELECT * FROM attendance_events")
        self.assertEqual(check_migration(self.db),(10,1))
        result=migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version",db=result.backup),[(10,)])
        self.assertEqual(before,self.query("SELECT * FROM attendance_records",db=result.backup))
        self.assertEqual(before[0],self.query("SELECT * FROM attendance_records")[0][:-3])
        self.assertEqual(events,self.query("SELECT * FROM attendance_events"))
        self.assertEqual(check_migration(self.db),(11,1))
        self.assertFalse(migrate(self.db).migrated)
        check_config(self.db,"BR","DEV")
        snap=create_snapshot(self.db,self.folder/"backup")
        restored=self.folder/"restored.db"
        restore_snapshot(snap.snapshot.folder,restored)
        self.assertEqual(check_migration(restored),(11,1))
        self.assertEqual(events,self.query("SELECT * FROM attendance_events",db=restored))
        self.assertEqual(self.query("SELECT * FROM break_records"),self.query("SELECT * FROM break_records",db=restored))
        self.integrity()

    def test_ddl_rollback(self):
        def fail(c):
            c.execute("DROP INDEX uq_employee_open_session")
            c.execute("ALTER TABLE attendance_records ADD COLUMN tmp TEXT")
            raise RuntimeError("test")
        before=self.query("SELECT name,sql FROM sqlite_schema ORDER BY name")
        with patch("app.database.attendance_correction_migration._apply_schema",fail):
            with self.assertRaises(RuntimeError):
                migrate(self.db)
        self.assertEqual(before,self.query("SELECT name,sql FROM sqlite_schema ORDER BY name"))
        self.assertEqual(check_migration(self.db),(10,1))
        self.assertEqual(len(list(self.folder.glob("*.pre_v11_*.db"))),1)

    def test_refuse_partial_wrong_and_missing(self):
        with self.assertRaises(MigrationError):
            migrate(self.folder/"missing.db")
        with self.assertRaises(MigrationError):
            migrate(self.db,backup=self.db)
        self.write("ALTER TABLE attendance_records ADD COLUMN missing_checkout INTEGER")
        with self.assertRaises(MigrationError):
            migrate(self.db)
        create_db(self.folder/"old.db",9)
        with self.assertRaises(MigrationError):
            migrate(self.folder/"old.db")

    def test_incomplete_v11_fails_closed(self):
        migrate(self.db)
        self.write("DROP TRIGGER tr_v11_evidence")
        with closing(get_connection(self.db,read_only=True)) as c:
            self.assertFalse(supports_attendance_schema(c))
        with self.assertRaises(MigrationError):
            migrate(self.db)


class Corrections(QueryFixture):
    VERSION=11

    def setUp(self):
        super().setUp()
        self.employee("a")
        self.assign("a",self.owner.admin_id)
        self.s=AttendanceCorrectionService(self.access,now=lambda:T+86400*8)
        self.as_of=T+86400*7

    def manual(self):
        return self.s.create("a",T,T+21600,reason="수동 등록")

    def test_rfid_fix_evidence_audit_and_void(self):
        self.tag(T,100,"CHECK_IN")
        self.tag(T+21600,21700,"CHECK_OUT")
        events=self.query("SELECT * FROM attendance_events")
        key=self.query("SELECT record_id FROM attendance_records")[0][0]
        old=self.s.get(key)
        self.assertEqual(old.entry_source,"RFID")
        fixed=self.s.correct(old,start=T-600,end=T+22200,breaks=[(T,T+600),(T+1800,T+2100)],reason="출퇴근 정정")
        self.assertEqual(fixed.worked_seconds,21900)
        self.assertEqual(fixed.check_in_event_id,old.check_in_event_id)
        self.assertEqual(fixed.check_out_event_id,old.check_out_event_id)
        changed=self.s.correct(fixed,breaks=[(T+600,T+1200)],reason="휴게 정정")
        self.assertEqual(changed.worked_seconds,22200)
        cleared=self.s.correct(changed,no_break=True,reason="휴게 없음")
        self.assertEqual(cleared.worked_seconds,22800)
        result=self.s.void(cleared,reason="오등록")
        self.assertEqual(result.status,"VOID")
        self.assertIsNone(result.worked_seconds)
        self.assertEqual(events,self.query("SELECT * FROM attendance_events"))
        logs=self.query("""SELECT before_json,after_json,admin_id FROM audit_logs
            WHERE target_id=? AND reason='휴게 정정'""",(key,))
        before,after,actor=logs[0]
        self.assertEqual((len(json.loads(before)["breaks"]),len(json.loads(after)["breaks"])),(2,1))
        self.assertEqual(actor,self.owner.admin_id)
        self.assertEqual(len(self.s.history(key)),4)
        with self.assertRaises(CorrectionConflict):
            self.s.correct(result,start=T,reason="거부")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("DELETE FROM attendance_corrections")
        self.assertEqual(self.service.search().statistics.worked_seconds,0)

    def test_missing_checkout_coexists_with_live_session(self):
        self.tag(T,100,"CHECK_IN")
        old=self.s.get(self.query("SELECT record_id FROM attendance_records")[0][0])
        detached=self.s.mark_missing_checkout(old,reason="전일 퇴근 누락")
        self.assertIsNone(detached.check_out_at)
        self.assertEqual(self.tag(T+86400,86500,"CHECK_IN").outcome,"CHECK_IN")
        with self.assertRaises(sqlite3.IntegrityError):
            self.record("duplicate","a",T+90000)
        self.assertEqual(self.tag(T+90000,90100,"CHECK_OUT").outcome,"CHECK_OUT")
        with self.assertRaises(CorrectionConflict):
            self.s.correct(detached,end=T+86500,reason="시간 중복")
        fixed=self.s.correct(detached,end=T+18000,no_break=True,reason="누락 보완")
        self.assertEqual((fixed.status,fixed.missing_checkout,fixed.worked_seconds),("COMPLETED",0,18000))
        self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(3,)])

    def test_orphan_checkout_linked_once_to_correct_person(self):
        self.employee("b")
        result=self.tag(T+3600,100,"CHECK_OUT")
        self.assertEqual(result.outcome,"REVIEW")
        before=self.query("SELECT * FROM attendance_events")
        with self.assertRaises(CorrectionConflict):
            self.s.complete_missing_checkin("b",T,result.event_id,reason="직원 불일치")
        record=self.s.complete_missing_checkin("a",T,result.event_id,reason="출근 누락",no_break=True)
        self.assertEqual(record.worked_seconds,3600)
        self.assertEqual(self.query("SELECT * FROM attendance_events"),before)
        self.assertEqual(self.query("SELECT record_id,resolution FROM attendance_event_reviews"),
                         [(record.record_id,"LINKED")])
        with self.assertRaises(CorrectionConflict):
            self.s.complete_missing_checkin("a",T,result.event_id,reason="재사용")

    def test_confirmed_record_lock_and_allocation(self):
        r=self.manual()
        self.write("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,start_at,end_at,
            contracted_seconds) VALUES('s','a',?,?,?,3600)""",(DAY,T,T+3600))
        self.write("""INSERT INTO attendance_allocations(allocation_id,record_id,schedule_id,kind,
            start_at,end_at,created_by) VALUES('z',?,'s','NORMAL',?,?,?)""",
            (r.record_id,T,T+3600,self.owner.admin_id))
        with self.assertRaises(CorrectionConflict):
            self.s.void(r,reason="실적 배분 보호")
        self.write("UPDATE attendance_records SET confirmed_at=1,confirmed_by=?",(self.owner.admin_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("DELETE FROM attendance_allocations")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE work_schedules SET status='CANCELLED',revision=revision+1")
        with self.assertRaises(CorrectionConflict):
            self.s.correct(self.s.get(r.record_id),end=T+7200,reason="확정 보호")

    def test_legacy_review_still_blocks(self):
        self.record("r","a",T,status="REVIEW",reason="시각 검토")
        with self.assertRaises(sqlite3.IntegrityError):
            self.record("next","a",T+86400)
        self.assertEqual(self.tag(T+60,100,"CHECK_IN").outcome,"REVIEW")

    def test_manual_overnight_overlap_and_no_break_comparison(self):
        t=ts("2027-01-04 22:00")
        old=self.s.create("a",t,t+28800,reason="야간")
        self.assertEqual(old.work_date,DAY)
        self.assertIsNone(old.worked_seconds)
        def read():
            return ScheduleComparisonService(self.access,now=self.s.now).month(
                CalendarQueryCriteria(2027,1)).rows[0].records[0].break_seconds
        self.assertIsNone(read())
        with self.assertRaises(CorrectionConflict):
            self.s.create("a",t+18000,t+36000,reason="중복")
        self.s.correct(old,no_break=True,reason="휴게 없음 확인")
        self.assertEqual(read(),0)
        self.s.create("a",t+28800,t+36000,reason="연속")
        self.assertFalse(self.query("SELECT * FROM attendance_events"))

    def test_bad_times_breaks_reason_and_stale_revision(self):
        r=self.manual()
        for args in (dict(end=T),dict(start=True),dict(start=T+999999),
                     dict(breaks=[(T-1,T+20)]),dict(breaks=[(T,T+2),(T+1,T+5)]),
                     dict(breaks=[(T,T+30)],no_break=True)):
            with self.assertRaises(CorrectionError):
                self.s.correct(r,reason="검증",**args)
        with self.assertRaises(CorrectionError):
            self.s.void(r,reason="  ")
        self.assertEqual(self.s.get(r.record_id),r)
        self.s.correct(r,start=T+60,reason="변경")
        with self.assertRaises(CorrectionConflict):
            self.s.correct(r,end=T+7200,reason="동시 변경")

    def test_external_break_change_and_break_conflict(self):
        old=self.manual()
        self.add_break("new",old.record_id,300,T+1800)
        with self.assertRaises(CorrectionConflict):
            self.s.correct(old,no_break=True,reason="오래된 화면")
        self.assertEqual(len(self.s.get(old.record_id).breaks),1)
        with self.assertRaises(CorrectionConflict):
            self.s.correct(self.s.get(old.record_id),end=T+1200,reason="휴게시간 초과")
        self.assertEqual(len(self.s.history(old.record_id)),1)

    def test_alert_key_and_weekly_rollover(self):
        r=self.manual()
        sql="""INSERT INTO attendance_alerts(alert_id,employee_id,record_id,event_type,
            segment_start,detected_at) VALUES(?,'a',?,'LATE_CHECK_IN',?,?)"""
        self.write(sql,("a",r.record_id,T,T+600))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write(sql,("b",r.record_id,T,T+600))
        self.write("UPDATE attendance_alerts SET status='RESOLVED', resolved_at=?",(T+610,))
        self.write(sql,("b",r.record_id,T,T+620))
        self.write("""INSERT INTO weekly_attendance_confirmations(confirmation_id,employee_id,
          week_start,week_end,confirmed_at,confirmed_by) VALUES('w','a','2026-12-30','2027-01-06',1,?)""",
          (self.owner.admin_id,))
        with self.assertRaises(CorrectionConflict):
            self.s.void(r,reason="월 경계")
        self.s.create("a",T+2*86400,T+2*86400+120,reason="다음 주")

    def test_rollback_audit_and_breaks(self):
        r=self.s.correct(self.manual(),breaks=[(T,T+600)],reason="휴게 등록")
        self.write("""CREATE TRIGGER fail BEFORE INSERT ON audit_logs
           BEGIN SELECT RAISE(ABORT,'test audit error'); END""")
        with self.assertRaises(CorrectionError):
            self.s.correct(r,breaks=[(T+600,T+900)],reason="저장 실패")
        self.assertEqual(self.s.get(r.record_id),r)
        self.assertEqual(len(self.s.history(r.record_id)),2)

    def test_branch_and_expiry(self):
        self.second_branch()
        with self.assertRaises(CorrectionError):
            self.s.get("foreign-record")
        with self.assertRaises(CorrectionError):
            self.s.create("foreign",T,T+300,reason="다른 지점")
        record=self.manual()
        self.elapsed+=20
        with self.assertRaises(AuthError):
            self.s.void(record,reason="만료")
        self.assertEqual(self.query("SELECT status FROM attendance_records WHERE employee_id='a'"),[("COMPLETED",)])

    def test_day_confirm_protects_database(self):
        r=self.manual()
        with self.access.authorized_connection(write=True) as (c,session):
            repo=AttendanceReviewRepository(c,session.branch_id)
            self.assertEqual(repo.save("a",DAY,"CONTRACTED","PENDING"),1)
            self.assertEqual(repo.save("a",DAY,"CONTRACTED","WORKED",revision=1,counts=1),1)
            row,=repo.search(DAY,DAY)
            self.assertEqual(repo.confirm(row["day_status_id"],2,session.admin_id),1)
        with self.assertRaises(CorrectionConflict):
            self.s.void(r,reason="잠금")
        with self.assertRaises(sqlite3.IntegrityError):
            self.add_break("b",r.record_id,600)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE attendance_records SET check_out_at=check_out_at+1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,
            start_at,end_at,contracted_seconds) VALUES('s','a',?,?,?,3600)""",(DAY,T,T+3600))

    def test_week_and_final_payroll(self):
        r=self.manual()
        self.write("""INSERT INTO weekly_attendance_confirmations(confirmation_id,employee_id,
            week_start,week_end,confirmed_at,confirmed_by) VALUES('w','a',?,'2027-01-11',1,?)""",
            (DAY,self.owner.admin_id))
        with self.assertRaises(CorrectionConflict):
            self.s.void(r,reason="주 확정")
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
          calc_rule_version,input_snapshot_json) VALUES('p','b','a','2027-01-01','2027-02-01','x','{}')""")
        self.write("UPDATE payroll SET status='FINAL', finalized_at=1, finalized_by=?",(self.owner.admin_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE weekly_attendance_confirmations SET revoked_at=2,revoked_by=?,reason='정정'",(self.owner.admin_id,))
        with self.assertRaises(CorrectionConflict):
            self.s.create("a",T+7*86400,T+7*86400+3600,reason="마감된 기간")
