import unittest
from dataclasses import replace
import test_admin_attendance_bulk as prior
from test_admin_attendance_review_gui import ReviewFixture,T,D,E
from app.services.attendance_bulk import AttendanceToleranceSimulationService,CorrectionError
from app.services.attendance_tolerance import (AttendanceToleranceService,AttendanceTolerancePolicy,
                                               AttendanceToleranceSettings,EXACT,ALLOWED)
from app.services.attendance_alert import AttendanceAlertService
from app.services.attendance_query_service import AttendanceQueryService
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery


class Boundary(unittest.TestCase):
    def test_all_directions(self):
        cfg=AttendanceToleranceSettings(enabled=True,early_out_on=True,early_out=20)
        for name,index,sign in [('early_in',0,-1),('late_in',0,1),('early_out',1,-1),('late_out',1,1)]:
            for step in (-1,0,1):
                pair=[0,0]
                pair[index]=sign*(cfg.limit(name)+step)
                self.assertEqual(AttendanceTolerancePolicy.classify(cfg,*pair)==ALLOWED,step<=0)
                self.assertNotEqual(AttendanceTolerancePolicy.classify(replace(cfg,enabled=False),*pair),ALLOWED)
        self.assertEqual(AttendanceTolerancePolicy.classify(cfg,0,0),EXACT)
        for bad in (True,1.2,-1,3601):
            with self.assertRaises(CorrectionError):
                replace(cfg,late_in=bad)


class Tolerance(ReviewFixture):
    term=prior.BulkTests.term
    normal=prior.BulkTests.normal

    def setUp(self):
        super().setUp()
        self.term("t")
        self.api=AttendanceToleranceService(self.access)
        self.bulk=AttendanceToleranceSimulationService(self.access,now=lambda:T+86400*10)
        self.old,ok=self.api.settings()
        self.assertTrue(ok)
        self.on=replace(self.old,enabled=True)

    def enable(self,**kw):
        return self.api.configure(self.old,replace(self.on,**kw),"지점 기준 적용")

    def test_simulation_and_save(self):
        self.normal(59)
        original=self.query("select * from attendance_events")
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"review")
        a,b=self.bulk.simulate(D,E,None,self.on)
        self.assertEqual((a.rate,b.rate,b.rest),(0,100,1))
        self.assertEqual(self.api.settings()[0],self.old)
        self.assertFalse(self.query("select * from attendance_allocations"))
        self.enable()
        p=self.bulk.preview(D,D)
        self.assertEqual(p.rows[0].note,ALLOWED)
        result=self.bulk.execute(p,"검토 완료")
        self.assertEqual(result.rows[0].state,"success",result.rows[0].note)
        self.assertEqual(self.query("select late_seconds from work_day_status"),[(0,)])
        self.assertEqual(original,self.query("select * from attendance_events"))
        self.assertIn('"start_delta"',self.query("select after_json from audit_logs where action='CONFIRM'")[0][0])
        self.assertEqual(self.bulk.simulate(D,D,None,p.policy)[0].rate,None)
        self.assertIn("조기 출근",AdminAuditQueryService(self.access).load(
            AuditQuery(category="attendance_tolerance_settings")).rows[0].detail)

    def test_extended_interval(self):
        self.shift("s","a",D,"09:00","15:00",kind="CONTRACTED")
        self.tag(T-600,100,"CHECK_IN")
        self.tag(T+22200,22900,"CHECK_OUT")
        self.bulk.correct(self.bulk.load("a",D).records[0],no_break=True,reason="휴게 확인")
        self.enable()
        p=self.bulk.preview(D,D)
        self.assertEqual(p.rows[0].note,ALLOWED)
        self.assertEqual(self.bulk.execute(p,"정상").rows[0].state,"success")
        dist=self.bulk.load("a",D).allocations[0]
        self.assertEqual(dist.saved[0][1].net,22800)

    def test_stale(self):
        self.normal()
        p=self.bulk.preview(D,D)
        self.enable()
        self.assertEqual(self.bulk.execute(p,"변경").rows[0].state,"failed")
        with self.assertRaises(CorrectionError):
            self.enable()

    def test_permission(self):
        _,access,_=self.manager()
        with self.assertRaises(CorrectionError):
            AttendanceToleranceService(access).configure(self.old,self.on,"권한")

    def test_conflicts(self):
        with self.assertRaises(CorrectionError):
            self.enable(late_in=60)
        self.enable()
        alerts=AttendanceAlertService(self.access)
        old,_=alerts.settings()
        with self.assertRaises(CorrectionError):
            alerts.configure(old,replace(old,checkout=10),"충돌")

    def test_no_break_unknown(self):
        self.normal(12,False)
        self.enable()
        self.assertEqual(self.bulk.preview(D,D).rows[0].state,"review")

    def test_manual_only(self):
        self.normal(1)
        self.enable(auto_allocate=False)
        self.assertIn("수동 배분",self.bulk.preview(D,D).rows[0].note)

    def test_rollback(self):
        self.write("""CREATE TRIGGER block BEFORE INSERT ON audit_logs
          BEGIN SELECT RAISE(ABORT,'test'); END""",())
        with self.assertRaises(CorrectionError):
            self.enable()
        self.assertEqual(self.api.settings()[0],self.old)

    def test_views(self):
        from app.services.schedule_comparison_service import ScheduleComparisonService
        from app.models.calendar_query import CalendarQueryCriteria
        from app.gui.comparison_policy import flag_text
        from app.gui.attendance_table import row_values
        self.normal(59)
        self.enable()
        page=AttendanceQueryService(self.access,now=lambda:T+86400).search()
        self.assertIn(ALLOWED,row_values(page.items[0]))
        month=ScheduleComparisonService(self.access,now=lambda:T+86400).month(CalendarQueryCriteria(2027,1))
        self.assertEqual(month.rows[0].start_delta,59)
        self.assertEqual(flag_text(month.rows[0]),ALLOWED)

    def test_week(self):
        self.normal(59)
        self.enable()
        self.shift("n","a","2027-01-10","19:00","02:00",kind="CONTRACTED")
        self.tag(T+6*86400+36059,6*86400+36159,"CHECK_IN")
        self.tag(T+6*86400+61200,6*86400+61300,"CHECK_OUT")
        self.bulk.correct(self.bulk.load("a","2027-01-10").records[0],no_break=True,reason="휴게 없음")
        for mode in ("day","week"):
            p=self.bulk.preview(D,"2027-01-10",mode=mode)
            self.assertTrue(all(x.state=="success" for x in self.bulk.execute(p,"검토").rows))
        from app.services.attendance_confirmation import ConfirmedAttendanceQueryService
        self.assertEqual(ConfirmedAttendanceQueryService(self.access).confirmed_week("a",E)["summary"]["seconds"],46800-118)

    def test_end_of_month_and_history(self):
        from test_admin_attendance_query import ts
        day="2027-01-31"
        start=ts(day+" 19:00")
        self.bulk.now=lambda:start+86400
        self.shift("n","a",day,"19:00","02:00",kind="CONTRACTED")
        self.tag(start-30,100,"CHECK_IN")
        self.tag(start+25200+600,25930,"CHECK_OUT")
        self.bulk.correct(self.bulk.load("a",day).records[0],no_break=True,reason="휴게 없음")
        cfg=self.enable()
        p=self.bulk.preview(day,day)
        self.assertEqual(p.rows[0].note,ALLOWED)
        self.assertEqual(self.bulk.execute(p,"월 경계").rows[0].state,"success")
        snapshot=self.query("select * from work_day_status")
        self.api.configure(cfg,self.old,"복원")
        self.assertEqual(snapshot,self.query("select * from work_day_status"))
        items=AttendanceQueryService(self.access,now=self.bulk.now).search().items
        self.assertEqual(items[0].timing_label,ALLOWED)
        self.assertEqual(self.bulk.preview(day,day).rows[0].state,"done")

    def test_alert_still_blocks(self):
        self.normal(30)
        self.enable()
        self.write("""INSERT INTO attendance_alerts(alert_id,employee_id,schedule_id,event_type,
            segment_start,detected_at) VALUES('x','a','s','LATE',?,?)""",(T,T))
        self.assertIn("알림",self.bulk.preview(D,D).rows[0].note)

    def test_simulation_format(self):
        from app.gui.components.attendance_tolerance import AttendanceTolerancePreviewDialog
        self.normal(25)
        result=self.bulk.simulate(D,E,None,self.on)
        self.assertIn("허용 1건",AttendanceTolerancePreviewDialog.format(*result))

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
        page.decision("tolerance")
        dialog=page.dialog
        dialog.fill(self.on)
        self.assertEqual(dialog.read(),self.on)
        dialog.fields["late_in"][2].set("60")
        with self.assertRaises(CorrectionError):
            dialog.read()
        dialog.close()
