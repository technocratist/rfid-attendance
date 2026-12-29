"""Catch a Tkinter internal callback-name collision without a display."""
import unittest
from unittest.mock import Mock

try:
    import tkinter as tk
except ImportError:
    tk = None

if tk is not None:
    from app.gui.admin_accounts_view import AdminAccountsDialog


@unittest.skipIf(tk is None, "Tkinter unavailable")
class AdminAccountsDialogRegressionTests(unittest.TestCase):
    def test_internal_wm_protocol_uses_tk_callback_registrar(self):
        # Toplevel.__init__ runs this same protocol registration when opening.
        # A business method named _register breaks it even before mapping.
        dialog = object.__new__(AdminAccountsDialog)
        dialog._w = ".accounts"
        dialog._tclCommands = None
        dialog.tk = Mock()

        self.assertIs(AdminAccountsDialog._register, tk.Misc._register)
        dialog.protocol("WM_DELETE_WINDOW", lambda: None)

        dialog.tk.createcommand.assert_called_once()
        name, callback = dialog.tk.createcommand.call_args.args
        self.assertTrue(callable(callback))
        self.assertEqual(dialog._tclCommands, [name])
        dialog.tk.call.assert_called_once_with(
            "wm", "protocol", ".accounts", "WM_DELETE_WINDOW", name)

    def test_registration_enter_dispatches_to_business_handler(self):
        dialog = object.__new__(AdminAccountsDialog)
        dialog._submit_registration = Mock()
        self.assertEqual(dialog._enter(None), "break")
        dialog._submit_registration.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
