"""STEP 17.8 cross-module integration: isolated DB, real auth/services and Tk.

All state-changing operations use TemporaryDirectory, never the operating DB.
Real widgets require an interactive desktop; service tests work headlessly.
"""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from app.database.schema_versions import SUPPORTED_SCHEMA_VERSIONS
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.gui.context import AdminContext, AdminSettings
from app.infrastructure.system_clock import local_datetime
from app.models.auth import AuthUnavailable, SessionRequired
from app.services.backup_service import create_snapshot
from app.services.dashboard_service import DashboardService
from app.services.system_status_service import SystemStatusService

try:
    import tkinter as tk
except ImportError:
    tk = None

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Step 17 integration fixture only"
FIXED_NOW = int(datetime(2026, 12, 28, 3, tzinfo=timezone.utc).timestamp())
METRICS = ("total_employees", "check_in_today", "check_out_today", "working_now", "review_needed")


class IsolatedProject:
    """An actual schema-v1 DB with two branches, configured external backups."""
    def __init__(self, folder, now):
        self.folder = Path(folder)
        self.now = now
        self.db = self.folder / "integration.db"
        self.config = self.folder / "cli_config.json"
        self.backups = self.folder / "external-backups"
        self.config.write_text(json.dumps({
            "db_path": self.db.name, "branch_code": "TEST-MAIN",
            "device_code": "GUI-TEST", "mode": "HID",
            "log_dir": "external-logs", "backup_dir": self.backups.name,
        }), encoding="utf-8")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT / "app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.executescript("""
                INSERT INTO branches(branch_id,branch_code,name) VALUES
                    ('main','TEST-MAIN','테스트 지점'),('other','TEST-OTHER','별도 지점');
                INSERT INTO devices(device_id,branch_id,device_code,name) VALUES
                    ('d1','main','GUI-TEST','통합 테스트'),('d2','other','GUI-TEST','별도 단말');
                INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES
                    ('e1','main','001','가상 직원 1','2020-01-01'),
                    ('e2','main','002','가상 직원 2','2020-01-01'),
                    ('e3','other','003','타 지점 직원','2020-01-01');
            """)
            conn.commit()
        settings = AdminSettings.from_options(config=self.config)
        self.context = AdminContext.create(settings)
        self.context.auth.initialize(PASSWORD)
        self.append_open("r-other", "other", "e3")
        self.append_open("r-main", "main", "e1")

    def append_open(self, record, branch, employee):
        with closing(get_connection(self.db)) as conn:
            conn.execute("""INSERT INTO attendance_records
                (record_id,branch_id,employee_id,work_date,check_in_at,status)
                VALUES(?,?,?,?,?,'OPEN')""",
                (record,branch,employee,local_datetime(self.now).date().isoformat(),self.now))

    def snapshot(self):
        # Logical DB contents, not WAL byte layout. Includes all tables, auth
        # settings, audit rows and schema; compare only after successful login.
        with closing(get_connection(self.db, read_only=True)) as conn:
            conn.execute("BEGIN")
            try:
                return tuple(conn.iterdump())
            finally:
                conn.rollback()

    def backup(self):
        return create_snapshot(self.db, self.backups).snapshot


class ServiceIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-step17-")
        self.addCleanup(tmp.cleanup)
        self.project = IsolatedProject(tmp.name, FIXED_NOW)
        self.addCleanup(self.project.context.auth.logout)
        self.context = self.project.context

    def test_config_login_dashboard_system_backup_same_db_and_no_writes(self):
        self.assertEqual(self.context.settings.db_path, self.project.db.resolve())
        self.assertEqual(self.context.settings.backup_dir, self.project.backups.resolve())
        dash = DashboardService(self.context.settings.db_path, self.context.auth, now=lambda:FIXED_NOW)
        status = SystemStatusService(self.context.settings.db_path, self.context.settings.backup_dir,
                                     now=lambda:FIXED_NOW)
        with self.assertRaises(SessionRequired):
            dash.load()
        self.context.auth.login(PASSWORD)
        self.assertEqual(self.context.auth.require_session().branch_id, "main")
        before = self.project.snapshot()
        summary = dash.load()
        self.assertEqual((summary.branch_code, summary.total_employees, summary.check_in_today,
                          summary.check_out_today, summary.working_now, summary.review_needed),
                         ("TEST-MAIN", 2, 1, 0, 1, 0))
        initial = status.load()
        self.assertEqual((initial.db_state, initial.schema_version, initial.backup_state),
                         ("CONNECTED", 1, "NONE"))
        snap = self.project.backup()
        checked = status.load()
        self.assertEqual(checked.backup_state, "AVAILABLE")
        self.assertEqual(checked.last_backup_at, datetime.fromisoformat(snap.created_at))
        self.assertEqual(self.project.snapshot(), before)

    def test_new_attendance_visible_after_refresh_no_cross_branch_counts(self):
        self.context.auth.login(PASSWORD)
        service = DashboardService(self.project.db, self.context.auth, now=lambda:FIXED_NOW)
        self.assertEqual(service.load().working_now, 1)
        self.project.append_open("r-main2","main","e2")
        before = self.project.snapshot()
        summary = service.load()
        self.assertEqual((summary.total_employees, summary.working_now, summary.check_in_today), (2,2,2))
        self.assertEqual(self.project.snapshot(), before)

    def test_missing_db_config_does_not_create_file(self):
        missing = self.project.folder / "not-created.db"
        settings = AdminSettings.from_options(db=missing, branch_code="TEST-MAIN")
        with self.assertRaises(AuthUnavailable):
            AdminContext.create(settings)
        self.assertFalse(missing.exists())
        self.assertEqual(SystemStatusService(missing).load().db_state, "ERROR")

    def test_schema_mismatch_fails_auth_and_status_reports_actual_version(self):
        self.context.auth.login(PASSWORD)
        with closing(get_connection(self.project.db)) as conn:
            conn.execute("PRAGMA user_version=99")
        status = SystemStatusService(self.project.db,self.project.backups).load()
        self.assertEqual((status.db_state,status.schema_version), ("SCHEMA_MISMATCH",99))
        with self.assertRaises(AuthUnavailable):
            DashboardService(self.project.db,self.context.auth,now=lambda:FIXED_NOW).load()
        # Restore the isolated fixture only, then verify the old session is invalid.
        with closing(get_connection(self.project.db)) as conn:
            conn.execute("PRAGMA user_version=1")
        with self.assertRaises(SessionRequired):
            self.context.auth.require_session()
        self.context.auth.login(PASSWORD)
        self.assertEqual(DashboardService(self.project.db,self.context.auth,now=lambda:FIXED_NOW).load().working_now,1)


@unittest.skipIf(tk is None, "Tkinter not installed")
class DesktopIntegrationTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.callback_errors = []
        self.root.report_callback_exception = lambda typ, val, tb: self.callback_errors.append((typ, val))
        self.addCleanup(self.cleanup_root)
        tmp = tempfile.TemporaryDirectory(prefix="rfid-step17-gui-")
        self.addCleanup(tmp.cleanup)
        self.project = IsolatedProject(tmp.name, int(time.time()))
        self.context = self.project.context
        self.addCleanup(self.context.auth.logout)
        from app.gui.auth_controller import AuthController
        self.controller = AuthController(self.root,self.context.auth,context=self.context)
        self.root.update()

    def cleanup_root(self):
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except tk.TclError:
            pass
        self.assertFalse(self.callback_errors, f"Unhandled Tk callback errors: {self.callback_errors}")

    def login(self):
        self.assertIsNone(self.controller.app)
        frame = self.controller.login_frame
        self.assertIsNotNone(frame)
        frame.username_entry.delete(0, "end")
        frame.username_entry.insert(0, "admin")
        frame.entry.insert(0,PASSWORD)
        frame.button.invoke()
        self.root.update()
        self.assertIsNotNone(self.controller.app)
        self.assertIsNone(self.controller.login_frame)
        return self.controller.app

    def route(self, app, key):
        app.nav_buttons[key].invoke()
        self.root.update()
        self.assertEqual(app.active_key,key)
        self.assertEqual(app.navigation.current.key,key)
        self.assertEqual(app.sidebar.selected_key,key)
        self.assertEqual(app.title_label.cget("text"),app.navigation.resolve(key).title)
        self.assertEqual([name for name,page in app.pages.items() if page.winfo_ismapped()],[key])
        return app.pages[key]

    def test_operational_login_all_routes_cache_dashboard_and_backup(self):
        from app.gui.navigation import PAGE_KEYS
        from app.gui.styles import SUCCESS
        snap = self.project.backup()
        app = self.login()
        before = self.project.snapshot()
        home = app.pages["home"]
        self.assertEqual(home.summary.branch_code,"TEST-MAIN")
        self.assertEqual(home.summary.total_employees,2)
        self.assertEqual(home.summary.working_now,1)
        self.assertIn("DB 연결 정상",app.status_bar.detail_label.cget("text"))
        self.assertIn("완료 백업 확인",app.status_bar.detail_label.cget("text"))
        self.assertEqual(app.status_bar.detail_label.cget("fg"),SUCCESS)
        shell = (app.header,app.sidebar,app.status_bar,app.content)
        for key in PAGE_KEYS:
            self.route(app,key)
        system = app.pages["system"]
        self.assertEqual(system.snapshot.last_backup_at,datetime.fromisoformat(snap.created_at))
        supported = "/".join(
             f"v{version}"
             for version in sorted(SUPPORTED_SCHEMA_VERSIONS)
             )
        self.assertEqual(
            system.values["schema"].cget("text"),
            f"v1 (지원 {supported})"
            )
        self.assertIn("KST",system.values["backup_at"].cget("text"))
        self.assertIs(self.route(app,"home"),home)
        self.assertIs(self.route(app,"system"),system)
        self.assertEqual(shell,(app.header,app.sidebar,app.status_bar,app.content))
        self.assertEqual(self.project.snapshot(),before)

    def assert_inside(self,widget,parent):
        self.assertTrue(widget.winfo_ismapped(),str(widget))
        left=widget.winfo_rootx()-parent.winfo_rootx()
        top=widget.winfo_rooty()-parent.winfo_rooty()
        # Allow one pixel for native rounding; this is a geometry check, not
        # pixel-perfect rendering, DPI or glyph validation.
        self.assertGreaterEqual(left,-1,str(widget))
        self.assertGreaterEqual(top,-1,str(widget))
        self.assertLessEqual(left+widget.winfo_width(),parent.winfo_width()+1,str(widget))
        self.assertLessEqual(top+widget.winfo_height(),parent.winfo_height()+1,str(widget))

    def test_operational_home_system_resize_and_footer(self):
        app = self.login()
        minimum = self.root.minsize()
        enlarged = (min(self.root.winfo_screenwidth()-48, minimum[0]+180),
                    min(self.root.winfo_screenheight()-96, minimum[1]+100))
        enlarged = tuple(max(a,b) for a,b in zip(minimum,enlarged))
        for width,height in (minimum,enlarged):
            self.root.geometry(f"{width}x{height}+0+0")
            for key in ("home","system"):
                page=self.route(app,key)
                self.assert_inside(app.header,self.root)
                self.assert_inside(app.status_bar,self.root)
                self.assert_inside(app.content,self.root)
                self.assert_inside(app.status_bar.clock_label,app.status_bar)
                self.assert_inside(page.refresh_button,app.content)
                widgets = list(page.shortcuts.values()) if key=="home" else [page.home_button,*page.values.values()]
                for widget in widgets:
                    self.assert_inside(widget,app.content)
        self.assertEqual(self.root.minsize(),minimum)

    def drive_modal(self,dialog,action):
        """Use the real Tk modal lifecycle; bounded watchdog prevents a hang."""
        errors=[]
        reached=[]
        pending=set()
        def poll():
            if not dialog.winfo_exists():
                return
            if self.root.grab_current() is dialog:
                reached.append(True)
                try:
                    action()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.cancel()
            else:
                pending.add(self.root.after(15,poll))
        def timeout():
            errors.append(AssertionError("Modal action timed out"))
            if dialog.winfo_exists():
                dialog.cancel()
        pending.add(self.root.after(15,poll))
        watchdog=self.root.after(4000,timeout)
        try:
            result=dialog.show()
        finally:
            for job in (*pending,watchdog):
                self.root.after_cancel(job)
        if errors:
            raise errors[0]
        self.assertTrue(reached)
        self.assertIsNone(self.root.grab_current())
        return result

    def test_common_dialogs_inside_authenticated_shell_no_db_mutation(self):
        from app.gui.components.dialogs import MessageDialog, TextInputDialog
        from app.gui.dialog_policy import DialogKind, InputRules
        app=self.login()
        page=app.pages["home"]
        before=self.project.snapshot()
        dialog=MessageDialog(page,app.theme,DialogKind.DELETE,"테스트 삭제 확인")
        self.assertEqual(dialog.accept_button.cget("style"),"Admin.Danger.TButton")
        self.assertIs(self.drive_modal(dialog,dialog.cancel_button.invoke),False)
        dialog=TextInputDialog(page,app.theme,"테스트 UID",rules=InputRules(max_length=10))
        def input_action():
            dialog.submit()
            self.assertTrue(dialog.input.instate(["invalid"]))
            dialog.value.set("0001234567")
            dialog.submit()
        self.assertEqual(self.drive_modal(dialog,input_action),"0001234567")
        self.route(app,"system")
        self.route(app,"home")
        self.assertEqual(self.project.snapshot(),before)

    def test_database_faults_clear_stale_values_and_recover(self):
        from app.gui.styles import DANGER, SUCCESS
        app=self.login()
        home=app.pages["home"]
        before=self.project.snapshot()
        with patch("app.services.dashboard_service.get_connection",
                   side_effect=sqlite3.OperationalError("PRIVATE_DASHBOARD_FAILURE")):
            home.refresh_button.invoke()
        self.assertIsNone(home.summary)
        self.assertTrue(all(home.metric_labels[k].cget("text")=="—" for k in METRICS))
        self.assertNotIn("PRIVATE",home.status_label.cget("text"))
        self.assertTrue(home.refresh_button.instate(["!disabled"]))
        home.refresh_button.invoke()
        self.assertEqual(home.summary.total_employees,2)

        system=self.route(app,"system")
        with patch("app.services.system_status_service.get_connection",
                   side_effect=sqlite3.OperationalError("PRIVATE_DB_PATH")):
            system.refresh_button.invoke()
        self.assertEqual(system.snapshot.db_state,"ERROR")
        self.assertEqual(system.values["schema"].cget("text"),"확인 불가")
        self.assertEqual(app.status_bar.detail_label.cget("fg"),DANGER)
        self.assertNotIn("PRIVATE",system.values["error"].cget("text"))
        system.refresh_button.invoke()
        self.assertEqual(system.snapshot.db_state,"CONNECTED")
        self.assertIn("DB 연결 정상",app.status_bar.detail_label.cget("text"))

        snap=self.project.backup()
        system.refresh_button.invoke()
        self.assertEqual(system.snapshot.backup_state,"AVAILABLE")
        self.assertEqual(app.status_bar.detail_label.cget("fg"),SUCCESS)
        # Corrupt a manifest under this temporary test folder only.
        (snap.folder/"manifest.json").write_text("bad manifest",encoding="utf-8")
        system.refresh_button.invoke()
        self.assertEqual(system.snapshot.backup_state,"WARNING")
        self.assertEqual(system.values["backup_at"].cget("text"),"확인 불가")
        self.assertEqual(self.project.snapshot(),before)

    def test_navigation_error_restores_real_status_and_selection(self):
        from app.gui.pages.base import BasePage
        from app.gui.styles import DANGER
        app=self.login()
        home=app.pages["home"]
        prior=(app.status_bar.detail_label.cget("text"),app.status_bar.detail_label.cget("fg"))
        class BrokenPage(BasePage):
            def on_show(self):
                raise RuntimeError("PRIVATE_INTERNAL_DETAIL")
        app._factories["employees"]=BrokenPage
        self.assertFalse(app.show_page("employees"))
        self.root.update()
        self.assertIs(app.pages["home"],home)
        self.assertEqual(app.active_key,"home")
        self.assertEqual(app.sidebar.selected_key,"home")
        self.assertTrue(home.winfo_ismapped())
        self.assertNotIn("employees",app.pages)
        self.assertIn("화면 전환 실패",app.status_bar.detail_label.cget("text"))
        self.assertNotIn("PRIVATE",app.status_bar.detail_label.cget("text"))
        self.assertEqual(app.status_bar.detail_label.cget("fg"),DANGER)
        self.route(app,"cards")
        self.assertEqual((app.status_bar.detail_label.cget("text"),
                          app.status_bar.detail_label.cget("fg")),prior)

    def test_clock_only_ticks_and_logout_cancels_timer_then_relogin(self):
        app=self.login()
        bar=app.status_bar
        now=[FIXED_NOW]
        # Schedule real Tk ticks using a deterministic clock source.
        with patch.object(app._system_status_service,"load",wraps=app._system_status_service.load) as load:
            bar.start_clock(now=lambda:now[0])
            first=bar.clock_label.cget("text")
            first_job=bar._clock_job
            now[0]+=1
            deadline=time.monotonic()+3
            while bar.clock_label.cget("text")==first and time.monotonic()<deadline:
                self.root.update()
                time.sleep(0.01)
            self.assertNotEqual(bar.clock_label.cget("text"),first)
            self.assertNotEqual(bar._clock_job,first_job)
            load.assert_not_called()
        job=bar._clock_job
        app.logout_button.invoke()
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(app.winfo_exists())
        self.assertIsNone(bar._clock_job)
        self.assertNotIn(job,self.root.tk.call("after","info"))
        with self.assertRaises(SessionRequired):
            self.context.auth.require_session()
        again=self.login()
        self.assertIsNot(again,app)
        self.assertIsNotNone(again.status_bar._clock_job)
        self.assertEqual(again.active_key,"home")

    def test_actual_db_schema_error_fails_closed_on_refresh(self):
        app=self.login()
        page=self.route(app,"system")
        with closing(get_connection(self.project.db)) as conn:
            conn.execute("PRAGMA user_version=99")
        page.refresh_button.invoke()
        self.assertIsNone(page.snapshot)
        self.assertTrue(all(page.values[key].cget("text") == "—" for key in ("db", "schema", "backup")))
        self.assertFalse(app.winfo_ismapped())
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(app.winfo_exists())
        self.assertTrue(self.controller.login_frame.button.instate(["disabled"]))
        self.assertIsNone(app.status_bar._clock_job)


if __name__ == "__main__":
    unittest.main()
