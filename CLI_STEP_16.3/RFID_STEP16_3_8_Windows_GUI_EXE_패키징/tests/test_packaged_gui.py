"""STEP16.3.8 packaging/launcher contract; actual PE tests run when built on Windows."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import attendance_gui_entry as entry
from app.employee_gui.supervisor import worker_command
from app.infrastructure.cli_deployment import CrashJournal, default_config_path, load_config
from scripts.employee_gui_hardware_test import prepare_run
from scripts.windows_autostart import instance_lock

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "gui_dist" / "attendance_gui.exe"


class PackagedGUITests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="rfid-gui-package-")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.run = prepare_run("0001234567", "0007654321", base=self.root)
        self.config_path = self.run / "normal" / "cli_config.json"
        self.cfg = load_config(self.config_path)
        self.journal = CrashJournal(self.cfg.journal)
        self.notice = Mock()

    def invoke(self, *args, windowed=False):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return entry.main(list(args), windowed=windowed, notice=self.notice)

    def counts(self):
        with closing(sqlite3.connect(self.cfg.db)) as conn:
            return tuple(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                         for t in ("attendance_events","attendance_records"))

    def test_source_self_test_no_external_data(self):
        self.assertEqual(self.invoke("--self-test"), 0)
        self.assertFalse(self.journal.path.exists())
        self.assertFalse(self.cfg.logs.exists())
        self.assertEqual(self.counts(), (0,0))

    def test_preflight_preserves_db_and_no_journal_or_log(self):
        data = self.cfg.db.read_bytes()
        self.assertEqual(self.invoke("--check","--config",str(self.config_path),windowed=True),0)
        self.assertEqual(self.cfg.db.read_bytes(),data)
        self.assertFalse(self.journal.path.exists())
        self.assertFalse(self.cfg.logs.exists())
        self.assertEqual(self.counts(),(0,0))
        self.notice.assert_not_called()

    def test_preflight_missing_db_and_bad_config_fail_silently(self):
        self.assertEqual(self.invoke("--check","--config",str(self.run/"missing"/"cli_config.json"),windowed=True),11)
        self.assertFalse((self.run/"missing"/"attendance_hw.db").exists())
        self.assertEqual(self.invoke("--check","--config",str(self.root/"absent.json"),windowed=True),11)
        self.notice.assert_not_called()

    def test_preflight_with_held_runtime_or_db_lock(self):
        for lock in (self.cfg.runtime_lock,self.cfg.db_lock):
            with self.subTest(lock=lock), instance_lock(lock):
                self.assertEqual(self.invoke("--check","--config",str(self.config_path),windowed=True),4)
        self.assertFalse(self.journal.path.exists())
        self.notice.assert_not_called()

    def test_preflight_inflight_blocks_without_ack(self):
        self.journal.write("IN_FLIGHT")
        self.assertEqual(self.invoke("--check","--config",str(self.config_path),windowed=True),20)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.assertEqual(self.counts(),(0,0))

    def test_preflight_corrupt_journal_blocks(self):
        self.journal.path.write_text("not json")
        self.assertEqual(self.invoke("--check","--config",str(self.config_path),windowed=True),11)
        self.assertEqual(self.journal.path.read_text(),"not json")

    def test_default_config_and_frozen_worker_command_share_external_config(self):
        bundle = self.root / "gui_dist"
        bundle.mkdir()
        exe = bundle / "attendance_gui.exe"
        with patch.object(sys,"frozen",True,create=True), patch.object(sys,"executable",str(exe)):
            self.assertEqual(default_config_path(),self.root/"cli_config.json")
            command = worker_command(self.cfg,acknowledge=True,no_auto_backup=True,no_sound=True)
            self.assertEqual(command,[str(exe),"--config",str(self.config_path),"--worker",
                                      "--worker-config-sha256",self.cfg.fingerprint,"--ack-recovery","--no-sound","--no-auto-backup"])

    def test_frozen_refuses_config_or_data_inside_bundle(self):
        bundle = self.root/"gui_dist"
        bundle.mkdir()
        exe = bundle/"attendance_gui.exe"
        inside = bundle/"cli_config.json"
        inside.write_bytes(self.config_path.read_bytes())
        with patch.object(sys,"frozen",True,create=True), patch.object(sys,"executable",str(exe)):
            self.assertEqual(self.invoke("--check","--config",str(inside),windowed=True),11)
            data = json.loads(self.config_path.read_text())
            for key in ("log_dir","backup_dir","db_path"):
                with self.subTest(key=key):
                    modified = dict(data)
                    target=bundle/("bad.db" if key=="db_path" else "bad")
                    if key=="db_path":
                        target.write_bytes(self.cfg.db.read_bytes())
                    modified[key]=str(target)
                    self.config_path.write_text(json.dumps(modified))
                    self.assertEqual(self.invoke("--check","--config",str(self.config_path),windowed=True),11)
        self.notice.assert_not_called()

    def test_windowed_parent_notices_only_on_failure(self):
        for code in (0,130,4,10,11,20,2):
            self.notice.reset_mock()
            with self.subTest(code=code), patch.object(entry.attendance_gui,"main",return_value=code):
                self.assertEqual(self.invoke(windowed=True),code)
            if code in (0,130):
                self.notice.assert_not_called()
            else:
                self.notice.assert_called_once()
                self.assertIn(str(code),self.notice.call_args.args[0])

    def test_windowed_missing_config_visibly_reports_failure(self):
        self.assertEqual(self.invoke("--config",str(self.root/"not-here.json"),windowed=True),11)
        self.notice.assert_called_once()
        self.assertIn("STARTUP_ERROR",self.notice.call_args.args[0])

    def test_child_failure_notifies_only_parent_and_unexpected_crash_retriable(self):
        with patch.object(entry.attendance_gui,"main",return_value=20):
            self.assertEqual(self.invoke("--worker",windowed=True),20)
        self.notice.assert_not_called()
        with patch.object(entry.attendance_gui,"main",side_effect=RuntimeError):
            self.assertEqual(self.invoke("--worker",windowed=True),1)
        self.notice.assert_not_called()
        with patch.object(entry.attendance_gui,"main",side_effect=RuntimeError):
            self.assertEqual(self.invoke(windowed=True),11)
        self.notice.assert_called_once()

    def test_windowed_handles_missing_standard_streams(self):
        def app(_argv):
            print("ordinary output")
            print("error",file=sys.stderr)
            self.assertFalse(sys.stdout.isatty())
            return 11
        with patch.object(sys,"stdout",None), patch.object(sys,"stderr",None), patch.object(entry.attendance_gui,"main",side_effect=app):
            self.assertEqual(entry.main([],windowed=True,notice=self.notice),11)
            self.assertIsNone(sys.stdout)
            self.assertIsNone(sys.stderr)
        self.assertIn("error",self.notice.call_args.args[0])

    def test_bounded_output(self):
        stream = entry.BoundedOutput(limit=5)
        self.assertEqual(stream.write("123456789"),9)
        self.assertEqual(stream.write("more"),4)
        self.assertEqual(stream.getvalue(),"12345")
        self.assertTrue(stream.truncated)

    def test_diagnose_summary_windowed_and_read_only(self):
        self.assertEqual(self.invoke("--diagnose","--config",str(self.config_path),windowed=True),0)
        self.notice.assert_called_once()
        self.assertIn("무결성: True",self.notice.call_args.args[0])
        self.assertIn("복구 저널: None",self.notice.call_args.args[0])
        self.assertFalse(self.journal.path.exists())
        self.assertEqual(self.counts(),(0,0))

    def test_gui_spec_builds_one_dir_windowed_and_has_only_schema_data(self):
        # Evaluate the actual spec with mock build functions (not a PE build).
        analysis, exe, collect, pyz = Mock(),Mock(),Mock(),Mock()
        env = dict(SPECPATH=str(ROOT),Analysis=analysis,EXE=exe,COLLECT=collect,PYZ=pyz)
        exec(compile((ROOT/"attendance_gui.spec").read_text(),"attendance_gui.spec","exec"),env)
        self.assertEqual(analysis.call_args.args[0],[str(ROOT/"attendance_gui_entry.py")])
        self.assertEqual(analysis.call_args.kwargs["datas"],[(str(ROOT/"app/database/schema_v1.sql"),"app/database")])
        self.assertTrue(exe.call_args.kwargs["exclude_binaries"])
        self.assertFalse(exe.call_args.kwargs["console"])
        self.assertEqual(exe.call_args.kwargs["name"],"attendance_gui")
        self.assertEqual(collect.call_args.kwargs["name"],"attendance_gui")

    @unittest.skipUnless(os.name=="nt", "Windows PowerShell required")
    def test_powershell_scripts_parse_without_execution(self):
        for path in (ROOT/"windows/build_gui.ps1",ROOT/"windows/manage_gui_exe.ps1"):
            # Parse only: do not create scheduled tasks or shortcuts in unit tests.
            code = "$t=$null;$e=$null;[System.Management.Automation.Language.Parser]::ParseFile(" + "'" + str(path).replace("'","''") + "',[ref]$t,[ref]$e) > $null;if($e.Count){$e|Out-String;exit 1}"
            p = subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",code],capture_output=True,text=True,timeout=20)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)

    @unittest.skipUnless(os.name=="nt" and EXE.is_file(),"Build Windows GUI EXE first")
    def test_actual_pe_subsystem_and_exe_readonly_smoke(self):
        import struct
        with EXE.open("rb") as f:
            f.seek(0x3c)
            pe=struct.unpack("<I", f.read(4))[0]
            f.seek(pe)
            self.assertEqual(f.read(4),b"PE\x00\x00")
            f.seek(pe+24+68)
            self.assertEqual(struct.unpack("<H",f.read(2))[0],2)
        self.assertTrue((EXE.parent/"_internal/app/database/schema_v1.sql").is_file())
        for argv, expected in ((["--self-test"],0),(["--check","--config",str(self.config_path)],0),
                               (["--check","--config",str(self.run/"missing"/"cli_config.json")],11)):
            p = subprocess.run([str(EXE),*argv],cwd=self.root,timeout=60)
            self.assertEqual(p.returncode,expected)
        self.assertEqual(self.counts(),(0,0))
        self.assertFalse(self.journal.path.exists())
        self.assertFalse(self.cfg.logs.exists())


if __name__ == "__main__":
    unittest.main()
