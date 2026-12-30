"""Style contracts, DB-free preview entry and actual Tk widget integration."""
from contextlib import redirect_stderr
import importlib.util
import io
import sys
import types
import unittest
from unittest.mock import Mock, patch

from admin_gui import main
from app.gui import styles
from app.gui.style_catalog import register_admin_styles


class FakeStyle:
    """Match ttk's incremental style configuration semantics for headless checks."""
    def __init__(self):
        self.options = {}
        self.maps = {}

    def configure(self, name, **kwargs):
        self.options.setdefault(name, {}).update(kwargs)

    def map(self, name, **kwargs):
        self.maps.setdefault(name, {}).update(kwargs)


class StyleContractTests(unittest.TestCase):
    def setUp(self):
        self.style = FakeStyle()
        self.fonts = {key: Mock(name=key) for key, _, _ in styles.FONT_SPECS}
        self.fonts["table"].metrics.return_value = 20
        self.fonts["body"].metrics.return_value = 20
        self.fonts["weekday"].metrics.return_value = 28
        register_admin_styles(self.style, self.fonts)

    def test_font_names_are_unique_and_legacy_names_remain(self):
        self.assertEqual(len(self.fonts), len(styles.FONT_SPECS))
        self.assertTrue({"small", "body", "nav", "nav_bold", "section", "brand",
                         "title", "card", "input", "table", "table_heading"} <= set(self.fonts))

    def test_namespaced_styles_only(self):
        self.assertTrue(all(name.startswith("Admin.") for name in self.style.options))
        self.assertTrue(all(name.startswith("Admin.") for name in self.style.maps))
        self.assertTrue({"Admin.Nav.TButton", "Admin.Selected.TButton", "Admin.Tile.TButton",
                         "Admin.Primary.TButton", "Admin.Secondary.TButton", "Admin.Danger.TButton",
                         "Admin.Entry.TEntry", "Admin.Password.TEntry", "Admin.TCombobox",
                         "Admin.TCheckbutton", "Admin.Page.TCheckbutton",
                         "Admin.Treeview", "Admin.Treeview.Heading", "Admin.Vertical.TScrollbar",
                         "Admin.Horizontal.TScrollbar", "Admin.Sidebar.Vertical.TScrollbar"}
                        <= set(self.style.options))

    def test_original_button_style_metrics_are_retained(self):
        for name, padding in (("Admin.Nav.TButton", (14, 9)), ("Admin.Selected.TButton", (14, 9)),
                              ("Admin.Primary.TButton", (16, 9)), ("Admin.Secondary.TButton", (12, 9)),
                              ("Admin.Tile.TButton", (0, 4))):
            self.assertEqual(self.style.options[name]["padding"], padding)

    def test_weekday_buttons_share_larger_font_and_height(self):
        sizes = {name: size for name, size, _ in styles.FONT_SPECS}
        self.assertEqual(sizes["body"], 10)
        self.assertEqual(sizes["weekday"], 14)
        for name, color in (("Admin.WeekdayOn.TButton", styles.BLUE),
                            ("Admin.WeekdayOff.TButton", "#F1F3F6")):
            props = self.style.options[name]
            self.assertIs(props["font"], self.fonts["weekday"])
            self.assertEqual(props["padding"], (2, 16))
            self.assertEqual(props["background"], color)
            self.assertEqual(2*28 + 2*props["padding"][1] + 2,
                             (3*(2*20 + 2*9 + 2))//2)
        # Only weekday controls have changed; existing body font is retained.
        self.assertIs(self.style.options["Admin.TCheckbutton"]["font"], self.fonts["body"])
        self.fonts["body"].metrics.return_value = 30
        self.fonts["weekday"].metrics.return_value = 42
        register_admin_styles(self.style, self.fonts)
        vertical = self.style.options["Admin.WeekdayOff.TButton"]["padding"][1]
        self.assertEqual(2*42 + 2*vertical + 2, (3*(2*30 + 2*9 + 2))//2)

    def test_danger_distinct_from_primary_and_secondary(self):
        for name, color in (("Admin.Primary.TButton", styles.BLUE),
                            ("Admin.Secondary.TButton", styles.WHITE),
                            ("Admin.Danger.TButton", styles.DANGER)):
            self.assertEqual(self.style.options[name]["background"], color)

    def test_disabled_precedes_mouse_states_in_each_button(self):
        for name in ("Admin.Primary.TButton", "Admin.Secondary.TButton", "Admin.Danger.TButton",
                     "Admin.Nav.TButton", "Admin.Selected.TButton", "Admin.Tile.TButton"):
            self.assertEqual(self.style.maps[name]["background"][0], ("disabled", styles.DISABLED_BG))
            self.assertEqual(self.style.maps[name]["foreground"][0], ("disabled", styles.DISABLED_INK))

    def test_invalid_and_focus_and_disabled_field_precedence(self):
        for name in ("Admin.Entry.TEntry", "Admin.Password.TEntry", "Admin.TCombobox"):
            self.assertEqual(self.style.maps[name]["bordercolor"],
                             [("disabled", styles.BORDER), ("invalid", styles.DANGER), ("focus", styles.FOCUS)])
            self.assertEqual(self.style.maps[name]["fieldbackground"],
                             [("disabled", styles.DISABLED_BG), ("invalid", styles.DANGER_LIGHT),
                              ("readonly", styles.READONLY_BG)])

    def test_table_uses_font_based_row_height(self):
        self.fonts["table"].metrics.assert_called_with("linespace")
        self.assertEqual(self.style.options["Admin.Treeview"]["rowheight"], 32)
        self.fonts["table"].metrics.return_value = 42
        register_admin_styles(self.style, self.fonts)
        self.assertEqual(self.style.options["Admin.Treeview"]["rowheight"], 54)
        self.fonts["table"].metrics.return_value = 10
        register_admin_styles(self.style, self.fonts)
        self.assertEqual(self.style.options["Admin.Treeview"]["rowheight"], 30)

    def test_table_selected_state_overrides_base_colors(self):
        self.assertEqual(self.style.maps["Admin.Treeview"]["background"], [("selected", styles.BLUE)])
        self.assertEqual(self.style.maps["Admin.Treeview"]["foreground"], [("selected", styles.WHITE)])

    def test_checkbutton_panel_and_page_surfaces(self):
        self.assertEqual(self.style.options["Admin.TCheckbutton"]["background"], styles.WHITE)
        self.assertEqual(self.style.options["Admin.Page.TCheckbutton"]["background"], styles.BG)
        self.assertEqual(self.style.maps["Admin.TCheckbutton"]["foreground"][0],
                         ("disabled", styles.DISABLED_INK))

    def test_spacing_tokens_are_ordered(self):
        spaces = (styles.SPACE_XS, styles.SPACE_SM, styles.SPACE_MD, styles.SPACE_LG, styles.SPACE_XL)
        self.assertEqual(spaces, tuple(sorted(set(spaces))))
        self.assertGreater(spaces[0], 0)


class StyleEntryTests(unittest.TestCase):
    def test_preview_styles_rejects_db_options_and_other_modes_without_io(self):
        for tail in (["--db", "x.db"], ["--config", "config.json"], ["--branch-code", "BR"],
                     ["--page", "home"], ["--preview"], ["--preview-layout"], ["--list-pages"]):
            with self.subTest(tail=tail), redirect_stderr(io.StringIO()), \
                 patch("app.gui.bootstrap.AdminContext.create") as context, \
                 self.assertRaises(SystemExit) as outcome:
                main(["--preview-styles", *tail])
            self.assertEqual(outcome.exception.code, 2)
            context.assert_not_called()

    def test_preview_styles_no_auth_context(self):
        root = Mock()
        root.winfo_exists.return_value = True
        tk = types.SimpleNamespace(Tk=Mock(return_value=root),
                                   TclError=type("TclError", (Exception,), {}))
        preview = Mock()
        modules = {"tkinter": tk, "app.gui.style_preview": types.SimpleNamespace(StylePreview=preview),
                   "app.gui.auth_controller": None}
        with patch.dict(sys.modules, modules), \
             patch("app.gui.bootstrap.AdminSettings.from_options") as settings, \
             patch("app.gui.bootstrap.AdminContext.create") as context:
            self.assertEqual(main(["--preview-styles"]), 0)
        preview.assert_called_once_with(root)
        settings.assert_not_called()
        context.assert_not_called()
        root.mainloop.assert_called_once()
        root.destroy.assert_called_once()


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class DataTableContractTests(unittest.TestCase):
    def test_column_contract(self):
        from app.gui.components.table import TableColumn, validate_columns
        good = TableColumn("code", "직원 코드", 100, 90, "center")
        self.assertEqual(validate_columns([good]), (good,))
        for args in (("", "제목"), ("#0", "제목"), ("code", "제목", 10, 11),
                     ("code", "제목", 100, 0), ("code", "제목", 100, 80, "invalid")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                TableColumn(*args)

    def test_empty_duplicate_and_invalid_columns(self):
        from app.gui.components.table import TableColumn, validate_columns
        col = TableColumn("id", "ID")
        for cols in ([], [col, col], ["id"]):
            with self.subTest(cols=cols), self.assertRaises(ValueError):
                validate_columns(cols)

    def test_row_conversion_preserves_leading_zero_and_korean(self):
        from app.gui.components.table import normalize_rows
        self.assertEqual(normalize_rows([("0001", ["0001234", "예시 직원", 680, None])], 4),
                         [("0001", ("0001234", "예시 직원", "680", ""))])

    def test_bad_rows_fail_before_widget_is_touched(self):
        from app.gui.components.table import DataTable, TableColumn
        table = types.SimpleNamespace(columns=(TableColumn("code", "코드"),), tree=Mock())
        for rows in ([("", ["A"])], [("a", ["A"]), ("a", ["B"])],
                     [("a", [])], [("a", "A")], [(1, ["A"])]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                DataTable.set_rows(table, rows)
            self.assertEqual(table.tree.mock_calls, [])

    def test_table_replacement_preserves_selection_and_alternates_tags(self):
        from app.gui.components.table import DataTable, TableColumn
        tree = Mock()
        tree.selection.return_value = ("c", "removed")
        tree.focus.return_value = "c"
        tree.get_children.return_value = ("c", "removed")
        tree.exists.return_value = True
        table = types.SimpleNamespace(columns=(TableColumn("code", "코드"),), tree=tree)
        DataTable.set_rows(table, [("a", ["001"]), ("c", ["003"])])
        tree.delete.assert_called_once_with("c", "removed")
        self.assertEqual(tree.insert.call_args_list[0].kwargs,
                         {"iid": "a", "values": ("001",), "tags": ("admin_even",)})
        self.assertEqual(tree.insert.call_args_list[1].kwargs["tags"], ("admin_odd",))
        tree.selection_set.assert_called_once_with("c")
        self.assertEqual(tree.focus.call_args.args, ("c",))

    def test_empty_table_no_delete_on_empty_tree(self):
        from app.gui.components.table import DataTable, TableColumn
        tree = Mock()
        tree.selection.return_value = ()
        tree.focus.return_value = ""
        tree.get_children.return_value = ()
        table = types.SimpleNamespace(columns=(TableColumn("code", "코드"),), tree=tree)
        DataTable.set_rows(table, [])
        tree.delete.assert_not_called()
        tree.insert.assert_not_called()

    def test_invalid_state_helper_does_not_change_other_states(self):
        from app.gui.components import set_invalid
        widget = Mock()
        set_invalid(widget)
        widget.state.assert_called_with(["invalid"])
        set_invalid(widget, False)
        widget.state.assert_called_with(["!invalid"])

    def test_demo_filters_are_combined(self):
        from app.gui.style_preview import DEMO_ROWS, filter_demo_rows
        all_rows = filter_demo_rows(DEMO_ROWS, "", "전체", False)
        self.assertEqual(len(all_rows), 24)
        self.assertEqual(filter_demo_rows(DEMO_ROWS, "  s001 ", "전체", False)[0][0], "demo-01")
        result = filter_demo_rows(DEMO_ROWS, "", "매장 B", True)
        self.assertTrue(result)
        self.assertTrue(all(row[1][2] == "매장 B" and row[1][4] == "재직" for row in result))
        self.assertEqual(filter_demo_rows(DEMO_ROWS, "존재하지 않음", "전체", False), [])


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class RealStyleTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.addCleanup(self.root.destroy)
        from app.gui.theme import Theme
        self.theme = Theme(self.root)

    def test_buttons_and_disabled_callback(self):
        from app.gui.components import button
        action = Mock()
        buttons = [button(self.root, name, action, variant=name)
                   for name in ("primary", "secondary", "danger")]
        for control in buttons:
            control.pack()
        self.root.update()
        self.assertEqual([b.cget("style") for b in buttons],
                         ["Admin.Primary.TButton", "Admin.Secondary.TButton", "Admin.Danger.TButton"])
        buttons[0].invoke()
        buttons[2].state(["disabled"])
        buttons[2].invoke()
        action.assert_called_once_with()
        self.assertEqual(self.theme.style.lookup("Admin.Danger.TButton", "background", ("disabled", "active")),
                         styles.DISABLED_BG)

    def test_weekday_button_native_height_and_alignment(self):
        from tkinter import ttk
        style = self.theme.style
        reference = "Test.LegacyWeekday.TButton"
        style.configure(reference, **style.configure("Admin.WeekdayOff.TButton"))
        style.configure(reference, font=self.theme.fonts["body"], padding=(2, 9))
        old = ttk.Button(self.root, text="월\n□", width=3, style=reference)
        off = ttk.Button(self.root, text="월\n□", width=3, style="Admin.WeekdayOff.TButton")
        on = ttk.Button(self.root, text="화\n✓", width=3, style="Admin.WeekdayOn.TButton")
        old.grid(row=0, column=0)
        off.grid(row=1, column=0, sticky="nsew")
        on.grid(row=1, column=1, sticky="nsew")
        self.root.update_idletasks()
        ratio = off.winfo_reqheight() / old.winfo_reqheight()
        # Native theme borders and glyph fallback can differ by platform.
        self.assertGreaterEqual(ratio, 1.30)
        self.assertLessEqual(ratio, 1.70)
        self.assertEqual(off.winfo_height(), on.winfo_height())

    def test_inputs_and_password(self):
        from app.gui.components import entry, combobox, set_invalid
        text = entry(self.root, self.theme)
        secret = entry(self.root, self.theme, password=True)
        select = combobox(self.root, self.theme, values=("A", "B"))
        for control in (text, secret, select):
            control.pack()
        self.root.update()
        text.insert(0, "000123")
        self.assertEqual(text.get(), "000123")
        self.assertEqual(secret.cget("style"), "Admin.Password.TEntry")
        self.assertEqual(secret.cget("show"), "•")
        select.current(1)
        self.assertEqual(select.get(), "B")
        self.assertTrue(select.instate(["readonly"]))
        set_invalid(select, True)
        self.assertTrue(select.instate(["invalid", "readonly"]))
        set_invalid(select, False)
        self.assertTrue(select.instate(["!invalid", "readonly"]))
        self.assertEqual(self.theme.style.lookup("Admin.Entry.TEntry", "bordercolor", ("invalid", "focus")),
                         styles.DANGER)

    def test_checkbox_variable_binding(self):
        import tkinter as tk
        from app.gui.components import checkbutton
        var = tk.BooleanVar(master=self.root, value=False)
        control = checkbutton(self.root, "활성", variable=var)
        control.pack()
        control.invoke()
        self.assertTrue(var.get())
        control.state(["disabled"])
        control.invoke()
        self.assertTrue(var.get())

    def test_table_scrollbars_row_tags_and_selection(self):
        from app.gui.components.table import DataTable, TableColumn
        table = DataTable(self.root, [TableColumn("code", "직원 코드", 300, 300),
                                     TableColumn("name", "이름", 300, 300)], height=4)
        table.pack(fill="both", expand=True)
        self.root.geometry("420x260")
        table.set_rows([(str(i), (f"{i:04d}", f"예시 직원 {i}")) for i in range(1, 31)])
        self.root.update()
        self.assertEqual(len(table.tree.get_children()), 30)
        self.assertEqual(str(table.tree.set("1", "code")), "0001")
        self.assertIn("admin_even", table.tree.item("1", "tags"))
        self.assertIn("admin_odd", table.tree.item("2", "tags"))
        self.assertLess(table.tree.xview()[1], 1)
        self.assertLess(table.tree.yview()[1], 1)
        table.tree.selection_set("2")
        table.set_rows([("2", ("0002", "예시 직원"))])
        self.assertEqual(table.selected_ids(), ("2",))
        with self.assertRaises(ValueError):
            table.set_rows([("x", ("wrong",))])
        self.assertEqual(table.tree.get_children(), ("2",))
        table.set_rows([])
        self.assertEqual(table.tree.get_children(), ())

    def test_preview_filters_reset_and_removes_only_samples(self):
        from app.gui.style_preview import StylePreview
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected DB access")), \
             patch("app.gui.context.AdminContext.create", side_effect=AssertionError("unexpected context")):
            preview = StylePreview(self.root)
            self.root.update()
            self.assertEqual(len(preview.table.tree.get_children()), 24)
            self.assertTrue(preview.delete_button.instate(["disabled"]))
            preview.keyword.set("X" * 21)
            self.assertFalse(preview.apply_filter())
            self.assertTrue(preview.search.instate(["invalid"]))
            self.assertEqual(len(preview.table.tree.get_children()), 24)
            preview.keyword.set("S001")
            self.assertTrue(preview.apply_filter())
            self.assertTrue(preview.search.instate(["!invalid"]))
            self.assertEqual(preview.table.tree.get_children(), ("demo-01",))
            preview.table.tree.selection_set("demo-01")
            self.root.update()
            self.assertTrue(preview.delete_button.instate(["!disabled"]))
            preview.delete_button.invoke()
            self.assertEqual(preview.table.tree.get_children(), ())
            preview.reset()
            self.assertEqual(len(preview.table.tree.get_children()), 24)


if __name__ == "__main__":
    unittest.main()
