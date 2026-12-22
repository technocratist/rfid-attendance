"""STEP 16.1 – real Rich rendering and unchanged attendance/log/sound boundaries."""
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime
import io
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

from rich.console import Console
from rich.text import Text

import attendance_cli
from app.cli.output_handler import LABELS, format_result, show_banner
from app.cli.rich_output import OUTCOME_STYLES, RichPresentation, create_presentation
from app.infrastructure.logging_config import configure_logging, close_logging
from app.infrastructure.system_clock import ClockMonitor, KST
from app.models.attendance_result import AttendanceResult
from scripts.preview_cli import render_demo
import test_attendance_service as fixtures

DEVICE = {"branch_code":"TEST-BR-001", "device_code":"TEST-DEV-001"}
STAMP = int(datetime(2026, 12, 22, 9, 1, 2, tzinfo=KST).timestamp())
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def make_ui(width=90, *, legacy=False, color=True):
    stream = io.StringIO()
    console = Console(file=stream, width=width, force_terminal=color,
                      color_system="standard" if color else None,
                      no_color=not color, legacy_windows=legacy,
                      highlight=False, markup=False, emoji=False)
    return RichPresentation(console), stream


class RichOutputTests(unittest.TestCase):
    def test_outcome_label_and_color_for_every_result(self):
        expected = {"CHECK_IN": "92", "CHECK_OUT": "96", "DUPLICATE": "33",
                    "UNREGISTERED": "91", "INACTIVE": "31", "REVIEW": "95", "INVALID": "91"}
        self.assertEqual(set(expected), set(LABELS))
        for outcome, code in expected.items():
            with self.subTest(outcome=outcome):
                ui, stream = make_ui()
                ui.show_result(AttendanceResult("e", outcome, STAMP))
                rendered = stream.getvalue()
                self.assertIn(LABELS[outcome], ANSI.sub("", rendered))
                self.assertIn(f"\x1b[1;{code}m", rendered)
                self.assertIn(outcome, OUTCOME_STYLES)

    def test_name_and_time_bold_with_local_timestamp(self):
        text = RichPresentation.result_text(AttendanceResult("e", "CHECK_IN", STAMP, employee_name="김민수"))
        self.assertIn("[2026-12-22 09:01:02]", text.plain)
        for token in ("09:01:02", "김민수"):
            matching = [span for span in text.spans if text.plain[span.start:span.end] == token]
            self.assertTrue(matching)
            self.assertEqual(matching[0].style, "bold")

    def test_dynamic_text_is_literal_and_control_characters_removed(self):
        result = AttendanceResult("e", "REVIEW", STAMP, reason="X\x1b[31m\nY",
                                  employee_name="[bold]이름[/bold]\x00",
                                  clock_quality="SUSPECT")
        text = RichPresentation.result_text(result)
        self.assertIn("[bold]이름[/bold]?", text.plain)
        self.assertIn("X?[31m?Y", text.plain)
        self.assertIn("SUSPECT", text.plain)
        self.assertNotIn("\x1b", text.plain)
        self.assertNotIn("\n", text.plain)

    def test_banner_hid_status_matches_configuration(self):
        ui, stream = make_ui()
        ui.show_banner(DEVICE,"HID",sound=True,clock_hold=False,backup_state="STARTED")
        text = ANSI.sub("", stream.getvalue())
        for token in ("RFID 출퇴근 관리","STEP 16.1","TEST-BR-001","TEST-DEV-001",
                      "CONNECTED","HID","실제 출퇴근 기록","LOCAL","외부 동기화 검증 아님",
                      "비프음 설정","자동 백업","백업 성공 여부는 로그 확인"):
            self.assertIn(token,text)
        self.assertNotIn("MANUAL_TEST",text)

    def test_banner_test_and_hold_and_failed_backup(self):
        ui, stream = make_ui()
        ui.show_banner(DEVICE,"MANUAL_TEST",sound=False,clock_hold=True,backup_state="FAILED")
        text = ANSI.sub("", stream.getvalue())
        for token in ("MANUAL_TEST","검토 이벤트만 저장","SUSPECT","차단 상태","OFF","시작 실패"):
            self.assertIn(token,text)
        self.assertNotIn("실제 출퇴근 기록",text)

    def test_legacy_ascii_and_narrow_screen(self):
        ui, stream = make_ui(width=44,legacy=True,color=False)
        ui.show_banner(DEVICE,"HID",sound=False,clock_hold=False,backup_state="OFF")
        ui.show_result(AttendanceResult("e","CHECK_IN",STAMP,employee_name="길이가긴직원이름입니다"))
        s=stream.getvalue()
        self.assertIn("+",s)
        self.assertNotIn("╭",s)
        self.assertNotIn("\x1b",s)
        self.assertIn("출근 완료",s)

    def test_plain_result_and_banner_have_no_escape(self):
        lines=[]
        show_banner(DEVICE,"HID",lines.append,sound=False,clock_hold=False,backup_state="OFF")
        lines.append(format_result(AttendanceResult("e","CHECK_IN",STAMP,employee_name="김민수")))
        self.assertNotIn("\x1b","\n".join(lines))
        self.assertIn("출근 완료 | 김민수",lines[-1])

    def test_opt_out_redirect_no_color_and_dumb(self):
        class Tty(io.StringIO):
            def isatty(self): return True
        for options in (dict(plain=True,stream=Tty(),environ={}),
                        dict(stream=io.StringIO(),environ={}),
                        dict(stream=Tty(),environ={"NO_COLOR":"1"}),
                        dict(stream=Tty(),environ={"TERM":"dumb"})):
            self.assertIsNone(create_presentation(**options))

    def test_reads_same_prompt_and_returns_raw_input(self):
        console=Mock()
        console.input.return_value="0009062148"
        ui=RichPresentation(console)
        self.assertEqual(ui.read("태그 대기 > "),"0009062148")
        self.assertIsInstance(console.input.call_args.args[0],Text)
        self.assertEqual(console.input.call_args.args[0].plain,"태그 대기 > ")
        console.input.side_effect=EOFError
        with self.assertRaises(EOFError):
            ui.read("태그 대기 > ")

    def test_preview_renders_all_without_database(self):
        ui,stream=make_ui()
        render_demo(ui)
        text=ANSI.sub("",stream.getvalue())
        self.assertIn("UI 미리보기",text)
        self.assertIn("DB 미연결",text)
        for label in LABELS.values():
            self.assertIn(label,text)

    def test_startup_falls_back_when_rich_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("attendance_cli.create_presentation",side_effect=ImportError("rich")), \
                 redirect_stderr(io.StringIO()) as error:
                code=attendance_cli.main(["--db",str(Path(directory)/"missing.db"),
                      "--branch-code","b","--device-code","d","--log-dir",directory])
            self.assertEqual(code,1)  # missing DB, NOT missing Rich
            self.assertIn("일반 텍스트",error.getvalue())
            self.assertIn("DB_NOT_FOUND",error.getvalue())
            self.assertIn("CLI_RICH_UNAVAILABLE",(Path(directory)/"attendance.log").read_text(encoding="utf-8"))


class RichIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.ServiceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log_dir=Path(self.tmp.name)
        self.logger=configure_logging(self.log_dir)
        self.addCleanup(close_logging,self.logger)
        self.ui,self.stream=make_ui()
        self.sounds=[]

    def execute(self,scans,**kwargs):
        scan=self.fixture.scan
        def player(outcome,**kw):
            self.assertFalse(self.fixture.db.in_transaction)
            self.sounds.append(outcome)
            return True
        options=dict(source="HID",presentation=self.ui,player=player,logger=self.logger,
                     clock_monitor=ClockMonitor(scan.tagged_at,scan.received_monotonic))
        options.update(kwargs)
        with patch("attendance_cli.iter_rfid_inputs",return_value=iter(scans)):
            return attendance_cli.run(self.fixture.db,"b","d",**options)

    def test_colored_attendance_and_sound_preserve_plain_file_logs(self):
        scan=self.fixture.scan
        self.fixture.db.execute("UPDATE employees SET name='김민수[bold]' WHERE employee_id='e'")
        scans=[scan,replace(scan,tagged_at=scan.tagged_at+1,received_monotonic=2.0),
               replace(scan,tagged_at=scan.tagged_at+60,received_monotonic=61.0),
               replace(scan,tagged_at=scan.tagged_at+70,received_monotonic=71.0,normalized_uid="999")]
        self.assertEqual(self.execute(scans),0)
        self.assertEqual(self.sounds,["CHECK_IN","DUPLICATE","CHECK_OUT","UNREGISTERED"])
        self.assertEqual(self.fixture.count("attendance_events"),4)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        text=self.stream.getvalue()
        self.assertIn("\x1b[1;92m",text)
        self.assertIn("김민수[bold]",text)
        log=(self.log_dir/"attendance.log").read_text(encoding="utf-8")
        self.assertNotIn("\x1b",log)
        self.assertNotIn("김민수",log)
        for outcome in self.sounds:
            self.assertIn("outcome="+outcome,log)

    def test_manual_mode_remains_review_only(self):
        scan=replace(self.fixture.scan,input_source="MANUAL_TEST")
        self.assertEqual(self.execute([scan],source="MANUAL_TEST"),0)
        self.assertEqual(self.fixture.count("attendance_records"),0)
        self.assertEqual(self.sounds,["REVIEW"])
        self.assertIn("MANUAL_TEST_ONLY",self.stream.getvalue())

    def test_rich_output_exception_after_commit_is_not_retried(self):
        with patch.object(self.ui,"show_result",side_effect=RuntimeError("private")):
            self.assertEqual(self.execute([self.fixture.scan]),1)
        self.assertEqual(self.fixture.count("attendance_events"),1)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertEqual(self.sounds,["ERROR"])
        log=(self.log_dir/"error.log").read_text(encoding="utf-8")
        self.assertIn("phase=OUTPUT scan=1 commit=YES",log)
        self.assertNotIn("\x1b",log)
        self.assertNotIn("private",log)

    def test_rich_beep_unavailable_notice_without_rollback(self):
        self.assertEqual(self.execute([self.fixture.scan],player=lambda *a,**kw:False),0)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("비프음 재생 불가",self.stream.getvalue())

    def test_backup_start_status_failure_is_not_db_failure(self):
        worker=Mock()
        worker.start.side_effect=OSError("disk")
        self.assertEqual(self.execute([self.fixture.scan],backup_worker=worker),0)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("시작 실패",self.stream.getvalue())
        self.assertIn("BACKUP_START_FAILED",(self.log_dir/"error.log").read_text(encoding="utf-8"))


if __name__=="__main__":
    unittest.main()
