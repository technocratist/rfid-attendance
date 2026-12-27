"""Headless navigation tests (no Tk root, no business database)."""
import os
import subprocess
import sys
import unittest

from admin_gui import main
from app.gui.navigation import NavigationModel, PAGES, PAGE_KEYS


class NavigationTests(unittest.TestCase):
    def test_default_home(self):
        nav = NavigationModel()
        self.assertEqual(nav.current.key, "home")

    def test_all_unique_routes(self):
        self.assertEqual(len(PAGE_KEYS), 10)
        self.assertEqual(len(set(PAGE_KEYS)), len(PAGES))

    def test_switch_every_route(self):
        nav = NavigationModel()
        for key in PAGE_KEYS[1:]:
            self.assertTrue(nav.select(key))
            self.assertEqual(nav.current.key, key)
        self.assertTrue(nav.select("home"))

    def test_same_route_is_noop(self):
        self.assertFalse(NavigationModel().select("home"))

    def test_unknown_does_not_change_current(self):
        nav = NavigationModel(initial="audit")
        with self.assertRaises(KeyError):
            nav.select("missing")
        self.assertEqual(nav.current.key, "audit")

    def test_invalid_initial(self):
        with self.assertRaises(KeyError):
            NavigationModel(initial="missing")

    def test_duplicate_registry_rejected(self):
        with self.assertRaises(ValueError):
            NavigationModel(pages=(PAGES[0], PAGES[0]))

    def test_resolve_does_not_change_current(self):
        nav = NavigationModel()
        result = nav.resolve("employees")
        self.assertEqual(result.title, "직원 관리")
        self.assertEqual(nav.current.key, "home")

    def test_gui_help_headless(self):
        # A Windows child writing to a pipe may use CP949 instead of UTF-8.
        # Capture bytes: subprocess reader threads must not decode arbitrary
        # locale-dependent output. Exercise both encodings on every platform.
        for encoding in ("utf-8", "cp949"):
            with self.subTest(encoding=encoding):
                env = {**os.environ, "PYTHONIOENCODING": encoding}
                result = subprocess.run([sys.executable, "admin_gui.py", "--help"],
                                        capture_output=True, env=env, timeout=10)
                self.assertEqual(result.returncode, 0,
                                 result.stderr.decode(encoding, errors="replace"))
                self.assertIn(b"employees", result.stdout)
                self.assertIn("관리자 GUI".encode(encoding), result.stdout)

    def test_invalid_cli_page_rejected_before_gui(self):
        with self.assertRaises(SystemExit) as error:
            main(["--page", "missing"])
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
