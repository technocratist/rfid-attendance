"""GUI input controller. No auto-toggle, queueing or unconfirmed success."""
from app.employee_gui.rfid_input import HIDInput
from app.infrastructure.rfid_reader import parse_rfid_input
from app.models.exceptions import PostCommitStateError

OUTCOME_TEXT = {
    "CHECK_IN": ("출근 완료", "check_in"),
    "CHECK_OUT": ("퇴근 완료", "check_out"),
    "DUPLICATE": ("중복 태그", "warning"),
    "UNREGISTERED": ("미등록 카드", "warning"),
    "INACTIVE": ("사용할 수 없는 카드 또는 직원", "warning"),
    "REVIEW": ("관리자 검토 필요", "warning"),
    "INVALID": ("잘못된 카드 입력", "warning"),
}
REASON_TEXT = {
    "ALREADY_CHECKED_IN": "이미 출근 상태입니다.",
    "NO_OPEN_SESSION": "진행 중인 출근 기록이 없습니다.",
    "MANUAL_TEST_ONLY": "테스트 모드: 근무 기록 저장 없음",
    "SESSION_REQUIRES_REVIEW": "근무 기록을 관리자에게 확인해주세요.",
}


class AttendanceController:
    def __init__(self, window, session, *, parser=parse_rfid_input, input_factory=HIDInput):
        self.window, self.root, self.session = window, window.root, session
        self.parser = parser
        self.request = self.future = self.poll_job = None
        self.failed = False
        self.input = input_factory(self.root, intent=lambda: window.intent_token, on_frame=self.handle_frame,
                                   focus_widget=getattr(window, "rfid_focus", None),
                                   on_status=getattr(window, "set_rfid_status", None))
        window.set_selection_listener(lambda _action: self.input.focus())
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after_idle(self.input.focus)

    def handle_frame(self, frame):
        if self.failed:
            self.window.append_log("입력이 차단되었습니다. 관리자에게 문의해주세요.", level="error")
            return
        if self.future is not None:
            self.window.append_log("처리 중입니다. 완료 후 다시 선택해주세요.", level="warning")
            return
        current = self.window.intent_token
        if frame.intent is None or current is None:
            if current is not None:
                self.window.cancel_selection("버튼 선택 전에 시작된 입력이 취소되었습니다.")
            self.window.append_log("버튼을 눌러주세요.", level="warning")
            return
        if frame.intent != current or frame.error:
            self.window.cancel_selection()
            self.window.append_log("카드 입력이 중단되었거나 선택이 변경되었습니다. 버튼을 다시 누르고 태그해주세요.", level="warning")
            return
        request = self.window.begin_processing()
        if request is None:
            self.window.append_log("버튼을 눌러주세요.", level="warning")
            return
        self.request = request
        try:
            scan = self.parser(frame.raw_uid, input_source=self.session.input_source)
            self.future = self.session.submit(scan, action=request.action)
            self.poll_job = self.root.after(25, self._poll)
        except Exception:
            self._fail("처리 시작 실패. 관리자 확인 후 재실행해주세요.")

    def _show_result(self, result):
        label, level = OUTCOME_TEXT.get(result.outcome, ("관리자 검토 필요","warning"))
        if result.reason in REASON_TEXT:
            label = REASON_TEXT[result.reason]
        elif result.clock_quality == "SUSPECT":
            label = "시스템 시각 이상 · 관리자 확인 필요"
        if result.employee_name:
            label = f"{result.employee_name} | {label}"
        self.window.append_log(label, level=level, timestamp=result.tagged_at)

    def _poll(self):
        self.poll_job = None
        if not self.future.done():
            self.poll_job = self.root.after(25, self._poll)
            return
        try:
            result = self.future.result()
        except PostCommitStateError as exc:
            try:
                self._show_result(exc.result)
            finally:
                self._fail("저장 완료 후 내부 오류. 재태그하지 말고 관리자 확인이 필요합니다.")
            return
        except Exception:
            self._fail("저장 성공 여부를 확인할 수 없습니다. 재태그 금지 · 관리자 확인 필요.")
            return
        try:
            # Do not display success for a mismatched result.
            if result.outcome in ("CHECK_IN","CHECK_OUT") and result.outcome != self.request.action:
                raise RuntimeError("Unexpected committed transition")
            self._show_result(result)
            self.session.acknowledge(self.future)
            self.window.finish_processing(self.request)
        except Exception:
            self._fail("처리 결과 확인 중 오류. 재태그 금지 · 관리자 확인 필요.")
            return
        self.request = self.future = None
        self.input.focus()

    def _fail(self, message):
        self.failed = True
        if self.request is not None:
            self.window.finish_processing(self.request)
        self.window.block_input(message)
        self.window.append_log(message, level="error")
        self.request = self.future = None

    def close(self):
        # A service transaction cannot be cancelled safely by closing a window.
        if self.future is not None and not self.future.done():
            self.window.append_log("출퇴근 처리 중입니다. 완료 후 종료해주세요.", level="warning")
            return
        if self.future is not None:
            if self.poll_job is not None:
                self.root.after_cancel(self.poll_job)
                self.poll_job = None
            self._poll()
        self.input.close()
        self.window.close()
