"""Rich CLI presentation only. No DB access, logging, RFID or sound logic."""
import os
import sys

from app.cli.output_handler import LABELS, safe_text, reason_text
from app.infrastructure.system_clock import local_datetime

# Deliberately use the standard terminal palette, including legacy Windows CMD.
# Every color has an explicit textual label; color alone is never the status.
OUTCOME_STYLES = {
    "CHECK_IN": "bold bright_green",
    "CHECK_OUT": "bold bright_cyan",
    "DUPLICATE": "bold yellow",
    "UNREGISTERED": "bold bright_red",
    "INACTIVE": "bold red",
    "REVIEW": "bold bright_magenta",
    "INVALID": "bold bright_red",
}
NOTICE_STYLES = {"info": "default", "warning": "bold yellow", "error": "bold bright_red"}


def create_presentation(*, plain=False, stream=None, environ=None):
    """Choose plain output for redirects, dumb terminals and explicit opt-outs.

    Import Rich lazily. The caller handles an ImportError without stopping RFID.
    """
    stream = sys.stdout if stream is None else stream
    environ = os.environ if environ is None else environ
    if (plain or not getattr(stream, "isatty", lambda: False)()
            or "NO_COLOR" in environ or environ.get("TERM", "").lower() == "dumb"):
        return None
    from rich.console import Console
    console = Console(file=stream, color_system="auto", highlight=False, markup=False,
                      emoji=False, soft_wrap=False)
    if not console.is_terminal or console.color_system is None:
        return None
    return RichPresentation(console)


class RichPresentation:
    """A single console owns all main-thread Rich output; logs stay separate."""
    def __init__(self, console):
        self.console = console

    @staticmethod
    def result_text(result):
        from rich.text import Text
        when = local_datetime(result.tagged_at)
        label = LABELS.get(result.outcome, "알 수 없는 결과")
        content = Text()
        content.append("[", style="dim")
        content.append(when.strftime("%Y-%m-%d"), style="dim")
        content.append(" ")
        content.append(when.strftime("%H:%M:%S"), style="bold")
        content.append("]  ", style="dim")
        content.append(label, style=OUTCOME_STYLES.get(result.outcome, "bold"))
        if result.employee_name:
            content.append("  |  ", style="dim")
            # Text.append treats dynamic names as literal, not Rich markup.
            content.append(safe_text(result.employee_name), style="bold")
        if result.reason:
            content.append("  |  ", style="dim")
            content.append(safe_text(reason_text(result.reason)), style="dim")
        if result.clock_quality == "SUSPECT":
            content.append("  |  ", style="dim")
            content.append("시간 이상: SUSPECT", style="bold yellow")
        return content

    def show_result(self, result):
        self.console.print(self.result_text(result))

    def show_banner(self, device, source, *, sound, clock_hold, backup_state, schema_version=1):
        from rich import box
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text

        grid = Table.grid(padding=(0, 2), expand=True)
        grid.add_column(style="dim", no_wrap=True)
        grid.add_column(ratio=1)

        def row(label, value, style="default"):
            grid.add_row(Text(label, style="dim"), Text(value, style=style))

        grid.add_row(
            Text("지점 / 단말기", style="dim"),
            Text(f"{safe_text(device['branch_code'])} / {safe_text(device['device_code'])}", style="bold"),
        )
        row("DB 연결", f"CONNECTED  ·  SQLite schema v{schema_version}", "bold bright_green")
        row("단말 상태", "활성", "bright_green")

        if source == "MANUAL_TEST":
            row("입력 모드", "MANUAL_TEST  ·  검토 이벤트만 저장", "bold yellow")
        else:
            row("입력 모드", "HID  ·  실제 출퇴근 기록", "bold bright_cyan")

        if clock_hold:
            row("시스템 시각", "SUSPECT  ·  차단 상태 (관리자 확인 필요)", "bold bright_red")
        else:
            row("시스템 시각", "LOCAL  ·  로컬 편차 감시 (외부 동기화 검증 아님)", "default")
        row("비프음 설정", "ON  ·  재생 시 장치 상태 확인" if sound else "OFF",
            "bright_green" if sound else "dim")
        backups = {
            "OFF": ("OFF", "dim"),
            "STARTED": ("ON  ·  백그라운드 시작 (백업 성공 여부는 로그 확인)", "bright_green"),
            "FAILED": ("시작 실패  ·  시스템 로그 확인", "bold bright_red"),
        }
        value, style = backups[backup_state]
        row("자동 백업", value, style)

        # ASCII for legacy Windows consoles whose fonts/box drawing may be limited.
        border = box.ASCII if self.console.legacy_windows else box.ROUNDED
        panel = Panel(
            grid, title=Text("RFID 출퇴근 관리", style="bold bright_cyan"),
            title_align="left",
            subtitle=Text("STEP 16.1", style="dim"), subtitle_align="right",
            border_style="cyan", box=border, safe_box=True, padding=(1, 2),
            width=min(self.console.width, 90),
        )
        self.console.print(panel)
        if clock_hold:
            self.show_notice("경고: 단말기 시간 차단 상태입니다. 태그는 검토용으로만 저장됩니다.",
                             level="warning")
        self.console.print(Text("카드를 태그하세요.  Ctrl+C 또는 EOF 종료 | 콘솔 포커스 유지",
                                style="dim"))

    def show_notice(self, message, *, level="info"):
        from rich.text import Text
        # Preserve deliberate newlines in internal messages, not control sequences.
        clean = "\n".join(safe_text(line) for line in str(message).split("\n"))
        self.console.print(Text(clean, style=NOTICE_STYLES.get(level, "default")))

    def read(self, prompt):
        from rich.text import Text
        # Console.input uses the standard line-input path; HID remains keyboard
        # input plus Enter. No raw input hooks, screen clears or Live refresh.
        return self.console.input(Text(safe_text(prompt), style="bold cyan"))
