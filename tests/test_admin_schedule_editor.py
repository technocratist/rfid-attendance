"""STEP 22-B PART 3: actual v9 SQL, authenticated services and calendar flows."""

from unittest.mock import patch, Mock


from test_admin_overall_schedule_calendar import Fixture, ts, Q, TODAY
from app.models.auth import SessionRequired,AdminPermissionDenied
from app.models.work_schedule import (WorkScheduleValidationError, WorkScheduleConflict,
    WorkScheduleNotFound, WorkScheduleUnavailable)
from app.services.schedule_editor_service import ScheduleEditorService
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery
from app.gui.components.schedule_editor import ScheduleEditorDialog,summary
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar

DAY="2027-01-04"


class EditorTests(Fixture):
    def setUp(self):
        super().setUp()
        self.editor=ScheduleEditorService(self.access)

    def state(self,d=DAY):
        return self.editor.load_day("a",d)

    def add(self,d=DAY,s="09:00",e="15:00",**kw):
        return self.editor.change(self.state(d),"ADD","일정 협의",start=s,end=e,**kw)

    def generate(self,d=DAY):
        plan=self.batch.preview("a",d,d)
        return self.batch.apply("a",d,d,expected=plan)

    def test_generated_edit_sync_keeps_other_dates_and_template(self):
        self.generate()
        self.generate("2027-01-11")
        other=self.state("2027-01-11")
        old=self.state()
        new=self.editor.change(old,"EDIT","교대 협의",schedule_id=old.rows[0].schedule_id,
                               start="11:00",end="18:00",pause="13:00",resume="13:30")
        self.assertEqual(new.rows[0].planned_net_seconds,23400)
        self.assertEqual(new.rows[0].source,"MANUAL")
        self.assertEqual(self.generate().plan.counts["PROTECTED"],1)
        self.assertEqual(self.state(),new)
        self.assertEqual(other,self.state("2027-01-11"))
        self.assertEqual(old.term_version,new.term_version)
        result=self.cal.month(Q(2027,1,employee_id="a"))
        self.assertEqual(result.statistics.net_seconds,41400)
        self.assertEqual(result.days[3].statistics.break_seconds,1800)
        self.assertTrue(result.days[3].timeline_shifts)

    def test_explicit_cancel_restore_not_auto_resurrected(self):
        self.generate()
        snap=self.state()
        ident=snap.rows[0].schedule_id
        cancelled=self.editor.change(snap,"CANCEL","요청",schedule_id=ident)
        self.assertEqual(self.generate().created_ids,())
        after=self.editor.change(cancelled,"RESTORE","정상 출근",schedule_id=ident)
        self.assertIn(cancelled.rows[0],after.rows)
        self.assertEqual(len(after.rows),2)
        self.assertEqual(self.cal.month(Q(2027,1)).statistics.shift_count,1)
        self.assertEqual(self.generate().created_ids,())
        logs=AdminAuditQueryService(self.access).load(AuditQuery(category="work_schedules",employee_id="a"))
        self.assertIn("일정 복원",{r.event for r in logs.rows})

    def test_off_multiple_shifts_clear_and_audit(self):
        self.generate()
        snap=self.add(DAY,"16:00","19:00",kind="EXTRA")
        off=self.editor.change(snap,"OFF","직원 요청")
        self.assertEqual(sum(r.status=="CANCELLED" for r in off.rows),2)
        self.assertEqual(self.generate().created_ids,())
        self.assertEqual(self.cal.month(Q(2027,1,employee_id="a")).employees[0].days[3].status.value,"DESIGNATED_OFF")
        with self.assertRaises(WorkScheduleConflict):self.add()
        cleared=self.editor.change(off,"CLEAR_OFF","근무 가능")
        self.assertEqual(cleared.day_type,"CONTRACTED")
        logs=AdminAuditQueryService(self.access).load(AuditQuery(employee_id="a",category="work_day_status"))
        self.assertEqual({r.reason for r in logs.rows},{"직원 요청","근무 가능"})
        self.assertEqual(len(AdminAuditQueryService(self.access).load(AuditQuery(employee_id="b")).rows),0)
        self.assertEqual(self.query("SELECT distinct admin_id FROM audit_logs WHERE target_table='work_day_status'"),[(self.owner.admin_id,)])

    def test_off_empty_day_no_regeneration_until_release(self):
        off=self.editor.change(self.state(),"OFF","휴무")
        self.assertEqual(self.generate().created_ids,())
        self.editor.change(off,"CLEAR_OFF","근무")
        self.assertEqual(len(self.generate().created_ids),1)

    def test_overnight_overlap_and_adjacent_boundary(self):
        snap=self.add(DAY,"22:00","02:00",pause="23:45",resume="00:15")
        self.assertIn("익일",summary(snap.rows[0])[2])
        self.assertEqual(snap.rows[0].planned_net_seconds,12600)
        with self.assertRaises(WorkScheduleConflict):self.add("2027-01-05","01:55","03:00")
        self.add("2027-01-05","02:00","03:00")
        self.assertEqual(self.cal.month(Q(2027,1)).statistics.net_seconds,16200)

    def test_invalid_times_and_reason(self):
        for values in [("12:00","12:00","",""),("9:00","12:00","",""),
                       ("09:00","12:00","10:00",""),("09:00","12:00","08:00","09:00")]:
            with self.assertRaises(WorkScheduleValidationError):
                self.add(DAY,*values[:2],pause=values[2],resume=values[3])
        with self.assertRaises(WorkScheduleValidationError):
            self.editor.change(self.state(),"OFF","   ")
        self.assertEqual(self.state().rows,())

    def test_race_new_shift_and_stale_revision(self):
        old=self.state()
        added=self.add()
        with self.assertRaises(WorkScheduleConflict):self.editor.change(old,"OFF","경합")
        ident=added.rows[0].schedule_id
        self.editor.change(added,"EDIT","조정",schedule_id=ident,start="10:00",end="14:00")
        with self.assertRaises(WorkScheduleConflict):self.editor.change(added,"CANCEL","경합",schedule_id=ident)

    def test_audit_trigger_failure_rolls_back_whole_off(self):
        self.generate()
        snap=self.add(DAY,"16:00","19:00")
        count=self.query("SELECT count(*) FROM audit_logs")
        self.write("""CREATE TRIGGER fail_off BEFORE INSERT ON audit_logs WHEN NEW.target_table='work_day_status'
                        BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(WorkScheduleUnavailable):self.editor.change(snap,"OFF","협의")
        self.assertEqual(self.state(),snap)
        self.assertEqual(count,self.query("SELECT count(*) FROM audit_logs"))

    def test_rfid_tag_after_load_preserved(self):
        snap=self.add()
        self.record("r","a",ts(DAY+" 09:01"),ts(DAY+" 14:58"),confirmed=True)
        records=self.query("SELECT * FROM attendance_records")
        with self.assertRaisesRegex(WorkScheduleConflict,"ATTENDANCE_EXISTS"):
            self.editor.change(snap,"CANCEL","수정",schedule_id=snap.rows[0].schedule_id)
        self.assertEqual(records,self.query("SELECT * FROM attendance_records"))
        self.assertEqual(self.state(),snap)

    def test_final_payroll_even_on_next_day(self):
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
                    calc_rule_version,input_snapshot_json) VALUES('pay','b','a','2027-02-01','2027-03-01','x','{}')""")
        self.write("UPDATE payroll SET status='FINAL',finalized_at=1,finalized_by=?",(self.owner.admin_id,))
        with self.assertRaisesRegex(WorkScheduleConflict,"FINAL_PAYROLL"):
            self.add("2027-01-31","22:00","01:00")

    def test_reviewed_and_linked_days(self):
        self.populate()
        with self.assertRaisesRegex(WorkScheduleConflict,"SUBSTITUTION_LINKED"):
            self.editor.change(self.state(),"CANCEL","취소",schedule_id="normal")
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,attendance_status)
            VALUES('day','a','2027-01-07','CONTRACTED','WORKED')""")
        with self.assertRaises(WorkScheduleConflict):self.add("2027-01-07")

    def test_scope_past_session_and_no_contract(self):
        self.second_branch()
        with self.assertRaises(WorkScheduleNotFound):self.editor.load_day("foreign",DAY)
        for employee,day in [("a","2026-12-30"),("a","2027-02-01"),("c",DAY)]:
            with self.assertRaises(WorkScheduleConflict):
                self.editor.change(self.editor.load_day(employee,day),"OFF","휴무")
        snap=self.state()
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):self.editor.change(snap,"OFF","휴무")

    def test_manager_edit_but_no_audit_view(self):
        _,access,_=self.manager()
        editor=ScheduleEditorService(access)
        editor.change(editor.load_day("a",DAY),"ADD","근무",start="09:00",end="17:00")
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(access).load(AuditQuery(category="work_schedules"))

    def test_both_calendar_callbacks_refresh_after_save_only(self):
        for personal in (False,True):
            p=object.__new__(OverallScheduleCalendar)
            p._visible=True
            p._snapshot=self.cal.month(Q(2027,1,employee_id="a" if personal else None))
            p.nav=Mock(selected_date=TODAY)
            p.authorize=self.access.require_session
            p.editor=None
            p.theme=Mock()
            p.edit_operation=Mock()
            p._selected_employee_id=Mock(return_value="a")
            if personal:p.employee_id="a"
            p.refresh=Mock()
            with patch("app.gui.components.schedule_editor.ScheduleEditorDialog") as cls:
                cls.return_value.show.side_effect=[False,True]
                self.assertFalse(p.open_editor())
                p.refresh.assert_not_called()
                self.assertTrue(p.open_editor())
                p.refresh.assert_called_once()
                self.assertEqual(cls.call_args.args[3],DAY)
                self.assertEqual(cls.call_args.args[5],"a")
                self.assertIsNone(p.editor)

    def test_roster_personal_save_refresh_and_return(self):
        import test_admin_employee_schedule_calendar as personal
        roster=personal.CallbackTests.roster(self)
        page=personal.CallbackTests.page(self)
        page.editor=None
        page.theme=Mock()
        page.grid=Mock()
        page.destroy=Mock()
        roster.edit_operation=lambda method,*a,**kw:getattr(self.editor,method)(*a,**kw)
        with patch("app.gui.pages.employee_schedule_calendar.EmployeeScheduleCalendar",return_value=page) as ctor:
            self.assertTrue(roster.open_selected_calendar())
            page.edit_operation=ctor.call_args.kwargs["edit_operation"]
        def save():
            current=page.edit_operation("load_day",page.employee_id,DAY)
            page.edit_operation("change",current,"ADD","근무 협의",start="08:00",end="12:00")
            return True
        with patch("app.gui.components.schedule_editor.ScheduleEditorDialog") as dialog:
            dialog.return_value.show.side_effect=save
            self.assertTrue(page.open_editor())
        self.assertEqual(page._snapshot.statistics.net_seconds,14400)
        self.assertEqual(page.timeline.set_day.call_args.args[0].statistics.shift_count,1)
        self.assertTrue(roster._return_from_calendar())
        roster._load.assert_called_once_with("김",None,25,workplace="SS_GN1")

    def test_off_clear_reinstates_previous_type_and_detects_stale_day(self):
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type)
                      VALUES('old','a','2027-01-04','EXTRA')""")
        old=self.state()
        off=self.editor.change(old,"OFF","휴무")
        clear=self.editor.change(off,"CLEAR_OFF","취소")
        self.assertEqual(clear.day_type,"EXTRA")
        with self.assertRaises(WorkScheduleConflict):self.editor.change(old,"OFF","경합")

    def test_prevent_second_restore_after_time_change(self):
        old=self.add()
        orig=old.rows[0].schedule_id
        cancelled=self.editor.change(old,"CANCEL","조정",schedule_id=orig)
        restored=self.editor.change(cancelled,"RESTORE","복원",schedule_id=orig)
        new=next(s for s in restored.rows if s.status=="PLANNED")
        changed=self.editor.change(restored,"EDIT","시간 이동",schedule_id=new.schedule_id,
                                   start="17:00",end="19:00")
        with self.assertRaises(WorkScheduleConflict):
            self.editor.change(changed,"RESTORE","중복",schedule_id=orig)

    def test_real_widgets_employee_roster_to_calendar_and_overall(self):
        import tkinter as tk
        from app.gui.application import AdminApplication
        from app.gui.context import AdminContext,AdminSettings
        try:root=tk.Tk()
        except tk.TclError:self.skipTest("No graphical display")
        self.addCleanup(root.destroy)
        root.geometry("1400x900")
        errors=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        app=AdminApplication(root,authorize=self.access.require_session,on_logout=Mock(),
            on_change_password=Mock(),context=AdminContext(AdminSettings(self.db,"BR"),self.access.auth),
            initial="employees")
        self.addCleanup(app.destroy)
        roster=app.pages["employees"]
        roster.table.tree.selection_set("a")
        root.update()
        self.assertTrue(roster.open_selected_calendar())
        page=roster.calendar_view
        page.nav.today(TODAY)
        page._set_month_controls()
        page.refresh()
        root.update()
        def interact(dialog):
            self.assertEqual(dialog.snapshot.employee_id,"a")
            dialog.inputs[0].set("10:00")
            dialog.inputs[1].set("16:00")
            dialog.reason.set("편집 테스트")
            dialog.buttons["ADD"].invoke()
            return dialog.result
        with patch.object(ScheduleEditorDialog,"show",interact),patch(
                "app.gui.components.schedule_editor.confirm_save",return_value=True):
            self.assertTrue(page.open_editor())
        self.assertEqual(page._snapshot.statistics.net_seconds,21600)
        page.back_button.invoke()
        app.show_page("schedules")
        overall=app.pages["schedules"].calendar
        overall.nav.today(TODAY)
        overall._set_month_controls()
        overall.refresh()
        overall.table.tree.selection_set("shift:"+self.state().rows[0].schedule_id)
        root.update()
        def cancel(dialog):
            dialog.table.tree.selection_set(self.state().rows[0].schedule_id)
            dialog.choose()
            dialog.reason.set("일정 취소 테스트")
            dialog.buttons["CANCEL"].invoke()
            return dialog.result
        with patch.object(ScheduleEditorDialog,"show",cancel),patch(
                "app.gui.components.schedule_editor.confirm_save",return_value=True):
            self.assertTrue(overall.open_editor())
        self.assertEqual(overall._snapshot.statistics.shift_count,0)
        self.assertFalse(errors)
