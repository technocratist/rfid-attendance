from contextlib import closing
import unittest
from time import perf_counter
from app.database.connection import get_connection
from app.services.attendance_bulk import AttendanceBulkConfirmationService, CorrectionError
from app.services.attendance_confirmation import ConfirmedAttendanceQueryService
from test_admin_attendance_review_gui import ReviewFixture,T,D,E
from test_admin_attendance_query import QueryFixture
import test_admin_calendar_query as calendar
import test_admin_schedule_performance as perf


class BulkTests(ReviewFixture):
    term=calendar.CalendarTests.term

    def setUp(self):
        super().setUp()
        self.term("t")
        self.bulk=AttendanceBulkConfirmationService(self.access,now=lambda:T+86400*10)

    def normal(self,delta=0,rest=True):
        self.shift("s","a",D,"09:00","15:00",kind="CONTRACTED")
        self.tag(T+delta,100,"CHECK_IN")
        self.tag(T+21600,21700-delta,"CHECK_OUT")
        if rest:
            self.bulk.correct(self.bulk.load("a",D).records[0],no_break=True,reason="휴게 없음 확인")

    def test_flow(self):
        self.normal()
        raw=self.query("select * from attendance_events")
        p=self.bulk.preview(D,"2027-01-10")
        self.assertEqual([x.state for x in p.rows],["ready"]*6+["review"],[x.note for x in p.rows])
        self.assertFalse(self.query("select * from attendance_allocations"))
        r=self.bulk.execute(p,"정상 검토")
        self.assertEqual([x.state for x in r.rows],["success"]*6+["review"],[x.note for x in r.rows])
        self.assertEqual(len(self.query("select * from attendance_allocations")),1)
        self.assertEqual(self.query("select * from attendance_events"),raw)
        self.assertEqual(len(self.query("select * from audit_logs where reason like ?",("%"+r.batch_id+"%",))),13)
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"done")
        self.assertEqual(self.bulk.execute(p,"중복").rows[0].state,"failed")

    def test_week(self):
        self.normal()
        self.shift("n","a","2027-01-10","19:00","02:00",kind="CONTRACTED")
        self.tag(T+6*86400+36000,6*86400+36100,"CHECK_IN")
        self.tag(T+6*86400+61200,6*86400+61300,"CHECK_OUT")
        self.bulk.correct(self.bulk.load("a","2027-01-10").records[0],no_break=True,reason="휴게 없음")
        week=lambda:self.bulk.preview(D,"2027-01-10",mode="week")
        self.assertEqual(week().rows[0].state,"review")
        r=self.bulk.execute(self.bulk.preview(D,"2027-01-10"),"정상")
        self.assertTrue(all(x.state=="success" for x in r.rows),[x.note for x in r.rows])
        self.assertEqual(self.bulk.execute(week(),"주 마감").rows[0].state,"success")
        self.assertEqual(week().rows[0].state,"done")
        self.assertEqual(ConfirmedAttendanceQueryService(self.access).confirmed_week("a",E)["summary"]["seconds"],46800)

    def test_rollback(self):
        self.normal()
        p=self.bulk.preview(D,E)
        self.write("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit_logs
            WHEN NEW.action='CONFIRM' BEGIN SELECT RAISE(ABORT,'test'); END""",())
        result=self.bulk.execute(p,"확정")
        self.assertTrue(all(x.state=="failed" for x in result.rows))
        for table in ("attendance_allocations","work_day_status"):
            self.assertFalse(self.query("select * from "+table))

    def test_late(self):
        self.normal(60)
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"review")

    def test_break_unknown(self):
        self.normal(rest=False)
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"review")

    def test_changed_and_other_employee(self):
        self.employee("b","동명이인","002","SS_GN2")
        self.term("t2","b")
        self.assertEqual(len(self.bulk.preview(E,E,"SS_GN2").rows),1)
        p=self.bulk.preview(E,E)
        self.shift("extra","a",E,"09:00","13:00")
        result=self.bulk.execute(p,"확인")
        self.assertEqual({x.employee:x.state for x in result.rows},{"a":"failed","b":"success"})

    def test_missing_and_invalid(self):
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"review")
        with self.assertRaises(CorrectionError):
            self.bulk.execute(self.bulk.preview(E,E)," ")
        for args in [(E,D),(D,D,"bad"),(D,"2029-01-01")]:
            with self.assertRaises(CorrectionError):
                self.bulk.preview(*args)


    def test_tag_review_and_alert(self):
        self.normal()
        self.event("unresolved",tagged=T,outcome="REVIEW",assignment="as")
        self.assertIn("RFID",self.bulk.preview(D,D).rows[0].note)
        self.write("""INSERT INTO attendance_alerts(alert_id,employee_id,schedule_id,event_type,
            segment_start,detected_at) VALUES('x','a','s','LATE',?,?)""",(T,T))
        self.assertIn("알림",self.bulk.preview(D,D).rows[0].note)

    def test_paid_after_preview(self):
        p=self.bulk.preview(E,E)
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,status,
            calc_rule_version,input_snapshot_json,gross_amount_krw,deduction_amount_krw,net_amount_krw,
            finalized_at,finalized_by) VALUES('p','b','a',?,'2027-01-06','DRAFT','1','{}',0,0,0,NULL,NULL)""",(E,))
        self.write("UPDATE payroll SET status='FINAL',finalized_at=?,finalized_by=? WHERE payroll_id='p'",
            (T+86400*8,self.owner.admin_id))
        self.assertEqual(self.bulk.execute(p,"확정").rows[0].state,"failed")
        self.assertIn("급여 마감",self.bulk.preview(E,E).rows[0].note)
        self.assertFalse(self.query("SELECT * FROM work_day_status"))

    def test_expired(self):
        from app.models.auth import AuthError
        p=self.bulk.preview(E,E)
        self.elapsed+=15
        with self.assertRaises(AuthError):
            self.bulk.execute(p,"확정")
        self.assertFalse(self.query("SELECT * FROM work_day_status"))

    def test_pending_leave(self):
        from app.services.attendance_decision import LeaveService
        LeaveService(self.access).save("a",E,E,"UNPAID","PENDING",None,"신청")
        self.assertIn("휴가",self.bulk.preview(E,E).rows[0].note)

    def test_normal_with_break_and_no_double_deduction(self):
        self.shift("s","a",D,"09:00","15:00",kind="CONTRACTED",minutes=30)
        self.tag(T,100,"CHECK_IN")
        self.tag(T+21600,21700,"CHECK_OUT")
        self.bulk.correct(self.bulk.load("a",D).records[0],
            breaks=[(T+3600,T+5400)],reason="실제 휴게")
        p=self.bulk.preview(D,D)
        self.assertEqual(self.bulk.execute(p,"정상").rows[0].state,"success")
        self.assertEqual(self.query("select end_at-start_at-break_seconds from attendance_allocations"),[(19800,)])

    def test_manual_record_needs_review(self):
        self.shift("s","a",D,"09:00","15:00",kind="CONTRACTED")
        self.bulk.create("a",T,T+21600,no_break=True,reason="누락")
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"review")

    def test_week_across_month(self):
        self.assertEqual(self.bulk.preview("2027-01-03","2027-01-03",mode="week").rows[0].first,
                         "2026-12-28")

    def test_gui_preview_and_confirm(self):
        from unittest.mock import Mock,patch
        from app.gui.components.attendance_bulk import AttendanceBulkConfirmationPage,summary
        page=object.__new__(AttendanceBulkConfirmationPage)
        page.preview=self.bulk.preview(D,E)
        self.assertIn("검토 필요 1건",summary(page.preview.rows))
        page.service=self.bulk
        page.params=lambda:(D,E,None,"day")
        page.filter=Mock()
        page.filter.value.return_value=False
        page.reason=Mock()
        page.reason.get.return_value="정상"
        page.page=Mock()
        page.page.run.side_effect=lambda f:f()
        page.winfo_exists=lambda:True
        page.submit,page.caption,page.render,page.update_idletasks=Mock(),Mock(),Mock(),Mock()
        with patch("app.gui.components.attendance_bulk.messagebox.askyesno",side_effect=[False,True]):
            page.save()
            self.assertFalse(self.query("select * from work_day_status"))
            page.save()
        self.assertIn("성공 1건",summary(page.preview.rows))

    def test_window(self):
        import tkinter as tk
        from datetime import date
        from app.gui.pages.attendance_review import AttendanceReviewPage
        from app.gui.navigation import PAGES
        from app.gui.theme import Theme
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("Display required")
        self.addCleanup(root.destroy)
        spec=next(s for s in PAGES if s.key=="attendance_review")
        page=AttendanceReviewPage(root,Theme(root),spec,None,service=self.queue,
            run=lambda f:f(),today=lambda:date.fromisoformat(E))
        page.pack(fill="both",expand=True)
        page.on_show()
        page.start.set(D)
        page.decision("bulk")
        dialog=page.dialog
        dialog.service=self.bulk
        dialog.load()
        root.update_idletasks()
        self.assertEqual(len(dialog.days.tree.get_children()),2)
        dialog.filter.choose(True)
        dialog.render()
        self.assertEqual(len(dialog.days.tree.get_children()),1)
        self.assertTrue(dialog.submit.instate(["disabled"]))
        dialog.close()


class Scale(QueryFixture):
    VERSION=10
    seed_year=perf.MixedYearTests.seed_year

    def test_month(self):
        self.seed_year()
        # Shift 12 of 48 normal workers per day by 59 seconds in the fixture,
        # before creating their immutable event history.
        with closing(get_connection(self.db)) as db,db:
            db.execute("""UPDATE attendance_records SET check_in_at=check_in_at+59
                WHERE work_date LIKE '2026-06-%' AND cast(employee_id as integer)%5=2""")
        from app.database.attendance_correction_migration import migrate
        with closing(get_connection(self.db)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO rfid_cards(card_id,branch_id,uid,card_number)
                SELECT employee_id,branch_id,printf('%010d',employee_id),employee_code FROM employees""")
            db.execute("""INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,
                assigned_at,assigned_by) SELECT employee_id,branch_id,employee_id,employee_id,1,? FROM employees""",
                (self.owner.admin_id,))
            for direction,col in (("CHECK_IN","check_in_at"),("CHECK_OUT","check_out_at")):
                db.execute(f"""INSERT INTO attendance_events(event_id,branch_id,device_id,assignment_id,
                    raw_uid,normalized_uid,tagged_at,outcome)
                    SELECT ?||record_id,'b','d',employee_id,uid,uid,{col},?
                    FROM attendance_records JOIN rfid_cards ON employee_id=card_id""",(direction,direction))
            db.execute("""UPDATE attendance_records SET check_in_event_id='CHECK_IN'||record_id,
                        check_out_event_id='CHECK_OUT'||record_id WHERE work_date LIKE '2026-06-%'""")
        migrate(self.db)
        with closing(get_connection(self.db)) as db,db:
            db.execute("""INSERT INTO employment_terms(term_id,employee_id,effective_from,hourly_wage_krw,
              schedule_type) SELECT 't'||employee_id,employee_id,'2026-01-01',12000,'VARIABLE' FROM employees""")
        begin=perf_counter()
        from app.services.attendance_bulk import AttendanceToleranceSimulationService,AttendanceToleranceSettings
        api=AttendanceToleranceSimulationService(self.access,now=lambda:T)
        before,after=api.simulate("2026-06-01","2026-06-30",None,AttendanceToleranceSettings(enabled=True))
        print("Simulation",before,after,before.rate,after.rate,perf_counter()-begin,flush=True)
        self.assertEqual((before.exact,after.tolerated,after.review),(720,240,240))
        from app.services.attendance_tolerance import AttendanceToleranceService
        AttendanceToleranceService(self.access).configure(AttendanceToleranceSettings(),
            AttendanceToleranceSettings(enabled=True),"허용 테스트")
        begin=perf_counter()
        p=AttendanceBulkConfirmationService(self.access,now=lambda:T).preview("2026-06-01","2026-06-30")
        print("Monthly preview 60 employees, 14400 records, 1200 in month",perf_counter()-begin,flush=True)
        self.assertEqual(len(p.rows),1800)
        self.assertEqual(sum(r.state=="ready" for r in p.rows),960)
        begin=perf_counter()
        saved=AttendanceBulkConfirmationService(self.access,now=lambda:T).execute(p,"월간 정상 근무")
        print("Confirmed 960 normal days",perf_counter()-begin,flush=True)
        self.assertEqual(sum(r.state=="success" for r in saved.rows),960)
        self.assertEqual(self.query("SELECT COUNT(*) FROM attendance_events"),[(28800,)])
        self.integrity()
