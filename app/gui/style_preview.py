"""Standalone interactive widget gallery with fabricated data, never DB/auth."""
import tkinter as tk

from app.gui.components import label, panel, button, entry, combobox, checkbutton, set_invalid
from app.gui.components.table import DataTable, TableColumn
from app.gui.layout_metrics import choose_window_bounds
from app.gui.styles import (BG, WHITE, MUTED, DANGER, SPACE_SM, SPACE_MD, SPACE_LG, SPACE_XL)
from app.gui.theme import Theme


# These rows are display-only fixtures. No actual person, card or company data.
DEMO_ROWS = tuple(
    (f"demo-{n:02d}", (f"S{n:03d}", f"예시 직원 {n:02d}", "매장 A" if n % 2 else "매장 B",
                      ("매니저" if n % 3 == 0 else "직원"), "재직" if n % 5 else "퇴직"))
    for n in range(1, 25)
)
DEMO_COLUMNS = (
    TableColumn("code", "직원 코드", 120, 100, "center"),
    TableColumn("name", "이름", 220, 140),
    TableColumn("branch", "근무지", 180, 120),
    TableColumn("role", "직책", 180, 120),
    TableColumn("status", "재직 상태", 150, 100, "center"),
)


def filter_demo_rows(rows, keyword, branch, employed_only):
    """Example UI filtering only (not an employee service)."""
    keyword = keyword.strip().casefold()
    return [(iid, values) for iid, values in rows
            if (not keyword or keyword in values[0].casefold() or keyword in values[1].casefold())
            and (branch == "전체" or values[2] == branch)
            and (not employed_only or values[4] == "재직")]


class StylePreview(tk.Frame):
    def __init__(self, root):
        super().__init__(root, bg=BG, bd=0)
        self.theme = Theme(root)
        root.title("RFID 관리자 GUI | STEP 17.4 공통 스타일 미리보기")
        self.pack(fill="both", expand=True)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.rows = list(DEMO_ROWS)
        self.keyword = tk.StringVar(master=self)
        self.branch = tk.StringVar(master=self, value="전체")
        self.employed_only = tk.BooleanVar(master=self, value=False)

        top = tk.Frame(self, bg=BG)
        top.grid(row=0, column=0, sticky="ew", padx=SPACE_XL, pady=(SPACE_LG, SPACE_MD))
        top.columnconfigure(0, weight=1)
        label(top, self.theme, "공통 컴포넌트", font="title").grid(row=0, column=0, sticky="w")
        label(top, self.theme, "샘플 전용 · 실제 DB 미접속 · 변경 사항 저장 안 함", fg=MUTED).grid(
            row=1, column=0, sticky="w", pady=(SPACE_SM, 0))
        button(top, "닫기", root.destroy, variant="secondary").grid(row=0, column=1, rowspan=2, sticky="e")

        form = panel(self)
        form.grid(row=1, column=0, sticky="ew", padx=SPACE_XL, pady=(0, SPACE_MD))
        form.columnconfigure(0, weight=2)
        form.columnconfigure(1, weight=1)
        label(form, self.theme, "직원명 / 코드", font="section", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=SPACE_LG, pady=(SPACE_MD, SPACE_SM))
        label(form, self.theme, "근무지", font="section", bg=WHITE).grid(
            row=0, column=1, sticky="w", padx=SPACE_LG, pady=(SPACE_MD, SPACE_SM))
        self.search = entry(form, self.theme, textvariable=self.keyword)
        self.search.grid(row=1, column=0, sticky="ew", padx=SPACE_LG)
        self.search.bind("<Return>", lambda event: self.apply_filter())
        self.branch_box = combobox(form, self.theme, values=("전체", "매장 A", "매장 B"),
                                   textvariable=self.branch)
        self.branch_box.grid(row=1, column=1, sticky="ew", padx=SPACE_LG)
        self.active_check = checkbutton(form, "재직 직원만 표시", variable=self.employed_only)
        self.active_check.grid(row=2, column=0, sticky="w", padx=SPACE_LG, pady=SPACE_SM)

        actions = tk.Frame(form, bg=WHITE)
        actions.grid(row=3, column=0, columnspan=2, sticky="ew", padx=SPACE_LG, pady=(0, SPACE_MD))
        self.apply_button = button(actions, "검색", self.apply_filter)
        self.apply_button.pack(side="left", padx=(0, SPACE_SM))
        button(actions, "초기화", self.reset, variant="secondary").pack(side="left", padx=(0, SPACE_SM))
        self.delete_button = button(actions, "선택 샘플 제거", self.remove_selected, variant="danger")
        self.delete_button.pack(side="left", padx=(0, SPACE_SM))
        self.delete_button.state(["disabled"])
        self.form_status = label(actions, self.theme, "", font="small", fg=MUTED, bg=WHITE)
        self.form_status.pack(side="left", fill="x", expand=True, padx=(SPACE_SM, 0))
        self.form_status.bind("<Configure>",
                              lambda event: self.form_status.configure(wraplength=max(1, event.width)))

        content = panel(self)
        content.grid(row=2, column=0, sticky="nsew", padx=SPACE_XL, pady=(0, SPACE_LG))
        content.columnconfigure(0, weight=1)
        content.rowconfigure(1, weight=1)
        title = tk.Frame(content, bg=WHITE)
        title.grid(row=0, column=0, sticky="ew", padx=SPACE_LG, pady=(SPACE_MD, SPACE_SM))
        title.columnconfigure(0, weight=1)
        label(title, self.theme, "직원 명부 · 샘플", font="card", bg=WHITE).grid(row=0, column=0, sticky="w")
        self.count_label = label(title, self.theme, "", fg=MUTED, bg=WHITE)
        self.count_label.grid(row=0, column=1, sticky="e")
        self.table = DataTable(content, DEMO_COLUMNS, height=7)
        self.table.grid(row=1, column=0, sticky="nsew", padx=SPACE_LG, pady=(0, SPACE_MD))
        self.table.tree.bind("<<TreeviewSelect>>", self._sync_selection, add="+")
        self.apply_filter()
        self.update_idletasks()
        bounds = choose_window_bounds(root.winfo_screenwidth(), root.winfo_screenheight(),
                                      requested_width=self.winfo_reqwidth(),
                                      requested_height=self.winfo_reqheight())
        root.minsize(bounds.min_width, bounds.min_height)
        root.geometry(bounds.geometry)
        self.search.focus_set()

    def _sync_selection(self, event=None):
        self.delete_button.state(["!disabled" if self.table.selected_ids() else "disabled"])

    def apply_filter(self):
        if len(self.keyword.get().strip()) > 20:
            set_invalid(self.search)
            self.form_status.configure(text="검색어는 20자 이하로 입력하세요.", fg=DANGER)
            self.search.focus_set()
            return False
        set_invalid(self.search, False)
        rows = filter_demo_rows(self.rows, self.keyword.get(), self.branch.get(), self.employed_only.get())
        self.table.set_rows(rows)
        self.count_label.configure(text=f"{len(rows)}건")
        self.form_status.configure(text="검색 완료" if rows else "검색 결과 없음", fg=MUTED)
        self._sync_selection()
        return True

    def reset(self):
        self.rows = list(DEMO_ROWS)
        self.keyword.set("")
        self.branch.set("전체")
        self.employed_only.set(False)
        self.apply_filter()
        self.search.focus_set()

    def remove_selected(self):
        # Only fabricated local preview rows; reset brings all rows back.
        selected = set(self.table.selected_ids())
        if not selected:
            return
        # Validate the active filter first; don't mutate the preview on error.
        if len(self.keyword.get().strip()) > 20:
            self.apply_filter()
            return
        self.rows = [row for row in self.rows if row[0] not in selected]
        self.apply_filter()
        self.form_status.configure(text="선택 샘플 제거 완료 · 초기화로 복원", fg=MUTED)
