"""Independent interactive preview of shared dialogs with memory-only state."""
import tkinter as tk

from app.gui.components import button, label, panel
from app.gui.components.dialogs import (
    confirm_save, confirm_delete, show_info, show_success, show_warning, show_error, ask_text,
)
from app.gui.layout_metrics import choose_window_bounds
from app.gui.styles import BG, WHITE, MUTED, SPACE_SM, SPACE_MD, SPACE_LG, SPACE_XL
from app.gui.theme import Theme


class DialogPreview(tk.Frame):
    def __init__(self, root):
        super().__init__(root, bg=BG, bd=0)
        self.theme = Theme(root)
        self.save_count = 0
        self.sample_exists = True
        self.memo = ""
        self.pack(fill="both", expand=True)
        self.columnconfigure(0, weight=1)
        root.title("RFID 관리자 GUI | STEP 17.5 공통 팝업 미리보기")

        top = tk.Frame(self, bg=BG)
        top.grid(row=0, column=0, sticky="ew", padx=SPACE_XL, pady=(SPACE_LG, SPACE_MD))
        top.columnconfigure(0, weight=1)
        label(top, self.theme, "공통 팝업 및 확인 다이얼로그", font="title").grid(row=0, column=0, sticky="w")
        label(top, self.theme, "샘플 전용 · DB 미접속 · 실제 저장 및 삭제 없음", fg=MUTED).grid(
            row=1, column=0, sticky="w", pady=(SPACE_SM, 0))
        button(top, "닫기", root.destroy, variant="secondary").grid(
            row=0, column=1, rowspan=2, sticky="e")

        actions = panel(self)
        actions.grid(row=1, column=0, sticky="ew", padx=SPACE_XL, pady=(0, SPACE_MD))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        label(actions, self.theme, "확인 팝업", font="card", bg=WHITE).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=SPACE_LG, pady=(SPACE_LG, SPACE_SM))
        self.save_button = button(actions, "저장 확인", self.preview_save)
        self.delete_button = button(actions, "삭제 확인", self.preview_delete, variant="danger")
        self.save_button.grid(row=1, column=0, sticky="ew", padx=SPACE_LG, pady=(0, SPACE_MD))
        self.delete_button.grid(row=1, column=1, sticky="ew", padx=SPACE_LG, pady=(0, SPACE_MD))
        label(actions, self.theme, "안내 및 경고", font="card", bg=WHITE).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=SPACE_LG, pady=(SPACE_SM, SPACE_SM))
        for r, c, text, command, variant in (
            (3, 0, "성공 안내", self.preview_success, "secondary"),
            (3, 1, "오류 경고", self.preview_error, "secondary"),
            (4, 0, "일반 안내", self.preview_info, "secondary"),
            (4, 1, "주의 경고", self.preview_warning, "secondary"),
        ):
            button(actions, text, command, variant=variant).grid(
                row=r, column=c, sticky="ew", padx=SPACE_LG, pady=(0, SPACE_SM))
        label(actions, self.theme, "입력 팝업", font="card", bg=WHITE).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=SPACE_LG, pady=(SPACE_MD, SPACE_SM))
        self.input_button = button(actions, "샘플 메모 입력", self.preview_input)
        self.input_button.grid(row=6, column=0, sticky="ew", padx=SPACE_LG, pady=(0, SPACE_LG))
        button(actions, "샘플 초기화", self.reset, variant="secondary").grid(
            row=6, column=1, sticky="ew", padx=SPACE_LG, pady=(0, SPACE_LG))

        output = panel(self)
        output.grid(row=2, column=0, sticky="ew", padx=SPACE_XL, pady=(0, SPACE_LG))
        output.columnconfigure(0, weight=1)
        label(output, self.theme, "샘플 상태", font="card", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=SPACE_LG, pady=(SPACE_MD, SPACE_SM))
        self.state_label = label(output, self.theme, "", bg=WHITE)
        self.state_label.grid(row=1, column=0, sticky="ew", padx=SPACE_LG)
        self.state_label.bind("<Configure>", lambda e: self.state_label.configure(wraplength=max(1, e.width)))
        self.result_label = label(output, self.theme, "", fg=MUTED, bg=WHITE)
        self.result_label.grid(row=2, column=0, sticky="ew", padx=SPACE_LG, pady=(SPACE_SM, SPACE_MD))
        self.result_label.bind("<Configure>", lambda e: self.result_label.configure(wraplength=max(1, e.width)))
        self._refresh("팝업을 선택하세요.")
        self.update_idletasks()
        bounds = choose_window_bounds(root.winfo_screenwidth(), root.winfo_screenheight(),
                                      requested_width=self.winfo_reqwidth(),
                                      requested_height=self.winfo_reqheight())
        root.minsize(bounds.min_width, bounds.min_height)
        root.geometry(bounds.geometry)

    def _refresh(self, result):
        sample = "존재" if self.sample_exists else "삭제됨"
        self.state_label.configure(text=f"저장 승인 {self.save_count}회  |  샘플: {sample}  |  메모: {self.memo or '(없음)'}")
        self.result_label.configure(text=result)
        self.delete_button.state(["!disabled" if self.sample_exists else "disabled"])

    def preview_save(self):
        if confirm_save(self, self.theme, "샘플 변경 사항을 저장하시겠습니까?"):
            self.save_count += 1
            self._refresh("저장 승인 · 메모리의 승인 횟수만 증가")
        else:
            self._refresh("저장 취소 · 변경 없음")

    def preview_delete(self):
        if not self.sample_exists:
            return
        if confirm_delete(self, self.theme, "선택한 가상 샘플을 삭제하시겠습니까?\n초기화하면 복구됩니다."):
            self.sample_exists = False
            self._refresh("삭제 승인 · 가상 샘플만 제거")
        else:
            self._refresh("삭제 취소 · 변경 없음")

    def preview_input(self):
        result = ask_text(self, self.theme, "샘플 메모를 40자 이하로 입력하세요.",
                          title="메모 입력", initial=self.memo, required=True, max_length=40)
        if result is None:
            self._refresh("입력 취소 · 변경 없음")
        else:
            self.memo = result
            self._refresh("입력 확인 · 메모리에만 반영")

    def preview_success(self):
        show_success(self, self.theme, "샘플 작업이 정상적으로 완료되었습니다.")

    def preview_error(self):
        show_error(self, self.theme, "샘플 오류 안내입니다. 실제 시스템 오류가 발생한 것은 아닙니다.")

    def preview_info(self):
        show_info(self, self.theme, "이 화면은 공통 팝업의 동작을 확인하는 독립 미리보기입니다.")

    def preview_warning(self):
        show_warning(self, self.theme, "실제 업무 화면에서는 변경 사항을 확인한 후 진행하세요.")

    def reset(self):
        self.save_count = 0
        self.sample_exists = True
        self.memo = ""
        self._refresh("샘플 초기화 완료")
