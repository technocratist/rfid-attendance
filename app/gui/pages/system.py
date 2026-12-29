"""STEP 17.7: read-only operational status. Management actions remain STEP 26."""
from app.gui.components import button, label, panel
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import WHITE, MUTED, DANGER, NOTE_INK, SPACE_SM, SPACE_MD, SPACE_LG
from app.gui.system_status_view import db_display, schema_text, backup_display, backup_time, clock_text
from app.models.auth import AuthError


class SystemPage(PlaceholderPage):
    def __init__(self, parent, theme, spec, navigate, *, status_loader=None, preview=False):
        self.status_loader = status_loader
        self.preview = preview
        self.snapshot = None
        if status_loader is None:
            # Keep the context-free structure view; never open the default DB.
            super().__init__(parent, theme, spec, navigate)
            return
        BasePage.__init__(self, parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)
        card = panel(self)
        card.grid(row=0, column=0, sticky="ew")
        card.columnconfigure(1, weight=1)
        label(card, theme, "시스템 상태", font="card", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=SPACE_LG, pady=SPACE_MD)
        self.refresh_button = button(card, "새로고침", self.refresh, variant="secondary")
        self.refresh_button.grid(row=0, column=1, sticky="e", padx=SPACE_LG, pady=SPACE_MD)
        self.values = {}
        for row, (key, title) in enumerate((
            ("db", "SQLite 연결"), ("schema", "DB 스키마"),
            ("backup", "최근 백업 상태"), ("backup_at", "최근 완료 백업"), ("checked", "최근 점검 시각"),
            ("error", "점검 오류"),
        ), start=1):
            label(card, theme, title, font="section", bg=WHITE).grid(
                row=row, column=0, sticky="nw", padx=SPACE_LG, pady=SPACE_SM)
            value = label(card, theme, "—", bg=WHITE)
            value.grid(row=row, column=1, sticky="ew", padx=SPACE_LG, pady=SPACE_SM)
            value.bind("<Configure>", lambda e, w=value: w.configure(wraplength=max(1, e.width-2)))
            self.values[key] = value
        self.note = label(card, theme,
                          ("미리보기 · 샘플 데이터 · 실제 DB 미접속\n" if preview else "") +
                          "하단 KST는 로컬 시스템 시각입니다.\n"
                          "백업은 완료 파일의 메타데이터만 확인합니다. 최근 시도 결과는 attendance.log / error.log에서 확인하세요.",
                          fg=NOTE_INK if preview else MUTED, font="small", bg=WHITE)
        self.note.grid(row=7, column=0, columnspan=2, sticky="ew", padx=SPACE_LG, pady=SPACE_MD)
        self.note.bind("<Configure>", lambda e: self.note.configure(wraplength=max(1, e.width-2)))
        self.home_button = button(self, "홈으로 이동", lambda: navigate("home"), variant="secondary")
        self.home_button.grid(row=1, column=0, sticky="w", pady=SPACE_MD)

    def _render(self, status):
        self.snapshot = status
        db, db_color = db_display(status)
        backup, backup_color = backup_display(status)
        self.values["db"].configure(text=db, fg=db_color)
        self.values["schema"].configure(text=schema_text(status), fg=db_color)
        self.values["backup"].configure(text=backup, fg=backup_color)
        self.values["backup_at"].configure(text=backup_time(status))
        self.values["checked"].configure(text=clock_text(status.checked_at))
        errors = [error for error in (status.db_error, status.backup_error) if error]
        self.values["error"].configure(text=" / ".join(errors) if errors else "점검 오류 없음",
                                       fg=DANGER if "ERROR" in (status.db_state, status.backup_state)
                                       else NOTE_INK if errors else MUTED)

    def refresh(self):
        if self.status_loader is None:
            return False
        self.refresh_button.state(["disabled"])
        try:
            self._render(self.status_loader())
        except AuthError:
            self.snapshot = None
            for value in self.values.values():
                value.configure(text="—", fg=MUTED)
            self.values["error"].configure(text="관리자 인증 확인 실패 · 다시 로그인하세요.", fg=DANGER)
            return False
        finally:
            self.refresh_button.state(["!disabled"])
        return True

    def on_show(self):
        self.refresh()
