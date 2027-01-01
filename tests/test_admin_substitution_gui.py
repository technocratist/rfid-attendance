"""STEP 22-C PART 2. Real v10 and sessions plus headless controller and live Tk tests."""
from contextlib import closing
from dataclasses import replace
from unittest.mock import Mock, patch
import tkinter as tk

from app.database.substitution_migration import migrate
from app.database.connection import get_connection
from app.gui.application import AdminApplication
from app.gui.components.substitution_dialog import SubstitutionDialog, matches, identity, remaining
from app.gui.pages.substitutions import SubstitutionListView, project
from app.gui.pages.audit import EVENT_OPTIONS
from app.gui.pages.schedule_workspace import ScheduleWorkspacePage
from app.models.auth import SessionRequired, AdminPermissionDenied
from app.models.work_schedule import WorkScheduleConflict
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.substitution_service import SubstitutionService
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from test_admin_overall_schedule_calendar import Fixture, SPEC, DATA
from test_admin_substitution_core import B, C, DAY

CATEGORY = "work_schedule_substitutions"


class Setup(Fixture):
    def setUp(self):
        super().setUp()
        migrate(self.db)
        self.write("UPDATE employees SET name='김민수',revision=revision+1 WHERE employee_id='b'")
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for eid in ("b","c"):
                EmploymentTermRepository(conn).insert("b",eid,eid+"-term",DATA)
            conn.commit()
        self.shift("normal","a",DAY,"09:00","15:00",kind="CONTRACTED")
        self.service2 = SubstitutionService(self.access)
        self.people = self.service2.people()
        self.snap = self.service2.load("normal")
        self.app = object.__new__(AdminApplication)
        self.app._require_access = self.access.require_session
        self.app._substitution_service = self.service2
        self.app._deny_access = Mock()
        self.op = self.app.substitution_operation


class ControllerTests(Setup):
    def test_picker_disambiguates_and_excludes(self):
        pair = matches(self.people,"김민수")
        self.assertEqual(len(pair),2)
        self.assertEqual({identity(p) for p in pair},{"김민수 (001)","김민수 (002)"})
        self.assertEqual(matches(self.people,"002",exclude="a")[0].employee_id,"b")
        self.assertFalse(matches(self.people,"001",exclude="a"))
        self.assertFalse(matches([replace(pair[0],status="INACTIVE")],""))
        self.assertFalse(hasattr(pair[0],"phone"))

    def test_scope_and_no_schedule(self):
        self.second_branch()
        self.assertNotIn("foreign",{p.employee_id for p in self.op("people")})
        self.assertFalse(self.op("originals","a","2027-01-05"))
        self.shift("extra","a",DAY,"15:00","16:00")
        self.shift("late","a",DAY,"18:00","22:00",kind="CONTRACTED")
        self.assertEqual([r.schedule_id for r in self.op("originals","a",DAY)],["normal","late"])

    def test_filter_both_participants_and_status(self):
        state = self.op("register",self.snap,B)
        for token in ("001","002","김민"):
            [(row,values)] = project(self.op("search",start_date=DAY,end_date=DAY),self.people,token)
            self.assertEqual(values[1:4],("예정","김민수 (001)","김민수 (002)"))
            self.assertNotIn(B.detail,str(values))
        self.assertFalse(list(project(state.active,self.people,"003")))
        self.op("cancel",state,row.substitution_id,reason="변경")
        self.assertFalse(self.op("search",status="ACTIVE"))
        self.assertEqual(next(project(self.op("search"),self.people,""))[1][1],"취소")

    def test_expiry_and_method_whitelist(self):
        with self.assertRaises(SessionRequired):
            self.op("_scope")
        self.elapsed += 20
        with self.assertRaises(SessionRequired):
            self.op("register",self.snap,B)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_schedule_substitutions"),[(0,)])

    def test_overnight_display(self):
        self.shift("night","a",DAY,"21:00","03:00",kind="CONTRACTED")
        snap = self.op("load","night")
        cmd = replace(B,start="22:00",end="02:00",pause="23:50",resume="00:20")
        result = self.op("preview",snap,cmd)
        self.assertEqual(result.net_seconds,12600)
        self.assertIn("익일 02:00",remaining(DAY,result.coverage))
        row = self.op("register",snap,cmd).active[0]
        values = next(project([row],self.people,""))[1]
        self.assertIn("익일",values[5])
        self.assertEqual(values[6:8],("0:30","3:30"))

    def test_audit_projection_search_and_hidden_reason(self):
        a = self.op("register",self.snap,B)
        b = self.op("modify",a,a.active[0].substitution_id,replace(B,start="11:00",end="15:00"),reason="비밀수정")
        c = self.op("replace",b,b.active[0].substitution_id,C,reason="비밀교체")
        self.op("cancel",c,c.active[0].substitution_id,reason="비밀취소")
        audit = AdminAuditQueryService(self.access)
        page = audit.load(AuditQuery(category=CATEGORY))
        self.assertEqual(len(page.rows),6)
        self.assertEqual({r.event for r in page.rows},{"대타 등록","대타 수정","대타 교체","대타 취소"})
        self.assertNotIn("비밀",str(page))
        self.assertNotIn(B.detail,str(page))
        self.assertIn("슈퍼스타코인",str(page))
        for eid,n in (("a",6),("b",4),("c",2)):
            self.assertEqual(len(audit.load(AuditQuery(employee_id=eid,category=CATEGORY)).rows),n)
        for event,n in (("CREATE",1),("MODIFY",2),("REPLACE",2),("CANCEL",1)):
            key = "SUBSTITUTION_"+event
            self.assertIn(key,EVENT_OPTIONS)
            self.assertEqual(len(audit.load(AuditQuery(action=key)).rows),n)

    def test_regular_manager_cannot_open_audit(self):
        _, access, _ = self.manager()
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(access).load(AuditQuery(category=CATEGORY))

    def dialog(self):
        d = object.__new__(SubstitutionDialog)
        d.snapshot, d.action, d.old, d.operation = self.snap,"register",None,self.op
        d.changing = d.new = True
        d._finished = d.busy = False
        d.by_id = {p.employee_id:p for p in self.people}
        d.picker = Mock()
        d.picker.selected.return_value = d.by_id["b"]
        d.site,d.code,d.detail,d.day,d.start_day,d.reason = [Mock() for _ in range(6)]
        d.site.current.return_value = d.code.current.return_value = 0
        d.day.get.return_value = d.start_day.get.return_value = DAY
        d.detail.get.return_value = d.reason.get.return_value = ""
        d.times = [Mock() for _ in range(4)]
        for var,t in zip(d.times,("09:00","13:00","10:00","10:30")):
            var.get.return_value = t
        d.save,d.notice,d.cancel,d.theme,d.winfo_exists,d._finish = [Mock() for _ in range(6)]
        d.save.instate.return_value = False
        return d

    def test_dialog_live_preview_and_conflict(self):
        d = self.dialog()
        d.preview()
        self.assertIn("3:30",d.notice.call_args.args[0])
        self.assertIn("13:00 ~ 15:00",d.notice.call_args.args[0])
        self.shift("own","b",DAY,"11:00","12:00")
        d.preview()
        self.assertIn("겹칩니다",d.notice.call_args.args[0])
        self.assertFalse(self.op("search"))

    def test_dialog_cancel_confirm_and_session_expiry(self):
        d = self.dialog()
        with patch("app.gui.components.substitution_dialog.confirm_save",return_value=False):
            d.submit()
        self.assertFalse(self.op("search"))
        self.access.auth.logout()
        d.preview()
        d.cancel.assert_called_once()

    def test_submit_rechecks_after_confirmation(self):
        d = self.dialog()
        def intervening(*_):
            self.op("register",self.snap,C)
            return True
        with patch("app.gui.components.substitution_dialog.confirm_save",side_effect=intervening):
            d.submit()
        self.assertIn("변경",d.notice.call_args.args[0])
        self.assertEqual([r.employee_id for r in self.op("search")],["c"])

    def test_list_invalidates_when_session_expires(self):
        page = object.__new__(SubstitutionListView)
        page.visible = True
        page.table,page.status,page.start,page.end,page.state_box,page.keyword = [Mock() for _ in range(6)]
        page.table.selected_ids.return_value = ()
        page.buttons, page.operation = {},self.op
        page.start.get.return_value = page.end.get.return_value = DAY
        page.keyword.get.return_value = ""
        page.state_box.current.return_value = 0
        page.first,page.last,page.dialog = Mock(),Mock(),Mock()
        self.op("register",self.snap,B)
        self.assertTrue(page.refresh())
        self.assertTrue(page.rows)
        self.access.auth.logout()
        self.assertFalse(page.refresh())
        self.assertFalse(page.rows)
        page.dialog.cancel.assert_called_once()


class TkTests(Setup):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.errors = []
        self.root.report_callback_exception = lambda *args:self.errors.append(args)
        self.addCleanup(self.cleanup_gui)
        from app.gui.theme import Theme
        self.root.geometry("1350x850")
        self.theme = Theme(self.root)
        self.page = SubstitutionListView(self.root,self.theme,self.op)
        self.page.pack(fill="both",expand=True)
        self.page.on_show()
        self.root.update()

    def cleanup_gui(self):
        self.root.destroy()
        self.assertEqual(self.errors,[])

    def test_real_dialog_and_list(self):
        dlg = SubstitutionDialog(self.page,self.theme,self.op,self.people,DAY)
        dlg._position()
        dlg.deiconify()
        dlg.owner_picker.keyword.set("001")
        dlg.owner_picker.box.current(0)
        dlg.reload()
        self.assertEqual(dlg.snapshot.original.schedule_id,"normal")
        self.assertEqual([v.get() for v in dlg.times],["09:00","15:00","",""])
        dlg.picker.keyword.set("002")
        dlg.picker.box.current(0)
        dlg.code.current(0)
        self.root.update()
        with patch("app.gui.components.substitution_dialog.confirm_save",return_value=True):
            dlg.after_cancel(dlg.job)
            dlg.preview()
            dlg.submit()
        self.assertTrue(dlg.result)
        self.page.refresh()
        key = next(iter(self.page.rows))
        self.page.table.tree.selection_set(key)
        self.root.update()
        self.assertFalse(self.page.buttons["modify"].instate(["disabled"]))
        self.page.on_hide()
        self.assertFalse(self.page.table.tree.get_children())

    def test_real_workspace_switch(self):
        workspace = ScheduleWorkspacePage(self.root,self.theme,SPEC,Mock(),operation=Mock(),
            query_loader=self.cal.month,authorize=self.access.require_session,substitution_operation=self.op)
        workspace.pack()
        workspace.on_show()
        workspace.substitution_button.invoke()
        self.assertTrue(workspace._substitution_page.ready)
        workspace.show_tab("calendar")
        self.assertFalse(workspace._substitution_page.visible)
        workspace.on_close()


class Changes(Setup):
    def test_retain_private_other_detail_without_returning_it(self):
        cmd = replace(B,reason_code="OTHER")
        first = self.op("register",self.snap,cmd)
        key = first.active[0].substitution_id
        new = replace(cmd,start="10:00",end="12:00",detail="")
        preview = self.op("preview",first,new,substitution_id=key)
        second = self.op("modify",first,key,new,reason="시간 조정")
        self.assertNotIn(B.detail,str(preview)+str(second))
        self.assertEqual(self.query("SELECT reason FROM work_schedule_substitutions WHERE status='ACTIVE'"),[(B.detail,)])

    def test_all_dialog_commands(self):
        state = self.snap
        for mode in ("register","modify","replace","cancel"):
            dlg = ControllerTests.dialog(self)
            dlg.new = mode=="register"
            dlg.changing = mode in ("register","replace")
            dlg.action = mode
            dlg.snapshot = state
            dlg.old = None if dlg.new else state.active[0]
            dlg.reason.get.return_value = "테스트 변경"
            if mode=="modify":
                dlg.times[1].get.return_value = "14:00"
            if mode=="replace":
                dlg.picker.selected.return_value = dlg.by_id["c"]
            with patch("app.gui.components.substitution_dialog.confirm_save",return_value=True):
                dlg.submit()
            dlg._finish.assert_called_once_with(True)
            state = self.op("load","normal")
            self.assertEqual(len(state.active),int(mode!="cancel"))
        self.assertEqual(len(state.history),3)
        self.assertEqual(state.coverage,self.snap.coverage)
