"""STEP 21 PART 4 — exact employee scope, cumulative totals, integrated routing."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
from unittest import skipIf

from app.gui.application import AdminApplication
from app.gui.pages.employees import EmployeesPage
from app.gui.attendance_table import lifetime_text
from app.models.attendance_query import (
    AttendanceQueryCriteria as Q, AttendanceEventCriteria as E, AttendanceStatus as S,
    AttendanceQueryNotFound, AttendanceQueryValidationError,
)
from app.models.auth import SessionRequired
from test_admin_attendance_query import QueryFixture, DAY, AS_OF
from test_admin_attendance_table_gui import stub_page, TODAY
from test_admin_attendance_event_detail import stub_panel, EventFixture
from test_admin_login import PASSWORD, NEW_PASSWORD, tk


class EmployeeAttendanceTests(QueryFixture):
    def setUp(self):
        super().setUp()
        self.employee("a","동명이인","001")
        self.employee("b","동명이인","002")
        self.employee("empty","새 직원","003")
        self.second_branch()
        self.record("a1","a",DAY+8*3600,DAY+13*3600)
        self.add_break("break","a1",1800)
        self.record("a2","a",DAY+86400+8*3600,DAY+86400+11*3600,confirmed=True)
        self.record("a-open","a",AS_OF-60)
        self.record("a-void","a",DAY-86400,DAY-86400+3600,status="VOID",reason="invalid")
        self.record("b1","b",DAY+9*3600,DAY+11*3600)

    def test_exact_employee_id_never_name_match_and_full_lifetime(self):
        q=Q(employee_id="a",start_date="2026-12-25",end_date="2026-12-25")
        page=self.service.search(q)
        self.assertEqual([r.record_id for r in page.items],["a1"])
        self.assertEqual(page.employee.employee_code,"001")
        self.assertEqual(page.statistics.worked_seconds,16200)
        stats=page.lifetime_statistics
        self.assertEqual((stats.record_count,stats.completed_count,stats.work_day_count,stats.worked_seconds),
                         (4,2,2,27000))
        self.assertEqual((stats.open_count,stats.void_count,stats.confirmed_worked_seconds),(1,1,10800))
        self.assertIn("7:30:00",lifetime_text(stats))
        general=self.service.search(Q(employee_name="동명이인"))
        self.assertEqual(general.total,5)
        self.assertIsNone(general.employee)
        self.assertIsNone(general.lifetime_statistics)

    def test_zero_rows_filters_and_paging_do_not_shrink_lifetime(self):
        full=self.service.search(Q(employee_id="a"))
        self.assertEqual(full.total,4)
        self.assertEqual(full.statistics,full.lifetime_statistics)
        for q in (Q(employee_id="a",limit=1,offset=2,sort_by="worked_seconds"),
                  Q(employee_id="a",limit=1,offset=100),
                  Q(employee_id="a",status=S.OPEN),
                  Q(employee_id="a",start_date="2026-01-01",end_date="2026-01-01")):
            p=self.service.search(q)
            self.assertEqual(p.lifetime_statistics,full.statistics)
            self.assertTrue(all(r.employee_id=="a" for r in p.items))
        p=self.service.search(Q(employee_id="empty"))
        self.assertEqual(p.total,0)
        self.assertEqual(p.employee.employee_name,"새 직원")
        self.assertEqual(p.lifetime_statistics.worked_seconds,0)

    def test_identity_refresh_retired_deleted_and_branch_access(self):
        self.write("UPDATE employees SET name='변경 이름',status='RESIGNED',resigned_on='2026-12-31',revision=revision+1 WHERE employee_id='b'")
        self.assertEqual(self.service.search(Q(employee_id="b")).employee.status,"RESIGNED")
        self.assertEqual(self.service.employee_scope("b").employee_name,"변경 이름")
        self.write("UPDATE employees SET deleted_at=?,deleted_by=?,revision=revision+1 WHERE employee_id='b'",
                   (AS_OF,self.owner.admin_id))
        self.assertTrue(self.service.search(Q(employee_id="b")).employee.deleted)
        self.assertEqual(self.service.search(Q(employee_id="b")).total,1)
        for ident in ("foreign","no-such"):
            with self.assertRaises(AttendanceQueryNotFound):
                self.service.employee_scope(ident)
            with self.assertRaises(AttendanceQueryNotFound):
                self.service.search(Q(employee_id=ident))
        with self.assertRaises(AttendanceQueryValidationError):
            self.service.employee_scope(None)

    def test_lifetime_snapshot_same_read_transaction(self):
        from app.repositories.attendance_query_repository import AttendanceQueryRepository
        original=AttendanceQueryRepository.page
        def concurrent(repo,*args,**kwargs):
            result=original(repo,*args,**kwargs)
            self.record("new","a",DAY+2*86400,DAY+2*86400+1800)
            return result
        with patch.object(AttendanceQueryRepository,"page",concurrent):
            page=self.service.search(Q(employee_id="a",start_date="2026-12-25"))
        self.assertEqual(page.lifetime_statistics.record_count,4)
        self.assertEqual(self.service.search(Q(employee_id="a")).total,5)

    def test_read_only_scope_and_general_admin_expiration(self):
        before=self.query("SELECT * FROM attendance_records ORDER BY record_id")
        member,access,service=self.manager()
        self.assertEqual(service.employee_scope("a").employee_code,"001")
        self.assertEqual(service.search(Q(employee_id="a")).lifetime_statistics.completed_count,2)
        self.access.set_admin_active(member.admin_id,is_active=False)
        with self.assertRaises(SessionRequired):
            service.employee_scope("a")
        self.assertEqual(before,self.query("SELECT * FROM attendance_records ORDER BY record_id"))
        self.integrity()


def scoped_stub(service,authorize):
    p=stub_page(service.search,authorize=authorize)
    p._page_visible=True
    p._active_tab="records"
    p._employee_scope=None
    p.scope_request=None
    p.event_panel=None
    p._record_widgets=(Mock(),Mock(),Mock(),Mock(),Mock())
    for k in ("employee_scope_bar","employee_scope_label","lifetime_label","filter_note"):
        setattr(p,k,Mock())
    return p


class ScopedPageTests(QueryFixture):
    def setUp(self):
        QueryFixture.setUp(self)
        self.employee("a","동명이인","001")
        self.employee("b","동명이인","002")
        self.employee("empty","미기록","003")
        self.record("old","a",DAY-86400,DAY-86400+3600)
        self.record("today","a",DAY+3600,DAY+7200)
        self.record("other","b",DAY,DAY+3600)
        self.p=scoped_stub(self.service,self.access.require_session)

    def test_page_scope_before_first_load_and_filter_changes(self):
        p=self.p
        p.scope_request=lambda:self.service.employee_scope("a")
        self.assertTrue(p.on_show())
        self.assertEqual(set(p._rows),{"old","today"})
        self.assertEqual(p._query.employee_id,"a")
        self.assertEqual(p.mode.get(),"전체 기간")
        self.assertIn("2:00:00",p.lifetime_label.configure.call_args.kwargs["text"])
        self.assertTrue(p.go_today())
        self.assertEqual(set(p._rows),{"today"})
        self.assertEqual(p._page.lifetime_statistics.worked_seconds,7200)
        p.status.set("미퇴근")
        self.assertTrue(p.refresh())
        self.assertFalse(p._rows)
        self.assertEqual(p._page.lifetime_statistics.worked_seconds,7200)
        self.assertTrue(p.reset())
        self.assertEqual(set(p._rows),{"old","today"})
        self.assertTrue(p.sort_by("check_in_at"))
        self.assertEqual(p._query.employee_id,"a")

    def test_scope_clear_and_sidebar_revisit_not_stale(self):
        p=self.p
        self.assertTrue(p.on_show())
        p.scope_request=lambda:self.service.employee_scope("empty")
        p.on_hide();self.assertTrue(p.on_show())
        self.assertEqual(p._page.total,0)
        self.assertEqual(p._page.employee.employee_id,"empty")
        self.assertTrue(p.clear_employee_scope())
        self.assertEqual(set(p._rows),{"today","other"})
        self.assertIsNone(p._query.employee_id)
        p.scope_request=lambda:self.service.employee_scope("a")
        p.on_hide();p.on_show()
        p.scope_request=None;p.on_hide();p.on_show()
        self.assertIsNone(p._query.employee_id)
        self.assertEqual(set(p._rows),{"today","other"})

    def test_scope_mismatch_and_expired_session_fail_closed(self):
        p=self.p
        p.scope_request=lambda:self.service.employee_scope("a")
        self.assertTrue(p.on_show())
        p.query_loader=lambda q:self.service.search(Q())
        self.assertFalse(p.refresh())
        self.assertFalse(p._rows)
        self.assertIsNone(p._page)
        p.query_loader=self.service.search
        self.elapsed+=11
        self.assertFalse(p.refresh())
        self.assertFalse(p._rows)

    def test_app_pending_scope_lifecycle_and_foreign_id(self):
        # Real bound access, mocked route only; scope must exist during on_show.
        app=object.__new__(AdminApplication)
        app._attendance_query_service=self.service
        app._pending_attendance_employee=None
        app.navigator=SimpleNamespace(active_key="employees")
        app._closed=False;app._access_failed=False
        app.session=self.access.session;app.authorize=self.access.require_session
        app._deny_access=Mock()
        def show(key):
            self.assertEqual(key,"attendance")
            self.assertEqual(app._pending_attendance_employee.employee_id,"a")
            return True
        app.show_page=Mock(side_effect=show)
        self.assertTrue(app.open_employee_attendance("a"))
        self.assertIsNone(app._pending_attendance_employee)
        self.assertFalse(app.open_employee_attendance("not-found"))
        app.show_page.assert_called_once()
        app.show_page.side_effect=RuntimeError("route failed")
        with self.assertRaises(RuntimeError):
            app.open_employee_attendance("a")
        self.assertIsNone(app._pending_attendance_employee)
        self.elapsed+=11
        self.assertFalse(app.open_employee_attendance("a"))
        app._deny_access.assert_called()

    def test_employee_detail_callback_not_available_for_stale_view(self):
        e=object.__new__(EmployeesPage)
        e._visible=True;e.operation=Mock();e.authorize=self.access.require_session
        e.form=e.audit_view=e.card_dialog=None
        view=SimpleNamespace(detail_mode=True,_overview=object(),form=None,employee_id="a",_message=Mock())
        e.terms_view=view;e.attendance_opener=Mock(return_value=True)
        self.assertTrue(e._open_employee_attendance())
        e.attendance_opener.assert_called_once_with("a")
        e._visible=False
        self.assertFalse(e._open_employee_attendance())
        e.attendance_opener.assert_called_once()


class ScopedEventsTests(EventFixture):
    def test_employee_events_and_related_record_scope_reset(self):
        self.make_events()
        # A reviewed exception explicitly linked to A but with no assignment:
        self.event("unassigned-link",tagged=DAY+23*3600,outcome="REVIEW",reason="SESSION_REQUIRES_REVIEW")
        self.review("explicit","unassigned-link","r")
        self.employee("b","동명이인","002")
        p=stub_panel(self.service,self.access.require_session)
        p.set_employee_scope("a")
        self.assertTrue(p.refresh())
        self.assertEqual(set(p._rows),{"evt:in","evt:out","evt:linked","evt:unrelated"})
        self.assertEqual(p._query.employee_id,"a")
        p.set_scope("r","선택 근무")
        self.assertTrue(p.refresh())
        self.assertIn("evt:unassigned-link",p._rows)
        self.assertNotIn("evt:unrelated",p._rows)
        self.assertTrue(p.clear_scope())
        self.assertEqual(p._query.employee_id,"a")
        self.assertNotIn("evt:unassigned-link",p._rows)
        self.assertTrue(p.reset())
        self.assertEqual(p._query.employee_id,"a")
        self.assertTrue(p.sort_by("tagged_at"))
        self.assertEqual(p._query.employee_id,"a")


@skipIf(tk is None,"Tkinter unavailable")
class DesktopIntegrationTests(EventFixture):
    def setUp(self):
        try:self.root=tk.Tk()
        except tk.TclError as exc:self.skipTest("No graphical display: "+str(exc))
        super().setUp()
        self.callback_errors=[]
        self.root.report_callback_exception=lambda *args:self.callback_errors.append(args)
        self.addCleanup(lambda:self.assertFalse(self.callback_errors))
        self.addCleanup(self.cleanup_root)
        self.make_events()
        self.employee("b","김민수","002")
        self.record("other","b",DAY,DAY+1800)
        self.manager()
        self.auth=self.access.auth
        self.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        self.controller=AuthController(self.root,self.auth,initial="employees",
            context=AdminContext(AdminSettings(self.db,"BR"),self.auth))
        clock=patch("app.services.attendance_query_service.capture_clock",return_value=(AS_OF,0))
        clock.start();self.addCleanup(clock.stop)

    def cleanup_root(self):
        try:
            if self.root.winfo_exists():
                if hasattr(self,"controller"):self.controller.close()
                else:self.root.destroy()
        except tk.TclError:pass

    def open_from_roster(self, app, employee="a"):
        e=app.pages["employees"]
        e.table.tree.selection_set(employee)
        self.root.update()
        self.assertTrue(e.open_detail())
        view=e.terms_view
        self.assertIsNotNone(view.employee_attendance_button)
        view.employee_attendance_button.invoke()
        self.root.update()
        self.assertEqual(app.active_key,"attendance")
        page=app.pages["attendance"]
        self.assertEqual(page._query.employee_id,employee)
        self.assertEqual(page.mode.get(),"전체 기간")
        return page

    def test_real_roster_lazy_and_cached_navigation_details(self):
        self.assertIsNone(self.controller.submit_login("owner",PASSWORD))
        self.root.update()
        app=self.controller.app
        p=self.open_from_roster(app)
        self.assertEqual(p.table.tree.get_children(),("r",))
        self.assertTrue(p.name_entry.instate(["disabled"]))
        self.assertIn("4:00:00",p.lifetime_label.cget("text"))
        p.table.tree.selection_set("r");self.root.update()
        self.assertTrue(p.show_related())
        self.assertTrue(p.event_panel.table.tree.exists("evt:in"))
        p.event_panel.table.tree.selection_set("evt:in");self.root.update()
        self.assertTrue(p.event_panel.open_detail())
        dialog=p.event_panel.detail_dialog
        self.assertTrue(dialog.show_uid())
        self.assertTrue(p.show_records())
        self.assertIsNone(p.event_panel.detail_dialog)
        self.assertTrue(p.show_events())
        self.assertEqual(p.event_panel._query.employee_id,"a")
        self.assertTrue(p.clear_employee_scope())
        self.assertIsNone(p._query.employee_id)
        self.assertTrue(app.show_page("employees"))
        self.assertIs(self.open_from_roster(app,"b"),p)
        self.assertEqual(p.table.tree.get_children(),("other",))
        self.assertTrue(app.show_page("employees"))
        self.assertTrue(app.show_page("attendance"))
        self.assertIsNone(p._query.employee_id)
        self.assertFalse(p.name_entry.instate(["disabled"]))

    def test_general_admin_event_detail_and_expiry(self):
        self.assertIsNone(self.controller.submit_login("manager",NEW_PASSWORD))
        self.root.update()
        p=self.open_from_roster(self.controller.app)
        self.assertTrue(p.show_events())
        p.event_panel.table.tree.selection_set("evt:in");self.root.update()
        self.assertTrue(p.event_panel.open_detail())
        self.assertIsNone(p.event_panel.detail_dialog.reveal_button)
        self.elapsed+=11
        self.assertFalse(p.event_panel.refresh())
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(p._rows)
