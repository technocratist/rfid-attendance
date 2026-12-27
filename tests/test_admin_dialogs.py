"""Headless contracts and real Tk modal integration tests (desktop required)."""
from contextlib import redirect_stderr
import importlib.util
import io
import sys
import types
import unittest
from unittest.mock import Mock, patch

from admin_gui import main
from app.gui.dialog_policy import DialogKind, MESSAGE_SPECS, InputRules, validate_input
from app.gui.styles import DANGER


class DialogPolicyTests(unittest.TestCase):
    def test_every_kind_has_spec(self):
        self.assertEqual(set(MESSAGE_SPECS), set(DialogKind))

    def test_confirmations_default_to_cancel(self):
        for kind in (DialogKind.SAVE, DialogKind.DELETE):
            with self.subTest(kind=kind):
                spec = MESSAGE_SPECS[kind]
                self.assertTrue(spec.confirmation)
                self.assertEqual(spec.default_focus, "cancel")

    def test_delete_is_danger_not_primary(self):
        spec = MESSAGE_SPECS[DialogKind.DELETE]
        self.assertEqual((spec.variant, spec.accent, spec.action), ("danger", DANGER, "삭제"))
        self.assertEqual(MESSAGE_SPECS[DialogKind.SAVE].variant, "primary")

    def test_notices_have_only_acknowledgement(self):
        for kind in (DialogKind.INFO, DialogKind.SUCCESS, DialogKind.WARNING, DialogKind.ERROR):
            spec = MESSAGE_SPECS[kind]
            self.assertFalse(spec.confirmation)
            self.assertEqual(spec.default_focus, "accept")
            self.assertEqual(spec.action, "확인")

    def test_required_rejects_empty_or_whitespace(self):
        for value in ("", "  ", "\t"):
            self.assertFalse(validate_input(value, InputRules()).valid)

    def test_optional_empty_is_valid_and_distinct_from_cancellation(self):
        result = validate_input(" ", InputRules(required=False))
        self.assertTrue(result.valid)
        self.assertEqual(result.value, "")

    def test_strips_only_outer_whitespace_by_default(self):
        result = validate_input("  정상 근무  ", InputRules(max_length=5))
        self.assertTrue(result.valid)
        self.assertEqual(result.value, "정상 근무")

    def test_preserves_whitespace_when_requested(self):
        result = validate_input(" a ", InputRules(strip=False, max_length=3))
        self.assertTrue(result.valid)
        self.assertEqual(result.value, " a ")

    def test_rejects_whitespace_only_even_without_stripping(self):
        self.assertFalse(validate_input("  ", InputRules(required=True, strip=False)).valid)

    def test_length_boundary_and_zero_prefix(self):
        self.assertEqual(validate_input("0001", InputRules(max_length=4)).value, "0001")
        self.assertTrue(validate_input("가나다라", InputRules(max_length=4)).valid)
        self.assertFalse(validate_input("가나다라마", InputRules(max_length=4)).valid)

    def test_invalid_rule_length_rejected_early(self):
        for size in (0, -1, True, 3.2, "3"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                InputRules(max_length=size)

    def test_validator_must_be_callable(self):
        with self.assertRaises(TypeError):
            InputRules(validator="not a validator")

    def test_multiline_is_rejected_including_trailing_newline(self):
        for value in ("a\nb", "abc\n", "\rabc", "\n"):
            self.assertFalse(validate_input(value, InputRules(required=False)).valid)

    def test_custom_validator_receives_normalized_text(self):
        validator = Mock(return_value="숫자만 허용합니다.")
        result = validate_input(" a ", InputRules(validator=validator))
        self.assertFalse(result.valid)
        self.assertEqual(result.error, "숫자만 허용합니다.")
        validator.assert_called_once_with("a")

    def test_custom_validator_success(self):
        result = validate_input(" 123 ", InputRules(validator=lambda v: None if v.isdigit() else "오류"))
        self.assertTrue(result.valid)
        self.assertEqual(result.value, "123")

    def test_builtin_validation_runs_before_custom_validation(self):
        validator = Mock(return_value=None)
        self.assertFalse(validate_input("too long", InputRules(max_length=3, validator=validator)).valid)
        validator.assert_not_called()

    def test_validator_failure_is_not_approved_or_leaked(self):
        error = Mock(side_effect=RuntimeError("SECRET"))
        result = validate_input("value", InputRules(validator=error))
        self.assertFalse(result.valid)
        self.assertNotIn("SECRET", result.error)

    def test_bad_custom_validator_return_fails_closed(self):
        for returned in (True, 123, "", "   "):
            result = validate_input("value", InputRules(validator=lambda v: returned))
            self.assertFalse(result.valid)


class DialogEntryTests(unittest.TestCase):
    def test_preview_dialogs_rejects_db_and_other_modes(self):
        for tail in (["--db", "x.db"], ["--config", "c.json"], ["--branch-code", "BR"],
                     ["--page", "home"], ["--preview"], ["--preview-layout"],
                     ["--preview-styles"], ["--list-pages"]):
            with self.subTest(tail=tail), redirect_stderr(io.StringIO()), \
                 patch("app.gui.bootstrap.AdminContext.create") as context, \
                 self.assertRaises(SystemExit) as outcome:
                main(["--preview-dialogs", *tail])
            self.assertEqual(outcome.exception.code, 2)
            context.assert_not_called()

    def test_preview_dialogs_does_not_create_auth_or_db_context(self):
        root = Mock()
        root.winfo_exists.return_value = True
        tk = types.SimpleNamespace(Tk=Mock(return_value=root),
                                   TclError=type("TclError", (Exception,), {}))
        preview = Mock()
        modules = {"tkinter": tk, "app.gui.dialog_preview": types.SimpleNamespace(DialogPreview=preview),
                   "app.gui.auth_controller": None}
        with patch.dict(sys.modules, modules), \
             patch("app.gui.bootstrap.AdminSettings.from_options") as settings, \
             patch("app.gui.bootstrap.AdminContext.create") as context:
            self.assertEqual(main(["--preview-dialogs"]), 0)
        preview.assert_called_once_with(root)
        settings.assert_not_called()
        context.assert_not_called()
        root.mainloop.assert_called_once()
        root.destroy.assert_called_once()


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class DialogAPIContractTests(unittest.TestCase):
    def test_confirmation_returns_true_only_on_explicit_true(self):
        from app.gui.components import dialogs
        for func, kind in ((dialogs.confirm_save, DialogKind.SAVE),
                           (dialogs.confirm_delete, DialogKind.DELETE)):
            for returned in (True, False, None, 1, "yes"):
                with self.subTest(func=func.__name__, returned=returned), \
                     patch.object(dialogs, "MessageDialog") as constructor:
                    constructor.return_value.show.return_value = returned
                    self.assertIs(func("parent", "theme", "질문"), returned is True)
                    constructor.assert_called_once_with("parent", "theme", kind, "질문", title=None)

    def test_notice_apis_do_not_return_approval(self):
        from app.gui.components import dialogs
        for func, kind in ((dialogs.show_info, DialogKind.INFO), (dialogs.show_success, DialogKind.SUCCESS),
                           (dialogs.show_warning, DialogKind.WARNING), (dialogs.show_error, DialogKind.ERROR)):
            with self.subTest(kind=kind), patch.object(dialogs, "MessageDialog") as constructor:
                constructor.return_value.show.return_value = True
                self.assertIsNone(func("parent", "theme", "메시지", title="제목"))
                constructor.assert_called_once_with("parent", "theme", kind, "메시지", title="제목")

    def test_input_public_api_preserves_empty_string_and_none(self):
        from app.gui.components import dialogs
        for returned in (None, "", "0001"):
            with patch.object(dialogs, "TextInputDialog") as constructor:
                constructor.return_value.show.return_value = returned
                result = dialogs.ask_text("parent", "theme", "입력", required=False, max_length=4)
                self.assertIs(result, returned)
                self.assertEqual(constructor.call_args.kwargs["rules"], InputRules(required=False, max_length=4))

    def test_invalid_input_rules_do_not_create_window(self):
        from app.gui.components import dialogs
        with patch.object(dialogs, "TextInputDialog") as constructor, self.assertRaises(ValueError):
            dialogs.ask_text("parent", "theme", "입력", max_length=0)
        constructor.assert_not_called()

    def test_modal_wont_replace_global_grab(self):
        from app.gui.components.dialogs import ModalDialog
        owner = Mock()
        owner.winfo_exists.return_value = True
        owner.winfo_viewable.return_value = True
        grab = owner.grab_current.return_value
        grab.grab_status.return_value = "global"
        grab.winfo_exists.return_value = True
        dialog = Mock()
        dialog._shown = False
        dialog.result = False
        dialog.winfo_exists.return_value = True
        dialog.owner = owner
        self.assertIs(ModalDialog.show(dialog), False)
        dialog.deiconify.assert_not_called()
        dialog.grab_set.assert_not_called()
        grab.grab_set.assert_not_called()
        dialog.destroy.assert_called_once_with()

    def test_destroyed_parent_or_invisible_owner_cancels(self):
        from app.gui.components.dialogs import ModalDialog
        dialog = Mock()
        dialog._shown = False
        dialog.result = None
        dialog.winfo_exists.return_value = True
        dialog.owner.winfo_exists.return_value = True
        dialog.owner.winfo_viewable.return_value = False
        self.assertIsNone(ModalDialog.show(dialog))
        dialog.grab_set.assert_not_called()
        dialog.destroy.assert_called_once_with()

    def test_single_use_guard(self):
        from app.gui.components.dialogs import ModalDialog
        dialog = Mock(_shown=True)
        with self.assertRaises(RuntimeError):
            ModalDialog.show(dialog)

    def test_preview_cancel_changes_neither_count_nor_sample(self):
        from app.gui import dialog_preview as p
        preview = types.SimpleNamespace(theme=object(), save_count=2, sample_exists=True,
                                        memo="기존", _refresh=Mock())
        with patch.object(p, "confirm_save", return_value=False), \
             patch.object(p, "confirm_delete", return_value=False), \
             patch.object(p, "ask_text", return_value=None):
            p.DialogPreview.preview_save(preview)
            p.DialogPreview.preview_delete(preview)
            p.DialogPreview.preview_input(preview)
        self.assertEqual((preview.save_count, preview.sample_exists, preview.memo), (2, True, "기존"))

    def test_preview_approval_changes_only_memory(self):
        from app.gui import dialog_preview as p
        preview = types.SimpleNamespace(theme=object(), save_count=0, sample_exists=True,
                                        memo="", _refresh=Mock())
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected database access")), \
             patch.object(p, "confirm_save", return_value=True), \
             patch.object(p, "confirm_delete", return_value=True), \
             patch.object(p, "ask_text", return_value="테스트"):
            p.DialogPreview.preview_save(preview)
            p.DialogPreview.preview_delete(preview)
            p.DialogPreview.preview_input(preview)
        self.assertEqual((preview.save_count, preview.sample_exists, preview.memo), (1, False, "테스트"))


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class RealDialogTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.tk = tk
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.addCleanup(self.root.destroy)
        from app.gui.theme import Theme
        self.theme = Theme(self.root)
        self.root.geometry("640x480")
        self.root.update()

    def drive(self, dialog, action):
        """Wait for the local grab, then perform the action; watchdog prevents hangs."""
        reached = []
        errors = []
        scheduled = []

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
                scheduled.append(self.root.after(15, poll))

        def timeout():
            errors.append(AssertionError("Modal action timed out"))
            if dialog.winfo_exists():
                dialog.cancel()

        scheduled.append(self.root.after(15, poll))
        watchdog = self.root.after(4000, timeout)
        try:
            result = dialog.show()
        finally:
            for timer in (*scheduled, watchdog):
                self.root.after_cancel(timer)
        if errors:
            raise errors[0]
        self.assertTrue(reached, "dialog never received its modal grab")
        return result

    def test_save_confirm_and_cancel_and_grab_released(self):
        from app.gui.components.dialogs import MessageDialog
        for approve in (True, False):
            dialog = MessageDialog(self.root, self.theme, DialogKind.SAVE, "저장할까요?")
            self.assertIs(dialog._default_focus, dialog.cancel_button)
            result = self.drive(dialog, (dialog.accept_button if approve else dialog.cancel_button).invoke)
            self.assertIs(result, approve)
            self.assertIsNone(self.root.grab_current())
            self.assertFalse(dialog.winfo_exists())

    def test_delete_uses_danger_and_default_cancel(self):
        from app.gui.components.dialogs import MessageDialog
        dialog = MessageDialog(self.root, self.theme, DialogKind.DELETE, "삭제할까요?")
        self.assertEqual(dialog.accept_button.cget("style"), "Admin.Danger.TButton")
        self.assertIs(dialog._default_focus, dialog.cancel_button)
        self.assertIs(self.drive(dialog, dialog.cancel_button.invoke), False)

    def test_escape_dismisses_confirmation(self):
        from app.gui.components.dialogs import MessageDialog
        dialog = MessageDialog(self.root, self.theme, DialogKind.DELETE, "삭제할까요?")
        def escape():
            dialog.cancel_button.focus_force()
            dialog.cancel_button.event_generate("<Escape>")
        self.assertIs(self.drive(dialog, escape), False)
        self.assertIsNone(self.root.grab_current())

    def test_window_manager_close_is_cancel(self):
        from app.gui.components.dialogs import MessageDialog
        dialog = MessageDialog(self.root, self.theme, DialogKind.DELETE, "삭제할까요?")
        def wm_close():
            dialog.tk.call(dialog.protocol("WM_DELETE_WINDOW"))
        self.assertIs(self.drive(dialog, wm_close), False)

    def test_return_on_default_cancel_does_not_approve(self):
        from app.gui.components.dialogs import MessageDialog

        dialog = MessageDialog(
            self.root,
            self.theme,
            DialogKind.DELETE,
            "삭제할까요?"
        )

        def enter_cancel():
            dialog.cancel_button.focus_force()

            self.root.update_idletasks()
            self.root.update()

            self.assertIs(
                dialog.cancel_button.focus_get(),
                dialog.cancel_button
            )

            dialog.cancel_button.event_generate(
                "<KeyPress-Return>",
                when="tail"
            )

        self.assertIs(self.drive(dialog, enter_cancel), False)

    def test_notice_acknowledgement_has_no_cancel_or_approval(self):
        from app.gui.components.dialogs import MessageDialog
        for kind in (DialogKind.SUCCESS, DialogKind.ERROR, DialogKind.INFO, DialogKind.WARNING):
            dialog = MessageDialog(self.root, self.theme, kind, "안내")
            self.assertIsNone(dialog.cancel_button)
            self.assertIsNone(self.drive(dialog, dialog.accept_button.invoke))

    def test_required_input_invalid_keeps_dialog_open_then_accepts(self):
        from app.gui.components.dialogs import TextInputDialog

        dialog = TextInputDialog(
            self.root,
            self.theme,
            "입력",
            rules=InputRules(max_length=4)
        )

        def action():
            dialog.submit()

            self.assertTrue(dialog.winfo_exists())
            self.assertTrue(dialog.input.instate(["invalid"]))
            self.assertIn("입력", dialog.error.cget("text"))

            dialog.value.set("12345")
            dialog.submit()

            self.assertTrue(dialog.winfo_exists())

            dialog.value.set(" 0001 ")
            dialog.input.focus_force()

            self.root.update_idletasks()
            self.root.update()

            self.assertIs(
                dialog.input.focus_get(),
                dialog.input
            )

            dialog.input.event_generate(
                "<KeyPress-Return>",
                when="tail"
            )

        self.assertEqual(self.drive(dialog, action), "0001")

    def test_input_cancel_and_empty_optional_have_distinct_results(self):
        from app.gui.components.dialogs import TextInputDialog
        first = TextInputDialog(self.root, self.theme, "입력", initial="기존 메모")
        self.assertIsNone(self.drive(first, first.cancel_button.invoke))
        second = TextInputDialog(self.root, self.theme, "입력", rules=InputRules(required=False))
        self.assertEqual(self.drive(second, second.accept_button.invoke), "")

    def test_parent_teardown_cancels_without_leaking_grab(self):
        from app.gui.components.dialogs import MessageDialog
        parent = self.tk.Frame(self.root)
        parent.pack()
        self.root.update()
        dialog = MessageDialog(parent, self.theme, DialogKind.DELETE, "삭제")
        self.assertIs(self.drive(dialog, parent.destroy), False)
        self.assertIsNone(self.root.grab_current())

    def test_nested_local_grab_restored(self):
        from app.gui.components.dialogs import MessageDialog
        outer = MessageDialog(self.root, self.theme, DialogKind.INFO, "외부")
        def nested():
            inner = MessageDialog(outer, self.theme, DialogKind.INFO, "내부")
            self.assertIsNone(self.drive(inner, inner.accept_button.invoke))
            self.assertIs(self.root.grab_current(), outer)
            outer.accept_button.invoke()
        self.assertIsNone(self.drive(outer, nested))
        self.assertIsNone(self.root.grab_current())

    def test_long_message_is_readonly_scrollable_text(self):
        from app.gui.components.dialogs import MessageDialog
        dialog = MessageDialog(self.root, self.theme, DialogKind.ERROR, "긴 안내 내용\n" * 30)
        def action():
            self.assertEqual(dialog.message_text.cget("state"), "disabled")
            self.assertLess(dialog.message_text.yview()[1], 1)
            dialog.accept_button.invoke()
        self.assertIsNone(self.drive(dialog, action))

    def test_preview_constructs_no_real_context_and_buttons_exist(self):
        from app.gui.dialog_preview import DialogPreview
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected database access")), \
             patch("app.gui.context.AdminContext.create", side_effect=AssertionError("unexpected context")):
            preview = DialogPreview(self.root)
            self.root.update()
            self.assertEqual(preview.save_count, 0)
            self.assertTrue(preview.sample_exists)
            self.assertTrue(preview.save_button.winfo_ismapped())
            self.assertTrue(preview.input_button.winfo_ismapped())


if __name__ == "__main__":
    unittest.main()
