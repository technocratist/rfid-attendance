"""STEP 17.7: real isolated SQLite/backup tests and status GUI contracts."""
from contextlib import closing, redirect_stderr
from datetime import datetime, timezone
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from admin_gui import main
from app.database.connection import get_connection
from app.gui.context import AdminSettings
from app.gui.system_status_view import clock_text, schema_text, backup_time, footer_display, sample_status
from app.services.backup_service import backup_root, create_snapshot
from app.services.system_status_service import SystemStatusService

ROOT = Path(__file__).resolve().parents[1]
NOW = int(datetime(2026, 12, 27, 15, tzinfo=timezone.utc).timestamp())


class StatusDatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "isolated.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
        self.backups = self.folder / "external-backups"
        self.service = SystemStatusService(self.db, self.backups, now=lambda: NOW)

    def test_readonly_real_probe_no_backup_creation_or_schema_change(self):
        before = self.db.read_bytes()
        with patch("app.services.system_status_service.get_connection", wraps=get_connection) as connect:
            status = self.service.load()
        connect.assert_called_once_with(self.db, read_only=True)
        self.assertEqual((status.db_state, status.schema_version, status.backup_state),
                         ("CONNECTED", 1, "NONE"))
        self.assertEqual(status.checked_at, NOW)
        self.assertIsNone(status.db_error)
        self.assertFalse(self.backups.exists())
        self.assertEqual(self.db.read_bytes(), before)

    def test_version_mismatch_not_normal(self):
        with closing(get_connection(self.db)) as conn:
            conn.execute("PRAGMA user_version=99")
        status = self.service.load()
        self.assertEqual(status.db_state, "SCHEMA_MISMATCH")
        self.assertEqual(status.schema_version, 99)
        self.assertIn("불일치", status.db_error)
        self.assertIn("v99", schema_text(status))

    def test_missing_db_never_created(self):
        db = self.folder/"missing.db"
        status = SystemStatusService(db).load()
        self.assertEqual(status.db_state, "ERROR")
        self.assertIsNone(status.schema_version)
        self.assertFalse(db.exists())
        self.assertFalse((db.parent/"backups").exists())

    def test_corruption_not_marked_connected(self):
        db = self.folder/"broken.db"
        db.write_bytes(b"not a sqlite database" * 100)
        status = SystemStatusService(db).load()
        self.assertEqual(status.db_state, "ERROR")
        self.assertIsNone(status.schema_version)

    def test_db_error_is_sanitized_and_backup_independent(self):
        with patch("app.services.system_status_service.get_connection",
                   side_effect=sqlite3.OperationalError("PRIVATE_DB_PATH")):
            status = self.service.load()
        self.assertEqual(status.db_state, "ERROR")
        self.assertEqual(status.backup_state, "NONE")
        self.assertNotIn("PRIVATE_DB_PATH", str(status))

    def test_actual_completed_snapshots_latest_and_readonly(self):
        first = create_snapshot(self.db, self.backups).snapshot
        second = create_snapshot(self.db, self.backups).snapshot
        self.assertNotEqual(first.folder, second.folder)
        root = backup_root(self.db, self.backups)
        before = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
        with patch("app.services.backup_service.verify_snapshot", side_effect=AssertionError("full verification")):
            status = self.service.load()
        self.assertEqual(status.backup_state, "AVAILABLE")
        self.assertEqual(status.last_backup_at, datetime.fromisoformat(second.created_at))
        self.assertEqual(sorted(str(p.relative_to(root)) for p in root.rglob("*")), before)
        self.assertEqual(status.suspicious_backups, 0)

    def test_partial_staging_ignored(self):
        folder = backup_root(self.db, self.backups)/".incomplete-dead"
        folder.mkdir(parents=True)
        (folder/"manifest.json").write_text("invalid",encoding="utf-8")
        self.assertEqual(self.service.load().backup_state, "NONE")
        self.assertTrue(folder.exists())

    def test_bad_manifest_warning_keeps_valid_snapshot(self):
        first = create_snapshot(self.db, self.backups).snapshot
        second = create_snapshot(self.db, self.backups).snapshot
        (second.folder/"manifest.json").write_text("invalid",encoding="utf-8")
        status = self.service.load()
        self.assertEqual(status.backup_state, "WARNING")
        self.assertEqual(status.suspicious_backups, 1)
        self.assertEqual(status.last_backup_at, datetime.fromisoformat(first.created_at))
        self.assertIn("1개", status.backup_error)

    def test_warning_only_is_not_success(self):
        item = create_snapshot(self.db, self.backups).snapshot
        (item.folder/"manifest.json").unlink()
        status = self.service.load()
        self.assertEqual(status.backup_state, "WARNING")
        self.assertIsNone(status.last_backup_at)
        self.assertEqual(backup_time(status), "확인 불가")

    def test_different_db_backup_never_used(self):
        create_snapshot(self.db, self.backups)
        other = self.folder/"other.db"
        self.assertEqual(SystemStatusService(other, self.backups).load().backup_state, "NONE")

    def test_default_backup_path_matches_existing_service(self):
        snap = create_snapshot(self.db).snapshot
        status = SystemStatusService(self.db).load()
        self.assertEqual(status.backup_state, "AVAILABLE")
        self.assertEqual(status.last_backup_at, datetime.fromisoformat(snap.created_at))

    def test_backup_io_error_preserves_db_status_no_secret(self):
        with patch("app.services.system_status_service.list_snapshots",
                   side_effect=PermissionError("PRIVATE_BACKUP_PATH")):
            status = self.service.load()
        self.assertEqual(status.db_state, "CONNECTED")
        self.assertEqual(status.backup_state, "ERROR")
        self.assertIsNone(status.last_backup_at)
        self.assertNotIn("PRIVATE_BACKUP_PATH",str(status))

    def test_invalid_backup_directory_reports_error(self):
        root = backup_root(self.db, self.backups)
        root.parent.mkdir(parents=True)
        root.write_text("not directory",encoding="utf-8")
        self.assertEqual(self.service.load().backup_state, "ERROR")

    def test_config_external_backup_path_resolved(self):
        config = self.folder/"cli_config.json"
        config.write_text(json.dumps({"db_path": self.db.name, "branch_code": "BR",
                                      "device_code": "DEV", "mode":"HID",
                                      "backup_dir": "external-backups"}), encoding="utf-8")
        settings = AdminSettings.from_options(config=config)
        self.assertEqual(settings.db_path, self.db.resolve())
        self.assertEqual(settings.backup_dir, self.backups.resolve())
        self.assertFalse(self.backups.exists())


class StatusPresentationTests(unittest.TestCase):
    def test_kst_day_transition(self):
        self.assertEqual(clock_text(NOW-1), "2026-12-27 23:59:59 KST")
        self.assertEqual(clock_text(NOW), "2026-12-28 00:00:00 KST")

    def test_unknown_schema_and_backup_differ_from_zero(self):
        from app.services.system_status_service import SystemStatus
        status = SystemStatus(NOW, "ERROR", None, "ERROR")
        self.assertEqual(schema_text(status), "확인 불가")
        self.assertEqual(backup_time(status), "확인 불가")
        self.assertIn("오류", footer_display(status)[0])

    def test_preview_sample_no_io(self):
        with patch("sqlite3.connect",side_effect=AssertionError("DB access")), \
             patch("app.services.system_status_service.list_snapshots",side_effect=AssertionError("backup access")):
            status = sample_status()
        self.assertEqual(status.db_state, "CONNECTED")
        self.assertEqual(status.backup_state, "AVAILABLE")
        self.assertIn("KST",backup_time(status))

    def test_preview_conflicts_rejected_before_io(self):
        for tail in (["--db","x.db"],["--config","x.json"],["--page","system"],
                     ["--branch-code","BR"],["--preview-dashboard"],["--list-pages"]):
            with self.subTest(tail=tail), redirect_stderr(io.StringIO()), \
                 patch("app.gui.bootstrap.AdminContext.create") as context, \
                 self.assertRaises(SystemExit):
                main(["--preview-system",*tail])
            context.assert_not_called()

    def test_preview_entry_does_not_construct_context(self):
        root=Mock()
        root.winfo_exists.return_value=True
        tk=types.SimpleNamespace(Tk=Mock(return_value=root), TclError=type("TclError",(Exception,),{}))
        preview=Mock()
        with patch.dict(sys.modules,{"tkinter":tk, "app.gui.layout_preview":types.SimpleNamespace(LayoutPreview=preview)}), \
             patch("app.gui.bootstrap.AdminContext.create") as context:
            self.assertEqual(main(["--preview-system"]),0)
        context.assert_not_called()
        preview.assert_called_once_with(root,system=True)


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class StatusGuiContractTests(unittest.TestCase):
    def test_tick_updates_clock_only_and_schedules_one_callback(self):
        from app.gui.components.status_bar import StatusBar
        bar = Mock(_clock_now=lambda: NOW)
        StatusBar._tick(bar)
        bar.clock_label.configure.assert_called_once_with(text="2026-12-28 00:00:00 KST")
        bar.after.assert_called_once_with(1000,bar._tick)
        self.assertEqual(bar._clock_job,bar.after.return_value)
        StatusBar.stop_clock(bar)
        bar.after_cancel.assert_called_once_with(bar.after.return_value)
        self.assertIsNone(bar._clock_job)
        StatusBar.stop_clock(bar)
        bar.after_cancel.assert_called_once()

    def test_refresh_renders_error_snapshot_without_stale_values(self):
        from app.gui.pages.system import SystemPage
        from app.services.system_status_service import SystemStatus
        a = sample_status()
        b = SystemStatus(NOW, "ERROR", None, "ERROR", db_error="DB 조회 실패", backup_error="백업 조회 실패")
        page = Mock(status_loader=Mock(side_effect=[a,b]))
        self.assertTrue(SystemPage.refresh(page))
        self.assertTrue(SystemPage.refresh(page))
        self.assertIs(page._render.call_args.args[0],b)
        page.refresh_button.state.assert_called_with(["!disabled"])

    def test_contextless_refresh_no_access(self):
        from app.gui.pages.system import SystemPage
        page = Mock(status_loader=None)
        self.assertFalse(SystemPage.refresh(page))
        page._render.assert_not_called()

    def test_footer_refresh_does_not_overwrite_navigation_error(self):
        from app.gui.application import AdminApplication
        status = sample_status()
        app = Mock(_system_status_service=Mock(), _navigation_error_detail=("old","red"))
        app._system_status_service.load.return_value=status
        app._load_protected.side_effect=lambda loader: loader()
        self.assertIs(AdminApplication.refresh_system_status(app),status)
        self.assertEqual(app._navigation_error_detail,footer_display(status))
        app.status_bar.detail_label.configure.assert_not_called()


@unittest.skipIf(importlib.util.find_spec("tkinter") is None,"Tkinter not installed")
class RealStatusGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        self.addCleanup(self.root.destroy)

    def test_system_preview_refresh_and_timer_cleanup(self):
        from app.gui.layout_preview import LayoutPreview
        with patch("sqlite3.connect",side_effect=AssertionError("DB access")):
            preview = LayoutPreview(self.root,system=True)
            self.root.update()
            page = preview.navigator.pages["system"]
            self.assertIn("샘플 데이터",page.note.cget("text"))
            self.assertIn("KST",preview.layout.status_bar.clock_label.cget("text"))
            self.assertIn("DB 미접속",preview.layout.status_bar.detail_label.cget("text"))
            page.refresh_button.invoke()
            self.assertIn("완료 백업",page.values["backup"].cget("text"))
            bar = preview.layout.status_bar
            job = bar._clock_job
            preview.destroy()
            self.assertIsNone(bar._clock_job)
            self.assertNotIn(job,self.root.tk.call("after","info"))

    def test_authenticated_initial_entry_and_refresh(self):
        from app.gui.application import AdminApplication
        from app.services.system_status_service import SystemStatus
        from app.models.auth import AdminSession
        ctx = types.SimpleNamespace(auth=Mock(),settings=AdminSettings(Path("unused.db")))
        ctx.auth.require_session.return_value = AdminSession("admin-fixture", "Test", "main", "admin")
        status = sample_status()
        broken = SystemStatus(NOW,"ERROR",None,"ERROR", db_error="DB 조회 실패",backup_error="백업 조회 실패")
        with patch("app.services.system_status_service.SystemStatusService") as service:
            service.return_value.load.side_effect=[status,broken,status]
            app = AdminApplication(self.root,authorize=ctx.auth.require_session,on_logout=Mock(),
                                   on_change_password=Mock(),context=ctx,initial="system")
            self.assertEqual(service.return_value.load.call_count,1)
            page = app.pages["system"]
            self.assertNotIn("샘플 데이터",page.note.cget("text"))
            page.refresh_button.invoke()
            self.assertIn("연결 오류",page.values["db"].cget("text"))
            self.assertIn("연결 오류",app.status_bar.detail_label.cget("text"))
            self.assertEqual(page.values["backup_at"].cget("text"),"확인 불가")
            app.show_page("employees")
            app.show_page("system")
            self.assertEqual(service.return_value.load.call_count,3)
            self.assertEqual(page.values["db"].cget("text"),"연결 정상")
            app.destroy()


if __name__ == "__main__":
    unittest.main()
