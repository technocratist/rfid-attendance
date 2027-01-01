"""v11 acceptance examples for STEP 23 PART 4."""
import tkinter as tk
import unittest
from dataclasses import replace
from unittest.mock import patch,Mock

from test_admin_attendance_review_gui import ReviewFixture,T,D,E,U
from app.gui.components.attendance_decision import (seconds, JudgmentDialog,LeaveDialog,WorkAllocationDialog)
from app.gui.pages.attendance_review import AttendanceReviewPage
from app.gui.navigation import PAGES
from app.gui.theme import Theme
from app.models.auth import AuthError
from app.models.calendar_query import CalendarQueryCriteria
from app.services.attendance_decision import (AttendanceJudgmentService,WorkAllocationService,LeaveService,
    CorrectionError,CorrectionConflict,Portion)
from app.services.schedule_comparison_service import ScheduleComparisonService

H=3600


class Decisions(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.j=AttendanceJudgmentService(self.access,now=lambda:U)
        self.l=LeaveService(self.access,now=lambda:U)
        self.w=WorkAllocationService(self.access,now=lambda:U)

    def work(self):
        self.shift("normal","a",D,"09:00","15:00",kind="CONTRACTED")
        self.record("r","a",T+600,T+6*H-300)
        self.add_break("b","r",1800,T+2*H)
        return self.w.load("r")

    def sub(self,start="15:00",end="21:00"):
        self.employee("b")
        self.shift("orig","b",D,"15:00","21:00",kind="CONTRACTED")
        self.shift("rep","a",D,start,end)
        self.write("""INSERT INTO work_schedule_substitutions(substitution_id,original_schedule_id,
              replacement_schedule_id,reason,created_by,workplace_code,reason_code)
              VALUES('link','orig','rep','test',?,'SS_GN1','PERSONAL')""",(self.owner.admin_id,))

    def combined(self):
        self.shift("normal","a",D,"09:00","15:00",kind="CONTRACTED")
        self.sub()
        self.record("r","a",T,T+12*H)
        for i in (3,9):
            self.add_break(str(i),"r",1800,T+i*H)
        return self.w.load("r")

    def test_eleven_hours(self):
        x=self.combined()
        parts=x.suggest()
        self.assertEqual([(p.kind,p.net) for p in parts],[("NORMAL",19800),("SUBSTITUTE",19800)])
        self.w.save(x,parts,"연속 근무")
        self.assertEqual(self.query("SELECT sum(end_at-start_at-break_seconds) FROM attendance_allocations"),[(39600,)])
        self.assertEqual(self.j.load("a",D).proposal,"WORKED")
        self.assertEqual(self.j.load("b",D).proposal,"NOT_REQUIRED")

    def test_mismatch_overlap_and_wrong_rest(self):
        x=self.combined()
        a,b=x.suggest()
        for bad in ((a,), (a,a), (replace(a,end=a.end-1),b),(replace(a,end=a.end+1),b),
                    (replace(a,rest=0),replace(b,rest=3600)),(replace(a,kind="EXTRA"),b),
                    (replace(a,schedule="orig"),b),(replace(a,rest=0),b)):
            with self.assertRaises(CorrectionError):
                self.w.save(x,bad,"차단")
        self.assertFalse(self.w.load("r").saved)

    def test_partial_and_leave_cover(self):
        self.sub("16:00","18:00")
        self.l.save("b",D,D,"PAID_LEAVE","APPROVED",1,"승인")
        original=self.j.load("b",D)
        self.assertEqual(original.plans[0].gross_seconds,4*H)
        self.assertEqual(original.proposal,"PAID_LEAVE")
        self.assertEqual(self.j.load("a",D).plans[0].kind,"SUBSTITUTE")
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules WHERE status='PLANNED'"),[(2,)])
        rows=self.rows_for_review()
        self.assertTrue(any(r.person.key=="a" and "출근 누락" in r.tags for r in rows))
        self.assertFalse(any(r.person.key=="b" and "출근 누락" in r.tags for r in rows))

    def test_separate_recognized_and_observed(self):
        x=self.work()
        self.w.save(x,x.suggest(),"확인")
        day=self.j.load("a",D)
        self.assertEqual((day.late,day.early),(600,300))
        self.j.save(day,"WORKED",1,240,60,"승인")
        updated=self.j.load("a",D)
        self.assertEqual((updated.saved["late_seconds"],updated.saved["early_leave_seconds"]),(240,60))
        self.assertEqual(updated.late,600)
        self.assertEqual(self.query("""SELECT json_extract(after_json,'$.observed_early_seconds')
                  FROM audit_logs WHERE target_table='work_day_status'"""),[(300,)])
        with self.assertRaises(CorrectionConflict):
            self.j.save(day,"WORKED",1,0,0,"중복")

    def test_release_invalidate_reassign(self):
        x=self.work()
        self.w.save(x,x.suggest(),"등록")
        day=self.j.load("a",D)
        self.j.save(day,"WORKED",1,0,0,"승인")
        with self.assertRaises(CorrectionConflict):
            self.w.correct(x.record,start=T,reason="수정")
        self.w.save(self.w.load("r"),(),"해제",release=True)
        self.assertEqual(self.j.load("a",D).saved["attendance_status"],"PENDING")
        self.w.correct(x.record,start=T,reason="수정")
        with self.assertRaises(CorrectionConflict):
            self.w.save(x,x.suggest(),"이전 자료")
        y=self.w.load("r")
        self.w.save(y,y.suggest(),"재배분")
        self.assertEqual(self.j.load("a",D).late,0)

    def test_schedule_change_conflict(self):
        x=self.work()
        self.write("UPDATE work_schedules SET revision=revision+1 WHERE schedule_id='normal'")
        with self.assertRaises(CorrectionConflict):
            self.w.save(x,x.suggest(),"변경 전")

    def test_no_break_unconfirmed(self):
        self.shift("extra","a",D,"09:00","10:00")
        self.record("r","a",T,T+H)
        x=self.w.load("r")
        with self.assertRaises(CorrectionError):
            self.w.save(x,x.suggest(),"휴게 없음 미확인")
        self.w.correct(x.record,no_break=True,reason="휴게 확인")
        y=self.w.load("r")
        self.w.save(y,y.suggest(),"배분")
        self.assertEqual(self.w.load("r").saved[0][1].kind,"EXTRA")

    def test_leave_lifecycle(self):
        self.shift("p","a",D,"09:00","17:00")
        x=self.l.save("a",D,D,"UNPAID","PENDING",None,"검토")
        self.assertIn("출근 누락",self.rows_for_review()[0].tags)
        self.assertEqual(len(self.l.preview("a",D,D)),1)
        self.write("""INSERT INTO attendance_alerts(alert_id,employee_id,schedule_id,event_type,segment_start,detected_at)
               VALUES('x','a','p','MISSING_CHECK_IN',?,?)""",(T,T+600))
        y=self.l.save("a",D,D,"APPROVED_ABSENCE","APPROVED",0,"승인",x)
        self.assertEqual(self.query("SELECT status FROM attendance_alerts"),[("CANCELLED",)])
        self.assertIn("승인 휴가",self.rows_for_review()[0].tags)
        self.assertFalse(ScheduleComparisonService(self.access,now=lambda:U).month(CalendarQueryCriteria(2027,1)).rows[0].needs_review)
        d=self.j.load("a",D)
        self.j.save(d,"APPROVED_LEAVE",0,0,0,"승인")
        with self.assertRaises(CorrectionConflict):
            self.l.save("a",D,D,"PAID_LEAVE","APPROVED",1,"동시 변경",x)
        self.l.save("a",D,D,"APPROVED_ABSENCE","CANCELLED",0,"철회",y)
        self.assertIn("출근 누락",self.rows_for_review()[0].tags)
        self.assertEqual(self.j.load("a",D).saved["attendance_status"],"PENDING")

    def test_overlap_leave(self):
        self.l.save("a",D,E,"UNPAID","APPROVED",0,"등록")
        with self.assertRaises(CorrectionError):
            self.l.save("a",E,E,"PAID_LEAVE","APPROVED",1,"중복")

    def test_absence_requires_admin(self):
        self.shift("p","a",D,"09:00","18:00")
        day=self.j.load("a",D)
        self.assertEqual(day.proposal,"REVIEW")
        self.assertIsNone(day.saved)
        self.j.save(day,"ABSENT",0,0,0,"근무자 확인")
        self.assertEqual(self.j.load("a",D).saved["attendance_status"],"ABSENT")

    def test_branch_and_expiry(self):
        self.second_branch()
        with self.assertRaises(CorrectionError):
            self.l.list_for("foreign")
        with self.assertRaises(CorrectionError):
            self.j.load("foreign",D)
        self.elapsed+=12
        with self.assertRaises(AuthError):
            self.j.load("a",D)

    def test_rollback(self):
        x=self.work()
        self.write("""CREATE TRIGGER crash BEFORE INSERT ON audit_logs
                   BEGIN SELECT RAISE(ABORT,'audit fault'); END""")
        with self.assertRaises(CorrectionError):
            self.w.save(x,x.suggest(),"롤백")
        self.assertFalse(self.w.load("r").saved)
        self.integrity()

    def test_no_allocation_no_worked(self):
        self.work()
        with self.assertRaises(CorrectionError):
            self.j.save(self.j.load("a",D),"WORKED",1,0,0,"배분 필요")

    def test_clock_format(self):
        self.assertEqual(seconds("0:30"),1800)
        self.assertEqual(seconds("01:10:01"),4201)
        with self.assertRaises(CorrectionError):
            seconds("00:60")


    def test_saved_distribution_invalidated_on_plan_change(self):
        d=self.work()
        self.w.save(d,d.suggest(),"확인")
        self.assertIn("배분 완료",self.rows_for_review()[0].tags)
        self.write("UPDATE work_schedules SET revision=revision+1 WHERE schedule_id='normal'")
        self.assertTrue(self.w.load("r").stale)
        self.assertIn("배분 필요",self.rows_for_review()[0].tags)
        with self.assertRaises(CorrectionError):
            self.j.save(self.j.load("a",D),"WORKED",1,0,0,"차단")
        d=self.w.load("r")
        self.w.save(d,d.suggest(),"재확인")
        self.assertFalse(self.w.load("r").stale)

    def test_reviewed_absence_manually_corrected(self):
        self.shift("p","a",D,"09:00","18:00")
        self.j.save(self.j.load("a",D),"ABSENT",0,0,0,"결근")
        self.w.create("a",T,T+3600,no_break=True,reason="보완")
        self.assertEqual(self.j.load("a",D).saved["attendance_status"],"PENDING")
        self.assertIn("배분 필요",self.rows_for_review()[0].tags)

    def test_reject_original_claiming_transferred_part(self):
        self.sub("16:00","18:00")
        self.record("r","b",T+6*H,T+12*H)
        self.w.correct(self.w.get("r"),no_break=True,reason="확인")
        x=self.w.load("r")
        with self.assertRaises(CorrectionError):
            self.w.save(x,[Portion("orig",T+6*H,T+12*H,0,"NORMAL")],"잘못된 전체 배분")

    def test_overnight(self):
        self.shift("p","a",D,"22:00","06:00",kind="CONTRACTED")
        self.record("r","a",T+13*H,T+21*H)
        self.add_break("b","r",1800,T+15*H-900)
        x=self.w.load("r")
        self.w.save(x,x.suggest(),"심야 근무")
        self.assertEqual(self.w.load("r").saved[0][1].net,27000)
        self.assertEqual(self.j.load("a",D).proposal,"WORKED")

    def test_gui_save_handlers(self):
        x=self.combined()
        w=object.__new__(WorkAllocationDialog)
        w.snapshot=x
        w.parts=list(x.suggest())
        w.service=self.w
        w.reason=Mock()
        w.reason.get.return_value="확인"
        w.info=Mock()
        w.commit=lambda text,callback:callback()
        w.save()
        self.assertEqual(len(self.w.load("r").saved),2)
        y=object.__new__(JudgmentDialog)
        y.snapshot=self.j.load("a",D)
        y.service=self.j
        y.reason=w.reason
        y.commit=w.commit
        y.emp=lambda:"a"
        y.day,y.who,y.status,y.counts=Mock(),Mock(),Mock(),Mock()
        y.day.get.return_value=D
        y.times=[Mock(),Mock()]
        for v in y.times:
            v.get.return_value="0:00:00"
        y.status.value.return_value="WORKED"
        y.counts.value.return_value=1
        y.save()
        self.assertEqual(self.j.load("a",D).saved["attendance_status"],"WORKED")

    def test_locked_day(self):
        self.shift("p","a",D,"09:00","18:00")
        self.j.save(self.j.load("a",D),"ABSENT",0,0,0,"확인")
        self.write("UPDATE work_day_status SET confirmed_at=?,confirmed_by=? WHERE employee_id='a'",(U,self.owner.admin_id))
        with self.assertRaises(CorrectionConflict):
            self.l.save("a",D,D,"PAID_LEAVE","APPROVED",1,"승인")


class WindowsDialog(ReviewFixture):
    def test_open_and_close_editors(self):
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("Display required")
        self.addCleanup(root.destroy)
        errors=[]
        root.report_callback_exception=lambda *e:errors.append(e)
        self.record("r","a",T,T+3600)
        spec=next(s for s in PAGES if s.key=="attendance_review")
        page=AttendanceReviewPage(root,Theme(root),spec,None,service=self.queue,
            run=lambda f:f(),today=lambda:__import__("datetime").date.fromisoformat(E))
        page.pack(fill="both",expand=True)
        page.kind.set("전체")
        page.on_show()
        root.update()
        page.table.tree.selection_set("r:r")
        for k,cls in (("judge",JudgmentDialog),("leave",LeaveDialog),("allocate",WorkAllocationDialog)):
            page.decision(k)
            root.update()
            self.assertIsInstance(page.dialog,cls)
            page.dialog.close()
        self.assertFalse(errors)
