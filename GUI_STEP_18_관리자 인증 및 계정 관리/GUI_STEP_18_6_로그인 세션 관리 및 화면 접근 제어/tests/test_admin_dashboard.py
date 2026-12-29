"""STEP 17.6 tests: isolated schema-v1 DB, KST counts, preview and Tk integration."""
from contextlib import closing, redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path
import importlib.util
import io
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from admin_gui import main
from app.database.connection import get_connection
from app.gui.dashboard_view import METRICS, metric_detail, metric_text, sample_summary
from app.infrastructure.system_clock import KST, local_datetime
from app.models.auth import AdminSession, SessionRequired
from app.models.dashboard import kst_day_bounds
from app.services.dashboard_service import DashboardService, DashboardUnavailable

ROOT = Path(__file__).resolve().parents[1]
NOW = int(datetime(2026, 12, 28, 9, tzinfo=KST).timestamp())
DAY = kst_day_bounds(NOW)
MAX = 57600


class DashboardPolicyTests(unittest.TestCase):
    def test_kst_day_boundaries(self):
        ts = int(datetime(2026, 12, 27, 15, tzinfo=timezone.utc).timestamp())
        self.assertEqual(kst_day_bounds(ts-1).date, "2026-12-27")
        self.assertEqual(kst_day_bounds(ts).date, "2026-12-28")
        self.assertEqual(kst_day_bounds(ts).start, ts)
        self.assertEqual(kst_day_bounds(ts).end, ts + 86400)

    def test_preview_sample_is_explicit_and_consistent(self):
        snap = sample_summary(NOW)
        self.assertEqual((snap.branch_code, snap.branch_name), ("DEMO", "가상 지점"))
        self.assertEqual(snap.date, "2026-12-28")
        self.assertEqual(snap.updated_label, "2026-12-28 09:00:00 KST")
        self.assertEqual(snap.review_needed, 5)

    def test_unknown_and_zero_not_conflated(self):
        from dataclasses import replace
        spec = METRICS[0]
        self.assertEqual(metric_text(None, spec), "—")
        self.assertEqual(metric_text(replace(sample_summary(NOW), total_employees=0), spec), "0명")

    def test_card_order_units_details(self):
        self.assertEqual([m.key for m in METRICS],
                         ["total_employees", "check_in_today", "check_out_today", "working_now", "review_needed"])
        self.assertEqual(metric_text(sample_summary(NOW), METRICS[-1]), "5건")
        self.assertIn("미검토 태그 2건", metric_detail(sample_summary(NOW), METRICS[-1]))


class DashboardDatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "isolated.db"
        with closing(sqlite3.connect(self.path)) as init:
            init.executescript((ROOT / "app/database/schema_v1.sql").read_text(encoding="utf-8"))
            init.executescript("""
                INSERT INTO branches(branch_id,branch_code,name) VALUES
                ('main','BR1','Main'),('other','BR2','Other'),('empty','BR3','Empty');
                INSERT INTO devices(device_id,branch_id,device_code,name) VALUES
                ('d','main','DEV','Test'),('d2','other','DEV','Test');
                INSERT INTO admin_users(admin_id,username,password_hash,display_name)
                VALUES('admin-fixture','fixture','HASH','Test');
            """)
            for key in "abcdefghijkl":
                status = "INACTIVE" if key == "j" else "RESIGNED" if key == "k" else "ACTIVE"
                hired = "2027-01-01" if key == "l" else "2020-01-01"
                resigned = "2026-12-20" if status == "RESIGNED" else None
                init.execute("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,resigned_on,status) "
                             "VALUES(?,?,?,?,?,?,?)", (key, "main", key, "Fixture", hired, resigned, status))
            init.execute("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) "
                         "VALUES('outside','other','OUT','Outside','2020-01-01')")
            self.add_record(init, "r1", "a", DAY.start+3600, DAY.start+7200)
            self.add_record(init, "r2", "a", DAY.start+10800, DAY.start+14400)
            self.add_record(init, "night-out", "b", DAY.start-3600, DAY.start+3600)
            self.add_record(init, "night-open", "c", DAY.start-3600)
            self.add_record(init, "today-open", "d", DAY.start+18000)
            self.add_record(init, "threshold", "e", NOW-MAX)
            self.add_record(init, "overdue", "f", NOW-MAX-1)
            self.add_record(init, "future", "g", NOW+1)
            self.add_record(init, "void", "h", DAY.start+10, DAY.start+20, "VOID")
            self.add_record(init, "review", "i", DAY.start+60, status="REVIEW")
            self.add_record(init, "outside-open", "outside", DAY.start, branch="other")
            for eid, branch, device, source, outcome in (
                ("raw-review", "main", "d", "HID", "REVIEW"),
                ("test-review", "main", "d", "MANUAL_TEST", "REVIEW"),
                ("resolved", "main", "d", "HID", "REVIEW"),
                ("noted", "main", "d", "HID", "REVIEW"),
                ("duplicate", "main", "d", "HID", "DUPLICATE"),
                ("other-review", "other", "d2", "HID", "REVIEW"),
            ):
                init.execute("""INSERT INTO attendance_events
                    (event_id,branch_id,device_id,raw_uid,tagged_at,input_source,outcome)
                    VALUES(?,?,?,'sample',?,?,?)""", (eid, branch, device, NOW-100000, source, outcome))
            for eid, resolution in (("resolved", "IGNORED"), ("noted", "NOTE")):
                init.execute("""INSERT INTO attendance_event_reviews
                    (review_id,event_id,admin_id,resolution,reason)
                    VALUES(?,?,'admin-fixture',?,'fixture')""", (eid+"-v", eid, resolution))
            init.commit()
        self.auth = Mock()
        self.auth.require_session.return_value = AdminSession("admin-fixture", "Test", "main")
        self.service = DashboardService(self.path, self.auth, now=lambda: NOW)

    @staticmethod
    def add_record(conn, rid, eid, start, end=None, status=None, branch="main"):
        status = status or ("OPEN" if end is None else "COMPLETED")
        conn.execute("""INSERT INTO attendance_records
            (record_id,branch_id,employee_id,work_date,check_in_at,check_out_at,status,review_reason)
            VALUES(?,?,?,?,?,?,?,?)""", (rid, branch, eid, local_datetime(start).date().isoformat(),
                                          start, end, status, "fixture" if status in ("VOID", "REVIEW") else None))

    def test_exact_branch_snapshot(self):
        s = self.service.load()
        self.assertEqual(self.auth.require_session.call_count, 2)
        self.assertEqual((s.branch_code, s.branch_name), ("BR1", "Main"))
        self.assertEqual((s.total_employees,s.active_employees), (12,9))
        self.assertEqual((s.check_in_today,s.check_out_today,s.working_now), (3,2,3))
        self.assertEqual((s.review_records,s.abnormal_open_records,s.unreviewed_events,s.review_needed), (1,2,1,4))

    def test_other_branch_uses_session_branch_only(self):
        self.auth.require_session.return_value = AdminSession("admin-fixture","Test","other")
        s = self.service.load()
        self.assertEqual((s.branch_code,s.total_employees,s.check_in_today,s.check_out_today,s.working_now,
                          s.review_needed), ("BR2",1,1,0,1,1))

    def test_empty_branch_is_real_zero(self):
        self.auth.require_session.return_value = AdminSession("admin-fixture","Test","empty")
        s = self.service.load()
        self.assertEqual((s.total_employees,s.active_employees,s.check_in_today,s.check_out_today,
                          s.working_now,s.review_needed), (0,0,0,0,0,0))

    def test_new_day_boundary_and_future_timestamp(self):
        midnight = DashboardService(self.path,self.auth,now=lambda: DAY.start).load()
        self.assertEqual(midnight.check_in_today,0)
        self.assertEqual(midnight.check_out_today,0)
        # At the exact recorded checkout instant, it is included (not at
        # the previous day; work_date of the overnight shift is yesterday).
        first = DashboardService(self.path,self.auth,now=lambda: DAY.start+3600).load()
        self.assertEqual(first.check_out_today,1)
        self.assertEqual(first.check_in_today,2)  # a and REVIEW i
        with closing(get_connection(self.path)) as conn:
            self.add_record(conn, "edge-void", "h", DAY.end-1, DAY.end+1, "VOID")
        self.assertEqual(self.service.load().check_in_today,3)

    def test_threshold_is_loaded_from_existing_setting(self):
        with closing(get_connection(self.path)) as conn:
            conn.execute("UPDATE app_settings SET value_json='36000' WHERE setting_key='review_session_max_seconds'")
        s = self.service.load()
        self.assertEqual(s.working_now,2)
        self.assertEqual(s.abnormal_open_records,3)

    def test_read_only_connection_and_no_writes(self):
        statements = []
        def connect(path, **opts):
            self.assertTrue(opts["read_only"])
            conn = get_connection(path, **opts)
            self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0],1)
            conn.set_trace_callback(statements.append)
            return conn
        with patch("app.services.dashboard_service.get_connection",side_effect=connect) as opened:
            self.service.load()
        opened.assert_called_once_with(self.path,read_only=True)
        self.assertTrue(any(s.strip().upper().startswith("SELECT") for s in statements))
        self.assertFalse(any(s.strip().upper().startswith(("INSERT","UPDATE","DELETE","CREATE","ALTER","DROP"))
                             for s in statements))

    def test_auth_failure_precedes_summary_db_access(self):
        self.auth.require_session.side_effect = SessionRequired("다시 로그인")
        with patch("app.services.dashboard_service.get_connection") as connect:
            with self.assertRaises(SessionRequired):
                self.service.load()
        connect.assert_not_called()

    def test_actual_auth_gate_logs_out_without_dashboard_access(self):
        from app.services.auth_service import AuthService
        auth = AuthService(self.path,"BR1")
        service = DashboardService(self.path,auth,now=lambda:NOW)
        with self.assertRaises(SessionRequired):
            service.load()

    def test_invalid_setting_and_missing_branch_fail_without_fake_zero(self):
        with closing(get_connection(self.path)) as conn:
            conn.execute("UPDATE app_settings SET value_json='0' WHERE setting_key='review_session_max_seconds'")
        with self.assertRaises(DashboardUnavailable):
            self.service.load()
        with closing(get_connection(self.path)) as conn:
            conn.execute("UPDATE app_settings SET value_json='57600' WHERE setting_key='review_session_max_seconds'")
        self.auth.require_session.return_value = AdminSession("admin-fixture","Test","not-registered")
        with self.assertRaises(DashboardUnavailable):
            self.service.load()

    def test_missing_database_never_created(self):
        missing = self.path.parent / "missing.db"
        with self.assertRaises(DashboardUnavailable):
            DashboardService(missing,self.auth,now=lambda:NOW).load()
        self.assertFalse(missing.exists())

    def test_unsupported_schema_safe_error(self):
        with closing(get_connection(self.path)) as conn:
            conn.execute("PRAGMA user_version=99")
        with self.assertRaises(DashboardUnavailable):
            self.service.load()

    def test_query_failure_does_not_leak_path_or_sql(self):
        with patch("app.services.dashboard_service.get_connection",
                   side_effect=sqlite3.OperationalError("SECRET /private/path")):
            with self.assertRaises(DashboardUnavailable) as raised:
                self.service.load()
        self.assertNotIn("SECRET", str(raised.exception))


class DashboardEntryTests(unittest.TestCase):
    def test_preview_conflicts_rejected_before_io(self):
        for tail in (["--db","x.db"],["--config","x.json"],["--branch-code","BR"],
                     ["--page","home"],["--preview"],["--preview-layout"],
                     ["--preview-styles"],["--preview-dialogs"],["--list-pages"]):
            with self.subTest(tail=tail), redirect_stderr(io.StringIO()), \
                    patch("app.gui.bootstrap.AdminContext.create") as context, \
                    self.assertRaises(SystemExit):
                main(["--preview-dashboard",*tail])
            context.assert_not_called()

    def test_preview_entry_does_not_create_context(self):
        root=Mock()
        root.winfo_exists.return_value=True
        tk=types.SimpleNamespace(Tk=Mock(return_value=root), TclError=type("TclError",(Exception,),{}))
        preview=Mock()
        modules={"tkinter":tk,"app.gui.layout_preview":types.SimpleNamespace(LayoutPreview=preview),
                 "app.gui.auth_controller":None}
        with patch.dict(sys.modules,modules), patch("app.gui.bootstrap.AdminContext.create") as context:
            self.assertEqual(main(["--preview-dashboard"]),0)
        context.assert_not_called()
        preview.assert_called_once_with(root,dashboard=True)
        root.mainloop.assert_called_once_with()


@unittest.skipIf(importlib.util.find_spec("tkinter") is None,"Tkinter not installed")
class DashboardRefreshContractTests(unittest.TestCase):
    def test_no_loader_never_queries(self):
        from app.gui.pages.home import HomePage
        page=Mock(summary_loader=None)
        self.assertFalse(HomePage.refresh(page))
        page._render.assert_not_called()

    def test_error_clears_previous_summary(self):
        from app.gui.pages.home import HomePage
        page=Mock(summary_loader=Mock(side_effect=DashboardUnavailable()))
        self.assertFalse(HomePage.refresh(page))
        self.assertIsNone(page._render.call_args.args[0])
        self.assertTrue(page._render.call_args.kwargs["error"])
        page.refresh_button.state.assert_called_with(["!disabled"])

    def test_auth_failure_clears_previous_summary(self):
        from app.gui.pages.home import HomePage
        page=Mock(summary_loader=Mock(side_effect=SessionRequired("private details")))
        self.assertFalse(HomePage.refresh(page))
        self.assertIsNone(page._render.call_args.args[0])
        self.assertNotIn("private",page._render.call_args.args[1])

    def test_success_renders_same_snapshot(self):
        from app.gui.pages.home import HomePage
        s=sample_summary(NOW)
        page=Mock(summary_loader=Mock(return_value=s))
        self.assertTrue(HomePage.refresh(page))
        self.assertIs(page._render.call_args.args[0],s)
        self.assertIn("KST",page._render.call_args.args[1])


@unittest.skipIf(importlib.util.find_spec("tkinter") is None,"Tkinter not installed")
class RealDashboardTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        self.addCleanup(self.root.destroy)

    def test_preview_sample_cards_and_shortcuts_no_db(self):
        from app.gui.layout_preview import LayoutPreview
        with patch("sqlite3.connect",side_effect=AssertionError("Unexpected DB")):
            preview=LayoutPreview(self.root,dashboard=True)
            self.root.update()
            home=preview.navigator.pages["home"]
            self.assertIn("샘플 데이터",home.status_label.cget("text"))
            self.assertEqual(home.metric_labels["total_employees"].cget("text"),"24명")
            self.assertEqual(home.metric_labels["review_needed"].cget("text"),"5건")
            home.shortcuts["attendance_review"].invoke()
            self.assertEqual(preview.navigation.current.key,"attendance_review")
            preview.show_page("home")
            self.assertIs(preview.navigator.pages["home"],home)
            home.refresh_button.invoke()
            self.assertIn("DB 미접속",home.status_label.cget("text"))

    def test_production_without_context_does_not_use_demo_data(self):
        from app.gui.application import AdminApplication
        with patch("sqlite3.connect",side_effect=AssertionError("Unexpected DB")):
            app=AdminApplication(self.root,authorize=lambda:None,on_logout=Mock(),on_change_password=Mock())
            home=app.pages["home"]
            self.assertIsNone(home.summary)
            self.assertTrue(home.refresh_button.instate(["disabled"]))
            self.assertTrue(all(w.cget("text")=="—" for w in home.metric_labels.values()))

    def test_authenticated_factory_refreshes_on_entry_and_button(self):
        from app.gui.application import AdminApplication
        ctx=types.SimpleNamespace(auth=Mock(),settings=types.SimpleNamespace(db_path=Path("unused.db")))
        ctx.auth.require_session.return_value = AdminSession("admin-fixture", "Test", "main", "admin")
        loader=Mock(side_effect=[sample_summary(NOW),sample_summary(NOW+1),DashboardUnavailable()])
        with patch("app.services.dashboard_service.DashboardService") as service:
            service.return_value.load=loader
            app=AdminApplication(self.root,authorize=ctx.auth.require_session,on_logout=Mock(),on_change_password=Mock(),context=ctx)
            home=app.pages["home"]
            self.assertEqual(loader.call_count,1)
            self.assertNotIn("미리보기",home.status_label.cget("text"))
            app.show_page("employees")
            app.show_page("home")
            self.assertEqual(loader.call_count,2)
            home.refresh_button.invoke()
            self.assertEqual(loader.call_count,3)
            self.assertIsNone(home.summary)
            self.assertTrue(all(w.cget("text")=="—" for w in home.metric_labels.values()))


if __name__ == "__main__":
    unittest.main()
