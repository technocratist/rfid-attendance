"""STEP 23 PART 5. Disposable SQLite v11 including the real tag service."""
import sqlite3
import tkinter as tk
from datetime import date
from time import perf_counter
from unittest.mock import patch
import test_admin_schedule_performance as perf
from test_admin_attendance_query import QueryFixture
from test_admin_attendance_review_gui import ReviewFixture,T,D,E,U
from app.services.attendance_confirmation import ConfirmedAttendanceQueryService
from app.services.attendance_decision import WorkAllocationService,LeaveService,CorrectionError
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.gui.components.attendance_confirmation import selection, AttendanceConfirmPanel
from app.gui.pages.attendance_review import AttendanceReviewPage
from app.gui.navigation import PAGES
from app.gui.theme import Theme

class Closing(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.now=T+86400*8
        self.c=ConfirmedAttendanceQueryService(self.access,now=lambda:self.now)
        self.write("""INSERT INTO employment_terms(term_id,employee_id,effective_from,hourly_wage_krw,
               schedule_type) VALUES('t','a','2026-01-01',12000,'VARIABLE')""",())

    def week(self):
        return self.c.week("a",D)

    def prep(self):
        for r in self.week().rows:
            if not r.saved and r.term:
                self.c.save(r.detail,"NOT_REQUIRED",0,0,0,"휴무 확인")

    def close_days(self):
        self.prep()
        w=self.week()
        action,dates=selection(w,"all",())
        self.c.apply(w,action,"일별 확인",dates)
        self.assertFalse(self.week().issues)

    def close_week(self):
        self.close_days()
        return self.c.apply(self.week(),"week","주별 확인")

    def test_tag_rollover_to_confirmed_snapshot(self):
        for key,day in (("p",D),("n",E)):
            self.shift(key,"a",day,"09:00","18:00",kind="CONTRACTED")
        self.tag(T,1,"CHECK_IN")
        self.tag(U,2,"CHECK_IN")
        self.assertTrue(any("퇴근 누락" in r.tags for r in self.rows_for_review()))
        self.tag(U+32280,33000,"CHECK_OUT")
        raw=self.query("SELECT * FROM attendance_events ORDER BY tagged_at")
        self.assertEqual(len(raw),3)
        alloc=WorkAllocationService(self.access,now=lambda:self.now)
        for row in self.week().rows[:2]:
            r=row.detail.records[0]
            self.c.correct(r,end=r.check_in_at+32400 if row.day==D else r.check_out_at,
                           reason="휴게 확인",no_break=True)
            x=alloc.load(r.record_id)
            alloc.save(x,x.suggest(),"일정 확인")
            d=self.c.load("a",row.day)
            self.c.save(d,"WORKED",1,d.late,d.early,"인정")
        key=self.close_week()
        snap=self.c.confirmed_week("a",E,key)
        self.assertEqual(snap["summary"]["seconds"],64680)
        self.assertEqual(snap["days"][1]["late_seconds"],120)
        self.assertEqual(self.query("SELECT * FROM attendance_events ORDER BY tagged_at"),raw)
        self.assertEqual(self.c.monthly(2027,1)[0]["confirmed_seconds"],64680)
        self.assertTrue(all(r.confirmed_at for r in self.rows().values()))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE work_schedules SET status='CANCELLED' WHERE schedule_id='p'",())
        with self.assertRaises(CorrectionError):
            self.c.void(self.week().rows[0].detail.records[0],reason="불가")
        for category in ("attendance_records","attendance_allocations","work_day_status","weekly_attendance_confirmations"):
            logs=AdminAuditQueryService(self.access).load(AuditQuery(category=category,employee_id="a")).rows
            self.assertTrue(logs)
            self.assertIn("변경 후",logs[0].detail)

    def test_rollover_release_new_version(self):
        key=self.close_week()
        w=self.week()
        with self.assertRaises(CorrectionError):
            self.c.apply(w,"release"," ",[D])
        self.c.apply(w,"release","출근 재확인",[D])
        self.assertEqual(self.week().summary["pending"],1)
        with self.assertRaises(CorrectionError):
            self.c.confirmed_week("a",D)
        self.assertNotEqual(key,self.close_week())
        with self.assertRaises(CorrectionError):
            self.c.confirmed_week("a",D,key)
        self.assertEqual(len(self.query("SELECT * FROM audit_logs WHERE action='REVOKE'")),2)

    def test_unweek_only(self):
        self.close_week()
        self.c.apply(self.week(),"unweek","주 검토")
        self.assertTrue(all(r.confirmed for r in self.week().rows))
        self.assertIsNone(self.week().active)

    def test_payroll_blocks_chain(self):
        self.close_week()
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,status,
            calc_rule_version,input_snapshot_json,gross_amount_krw,deduction_amount_krw,net_amount_krw,
            finalized_at,finalized_by) VALUES('p','b','a',?,'2027-01-06','DRAFT','1','{}',0,0,0,NULL,NULL)""",(E,))
        self.write("UPDATE payroll SET status='FINAL',finalized_at=?,finalized_by=? WHERE payroll_id='p'",
            (self.now,self.owner.admin_id))
        with self.assertRaises(CorrectionError):
            self.c.apply(self.week(),"release","다른 날 변경",[D])
        self.assertTrue(self.week().active)

    def test_rollback(self):
        self.close_week()
        with patch("app.services.attendance_confirmation.audit",side_effect=[None,sqlite3.IntegrityError()]):
            with self.assertRaises(CorrectionError):
                self.c.apply(self.week(),"release","해제 요청",[D])
        self.assertTrue(self.week().active)
        self.assertTrue(self.week().rows[0].confirmed)

    def test_boundaries(self):
        self.write("UPDATE employment_terms SET week_start_weekday=6",())
        w=self.c.week("a","2027-01-01")
        self.assertEqual((w.first,w.end),("2026-12-27","2027-01-03"))
        self.assertEqual(self.c.week("a","2027-02-01").first,"2027-01-31")

    def test_partial_contract(self):
        self.write("UPDATE employment_terms SET effective_from=?,effective_to='2027-01-07'",(E,))
        self.assertEqual(self.c.week("a",E).summary["pending"],2)

    def test_early_and_missing(self):
        self.prep()
        self.now=U
        with self.assertRaises(CorrectionError):
            self.c.apply(self.week(),"week","이른 확정")
        self.assertIn("주 종료 전",self.week().issues)

    def test_stale_batch(self):
        self.prep()
        w=self.week()
        self.c.save(w.rows[0].detail,"REVIEW",None,0,0,"재검토")
        with self.assertRaises(CorrectionError):
            self.c.apply(w,"days","일괄",[E,D])
        with self.assertRaises(CorrectionError):
            self.c.apply(self.week(),"days","일괄",[E,D])
        self.assertFalse(self.week().rows[1].confirmed)

    def test_manual_absence_and_leave(self):
        self.shift("p","a",D,"09:00","18:00")
        self.c.save(self.c.load("a",D),"ABSENT",0,0,0,"결근 확인")
        LeaveService(self.access,now=lambda:self.now).save("a",E,E,"PAID_LEAVE","APPROVED",1,"승인")
        self.c.save(self.c.load("a",E),"PAID_LEAVE",1,0,0,"인정")
        self.close_week()
        summary=self.week().summary
        self.assertEqual((summary["absent"],summary["leave"]),(1,1))

    def test_missing_break_and_allocation(self):
        self.record("r","a",T,T+3600)
        self.assertIn("근무·휴게 미확인",self.week().rows[0].issues)
        self.c.correct(self.c.get("r"),no_break=True,reason="확인")
        self.assertIn("실적 합계 불일치",self.week().rows[0].issues)

    def test_open_alert(self):
        self.shift("n","a",D,"09:00","18:00")
        self.write("""INSERT INTO attendance_alerts(alert_id,employee_id,schedule_id,event_type,
            segment_start,detected_at) VALUES('x','a','n','LATE',?,?)""",(T,T))
        self.assertIn("미해결 근태 알림",self.week().rows[0].issues)

    def test_review_tag(self):
        self.event("unresolved",tagged=T,outcome="REVIEW",assignment="as")
        self.prep()
        w=self.week()
        self.assertIn("RFID 이벤트 검토 필요",w.rows[0].issues)
        with self.assertRaises(CorrectionError):
            self.c.apply(w,"days","차단",[D])
        self.c.review_event(w,"unresolved","중복 입력 확인")
        self.assertFalse(self.week().rows[0].issues)
        self.assertEqual(self.query("SELECT outcome FROM attendance_events"),[("REVIEW",)])
        with self.assertRaises(CorrectionError):
            self.c.review_event(w,"unresolved","동시 등록")

    def test_gui_handler(self):
        from unittest.mock import Mock
        self.prep()
        panel=object.__new__(AttendanceConfirmPanel)
        panel.week=self.week()
        panel.service=self.c
        panel.who,panel.table,panel.action,panel.anchor,panel.reason=Mock(),Mock(),Mock(),Mock(),Mock()
        panel.anchor.get.return_value=D
        panel.emp=lambda:"a"
        panel.who.get.return_value="001"
        panel.action.value.return_value="days"
        panel.reason.get.return_value="일 확정"
        panel.table.selection.return_value=(D,E)
        panel.commit=lambda text,callback:callback()
        panel.save()
        self.assertEqual(self.week().summary["pending"],5)

    def test_window(self):
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("Display required")
        self.addCleanup(root.destroy)
        self.record("r","a",T,T+3600)
        spec=next(s for s in PAGES if s.key=="attendance_review")
        page=AttendanceReviewPage(root,Theme(root),spec,None,service=self.queue,
            run=lambda f:f(),today=lambda:date.fromisoformat(E))
        page.pack(fill="both",expand=True)
        page.kind.set("전체")
        page.on_show()
        root.update()
        page.table.tree.selection_set("r:r")
        page.decision("confirm")
        root.update()
        self.assertIsInstance(page.dialog,AttendanceConfirmPanel)
        self.assertEqual(len(page.dialog.table.get_children()),7)
        page.dialog.close()


class Monthly(QueryFixture):
    VERSION=10
    seed_year=perf.MixedYearTests.seed_year

    def test_60_employees(self):
        from app.database.attendance_correction_migration import migrate
        self.seed_year()
        migrate(self.db)
        service=ConfirmedAttendanceQueryService(self.access)
        start=perf_counter()
        rows=service.monthly(2026,6)
        elapsed=perf_counter()-start
        print(f"June: {elapsed:.4f}s")
        self.assertEqual((len(rows),sum(r['records'] for r in rows)),(60,1200))
        self.assertLess(elapsed,2)
