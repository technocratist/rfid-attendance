"""STEP 21 PART 3: real v8 DB, headless GUI flow, desktop acceptance."""
from datetime import date
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from app.gui.attendance_event_table import (
    event_criteria, event_values, event_tag, sort_events,
    safe_detail_text, privileged_uid_text, raw_preview,
)
from app.gui.pages.attendance_events import AttendanceEventsPanel, EventDetailDialog
from app.gui.application import AdminApplication
from app.models.attendance_query import (
    AttendanceEventCriteria as E, AttendanceQueryValidationError,
    AttendanceQueryNotFound, AttendanceQueryPermissionDenied,
)
from app.models.auth import SessionRequired
from app.models.employee import WORKPLACES
from test_admin_attendance_query import QueryFixture, DAY, AS_OF
from test_admin_attendance_table_gui import var
from test_admin_login import PASSWORD, NEW_PASSWORD

try:
    import tkinter as tk
except ImportError:
    tk=None

TODAY=date(2026,12,26)

def criteria(**changes):
    defaults=dict(keyword="",workplace="전체",outcome="전체 예외",reason="전체",
                  clock="전체",source="전체",review="전체",start="",end="",today=TODAY)
    return event_criteria(**(defaults|changes))


class FilterTests(TestCase):
    def test_filter_mapping(self):
        q=criteria(outcome="사용 불가",reason="분실 카드",review="이력 있음",
                   clock="시각 이상 의심",source="RFID 리더기",keyword=" 김 ",
                   workplace=WORKPLACES["SS_GN1"],record_id="r")
        self.assertEqual((q.outcome,q.reason,q.has_review,q.clock_quality,q.input_source,
                          q.keyword,q.workplace_code,q.record_id),
                         ("INACTIVE","CARD_LOST",True,"SUSPECT","HID","김","SS_GN1","r"))
        self.assertFalse(q.include_success)
        self.assertTrue(criteria(outcome="전체 이벤트").include_success)
        self.assertTrue(criteria(outcome="출근").include_success)
        self.assertIsNone(criteria().start_date)

    def test_invalid_filters_dates_and_sort(self):
        for changes in ({"start":"2026-12-27"},{"start":"2026-12-26","end":"2026-12-25"},
                        {"end":"2026-02-30"},{"reason":"bad"},{"clock":"bad"},
                        {"record_id":""},{"keyword":"x\n"},{"sort_by":"raw_uid"}):
            with self.subTest(changes=changes),self.assertRaises(AttendanceQueryValidationError):
                criteria(**changes)
        q=criteria(record_id="record")
        a=sort_events(q,"review_history_count")
        self.assertFalse(a.descending);self.assertEqual(a.record_id,"record")
        self.assertTrue(sort_events(a,"review_history_count").descending)
        with self.assertRaises(ValueError): sort_events(q,"uid")

    def test_raw_preview_preserves_zeroes_escapes_controls(self):
        self.assertEqual(raw_preview("000123"),"'000123'")
        self.assertEqual(raw_preview("a\n\x00"),"'a\\n\\x00'")
        self.assertIn("256자",raw_preview("x"*300))


class EventFixture(QueryFixture):
    def make_events(self):
        self.employee("a","김민수","001")
        self.assign("a",self.owner.admin_id)
        self.event("in",tagged=DAY+22*3600,outcome="CHECK_IN",reason=None,assignment="as")
        self.event("out",tagged=DAY+26*3600,outcome="CHECK_OUT",reason=None,assignment="as")
        self.record("r","a",DAY+22*3600,DAY+26*3600,check_in_event="in",check_out_event="out")
        self.event("linked",tagged=DAY+23*3600,outcome="REVIEW",reason="CLOCK_DRIFT",
                   quality="SUSPECT",assignment="as")
        self.event("unrelated",tagged=DAY+23*3600+1,outcome="DUPLICATE",reason="RECENT_TRANSITION",
                   assignment="as")
        self.review("note","linked","r")
        self.review("note2","linked",None,"NOTE")
        self.event("unknown",tagged=DAY+86400,uid="0009876543")

    def review(self,ident,event,record,resolution="LINKED"):
        self.write("""INSERT INTO attendance_event_reviews(review_id,event_id,record_id,admin_id,
                      resolution,reason,created_at) VALUES(?,?,?,?,?,'private review note',?)""",
                   (ident,event,record,self.owner.admin_id,resolution,AS_OF))


class DetailTests(EventFixture):
    def test_explicit_record_scope_includes_overnight_and_review_only(self):
        self.make_events()
        page=self.service.events(E(record_id="r",include_success=True))
        self.assertEqual({e.event_id for e in page.items},{"in","out","linked"})
        self.assertEqual(self.service.events(E(record_id="r")).total,1)
        self.assertEqual(self.service.events(E(record_id="r",include_success=True,has_review=True)).total,1)
        self.assertEqual(self.service.events(E(record_id="r",include_success=True,start_date="2026-12-26")).items[0].event_id,"out")
        detail=self.service.event_detail("linked")
        self.assertEqual(detail.linked_record_ids,("r",))
        self.assertEqual([r.record_id for r in detail.related_records],["r"])
        self.assertEqual(detail.related_records[0].check_out_text,"익일 02:00:00")
        self.assertEqual({r.review_id for r in detail.review_history},{"note","note2"})
        self.assertEqual(detail.event.review_history_count,2)
        self.assertIsNone(detail.event.record_id)
        self.assertEqual(self.service.event_detail("in").event.record_id,"r")
        self.assertEqual(self.service.event_detail("unrelated").related_records,())

    def test_branch_scope_blocks_foreign_record_and_event(self):
        self.make_events()
        self.second_branch()
        self.review("cross","linked","foreign-record")
        self.review("cross2","foreign-event","r")
        with self.assertRaises(AttendanceQueryNotFound):
            self.service.events(E(record_id="foreign-record",include_success=True))
        with self.assertRaises(AttendanceQueryNotFound):
            self.service.event_detail("foreign-event",reveal_uid=True)
        detail=self.service.event_detail("linked")
        self.assertEqual(detail.linked_record_ids,("r",))
        self.assertEqual(detail.event.review_history_count,2)
        self.assertNotIn("foreign-record",safe_detail_text(detail))
        self.assertEqual(self.service.events(E(record_id="r",include_success=True)).total,3)

    def test_detail_uid_privilege_and_private_note_excluded(self):
        self.make_events()
        detail=self.service.event_detail("linked",reveal_uid=True)
        self.assertIn("****6543",safe_detail_text(detail))
        self.assertNotIn("0009876543",safe_detail_text(detail))
        self.assertNotIn("private review note",safe_detail_text(detail))
        self.assertIn("0009876543",privileged_uid_text(detail))
        self.assertIsNone(privileged_uid_text(self.service.event_detail("linked")))
        member,access,service=self.manager()
        self.assertIsNone(service.event_detail("linked").raw_uid)
        with self.assertRaises(AttendanceQueryPermissionDenied):
            service.event_detail("linked",reveal_uid=True)
        self.assertEqual(service.events(E(record_id="r")).total,1)
        self.access.set_admin_active(member.admin_id,is_active=False)
        with self.assertRaises(SessionRequired):
            service.event_detail("linked")

    def test_exception_types_and_no_employee_row(self):
        cases={"CARD_NOT_FOUND":"UNREGISTERED","CARD_UNASSIGNED":"INACTIVE",
               "CARD_DISABLED":"INACTIVE","CARD_LOST":"INACTIVE","CARD_DAMAGED":"INACTIVE",
               "CARD_DEFECTIVE":"INACTIVE","RECENT_TRANSITION":"DUPLICATE"}
        for i,(reason,outcome) in enumerate(cases.items()):
            self.event(str(i),reason=reason,outcome=outcome,tagged=DAY+i)
        self.event("invalid",uid=None,raw="SECRET\nraw",outcome="INVALID",reason="private failure text")
        self.assertEqual(self.service.events().total,8)
        for reason in cases:
            row=self.service.events(E(reason=reason)).items[0]
            self.assertIsNone(row.employee_id)
            self.assertIn("미확인",event_values(row))
            self.assertNotIn("0009876543",repr(event_values(row)))
        detail=self.service.event_detail("invalid")
        self.assertEqual(detail.event.uid_masked,"****")
        self.assertNotIn("SECRET",safe_detail_text(detail))
        self.assertNotIn("private failure text",safe_detail_text(detail))
        self.assertIn("SECRET\\nraw",privileged_uid_text(self.service.event_detail("invalid",reveal_uid=True)))

    def test_review_sort_numeric_and_no_db_changes(self):
        self.make_events()
        before={table:self.query(f"SELECT * FROM {table} ORDER BY rowid")
                for table in ("attendance_records","attendance_events","attendance_event_reviews")}
        p=self.service.events(E(include_success=True,sort_by="review_history_count",limit=1))
        self.assertEqual(p.items[0].event_id,"linked")
        self.assertEqual(p.total,5)
        self.assertEqual(event_tag(p.items[0]),"SUSPECT")
        self.service.event_detail("linked",reveal_uid=True)
        self.assertEqual(before,{table:self.query(f"SELECT * FROM {table} ORDER BY rowid") for table in before})
        self.assertEqual(self.query("PRAGMA user_version"),[(8,)])
        self.integrity()

    def test_application_session_gate(self):
        self.make_events()
        app=object.__new__(AdminApplication)
        app._closed=False;app._access_failed=False
        app._attendance_query_service=self.service
        app.session=self.access.session;app.authorize=self.access.require_session
        app._deny_access=Mock()
        self.assertEqual(app.refresh_attendance_events(E()).total,3)
        self.assertTrue(app.refresh_attendance_event_detail("linked",reveal_uid=True).uid_revealed)
        self.elapsed+=11
        with self.assertRaises(SessionRequired): app.refresh_attendance_event_detail("linked",reveal_uid=True)
        app._deny_access.assert_called()


def stub_panel(service,authorize):
    p=object.__new__(AttendanceEventsPanel)
    p.theme=Mock();p.today=lambda:TODAY
    p.query_loader=Mock(side_effect=service.events)
    p.detail_loader=Mock(side_effect=service.event_detail)
    p.authorize=authorize;p.can_reveal=True
    p._visible=True;p._dirty=True;p._syncing=False
    p._scope_id=None;p._rows={};p._page=None;p._query=E()
    p.detail_dialog=None
    p.start=var(TODAY.isoformat());p.end=var(TODAY.isoformat())
    p._vars={key:var(value) for key,value in dict(keyword="",workplace="전체",outcome="전체 예외",
                                    reason="전체",clock="전체",source="전체",review="전체").items()}
    p._widgets={key:Mock() for key in p._vars}
    for attr in ("scope_bar","scope_label","start_picker","end_picker","result_label","next_button",
                 "prev_button","detail_button","page_label","table"):
        setattr(p,attr,Mock())
    p.table.selected_ids.return_value=()
    return p


class HeadlessTests(EventFixture):
    def setUp(self):
        super().setUp()
        self.make_events()
        self.p=stub_panel(self.service,self.access.require_session)

    def test_default_filter_scope_cross_day_and_scope_reset(self):
        p=self.p
        self.assertTrue(p.refresh())
        self.assertEqual(set(p._rows),{"evt:unknown"})
        p.set_scope("r","2026-12-25 김민수")
        self.assertTrue(p.refresh())
        self.assertEqual(set(p._rows),{"evt:in","evt:out","evt:linked"})
        self.assertEqual(p.start.get(),"")
        self.assertTrue(p.reset())
        self.assertEqual(p._query.record_id,"r")
        self.assertTrue(p.clear_scope())
        self.assertEqual(set(p._rows),{"evt:unknown"})
        self.assertIsNone(p._query.record_id)
        p.set_scope("r","caption")
        p.on_hide()
        p.clear_scope()
        self.assertTrue(p.on_show())
        self.assertIsNone(p._query.record_id)
        self.assertEqual(p._vars["outcome"].get(),"전체 예외")

    def test_dirty_filter_and_popup_lifecycle(self):
        p=self.p
        p.all_dates()
        p.table.selected_ids.return_value=("evt:linked",)
        with patch("app.gui.pages.attendance_events.EventDetailDialog") as dialog:
            self.assertTrue(p.open_detail())
            self.assertEqual(p.detail_loader.call_args.args,("linked",))
            self.assertEqual(p.detail_loader.call_args.kwargs,{})
            p._vars["reason"].set("미등록 카드");p._changed()
            dialog.return_value.destroy.assert_called_once()
            self.assertFalse(p._rows)
            self.assertFalse(p.open_detail())
            self.assertTrue(p.refresh())
            self.assertEqual(set(p._rows),{"evt:unknown"})
        p.on_hide()
        self.assertFalse(p._rows)
        self.assertFalse(p.open_detail())

    def test_scope_sort_and_expired_session_clears(self):
        p=self.p
        p.set_scope("r","caption")
        self.assertTrue(p.refresh())
        self.assertTrue(p.sort_by("review_history_count"))
        self.assertEqual(p._query.record_id,"r")
        self.elapsed+=11
        self.assertFalse(p.refresh())
        self.assertFalse(p._rows)
        self.assertIsNone(p._page)

    def test_raw_dialog_no_cached_dto_and_timer(self):
        d=object.__new__(EventDetailDialog)
        d._closed=False;d._revealed=False;d._can_reveal=True
        d._uid_job=None;d._focus_job=None
        d.event_id="linked";d._authorize=self.access.require_session
        d._loader=Mock(side_effect=self.service.event_detail)
        d.note=Mock();d.uid_label=Mock();d.reveal_button=Mock()
        d.after=Mock(return_value="job");d.after_cancel=Mock()
        self.assertTrue(d.show_uid())
        d._loader.assert_called_once_with("linked",reveal_uid=True)
        self.assertIn("0009876543",d.uid_label.configure.call_args.kwargs["text"])
        self.assertEqual(d.after.call_args.args[0],15000)
        self.assertTrue(d.toggle_uid())
        d.uid_label.configure.assert_called_with(text="")
        d.after_cancel.assert_called_with("job")
        d._can_reveal=False
        self.assertFalse(d.show_uid())


@skipIf(tk is None,"Tkinter unavailable")
class RealEventsGuiTests(EventFixture):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        super().setUp()
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(lambda:self.assertFalse(self.errors))
        self.addCleanup(self.cleanup_root)
        self.make_events()
        self.manager()
        self.auth=self.access.auth
        self.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        self.controller=AuthController(self.root,self.auth,initial="attendance",
            context=AdminContext(AdminSettings(self.db,"BR"),self.auth))
        clock=patch("app.services.attendance_query_service.capture_clock",return_value=(AS_OF,0))
        clock.start();self.addCleanup(clock.stop)

    def cleanup_root(self):
        if self.root.winfo_exists():
            if hasattr(self,"controller"):self.controller.close()
            else:self.root.destroy()

    def login(self,username="owner",password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username,password))
        self.root.update()
        p=self.controller.app.pages["attendance"]
        p.today=lambda:date(2026,12,25)
        p.go_today()
        self.root.update()
        return p

    def test_real_tabs_related_event_and_raw_mask_then_navigation(self):
        p=self.login()
        p.table.tree.selection_set("r")
        self.root.update()
        self.assertTrue(p.show_related())
        e=p.event_panel
        self.root.update()
        self.assertEqual(set(e.table.tree.get_children()),{"evt:in","evt:out","evt:linked"})
        self.assertTrue(e.table.winfo_ismapped())
        self.assertFalse(p.table.winfo_ismapped())
        e.table.tree.selection_set("evt:linked")
        self.root.update()
        self.assertTrue(e.open_detail())
        dialog=e.detail_dialog
        self.assertIsNotNone(dialog.reveal_button)
        self.assertTrue(dialog.show_uid())
        self.assertIn("0009876543",dialog.uid_label.cget("text"))
        dialog.hide_uid()
        self.assertEqual(dialog.uid_label.cget("text"),"")
        self.assertTrue(p.show_records())
        self.root.update()
        self.assertIsNone(e.detail_dialog)
        self.assertTrue(p.table.winfo_ismapped())
        self.assertTrue(p.show_events())
        self.root.update()
        self.assertIsNone(e._scope_id)
        self.assertEqual(e._vars["outcome"].get(),"전체 예외")

    def test_real_general_admin_mask_and_logout(self):
        p=self.login("manager",NEW_PASSWORD)
        p.show_events()
        e=p.event_panel;e.all_dates()
        self.root.update()
        e.table.tree.selection_set("evt:unknown")
        self.assertTrue(e.open_detail())
        dialog=e.detail_dialog
        self.assertIsNone(dialog.reveal_button)
        self.assertEqual(e.table.tree.set("evt:unknown","uid"),"****6543")
        self.assertFalse(dialog.show_uid())
        self.elapsed+=11
        self.assertFalse(e.refresh())
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertIsNone(e.detail_dialog)
