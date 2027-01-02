"""Compact home dashboard. Real data only through the authenticated loader."""
import tkinter as tk

from app.gui.components import button, label, panel
from app.gui.dashboard_view import METRICS, metric_text, metric_detail
from app.gui.navigation import PAGES
from app.gui.pages.base import BasePage
from app.gui.styles import BG, WHITE, MUTED, NOTE_INK, DANGER, SPACE_SM, SPACE_MD
from app.models.auth import AuthError
from app.services.dashboard_service import DashboardUnavailable


class HomePage(BasePage):
    def __init__(self, parent, theme, spec, navigate, *, summary_loader=None, alert_loader=None, preview=False, show_audit=True):
        super().__init__(parent, theme, spec, navigate)
        self.summary_loader = summary_loader
        self.alert_loader=alert_loader
        self.alert_timer=None
        self.preview = preview
        self.summary = None
        self.columnconfigure(0, weight=1)

        top = tk.Frame(self, bg=BG)
        top.grid(row=0, column=0, sticky="ew", pady=(0, SPACE_MD))
        top.columnconfigure(0, weight=1)
        self.branch_label = label(top, theme, "오늘의 근태 현황", font="card")
        self.branch_label.grid(row=0, column=0, sticky="ew")
        self.branch_label.bind("<Configure>",
                               lambda e: self.branch_label.configure(wraplength=max(1, e.width)))
        self.status_label = label(top, theme, "", font="small", fg=MUTED)
        self.status_label.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(SPACE_SM, 0))
        self.status_label.bind("<Configure>",
                               lambda e: self.status_label.configure(wraplength=max(1, e.width)))
        self.refresh_button = button(top, "새로고침", self.refresh, variant="secondary")
        self.refresh_button.grid(row=0, column=1, sticky="e")

        self.alert_text=label(top,theme,"",font="small",fg=NOTE_INK)
        if alert_loader:
            self.alert_text.grid(row=2,column=0,columnspan=2,sticky="ew")
            self.alert_text.bind("<Button-1>",lambda _:navigate("attendance_review"))
        cards = tk.Frame(self, bg=BG)
        cards.grid(row=1, column=0, sticky="ew", pady=(0, SPACE_MD))
        for col in range(3):
            cards.columnconfigure(col, weight=1, uniform="summary")
        self.metric_labels = {}
        self.detail_labels = {}
        for index, spec in enumerate(METRICS):
            tile = panel(cards)
            col, row = index % 3, index // 3
            tile.grid(row=row, column=col, columnspan=2 if index == 4 else 1,
                      sticky="nsew", padx=(0 if col == 0 else SPACE_SM, 0),
                      pady=(0 if row == 0 else SPACE_SM, 0))
            tile.columnconfigure(0, weight=1)
            label(tile, theme, spec.title, font="section", bg=WHITE).grid(
                row=0, column=0, sticky="w", padx=SPACE_MD, pady=(SPACE_SM, 0))
            value = label(tile, theme, "—", font="title", fg=spec.color, bg=WHITE)
            value.grid(row=1, column=0, sticky="w", padx=SPACE_MD, pady=(0, 0))
            detail = label(tile, theme, spec.description, font="small", fg=MUTED, bg=WHITE)
            detail.grid(row=2, column=0, sticky="ew", padx=SPACE_MD, pady=(0, SPACE_SM))
            detail.bind("<Configure>", lambda e, w=detail: w.configure(wraplength=max(1, e.width)))
            self.metric_labels[spec.key] = value
            self.detail_labels[spec.key] = detail

        label(self, theme, "자주 사용하는 화면", font="section").grid(
            row=2, column=0, sticky="w", pady=(0, SPACE_SM))
        quick = tk.Frame(self, bg=BG)
        quick.grid(row=3, column=0, sticky="ew")
        for col in range(3):
            quick.columnconfigure(col, weight=1, uniform="shortcut")
        self.shortcuts = {}
        specs = {page.key: page for page in PAGES}
        shortcuts = ("employees", "cards", "attendance", "attendance_review")
        if show_audit:
            shortcuts += ("audit",)
        for index, key in enumerate(shortcuts):
            shortcut = button(quick, specs[key].title, lambda route=key: navigate(route), variant="secondary")
            shortcut.grid(row=index//3, column=index%3, sticky="ew",
                          padx=(0 if index%3 == 0 else SPACE_SM, 0), pady=(0, SPACE_SM))
            self.shortcuts[key] = shortcut
        self._render(None, "요약 조회 대기" if summary_loader else "요약 조회 미연동")
        if summary_loader is None:
            self.refresh_button.state(["disabled"])

    def _render(self, summary, message, *, error=False):
        self.summary = summary
        self.branch_label.configure(text=(f"오늘의 근태 현황 · {summary.branch_name} ({summary.branch_code})"
                                          if summary else "오늘의 근태 현황"))
        # Include persistent sample marker even if the sample loader fails.
        prefix = "미리보기 · 샘플 데이터 · DB 미접속 | " if self.preview else ""
        self.status_label.configure(text=prefix + message, fg=DANGER if error else (NOTE_INK if self.preview else MUTED))
        for spec in METRICS:
            self.metric_labels[spec.key].configure(text=metric_text(summary, spec))
            self.detail_labels[spec.key].configure(text=metric_detail(summary, spec))

    def refresh(self):
        if self.summary_loader is None:
            return False
        # No nested Tk event loop; one short-lived synchronous snapshot per request.
        # Failed refresh clears the old values rather than showing false zero/stale counts.
        self.refresh_button.state(["disabled"])
        try:
            summary = self.summary_loader()
        except AuthError:
            self._render(None, "관리자 인증 확인 실패 · 다시 로그인하세요.", error=True)
            return False
        except DashboardUnavailable as exc:
            self._render(None, str(exc), error=True)
            return False
        finally:
            self.refresh_button.state(["!disabled"])
        self._render(summary, f"기준 {summary.date} | 조회 {summary.updated_label}")
        return True

    def poll_alerts(self):
        from app.gui.pages.attendance_alerts import headline
        from app.services.attendance_correction_service import CorrectionError
        self.alert_timer=None
        try:
            self.alert_text.configure(text=headline(self.alert_loader()))
        except AuthError:
            return
        except (CorrectionError,ValueError,TypeError):
            self.alert_text.configure(text="근태 알림 조회 불가 · v11~v12 DB 및 설정 확인")
        self.alert_timer=self.after(10000,self.poll_alerts)

    def on_show(self):
        self.refresh()
        if self.alert_loader and self.alert_timer is None and self.winfo_exists():
            self.poll_alerts()

    def on_hide(self):
        if self.alert_timer:
            self.after_cancel(self.alert_timer)
            self.alert_timer=None
        self.alert_text.configure(text="")

    on_close=on_hide
