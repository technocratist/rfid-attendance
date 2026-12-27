"""STEP 17.1: composition, side-effect boundaries and module registration."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from admin_gui import main
from app.database.connection import DEFAULT_DB_PATH
from app.gui.context import AdminContext, AdminSettings
from app.gui.navigation import PAGE_KEYS, PAGES
from app.models.auth import AuthUnavailable, SessionRequired
from test_auth_service import make_db, PASSWORD

ROOT = Path(__file__).resolve().parents[1]


class EntryTests(unittest.TestCase):
    def test_import_has_no_tk_root_or_database_side_effect(self):
        code = """
import sqlite3, sys
from unittest.mock import patch
with patch('sqlite3.connect', side_effect=AssertionError('unexpected SQLite')):
    import admin_gui
    from app.gui.context import AdminSettings, AdminContext
    from app.gui.page_registry import build_page_factories
    assert 'tkinter' not in sys.modules
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_list_pages_never_creates_context_or_display(self):
        out = io.StringIO()
        with patch("app.gui.bootstrap.AdminContext.create") as create, \
             patch.dict(sys.modules, {"tkinter": None}), redirect_stdout(out):
            self.assertEqual(main(["--list-pages"]), 0)
        create.assert_not_called()
        self.assertEqual(out.getvalue().splitlines(), [f"{s.key}\t{s.title}" for s in PAGES])

    def test_reject_ambiguous_options_before_io(self):
        for args in (["--db", "a.db", "--config", "c.json"],
                     ["--config", "c.json", "--branch-code", "BR"],
                     ["--preview", "--db", "a.db"],
                     ["--preview", "--config", "c.json"],
                     ["--preview", "--page", "home"],
                     ["--list-pages", "--branch-code", "BR"],
                     ["--list-pages", "--preview"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), \
                 patch("app.gui.bootstrap.AdminContext.create") as create, \
                 self.assertRaises(SystemExit) as err:
                main(args)
            self.assertEqual(err.exception.code, 2)
            create.assert_not_called()

    def test_missing_tk_has_clear_error_without_io(self):
        err = io.StringIO()
        with patch.dict(sys.modules, {"tkinter": None}), \
             patch("app.gui.bootstrap.AdminContext.create") as create, redirect_stderr(err):
            self.assertEqual(main([]), 1)
        self.assertIn("Tkinter", err.getvalue())
        create.assert_not_called()

    @staticmethod
    def fake_tk():
        root = Mock()
        root.winfo_exists.return_value = True
        tk = types.SimpleNamespace(Tk=Mock(return_value=root),
                                   TclError=type("TclError", (Exception,), {}))
        return root, tk

    def test_headless_launch_does_not_touch_db(self):
        _, tk = self.fake_tk()
        tk.Tk.side_effect = tk.TclError("no display")
        with patch.dict(sys.modules, {"tkinter": tk}), redirect_stderr(io.StringIO()), \
             patch("app.gui.bootstrap.AdminContext.create") as create:
            self.assertEqual(main([]), 1)
        create.assert_not_called()

    def test_preview_never_constructs_auth_or_protected_application(self):
        root, tk = self.fake_tk()
        preview = Mock()
        modules = {"tkinter": tk, "app.gui.preview": types.SimpleNamespace(StructurePreview=preview),
                   "app.gui.auth_controller": None}
        with patch.dict(sys.modules, modules), \
             patch("app.gui.bootstrap.AdminSettings.from_options") as settings, \
             patch("app.gui.bootstrap.AdminContext.create") as create:
            self.assertEqual(main(["--preview"]), 0)
        preview.assert_called_once_with(root)
        settings.assert_not_called()
        create.assert_not_called()
        root.mainloop.assert_called_once()
        root.destroy.assert_called_once()

    def test_operational_launch_delegates_to_existing_auth_gate(self):
        root, tk = self.fake_tk()
        ctx, controller = Mock(), Mock()
        config = object()
        with patch.dict(sys.modules, {"tkinter": tk, "app.gui.auth_controller":
                                     types.SimpleNamespace(AuthController=controller)}), \
             patch("app.gui.bootstrap.AdminSettings.from_options", return_value=config) as settings, \
             patch("app.gui.bootstrap.AdminContext.create", return_value=ctx) as create:
            self.assertEqual(main(["--db", "a.db", "--branch-code", "BR", "--page", "audit"]), 0)
        settings.assert_called_once_with(db="a.db", branch_code="BR", config=None)
        create.assert_called_once_with(config)
        controller.assert_called_once_with(root, ctx.auth, initial="audit", context=ctx)
        ctx.auth.logout.assert_called_once()
        root.mainloop.assert_called_once()
        root.destroy.assert_called_once()

    def test_config_startup_failure_closes_root(self):
        root, tk = self.fake_tk()
        with patch.dict(sys.modules, {"tkinter": tk}), redirect_stderr(io.StringIO()), \
             patch("app.gui.bootstrap.AdminSettings.from_options", side_effect=ValueError("secret")):
            self.assertEqual(main(["--config", "invalid.json"]), 1)
        root.mainloop.assert_not_called()
        root.destroy.assert_called_once()


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "근태 데이터.db"

    def test_settings_resolves_paths_without_opening_database(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected connection")):
            self.assertEqual(AdminSettings.from_options().db_path, DEFAULT_DB_PATH.resolve())
            value = AdminSettings.from_options(db=self.db, branch_code="BR")
        self.assertEqual(value.db_path, self.db.resolve())
        self.assertEqual(value.branch_code, "BR")
        self.assertFalse(self.db.exists())

    def test_context_uses_existing_config_relative_to_config_file(self):
        self.db.touch()
        path = self.folder / "cli_config.json"
        path.write_text(json.dumps({"db_path": self.db.name, "branch_code": "BR",
                                    "device_code": "DEV", "mode": "HID"}), encoding="utf-8")
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected connection")):
            settings = AdminSettings.from_options(config=path)
        self.assertEqual(settings.db_path, self.db.resolve())
        self.assertEqual(settings.branch_code, "BR")
        self.assertEqual(settings.config_path, path.resolve())

    def test_context_keeps_authentication_required_and_existing_schema(self):
        make_db(self.db)
        settings = AdminSettings.from_options(db=self.db, branch_code="BR")
        before = self.db.read_bytes()
        ctx = AdminContext.create(settings)
        with self.assertRaises(SessionRequired):
            ctx.auth.require_session()
        self.assertEqual(self.db.read_bytes(), before)
        ctx.auth.initialize(PASSWORD)
        ctx.auth.login(PASSWORD)
        self.assertEqual(ctx.auth.require_session().branch_id, "b")
        ctx.auth.logout()
        with self.assertRaises(SessionRequired):
            ctx.auth.require_session()

    def test_missing_database_is_never_created(self):
        with self.assertRaises(AuthUnavailable):
            AdminContext.create(AdminSettings.from_options(db=self.db))
        self.assertFalse(self.db.exists())

    def test_direct_settings_conflict_rejected(self):
        with self.assertRaises(ValueError):
            AdminSettings.from_options(db=self.db, config=self.folder / "cli_config.json")


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter unavailable")
class RegistryTests(unittest.TestCase):
    def test_exact_route_factory_coverage_and_distinct_classes(self):
        from app.gui.page_registry import build_page_factories
        from app.gui.pages.base import BasePage
        from app.gui.pages.placeholder import PlaceholderPage
        factories = build_page_factories()
        self.assertEqual(tuple(factories), PAGE_KEYS)
        self.assertEqual(len(set(factories.values())), len(PAGE_KEYS))
        for key, factory in factories.items():
            with self.subTest(page=key):
                self.assertTrue(issubclass(factory, BasePage))
                self.assertEqual(factory.__module__, f"app.gui.pages.{key}")
                if key != "home":
                    self.assertTrue(issubclass(factory, PlaceholderPage))

    def test_palette_and_widget_imports_remain_compatible(self):
        from app.gui import styles, theme
        from app.gui import components
        self.assertEqual(styles.BG, theme.BG)
        self.assertIs(components.label, theme.label)
        self.assertIs(components.panel, theme.panel)


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter unavailable")
class RealPreviewTests(unittest.TestCase):
    def test_preview_is_static_and_does_not_open_db(self):
        import tkinter as tk
        from app.gui.preview import StructurePreview
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected SQLite")):
            preview = StructurePreview(root)
            root.update()
        self.assertTrue(preview.winfo_exists())
        self.assertIn("STEP 17.1", root.title())
        self.assertGreater(preview.winfo_width(), 100)


if __name__ == "__main__":
    unittest.main()
