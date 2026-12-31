"""STEP 21 follow-up: live refresh, date grid, and lifecycle regression tests."""
from datetime import timedelta
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import Mock

from app.gui.attendance_live_refresh import AttendanceLiveRefresh, LIVE_INTERVAL_MS
from app.gui.pages.attendance import AttendancePage
from app.gui.navigation import PageSpec
from app.gui.theme import Theme
from app.models.attendance_query import AttendanceStatus as S, AttendanceQueryUnavailable
from test_admin_attendance_query import QueryFixture, DAY
from test_admin_attendance_table_gui import stub_page, TODAY
from test_admin_attendance_event_detail import EventFixture, stub_panel
from test_admin_attendance_integration import scoped_stub
from test_admin_login import tk


def setup_live_doubles(page):
    # The headless page doubles intentionally have no Tk widget hierarchy.
    page.start_picker.popup = None
    page.end_picker.popup = None
    page.table.tree.xview.return_value = (.2, .8)
    page.table.tree.yview.return_value = (.3, .9)
    page.live_label = Mock()
    page._live_timer = Mock()
    return page


class TimerTests(TestCase):
    def test_one_timer_no_overlap_stop_and_destroy(self):
        owner = Mock()
        owner.after.side_effect = ["job1", "job2", "job3"]
        callback = Mock()
        timer = AttendanceLiveRefresh(owner, callback)
        timer.start()
        timer.start()
        owner.after.assert_called_once_with(LIVE_INTERVAL_MS, timer._tick)
        timer._tick()
        callback.assert_called_once()
        self.assertEqual(timer._job, "job2")
        timer.stop()
        owner.after_cancel.assert_called_once_with("job2")
        timer._tick()
        callback.assert_called_once()
        timer.start()
        timer._destroyed(SimpleNamespace(widget=object()))
        self.assertTrue(timer.running)
        timer._destroyed(SimpleNamespace(widget=owner))
        self.assertFalse(timer.running)
        self.assertIsNone(timer._job)
        owner.after_cancel.assert_called_with("job3")

    def test_stop_inside_tick_cancels_next_schedule(self):
        owner=Mock()
        timer=AttendanceLiveRefresh(owner,lambda:timer.stop())
        timer.start()
        timer._tick()
        self.assertFalse(timer.running)
        self.assertEqual(owner.after.call_count,1)


class LiveRecordsTests(QueryFixture):
    def setUp(self):
        super().setUp()
        self.employee("a","동명이인","001")
        self.employee("b","동명이인","002")
        self.assign("a",self.owner.admin_id)
        self.as_of=DAY+60
        self.current=TODAY
        self.loader=Mock(side_effect=self.service.search)
        self.p=setup_live_doubles(stub_page(self.loader,today=lambda:self.current,
                                             authorize=self.access.require_session))

    def test_real_attendance_service_check_in_out_live(self):
        p=self.p
        self.assertTrue(p.refresh())
        self.assertEqual(p._page.total,0)
        checkin=self.tag(DAY+10,110,"CHECK_IN")
        self.assertEqual(checkin.outcome,"CHECK_IN")
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._rows[checkin.record_id].status,S.OPEN)
        self.assertEqual(p._page.statistics.open_count,1)
        self.as_of=DAY+3600
        self.assertEqual(self.tag(DAY+3600,3700,"CHECK_OUT").outcome,"CHECK_OUT")
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._rows[checkin.record_id].status,S.COMPLETED)
        self.assertEqual(p._page.statistics.worked_seconds,3590)
        p.table.tree.xview_moveto.assert_called_with(.2)
        p.table.tree.yview_moveto.assert_called_with(.3)
        self.integrity()

    def test_identical_snapshot_keeps_table_and_headers_untouched(self):
        p=self.p
        p.refresh()
        self.as_of+=1
        p.table.set_rows.reset_mock()
        p.table.tree.heading.reset_mock()
        self.assertTrue(p._auto_refresh())
        p.table.set_rows.assert_not_called()
        p.table.tree.heading.assert_not_called()

    def test_scoped_statistics_and_paging_preserved(self):
        p=setup_live_doubles(scoped_stub(self.service,self.access.require_session))
        p.today=lambda:self.current
        p.scope_request=lambda:self.service.employee_scope("a")
        self.record("old","a",DAY-86400,DAY-86400+3600)
        self.record("other","b",DAY,DAY+30)
        self.assertTrue(p.on_show())
        self.assertTrue(p.sort_by("check_in_at"))
        self.assertTrue(p.go_today())
        scope=p._query
        self.as_of=DAY+3600
        self.record("new","a",DAY+100,DAY+600)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query,scope)
        self.assertEqual(set(p._rows),{"new"})
        self.assertEqual(p._page.lifetime_statistics.worked_seconds,4100)
        self.assertTrue(p._page.employee.employee_id=="a")

    def test_page_offset_and_filter_remain(self):
        from unittest.mock import patch
        p=self.p
        self.record("old","a",DAY+1,DAY+5)
        self.record("old-b","b",DAY+10,DAY+15)
        with patch("app.gui.pages.attendance.PAGE_SIZE",1):
            self.assertTrue(p.refresh())
        self.assertTrue(p.sort_by("check_in_at"))
        self.assertTrue(p.turn_page(1))
        previous=p._query
        self.record("latest","a",DAY+20,DAY+30)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query,previous)
        self.assertEqual(p._page.total,3)

    def test_dirty_filter_calendar_and_hidden_page_do_not_poll(self):
        p=self.p
        p.refresh()
        count=self.loader.call_count
        p.start_picker.popup=object()
        self.assertFalse(p._auto_refresh())
        self.assertEqual(self.loader.call_count,count)
        p.start_picker.popup=None
        p.name.set("new")
        p._filter_changed()
        self.assertFalse(p._auto_refresh())
        self.assertEqual(self.loader.call_count,count)
        self.assertTrue(p.refresh())
        p.on_hide()
        count=self.loader.call_count
        p._live_timer.stop.assert_called()
        self.assertFalse(p._auto_refresh())
        self.assertEqual(self.loader.call_count,count)

    def test_domain_error_clears_records_retries_and_auth_error_stops(self):
        p=self.p
        self.record("old","a",DAY,DAY+10)
        p.refresh()
        self.loader.side_effect=AttendanceQueryUnavailable("DB 조회 실패")
        self.assertFalse(p._auto_refresh())
        self.assertFalse(p._rows)
        self.assertIsNotNone(p._live_criteria)
        self.loader.side_effect=self.service.search
        self.assertTrue(p._auto_refresh())
        self.assertEqual(set(p._rows),{"old"})
        self.elapsed+=11
        self.assertFalse(p._auto_refresh())
        p._live_timer.stop.assert_called()
        self.assertIsNone(p._live_criteria)
        self.assertFalse(p._rows)

    def test_midnight_current_preset_rolls_historical_custom_stays(self):
        p=self.p
        p.refresh()
        self.current+=timedelta(days=1)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query.start_date,self.current.isoformat())
        self.assertTrue(p.move_period(-1))
        previous=p._query
        self.current+=timedelta(days=1)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query,previous)
        p.start.set(TODAY.isoformat());p.end.set(TODAY.isoformat())
        p._date_changed()
        p.refresh()
        self.current+=timedelta(days=1)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query.start_date,TODAY.isoformat())

    def test_auto_poll_does_not_extend_admin_idle_session(self):
        p=self.p
        self.assertTrue(p.refresh())
        self.elapsed+=5
        self.assertTrue(p._auto_refresh())
        self.elapsed+=6
        self.assertFalse(p._auto_refresh())
        self.assertIsNone(p._live_criteria)


class LiveEventsTests(EventFixture):
    def setUp(self):
        super().setUp()
        self.make_events()
        self.p=setup_live_doubles(stub_panel(self.service,self.access.require_session))

    def test_new_event_live_preserves_related_scope_and_mask(self):
        p=self.p
        p.set_employee_scope("a")
        self.assertTrue(p.refresh())
        previous=p._query
        self.event("fresh",tagged=DAY+100,assignment="as",outcome="DUPLICATE",reason="RECENT_TRANSITION")
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query,previous)
        self.assertIn("evt:fresh",p._rows)
        self.assertNotEqual(p._rows["evt:fresh"].uid_masked,"0009876543")
        p.set_scope("r","관련 기록")
        self.assertTrue(p.refresh())
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query.record_id,"r")
        self.assertNotIn("evt:fresh",p._rows)

    def test_detail_popup_pauses_and_resume_does_not_force_close(self):
        p=self.p
        p.refresh()
        p.detail_dialog=Mock()
        count=p.query_loader.call_count
        self.assertFalse(p._auto_refresh())
        self.assertEqual(p.query_loader.call_count,count)
        p.detail_dialog.destroy.assert_not_called()
        p.detail_dialog=None
        self.event("fresh",tagged=DAY+86400+100)
        self.assertTrue(p._auto_refresh())
        self.assertIn("evt:fresh",p._rows)
        p.on_hide()
        p._live_timer.stop.assert_called()
        self.assertFalse(p._auto_refresh())

    def test_default_today_rolls_but_explicit_date_does_not(self):
        p=self.p
        current=[TODAY]
        p.today=lambda:current[0]
        p.reset()
        current[0]+=timedelta(days=1)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query.start_date,current[0].isoformat())
        p.start.set(TODAY.isoformat());p.end.set(TODAY.isoformat());p._date_changed()
        p.refresh()
        current[0]+=timedelta(days=1)
        self.assertTrue(p._auto_refresh())
        self.assertEqual(p._query.start_date,TODAY.isoformat())


@skipIf(tk is None,"Tkinter unavailable")
class DesktopLiveTests(QueryFixture):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        self.addCleanup(self.root.destroy)
        super().setUp()
        self.employee("a")
        self.assign("a",self.owner.admin_id)
        self.as_of=DAY+60
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(lambda:self.assertFalse(self.errors))
        self.p=AttendancePage(self.root,Theme(self.root),PageSpec("attendance","출퇴근 기록","","업무"),
             lambda _key:None,query_loader=self.service.search,authorize=self.access.require_session,
             today=lambda:TODAY,event_loader=self.service.events,detail_loader=self.service.event_detail)
        self.p.pack(fill="both",expand=True)
        self.addCleanup(self.p.on_close)
        self.p._live_timer.interval_ms=25
        self.p.event_panel._live_timer.interval_ms=25
        self.p.on_show()
        self.root.update()

    def test_date_grid_aligns_at_multiple_window_sizes(self):
        p=self.p
        for size in ("1100x740","1650x900"):
            self.root.geometry(size)
            self.root.update_idletasks()
            for picker,field in ((p.start_picker,p.name_entry),(p.end_picker,p.code_entry)):
                self.assertEqual(picker.winfo_rootx(),field.winfo_rootx())
                self.assertEqual(picker.winfo_width(),field.winfo_width())
        self.assertTrue(p.show_events())
        self.root.update_idletasks()
        e=p.event_panel
        for picker,field in ((e.start_picker,e._widgets["outcome"]),(e.end_picker,e._widgets["reason"])):
            self.assertEqual(picker.winfo_rootx(),field.winfo_rootx())
            self.assertEqual(picker.winfo_width(),field.winfo_width())

    def test_actual_tk_timer_reflects_check_in_out_keeps_selection_and_stops(self):
        import time
        p=self.p
        def wait_for(predicate):
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                self.root.update()
                if predicate():
                    return True
                time.sleep(.01)
            return False
        first=self.tag(DAY+10,110,"CHECK_IN")
        self.assertTrue(wait_for(lambda:first.record_id in p._rows))
        p.table.tree.selection_set(first.record_id)
        self.as_of=DAY+3600
        self.assertEqual(self.tag(DAY+3600,3700,"CHECK_OUT").outcome,"CHECK_OUT")
        self.assertTrue(wait_for(lambda:p._rows[first.record_id].status==S.COMPLETED))
        self.assertEqual(p.table.selected_ids(),(first.record_id,))
        self.assertTrue(p.show_events())
        self.assertFalse(p._live_timer.running)
        self.assertTrue(p.event_panel._live_timer.running)
        self.assertTrue(p.show_records())
        self.assertFalse(p.event_panel._live_timer.running)
        self.assertTrue(p._live_timer.running)
        p.on_hide()
        self.assertFalse(p._live_timer.running)
        self.assertIsNone(p._live_timer._job)
