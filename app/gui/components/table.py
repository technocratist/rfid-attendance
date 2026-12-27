"""Reusable styled table with scrollbars; no database or sorting policy."""
from dataclasses import dataclass
from tkinter import ttk

from app.gui.styles import WHITE, ROW_ALT


@dataclass(frozen=True)
class TableColumn:
    key: str
    title: str
    width: int = 140
    minwidth: int = 80
    anchor: str = "w"
    stretch: bool = True

    def __post_init__(self):
        if (not isinstance(self.key, str) or not self.key.strip()
                or self.key.startswith("#") or not isinstance(self.title, str)):
            raise ValueError("Invalid table column identifier/title")
        if (not isinstance(self.width, int) or not isinstance(self.minwidth, int)
                or self.minwidth < 1 or self.width < self.minwidth):
            raise ValueError("Invalid table column width")
        if self.anchor not in ("w", "center", "e"):
            raise ValueError("Invalid table column anchor")


def validate_columns(columns):
    columns = tuple(columns)
    if not columns or any(not isinstance(c, TableColumn) for c in columns):
        raise ValueError("At least one TableColumn is required")
    if len({c.key for c in columns}) != len(columns):
        raise ValueError("Duplicate table column identifier")
    return columns


def normalize_rows(rows, column_count):
    """Validate all rows before touching the widget, including stable text IDs."""
    prepared = []
    seen = set()
    for iid, values in rows:
        if not isinstance(iid, str) or not iid.strip() or iid in seen:
            raise ValueError("Missing or duplicate table row ID")
        if isinstance(values, (str, bytes)):
            raise ValueError("Table cells must be a sequence, not a string")
        values = tuple(values)
        if len(values) != column_count:
            raise ValueError("Table row does not match column count")
        seen.add(iid)
        prepared.append((iid, tuple("" if value is None else str(value) for value in values)))
    return prepared


class DataTable(ttk.Frame):
    """Flat table with explicit columns and stable row IDs.

    Treeview is exposed for future column sorting, row actions and bindings.
    The component never infers employee IDs or converts data to numbers.
    """
    def __init__(self, parent, columns, *, height=8, selectmode="browse"):
        self.columns = validate_columns(columns)
        super().__init__(parent, style="Admin.Surface.TFrame")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            self, columns=tuple(c.key for c in self.columns), show="headings",
            style="Admin.Treeview", height=height, selectmode=selectmode, takefocus=True,
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.vscroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview,
                                    style="Admin.Vertical.TScrollbar")
        self.hscroll = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview,
                                    style="Admin.Horizontal.TScrollbar")
        self.vscroll.grid(row=0, column=1, sticky="ns")
        self.hscroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=self.vscroll.set, xscrollcommand=self.hscroll.set)
        for col in self.columns:
            self.tree.heading(col.key, text=col.title, anchor=col.anchor)
            self.tree.column(col.key, width=col.width, minwidth=col.minwidth,
                             anchor=col.anchor, stretch=col.stretch)
        self.tree.tag_configure("admin_even", background=WHITE)
        self.tree.tag_configure("admin_odd", background=ROW_ALT)

    def set_rows(self, rows):
        """Replace rows, alternate row colors and preserve surviving selections."""
        prepared = normalize_rows(rows, len(self.columns))
        selected = set(self.tree.selection())
        focused = self.tree.focus()
        children = self.tree.get_children("")
        if children:
            self.tree.delete(*children)
        for index, (iid, values) in enumerate(prepared):
            self.tree.insert("", "end", iid=iid, values=values,
                             tags=("admin_odd" if index % 2 else "admin_even",))
        surviving = tuple(iid for iid, _ in prepared if iid in selected)
        if surviving:
            self.tree.selection_set(*surviving)
        if focused and self.tree.exists(focused):
            self.tree.focus(focused)

    def selected_ids(self):
        return self.tree.selection()
