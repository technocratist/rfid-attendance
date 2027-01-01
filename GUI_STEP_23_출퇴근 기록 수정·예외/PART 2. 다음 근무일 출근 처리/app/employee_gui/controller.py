"""GUI input controller. No auto-toggle, queueing or unconfirmed success."""
from app.cli.output_handler import SHIFT_MESSAGES
from app.cli.error_handler import classify_error
from app.employee_gui.rfid_input import HIDInput
from app.infrastructure.rfid_reader import parse_rfid_input
from app.models.exceptions import PostCommitStateError

OUTCOME_TEXT = {
    "CHECK_IN": ("출근 완료", "check_in"),
    "CHECK_OUT": ("퇴근 완료", "check_out"),
    "DUPLICATE": ("중복 태그", "warning"),
    "UNREGISTERED": ("미등록 카드", "error"),
    "INACTIVE": ("사용할 수 없는 카드 또는 직원", "error"),
    "REVIEW": ("관리자 검토 필요", "warning"),
    "INVALID": ("잘못된 카드 입력", "error"),
}
REASON_TEXT = {
    **SHIFT_MESSAGES,
    "PREVIOUS_CHECKOUT_MISSING": "출근 완료 · " + SHIFT_MESSAGES["PREVIOUS_CHECKOUT_MISSING"],
    "ALREADY_CHECKED_IN": "이미 출근 상태입니다.",
    "NO_OPEN_SESSION": "진행 중인 출근 기록이 없습니다.",
    "MANUAL_TEST_ONLY": "테스트 모드: 근무 기록 저장 없음",
    "SESSION_REQUIRES_REVIEW": "근무 기록을 관리자에게 확인해주세요.",
}


class AttendanceController:
    def __init__(self, window, session, *, parser=parse_rfid_input, input_factory=HIDInput,
                 operations=None):
        self.window, self.root, self.session = window, window.root, session
        self.parser, self.operations = parser, operations
        self.request = self.future = self.poll_job = self.operations_job = None
        self.failed = self.closed = self.shutting_down = False
        self.scan_no = self.request_scan_no = 0
        self.input = input_factory(self.root, intent=lambda: window.intent_token, on_frame=self.handle_frame,
                                   focus_widget=getattr(window, "rfid_focus", None),
                                   on_status=getattr(window, "set_rfid_status", None))
        window.set_selection_listener(lambda _action: self.input.focus())
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after_idle(self.input.focus)
        if operations is not None:
            self._poll_operations()

    def _poll_operations(self):
        self.operations_job = None
        if not self.closed and self.operations is not None:
            try:
                self.operations.poll(self.window)
            except Exception as exc:
                # An operational status rendering error is not a DB error.
                self.operations.failure(exc, phase="OUTPUT")
                return
            self.operations_job = self.root.after(250, self._poll_operations)

    def _skip(self, reason, *, sound=None):
        if self.operations is not None:
            self.operations.skipped(self.scan_no, reason)
        if sound:
            self._notify(sound)

    def _notify(self, outcome, *, committed=None, event_id=None, scan_no=None):
        if self.operations is None:
            return
        try:
            self.window.play_result_sound(outcome)
        except Exception as exc:
            self.operations.failure(exc, phase="SOUND", scan_no=self.scan_no if scan_no is None else scan_no,
                                    committed=committed, event_id=event_id)
            try:
                self.window.append_log("비프음을 재생할 수 없습니다. 화면을 확인하세요.", level="warning")
            except Exception:
                pass

    def handle_frame(self, frame):
        if self.closed or self.shutting_down:
            return
        self.scan_no += 1
        if self.failed:
            self.window.append_log("입력이 차단되었습니다. 관리자에게 문의해주세요.", level="error")
            self._skip("INPUT_BLOCKED")
            return
        if self.future is not None:
            self.window.append_log("처리 중입니다. 완료 후 다시 선택해주세요.", level="warning")
            self._skip("PROCESSING")
            return
        current = self.window.intent_token
        if frame.intent is None or current is None:
            if current is not None:
                self.window.cancel_selection("버튼 선택 전에 시작된 입력이 취소되었습니다.")
            self.window.append_log("버튼을 눌러주세요.", level="warning")
            self._skip("NO_SELECTION", sound="REVIEW")
            return
        if frame.intent != current or frame.error:
            self.window.cancel_selection()
            self.window.append_log("카드 입력이 중단되었거나 선택이 변경되었습니다. 버튼을 다시 누르고 태그해주세요.", level="warning")
            self._skip("INVALID_FRAME", sound="INVALID")
            return
        request = self.window.begin_processing()
        if request is None:
            self.window.append_log("버튼을 눌러주세요.", level="warning")
            self._skip("SELECTION_EXPIRED", sound="REVIEW")
            return
        self.request, self.request_scan_no = request, self.scan_no
        try:
            scan = self.parser(frame.raw_uid, input_source=self.session.input_source)
        except Exception as exc:
            self._fail("입력 처리 실패. 관리자 확인 후 재실행해주세요.", exc,
                       phase="INPUT", committed=False)
            return
        try:
            self.future = self.session.submit(scan, action=request.action)
            self.poll_job = self.root.after(25, self._poll)
        except Exception as exc:
            self._fail("처리 시작 실패. 관리자 확인 후 재실행해주세요.", exc,
                       phase="PROCESS_START", committed=None)

    def _show_result(self, result):
        label, level = OUTCOME_TEXT.get(result.outcome, ("관리자 검토 필요","warning"))
        if result.clock_quality == "SUSPECT":
            label, level = "시스템 시각 이상 · 관리자 확인 필요 (태그 시각 확인)", "warning"
        elif result.reason in REASON_TEXT:
            label = REASON_TEXT[result.reason]
        if result.employee_name:
            label = f"{result.employee_name} | {label}"
        self.window.append_log(label, level=level, timestamp=result.tagged_at)

    def _record_result(self, result):
        if self.operations is not None:
            self.operations.committed(result, self.request_scan_no)

    def _show_matching(self, result):
        if result.outcome in ("CHECK_IN", "CHECK_OUT") and result.outcome != self.request.action:
            raise RuntimeError("Unexpected committed transition")
        self._show_result(result)

    def _poll(self):
        self.poll_job = None
        if self.closed or self.future is None:
            return
        if not self.future.done():
            self.poll_job = self.root.after(25, self._poll)
            return
        try:
            result = self.future.result()
        except PostCommitStateError as exc:
            self._record_result(exc.result)
            try:
                self._show_matching(exc.result)
            except Exception as output_exc:
                if self.operations is not None:
                    self.operations.failure(output_exc, phase="OUTPUT",
                                            scan_no=self.request_scan_no, committed=True,
                                            event_id=exc.result.event_id)
            self._fail("저장 완료 후 내부 오류. 재태그하지 말고 관리자 확인이 필요합니다.", exc,
                       phase="POST_COMMIT", committed=True, event_id=exc.result.event_id)
            return
        except Exception as exc:
            self._fail("저장 성공 여부를 확인할 수 없습니다. 재태그 금지 · 관리자 확인 필요.", exc,
                       phase="PROCESS", committed=None)
            return

        # Confirmed DB result is logged regardless of subsequent UI/audio failures.
        self._record_result(result)
        phase = "OUTPUT"
        try:
            self._show_matching(result)
            phase = "ACK"
            self.session.acknowledge(self.future)
            phase = "OUTPUT"
            self.window.finish_processing(self.request)
        except Exception as exc:
            self._fail("처리 결과 확인 중 오류. 재태그 금지 · 관리자 확인 필요.", exc,
                       phase=phase, committed=True, event_id=result.event_id)
            return
        self.request = self.future = None
        self._notify(result.outcome, committed=True, event_id=result.event_id,
                     scan_no=self.request_scan_no)
        self.input.focus()

    def _fail(self, message, exc, *, phase, committed=None, event_id=None):
        self.failed = True
        if self.poll_job is not None:
            try:
                self.root.after_cancel(self.poll_job)
            except Exception:
                pass
            self.poll_job = None
        if self.operations is not None:
            self.operations.input_blocked()
            info = self.operations.failure(exc, phase=phase, scan_no=self.request_scan_no,
                                           committed=committed, event_id=event_id)
        else:
            info = classify_error(exc, phase=phase)
        message = f"{message} [{info.code}] {info.message}"
        # Even a damaged window cannot permit the controller to submit again.
        try:
            if self.request is not None:
                self.window.finish_processing(self.request)
        except Exception:
            pass
        try:
            self.window.block_input(message)
        except Exception:
            pass
        try:
            self.window.append_log(message, level="error")
        except Exception:
            pass
        self.request = self.future = None
        self._notify("ERROR", committed=committed, event_id=event_id, scan_no=self.request_scan_no)

    def request_shutdown(self):
        """Ctrl+C: stop accepting new cards; finish any existing transaction."""
        if not self.shutting_down:
            self.shutting_down = True
            self.window.block_input("프로그램 종료 대기 중")
        active = self.future if self.future is not None else getattr(self.session, "pending", None)
        if active is not None and not active.done():
            return
        self.close()

    def close(self):
        # A service transaction cannot be cancelled safely by closing a window.
        # A failed Tk callback may have cleared self.future while the DB
        # executor still owns a request. Do not close before it finishes.
        active = self.future if self.future is not None else getattr(self.session, "pending", None)
        if active is not None and active.done() is False:
            self.window.append_log("출퇴근 처리 중입니다. 완료 후 종료해주세요.", level="warning")
            return
        if self.future is not None:
            if self.poll_job is not None:
                self.root.after_cancel(self.poll_job)
                self.poll_job = None
            self._poll()
        self.closed = True
        if self.operations_job is not None:
            self.root.after_cancel(self.operations_job)
            self.operations_job = None
        self.input.close()
        self.window.close()
