"""Isolated packaged-entry tests, including true subprocess crash on POSIX."""
from contextlib import closing, redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import cli_entry as entry
from app.infrastructure.cli_deployment import CrashJournal, DeploymentError, load_config
from scripts.windows_autostart import instance_lock

ROOT=Path(__file__).resolve().parents[1]


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="rfid-exe-")
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db=self.root/"data"/"attendance test.db"
        self.db.parent.mkdir()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.executescript("""
             INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test');
             INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Test');
             INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('a','a','TEST','Test');
             INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','EMP','Test','2020-01-01');
             INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('c','b','0009062148','001');
             INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,'a');
            """)
        self.path=self.root/"cli_config.json"
        self.data={"db_path":"data/attendance test.db","branch_code":"BR","device_code":"DEV",
                   "mode":"HID","restart_limit":2,"restart_delay_seconds":1,"no_sound":True}
        self.path.write_text(json.dumps(self.data),encoding="utf-8")
        self.cfg=load_config(self.path)
        self.journal=CrashJournal(self.cfg.journal)

    def change_config(self, **kwargs):
        self.path.write_text(json.dumps(dict(self.data,**kwargs)),encoding="utf-8")
        return load_config(self.path)

    def query(self,sql):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def worker(self, **kwargs):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return entry.worker(self.cfg,**kwargs)

    def supervise(self, codes, **kwargs):
        processes=[]
        def spawn(*args, **kw):
            child=Mock(pid=1234)
            code=codes[len(processes)]
            child.wait.return_value=code
            processes.append((args,kw,child))
            return child
        sleeps=[]
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            code=entry.supervise(self.cfg, spawn=spawn, sleep=sleeps.append, **kwargs)
        return code,processes,sleeps

    def test_paths_resolve_relative_to_config_not_cwd(self):
        self.assertEqual(self.cfg.db,self.db)
        self.assertEqual(self.cfg.logs,self.root/"logs")
        self.assertEqual(self.cfg.backups,self.db.parent/"backups")
        self.assertIn(f"--db={self.db}",self.cfg.cli_args())
        self.assertIn("--hid",self.cfg.cli_args())
        self.assertIn("--no-sound", self.cfg.cli_args())

    def test_explicit_test_mode(self):
        cfg=self.change_config(mode="TEST",plain=True)
        self.assertNotIn("--hid",cfg.cli_args())
        self.assertIn("--plain",cfg.cli_args())

    def test_invalid_config_refuses(self):
        for option in ({"mode":"AUTO"},{"restart_limit":True},{"restart_delay_seconds":0},
                       {"backup_keep":0},{"no_sound":"false"},{"db_path":"does-not-exist.db"},
                       {"unrecognized":1}):
            with self.subTest(option=option), self.assertRaises(DeploymentError):
                self.change_config(**option)
        self.assertFalse((self.root/"does-not-exist.db").exists())

    def test_duplicate_keys_refused(self):
        self.path.write_text('{"mode":"TEST","mode":"HID"}')
        with self.assertRaises(DeploymentError): load_config(self.path)

    def test_external_database_and_outputs_refused_inside_bundle(self):
        bundle=self.root/"cli_dist"; bundle.mkdir()
        config_copy=bundle/"config.json"
        config_copy.write_bytes(self.path.read_bytes())
        with self.assertRaises(DeploymentError): load_config(config_copy,bundle_dir=bundle)
        self.path.write_text(json.dumps(dict(self.data,log_dir="cli_dist/logs")))
        with self.assertRaises(DeploymentError): load_config(self.path,bundle_dir=bundle)

    def test_bundle_db_refused_even_if_file_exists(self):
        bundle=self.root/"cli_dist";bundle.mkdir()
        (bundle/"bad.db").write_bytes(self.db.read_bytes())
        self.path.write_text(json.dumps(dict(self.data,db_path="cli_dist/bad.db")))
        with self.assertRaises(DeploymentError): load_config(self.path,bundle_dir=bundle)

    def test_self_test_works_without_config_or_external_db(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(entry.main(["--config",str(self.root/"missing.json"),"--self-test"]),0)
        self.assertIn("SELF_TEST_OK",out.getvalue())
        self.assertFalse(self.cfg.journal.exists())
        self.assertFalse(self.cfg.logs.exists())

    def test_preflight_read_only(self):
        code=entry.main(["--config",str(self.path),"--check"])
        self.assertEqual(code,0)
        self.assertFalse(self.cfg.logs.exists())
        self.assertFalse(self.cfg.journal.exists())
        self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(0,)])

    def test_corrupt_journal_fail_closed(self):
        self.cfg.journal.write_text('{"version":1,"state":[]}')
        cli=Mock()
        self.assertEqual(self.worker(cli_main=cli),entry.STARTUP_FAILURE)
        cli.assert_not_called()

    def test_clean_normal_exit(self):
        def cli(args, *, lifecycle):
            lifecycle("IDLE")
            return 0
        self.assertEqual(self.worker(cli_main=cli),0)
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_inflight_blocks_until_explicit_ack(self):
        self.journal.write("IN_FLIGHT")
        cli=Mock(return_value=0)
        self.assertEqual(self.worker(cli_main=cli),entry.RECOVERY_REQUIRED)
        cli.assert_not_called()
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.assertEqual(self.worker(cli_main=cli,acknowledge=True),0)
        cli.assert_called_once()
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_ack_does_not_bypass_failed_health_check(self):
        self.journal.write("IN_FLIGHT")
        cli=Mock()
        with patch.object(entry,"recovery_check",side_effect=DeploymentError("invalid")):
            self.assertEqual(self.worker(cli_main=cli,acknowledge=True),entry.RECOVERY_REQUIRED)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        cli.assert_not_called()

    def test_handled_cli_failure_keeps_inflight(self):
        def cli(args,*,lifecycle):
            lifecycle("IN_FLIGHT")
            return 1
        self.assertEqual(self.worker(cli_main=cli),entry.CONTROLLED_FAILURE)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_interrupt_during_processing_is_not_clean(self):
        def cli(args,*,lifecycle):
            lifecycle("IN_FLIGHT")
            return 130
        self.assertEqual(self.worker(cli_main=cli),entry.RECOVERY_REQUIRED)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_idle_crash_requires_read_only_diagnostic(self):
        self.journal.write("IDLE")
        cli=Mock(return_value=0)
        with patch.object(entry,"recovery_check",wraps=entry.recovery_check) as check:
            self.assertEqual(self.worker(cli_main=cli),0)
            check.assert_called_once_with(self.cfg)
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_old_step15_db_lock_blocks_packaged_worker(self):
        cli=Mock()
        with instance_lock(self.cfg.db_lock):
            self.assertEqual(self.worker(cli_main=cli),entry.DUPLICATE)
        cli.assert_not_called()

    def test_double_click_duplicate_supervisor(self):
        with instance_lock(self.cfg.runtime_lock):
            code,processes,_=self.supervise([0])
            self.assertEqual(code,entry.DUPLICATE)
            self.assertEqual(processes,[])

    def test_external_logs_lock(self):
        with instance_lock(self.cfg.logs/".supervisor.lock"):
            code,processes,_=self.supervise([0])
            self.assertEqual(code,entry.DUPLICATE)
            self.assertEqual(processes,[])

    def test_supervisor_restart_on_unexpected_exit_not_normal(self):
        code,processes,sleeps=self.supervise([-9,0])
        self.assertEqual(code,0)
        self.assertEqual(len(processes),2)
        self.assertEqual(sleeps,[1])
        self.assertIn("WORKER_CRASH_RESTART",(self.cfg.logs/"supervisor.log").read_text())
        code,processes,sleeps=self.supervise([0])
        self.assertEqual((code,len(processes),sleeps),(0,1,[]))

    def test_supervisor_no_retries_on_controlled_failure_or_recovery_gate(self):
        for code in (entry.CONTROLLED_FAILURE,entry.RECOVERY_REQUIRED,entry.DUPLICATE,130):
            self.assertEqual(self.supervise([code])[:1],(code,))
            result=self.supervise([code])
            self.assertEqual(len(result[1]),1)
            self.assertEqual(result[2],[])

    def test_restart_budget_and_ack_not_reused(self):
        code,processes,sleeps=self.supervise([1,1,1],acknowledge=True)
        self.assertEqual(code,entry.CONTROLLED_FAILURE)
        self.assertEqual(len(processes),3)
        self.assertEqual(sleeps,[1,1])
        self.assertIn("--ack-recovery",processes[0][0][0])
        self.assertNotIn("--ack-recovery",processes[1][0][0])

    def test_worker_refuses_changed_config_fingerprint(self):
        before=self.cfg.fingerprint
        self.change_config(mode="TEST")
        with patch.object(entry,"console_available",return_value=True), patch.object(entry,"worker") as worker, redirect_stderr(io.StringIO()):
            code=entry.main(["--config",str(self.path),"--worker","--worker-config-sha256",before])
        self.assertEqual(code,entry.STARTUP_FAILURE)
        worker.assert_not_called()

    def test_lifecycle_records_before_actual_db_operation(self):
        from attendance_cli import run
        from app.database.connection import get_connection
        timeline=[]
        original=self.journal.write
        def transition(state):
            timeline.append((state,self.query("SELECT count(*) FROM attendance_events")[0][0]))
            original(state)
        reads=iter(["0009062148"])
        def reader(_):
            try:return next(reads)
            except StopIteration:raise EOFError
        with closing(get_connection(self.db)) as conn:
            self.assertEqual(run(conn,"BR","DEV",source="HID",sound=False,reader=reader,
                                 emit=lambda _:None,lifecycle=transition),0)
        self.assertEqual(timeline,[("IDLE",0),("IN_FLIGHT",0),("IDLE",1)])
        self.assertEqual(self.query("SELECT outcome FROM attendance_events"),[("CHECK_IN",)])

    @unittest.skipUnless(os.name=="posix", "POSIX pseudo-terminal crash smoke; use Windows checklist on Windows")
    def test_real_worker_kill_idle_automatically_restarts_without_replay(self):
        import pty,select,signal,errno
        master,slave=pty.openpty()
        output=bytearray()
        proc=subprocess.Popen([sys.executable,"-u",str(ROOT/"cli_entry.py"),"--config",str(self.path)],cwd=self.root,
                              stdin=slave,stdout=slave,stderr=slave,
                              env=dict(os.environ,PYTHONIOENCODING="utf-8",NO_COLOR="1"))
        os.close(slave)
        known_pids=[]
        def drain():
            readable,_,_=select.select([master],[],[],.05)
            if readable:
                try: output.extend(os.read(master,65536))
                except OSError as exc:
                    if exc.errno!=errno.EIO: raise
        def until(predicate,timeout=15):
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                drain()
                if predicate():return
                if proc.poll() is not None:self.fail(f"supervisor ended {proc.returncode}: {bytes(output)[-1000:]!r}")
            self.fail(f"timed out: {bytes(output)[-1000:]!r}")
        def pids():
            log=self.cfg.logs/"supervisor.log"
            values=[int(n) for n in re.findall(r"WORKER_PID pid=(\d+)",log.read_text())] if log.exists() else []
            known_pids[:]=values
            return values
        try:
            prompt="태그 대기 > ".encode()
            until(lambda:len(pids())==1 and prompt in output and self.journal.read()=="IDLE")
            os.kill(pids()[0],signal.SIGKILL)
            until(lambda:len(pids())==2 and output.count(prompt)>=2 and self.journal.read()=="IDLE")
            self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(0,)])
            os.write(master,b"0009062148\n")
            until(lambda:"출근 완료".encode() in output and self.journal.read()=="IDLE")
            os.write(master,b"\x04")
            self.assertEqual(proc.wait(timeout=12),0)
            self.assertEqual(self.query("SELECT outcome FROM attendance_events"),[("CHECK_IN",)])
            self.assertEqual(self.journal.read(),"CLEAN")
        finally:
            if proc.poll() is None:
                # Test processes only; never use force termination on production.
                try:
                    for pid in known_pids:
                        try: os.kill(pid,signal.SIGKILL)
                        except ProcessLookupError: pass
                finally:
                    proc.kill();proc.wait(timeout=10)
            os.close(master)


if __name__=="__main__":
    unittest.main()
