"""STEP22-A PART3: GUI callbacks + v9 real temporary DB, no production writes."""
from dataclasses import replace
from datetime import date
from contextlib import closing
import unittest
from unittest.mock import Mock,patch
from app.database.connection import get_connection
from app.gui.components.weekly_schedule_editor import collect_templates,template_clocks
from app.gui.components.schedule_preview import preview_rows,counts_text
from app.gui.employment_term_policy import weekly_label,weekday_ranges,daily_label,prepare_term
from app.gui.employee_roster import row_values
from app.gui.pages.schedules import SchedulesPage
from app.models.employment_term import EmploymentTermValidationError,EmploymentTermInput
from app.models.work_schedule import WorkScheduleConflict,WorkScheduleValidationError
from app.models.auth import SessionRequired
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.employment_term_service import EmploymentTermService
from app.services.schedule_generation_service import ScheduleGenerationService
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery,_term_snapshot
from test_admin_attendance_query import QueryFixture,ts
from test_admin_contract_integration_v7 import form_for,panel_for
from test_admin_login import tk

ROWS=(("09:00","15:00","12:00","13:00"),
      ("","","",""),("","","",""),("","","",""),
      ("18:00","23:30","20:00","20:30"),("","","",""),
      ("19:00","02:00","",""))
MASK=1|16|64
TEMPLATES=collect_templates(MASK,ROWS)
DATA=EmploymentTermInput("2027-01-01","2027-02-01",12000,"FIXED",
    17*3600,3,conditions_confirmed=1,weekday_templates=TEMPLATES)

class EditorPolicyTests(unittest.TestCase):
    def test_independent_weekdays_and_totals(self):
        self.assertEqual(tuple(t.weekday for t in TEMPLATES),(0,4,6))
        self.assertEqual(sum(t.net_seconds for t in TEMPLATES),17*3600)
        self.assertEqual(TEMPLATES[2].work_end_minute,1560)
        self.assertEqual(template_clocks(TEMPLATES[0]),ROWS[0])
        self.assertEqual(template_clocks(TEMPLATES[2]),ROWS[6])
    def test_empty_invalid_break_and_overlapping_sunday(self):
        with self.assertRaises(EmploymentTermValidationError):collect_templates(0,ROWS)
        for bad in (("09:00","15:00","08:00","10:00"),
                    ("09:00","15:00","12:00",""),
                    ("01:00","06:00","","")):
            with self.assertRaises(EmploymentTermValidationError):
                collect_templates(MASK,(bad,*ROWS[1:]))
        with self.assertRaises(EmploymentTermValidationError):
            collect_templates(127,(("00:00","08:00","",""),)*7)
    def test_disabled_row_not_validated(self):
        rows=list(ROWS);rows[1]=("BOGUS","", "", "")
        self.assertEqual(collect_templates(MASK,rows),TEMPLATES)
    def test_audit_projection_disallows_arbitrary_text(self):
        import json
        self.assertNotIn("PRIVATE",_term_snapshot(json.dumps({"weekday_templates":[
            {"weekday":"PRIVATE","work_start_minute":540,"work_end_minute":840},
            {"weekday":0,"work_start_minute":"PRIVATE","work_end_minute":840}]})))

class GuiFixture(QueryFixture):
    VERSION=9
    def setUp(self):
        super().setUp()
        self.employee("e")
        self.employee("f")
        self.second_branch()
        self.contracts=EmploymentTermService(self.access)
        self.schedules=ScheduleGenerationService(self.access)
        self.clock=patch("app.services.schedule_sync_policy.today_kst",return_value=date(2027,1,1))
        self.clock.start();self.addCleanup(self.clock.stop)
        today=patch("app.services.employment_term_service.today_kst",return_value=date(2027,1,1))
        today.start();self.addCleanup(today.stop)
    def raw_term(self,ident,employee,data=DATA):
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            val=EmploymentTermRepository(conn).insert("b",employee,ident,data)
            conn.commit()
            return val

@unittest.skipIf(tk is None,"Tkinter unavailable")
class CallbackTests(GuiFixture):
    def setUp(self):
        super().setUp()
        self.interp=tk.Tcl()
        self.emp=self.contracts.overview("e").employee
    def form(self,mode="new",original=None,rows=ROWS,mask=MASK):
        f=form_for(self.interp,self.emp,original,mode)
        f.supports_weekday_templates=True
        f._legacy_fixed=False
        f.separate_times=tk.BooleanVar(self.interp,value=True)
        f.weekly_editor=Mock()
        f.weekly_editor.collect.side_effect=lambda:collect_templates(
            sum(1<<i for i,v in enumerate(f.weekday_vars) if v.get()),rows)
        f.condition_values["schedule_type"].set("고정근무")
        for i,v in enumerate(f.weekday_vars):v.set(bool(mask&(1<<i)))
        if mode=="new":f.values["effective_to"].set("2027-01-31")
        return f
    def save(self,f,approve=True,side_effect=None):
        p=panel_for(self.contracts,self.access,self.emp,f)
        with patch("app.gui.pages.employment_terms.SchedulePreviewDialog") as d:
            d.return_value.show.side_effect=side_effect
            d.return_value.show.return_value=approve
            result=p.save()
        return p,result,d
    def test_register_preview_approval_and_reopen(self):
        f=self.form()
        data=f.data()
        self.assertEqual(data.weekday_templates,TEMPLATES)
        self.assertEqual(data.weekly_contract_seconds,17*3600)
        p,ok,d=self.save(f,approve=False)
        self.assertFalse(ok)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        self.assertEqual(p.operation.call_args.args[0],"preview_register")
        p,ok,d=self.save(f)
        self.assertTrue(ok,f.set_error.call_args_list)
        term=self.contracts.get(p.refresh.call_args.kwargs["selected"])
        self.assertEqual(term.as_input(),data)
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(14,)])
        self.assertTrue(self.contracts.overview("e").supports_weekday_templates)
        self.assertEqual(weekly_label(term),"17:00 / 3일 / 월·금·일")
        self.assertIn("익일 02:00",weekday_ranges(term)[0])
        item=next(i for i in self.contracts.roster(limit=20).items if i.employee.employee_id=="e")
        self.assertIn("일 19:00~익일 02:00",row_values(item)[15])
        self.assertIn("월 05:00",daily_label(term))
        for key in ("work_hours","break_hours","daily"):
            self.contracts.roster(sort_by=key)
        logs=AdminAuditQueryService(self.access).load(AuditQuery(category="employment_terms",employee_id="e"))
        self.assertIn("요일별 시간표: 일 19:00~익일 02:00",logs.rows[0].detail)
        events=AdminAuditQueryService(self.access).load(AuditQuery(category="work_schedules",employee_id="e"))
        self.assertEqual(len(events.rows),14)
        self.assertTrue(all("일정 생성"==r.event for r in events.rows))
    def test_change_renew_and_preserve_history(self):
        term=self.contracts.register("e",DATA)
        f=self.form("change",term,mask=16)
        f.values["effective_from"].set("2027-01-15")
        p,ok,_=self.save(f)
        self.assertTrue(ok,f.set_error.call_args_list)
        successor=self.contracts.get(p.refresh.call_args.kwargs["selected"])
        self.assertEqual(successor.weekday_templates,(TEMPLATES[1],))
        self.assertEqual(self.contracts.get(term.term_id).weekday_templates,TEMPLATES)
        renewed=self.form("renew",successor,mask=1)
        renewed.values["effective_to"].set("2027-02-28")
        p,ok,_=self.save(renewed)
        self.assertTrue(ok,renewed.set_error.call_args_list)
        self.assertEqual(self.contracts.history("e").total,3)
        self.integrity()
    def test_stale_during_dialog_no_schedule_write(self):
        f=self.form()
        def change():
            self.contracts.register("e",DATA)
            return True
        p,ok,_=self.save(f,side_effect=change)
        self.assertFalse(ok)
        self.assertEqual(self.contracts.history("e").total,1)
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules WHERE status='PLANNED'"),[(14,)])
    def test_expired_during_dialog_no_write(self):
        f=self.form()
        def expire():
            self.access.auth.logout()
            return True
        p,ok,_=self.save(f,side_effect=expire)
        self.assertFalse(ok)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        p._auth_failed.assert_called_once()
    def test_switch_to_uniform_clears_explicit_fields_only_after_approval(self):
        term=self.contracts.register("e",DATA)
        f=self.form("correct",term)
        f.separate_times.set(False)
        for k,v in zip(("work_start_minute","work_end_minute","break_start_minute","break_end_minute"),ROWS[0]):
            f.condition_values[k].set(v)
        new=f.data()
        self.assertEqual(new.weekday_templates,())
        self.assertEqual(new.work_weekday_mask,MASK)
        p,ok,_=self.save(f,approve=False)
        self.assertFalse(ok)
        self.assertEqual(self.contracts.get(term.term_id),term)
        p,ok,_=self.save(f)
        self.assertTrue(ok,f.set_error.call_args_list)
        self.assertEqual(self.contracts.get(term.term_id).weekday_templates,())

class BatchTests(GuiFixture):
    def test_branch_scoped_targets_and_interval(self):
        self.employee("past")
        self.write("UPDATE employees SET status='RESIGNED',resigned_on='2026-12-31',revision=revision+1 WHERE employee_id='past'")
        ids=[r[0] for r in self.schedules.targets("2027-01-01","2027-01-31")]
        self.assertEqual(set(ids),{"e","f"})
        with self.assertRaises(WorkScheduleValidationError):
            self.schedules.targets("2027-01-01","2028-02-01")
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.schedules.targets("2027-01-01","2027-01-31")
    def page(self):
        page=object.__new__(SchedulesPage)
        page._visible=True
        page._generation=0
        page._phase=None
        page._targets=()
        page._plans={}
        page._result={}
        page._period=None
        page._queue=[]
        page._confirmed=False
        page._job=None
        page.start=Mock();page.start.get.return_value="2027-01-01"
        page.end=Mock();page.end.get.return_value="2027-01-31"
        page.theme=Mock()
        page.authorize=self.access.require_session
        page.operation=Mock(side_effect=lambda method,*args,**kwargs:getattr(self.schedules,method)(*args,**kwargs))
        page.message=Mock()
        page._render=Mock()
        page._schedule=Mock()
        return page
    def drain(self,page):
        while page._phase:page._step(page._generation)
    def test_batch_preview_partial_conflict_idempotent_and_stale(self):
        self.raw_term("old-e","e")
        self.raw_term("old-f","f")
        page=self.page()
        self.assertTrue(page.preview())
        self.drain(page)
        self.assertEqual(len(page._eligible()),2)
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(0,)])
        self.record("r","f",ts("2027-01-01 18:00"),ts("2027-01-01 23:30"))
        with patch("app.gui.pages.schedules.confirm_save",return_value=True):
            self.assertTrue(page.apply())
        self.drain(page)
        self.assertTrue(page._result["e"].startswith("완료"))
        self.assertTrue(page._result["f"].startswith("실패"))
        self.assertEqual(self.query("SELECT employee_id,count(*) FROM work_schedules GROUP BY employee_id"),[("e",14)])
        self.assertTrue(page.preview());self.drain(page)
        self.assertFalse(page._eligible())
        self.assertIn("충돌",page._result["f"])
    def test_stop_retains_committed_employee_and_invalidates_queued_callback(self):
        self.raw_term("old-e","e")
        self.raw_term("old-f","f")
        page=self.page()
        page.preview();self.drain(page)
        with patch("app.gui.pages.schedules.confirm_save",return_value=True):page.apply()
        token=page._generation
        page._step(token)
        page.stop()
        page._step(token)
        self.assertEqual(self.query("SELECT employee_id,count(*) FROM work_schedules GROUP BY employee_id"),[("e",14)])
        self.assertIn("중단",page._result["f"])
    def test_period_change_invalidates_approval(self):
        self.raw_term("old-e","e")
        page=self.page()
        page.preview();self.drain(page)
        page._changed()
        self.assertFalse(page.apply())
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(0,)])
    def test_sixty_employees_one_day_batch_and_idempotence(self):
        from app.models.work_schedule import WeekdayTemplate
        data=replace(DATA,weekday_templates=(WeekdayTemplate(4,540,840),),
                     weekly_contract_days=1,weekly_contract_seconds=18000)
        for index in range(58):
            self.employee(f"staff{index}")
        targets=self.schedules.targets("2027-01-01","2027-01-01")
        self.assertEqual(len(targets),60)
        for ident,_,_ in targets:
            self.raw_term("t-"+ident,ident,data)
        page=self.page()
        page.end.get.return_value="2027-01-01"
        self.assertTrue(page.preview());self.drain(page)
        self.assertEqual(len(page._eligible()),60)
        with patch("app.gui.pages.schedules.confirm_save",return_value=True):
            self.assertTrue(page.apply())
        self.drain(page)
        self.assertTrue(all(v.startswith("완료") for v in page._result.values()))
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(60,)])
        self.assertTrue(page.preview());self.drain(page)
        self.assertFalse(page._eligible())
        self.integrity()
    def test_preview_rows_prior_and_after_times(self):
        self.raw_term("old-e","e")
        p=self.schedules.preview("e","2027-01-01","2027-01-31")
        self.assertIn("추가 14건",counts_text(p))
        self.assertTrue(any("익일 02:00" in row[1][3] for row in preview_rows(p)))

@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealGuiTests(GuiFixture):
    def setUp(self):
        super().setUp()
        try:self.root=tk.Tk()
        except tk.TclError:self.skipTest("No graphical display")
        self.addCleanup(self.root.destroy)
        self.root.geometry("1200x850")
        from app.gui.theme import Theme
        self.theme=Theme(self.root)
    def test_real_weekday_editor_switch_and_values(self):
        from app.gui.pages.employment_terms import EmploymentTermForm
        term=self.contracts.register("e",DATA)
        emp=self.contracts.overview("e").employee
        form=EmploymentTermForm(self.root,self.theme,employee=emp,mode="correct",original=term,
            save=lambda:None,cancel=lambda:None,before_calendar=lambda p:True,
            supports_conditions=True,supports_schedule_details=True,supports_variable_schedule=True,
            supports_weekday_templates=True)
        form.pack(fill="both",expand=True)
        self.root.update_idletasks()
        self.assertTrue(form.separate_times.get())
        self.assertEqual(form.weekly_editor.collect(),TEMPLATES)
        self.assertTrue(form.weekly_editor.inputs[1][0].instate(["disabled"]))
        form.weekday_boxes[1].invoke()
        self.assertFalse(form.weekly_editor.inputs[1][0].instate(["disabled"]))
        form.weekday_boxes[1].invoke()
        self.assertIn("익일 퇴근",form.weekly_editor.summaries[6].cget("text"))
        self.assertEqual(form.weekly_editor.collect(),TEMPLATES)
        form.destroy()
    def test_real_preview_blocked_button_and_batch_widgets(self):
        from app.gui.components.schedule_preview import SchedulePreviewDialog
        from app.gui.navigation import PAGES
        self.raw_term("old-e","e")
        self.record("r","e",ts("2027-01-01 18:00"),ts("2027-01-01 23:30"))
        plan=self.schedules.preview("e","2027-01-01","2027-01-31")
        d=SchedulePreviewDialog(self.root,self.theme,plan)
        self.assertTrue(d.accept_button.instate(["disabled"]))
        d.accept()
        self.assertFalse(d.result)
        d.cancel()
        p=SchedulesPage(self.root,self.theme,next(x for x in PAGES if x.key=="schedules"),lambda k:None,
                        operation=lambda m,*a,**kw:getattr(self.schedules,m)(*a,**kw),authorize=self.access.require_session)
        p.pack(fill="both",expand=True);p.on_show()
        p.start.set("2027-01-01");p.end.set("2027-01-31")
        p.preview()
        # Let queued UI callbacks complete; no modal or real DB is held open.
        for _ in range(30):
            self.root.after(5);self.root.update()
            if not p._phase:break
        self.assertFalse(p._phase)
        self.assertTrue(p.apply_button.instate(["disabled"]))
        p.destroy()
