"""Executable Tk authentication checks against isolated real SQLite databases."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock

try:
    import tkinter as tk
except ImportError:
    tk=None

from app.database.connection import get_connection
from app.models.auth import SessionRequired
from app.services.auth_service import AuthService
from test_auth_service import make_db,PASSWORD,NEW_PASSWORD,WRONG


@unittest.skipIf(tk is None,"Tkinter not installed")
@unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"),"No graphical DISPLAY available")
class AuthGuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("Cannot open Tk display: "+str(exc))
        self.addCleanup(self.close)
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"gui.db"
        make_db(self.db)
        self.auth=AuthService(self.db)
        self.auth.initialize(PASSWORD)
        from app.gui.auth_controller import AuthController
        self.controller=AuthController(self.root,self.auth,initial="employees")
        self.root.update()

    def close(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def enter(self,password):
        frame=self.controller.login_frame
        frame.username_entry.delete(0, "end")
        frame.username_entry.insert(0, "admin")
        frame.entry.insert(0,password)
        frame.button.invoke()
        self.root.update()

    def assert_login_only(self):
        self.assertIsNone(self.controller.app)
        self.assertIsNotNone(self.controller.login_frame)
        self.assertTrue(self.controller.login_frame.winfo_ismapped())
        with self.assertRaises(SessionRequired):
            self.auth.require_session()

    def test_requested_initial_page_still_requires_login(self):
        self.assert_login_only()
        self.enter(WRONG)
        self.assert_login_only()
        self.assertEqual(self.controller.login_frame.entry.get(),"")
        self.assertNotIn(WRONG,self.controller.login_frame.status.cget("text"))

    def test_valid_login_and_logout_destroys_menu(self):
        self.enter(PASSWORD)
        app=self.controller.app
        self.assertIsNotNone(app)
        self.assertEqual(app.active_key,"employees")
        self.assertIsNone(self.controller.login_frame)
        app.logout_button.invoke()
        self.root.update()
        self.assert_login_only()
        self.assertFalse(app.winfo_exists())

    def test_protected_constructor_rejects_no_session(self):
        from app.gui.application import AdminApplication
        with self.assertRaises(SessionRequired):
            AdminApplication(self.root,authorize=self.auth.require_session,on_logout=Mock(),on_change_password=Mock())
        self.assert_login_only()

    def test_password_entry_masked(self):
        self.assertNotEqual(self.controller.login_frame.entry.cget("show"),"")
        self.assert_login_only()

    def test_change_mismatch_stays_in_dialog(self):
        self.enter(PASSWORD)
        self.controller.app.password_button.invoke()
        dialog=self.controller.dialog
        for entry,value in zip(dialog.entries,(PASSWORD,NEW_PASSWORD,WRONG)):
            entry.insert(0,value)
        dialog.save_button.invoke()
        self.root.update()
        self.assertTrue(dialog.winfo_exists())
        self.assertIn("일치하지",dialog.status.cget("text"))
        self.assertIsNotNone(self.controller.app)
        self.assertEqual([entry.get() for entry in dialog.entries],["","",""])

    def test_password_change_relogin(self):
        self.enter(PASSWORD)
        self.controller.app.password_button.invoke()
        dialog=self.controller.dialog
        self.assertTrue(all(entry.cget("show") for entry in dialog.entries))
        for entry,value in zip(dialog.entries,(PASSWORD,NEW_PASSWORD,NEW_PASSWORD)):
            entry.insert(0,value)
        dialog.save_button.invoke()
        self.root.update()
        self.assert_login_only()
        self.assertIn("변경이 완료",self.controller.login_frame.status.cget("text"))
        self.enter(PASSWORD)
        self.assert_login_only()
        self.enter(NEW_PASSWORD)
        self.assertIsNotNone(self.controller.app)

    def test_navigation_revokes_disabled_admin(self):
        self.enter(PASSWORD)
        with closing(get_connection(self.db)) as conn:
            conn.execute("UPDATE admin_users SET is_active=0")
        self.controller.app.nav_buttons["audit"].invoke()
        self.root.update()
        self.assert_login_only()
        self.assertTrue(self.controller.login_frame.button.instate(["disabled"]))

    def test_uninitialized_gui_offers_signup_but_no_menu(self):
        self.controller.close()
        self.root=tk.Tk()
        empty=self.db.with_name("uninitialized.db")
        make_db(empty)
        self.auth=AuthService(empty)
        from app.gui.auth_controller import AuthController
        self.controller=AuthController(self.root,self.auth)
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.controller.login_frame)
        frame=self.controller.registration_frame
        self.assertTrue(frame.winfo_ismapped())
        self.assertEqual(set(frame.entries), {"username", "display_name", "password", "confirmation"})
        with self.assertRaises(SessionRequired):
            self.auth.require_session()


if __name__=="__main__":
    unittest.main()
