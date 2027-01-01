"""Real v11 transactions with controlled HID inputs, no live card required."""
import sqlite3
import subprocess
import sys
from unittest.mock import Mock

from app.cli.output_handler import format_result
from app.cli.rich_output import RichPresentation
from app.employee_gui.controller import AttendanceController
from app.services.next_day_checkin_policy import AMBIGUOUS, LOCKED, ROLLOVER
from test_admin_attendance_query import QueryFixture, ts
from test_admin_overall_schedule_calendar import Fixture

D = "2027-01-04"
E = "2027-01-05"
T = ts(D+" 09:00")
U = T+86400+120


class NextDayTests(QueryFixture):
    VERSION = 11
    shift = Fixture.shift

    def setUp(self):
        super().setUp()
        self.employee("a","김민수","001")
        self.assign("a",self.owner.admin_id)

    def plans(self):
        self.shift("first","a",D,"09:00","18:00",kind="CONTRACTED")
        self.shift("next","a",E,"09:00","18:00",kind="CONTRACTED")

    def states(self):
        return self.query("""SELECT status,missing_checkout,check_in_at,check_out_at
            FROM attendance_records ORDER BY check_in_at""")

    def check_pair(self):
        self.assertEqual(self.states(),[("REVIEW",1,T,None),("OPEN",0,U,None)])
        self.assertEqual(self.query("SELECT action,actor_type FROM audit_logs WHERE reason=? ORDER BY action",
                                    (ROLLOVER,)),[("CREATE","SYSTEM"),("REVIEW","SYSTEM")])
        self.integrity()

    def test_explicit_and_presentations(self):
        self.plans()
        self.assertEqual(self.tag(T,1,"CHECK_IN").outcome,"CHECK_IN")
        original=self.query("SELECT * FROM attendance_events")
        r=self.tag(U,2,"CHECK_IN")
        self.assertEqual((r.outcome,r.reason),("CHECK_IN",ROLLOVER))
        self.check_pair()
        self.assertEqual(original,self.query("SELECT * FROM attendance_events WHERE tagged_at=?",(T,)))
        c=object.__new__(AttendanceController)
        c.window=Mock()
        c._show_result(r)
        call=c.window.append_log.call_args
        self.assertEqual(call.kwargs["timestamp"],U)
        for message in [format_result(r),RichPresentation.result_text(r).plain,call.args[0]]:
            for part in ("김민수","출근 완료","퇴근 누락","관리자"):
                self.assertIn(part,message)
            self.assertNotIn("0001234567",message)
        self.assertEqual(self.tag(U+1,3,"AUTO").outcome,"DUPLICATE")
        self.assertEqual(self.tag(U+32000,4,"CHECK_OUT").outcome,"CHECK_OUT")
        self.assertEqual(self.states()[0],("REVIEW",1,T,None))

    def test_auto_with_plans_and_more_than_one_missing(self):
        self.plans()
        self.shift("third","a","2027-01-06","09:00","18:00")
        self.tag(T,1,"AUTO")
        self.assertEqual(self.tag(U,2,"AUTO").reason,ROLLOVER)
        self.check_pair()
        self.assertEqual(self.tag(U+86400,3,"AUTO").reason,ROLLOVER)
        self.assertEqual([r[0] for r in self.states()],["REVIEW","REVIEW","OPEN"])

    def test_no_schedule_auto_then_explicit(self):
        self.record("old","a",T)
        r=self.tag(U,1,"AUTO")
        self.assertEqual((r.outcome,r.reason),("REVIEW",AMBIGUOUS))
        self.assertEqual(self.query("SELECT outcome FROM attendance_events"),[("REVIEW",)])
        self.assertEqual(self.states(),[("OPEN",0,T,None)])
        self.tag(U,2,"CHECK_IN")
        self.check_pair()

    def test_short_unscheduled_overnight(self):
        self.record("old","a",U-9*3600-600)
        self.assertEqual(self.tag(U,1,"CHECK_IN").outcome,"REVIEW")
        self.assertEqual(self.tag(U+60,2,"AUTO").outcome,"REVIEW")
        self.assertEqual(self.tag(U+120,3,"CHECK_OUT").outcome,"CHECK_OUT")

    def test_midnight_is_not_an_exit(self):
        self.shift("night","a",D,"22:00","06:00")
        self.tag(ts(D+" 22:00"),1,"CHECK_IN")
        self.assertEqual(self.tag(ts(E+" 01:00"),2,"CHECK_IN").outcome,"REVIEW")
        self.assertEqual(self.tag(ts(E+" 06:02"),3,"AUTO").outcome,"CHECK_OUT")
        self.assertEqual(len(self.states()),1)

    def test_contiguous_shifts(self):
        self.shift("night","a",D,"22:00","06:00")
        self.shift("day","a",E,"06:00","12:00")
        self.record("old","a",ts(D+" 22:00"))
        at=ts(E+" 06:02")
        self.assertEqual(self.tag(at,1,"AUTO").reason,AMBIGUOUS)
        self.assertEqual(self.tag(at+10,2,"CHECK_IN").reason,AMBIGUOUS)
        self.assertEqual(self.tag(at+20,3,"CHECK_OUT").outcome,"CHECK_OUT")

    def test_explicit_exit_never_opens(self):
        self.plans()
        self.record("old","a",T)
        self.assertEqual(self.tag(U,1,"CHECK_OUT").outcome,"REVIEW")
        self.assertEqual(self.states(),[("OPEN",0,T,None)])

    def test_early_or_late_auto(self):
        self.plans()
        self.record("old","a",T)
        for i,at in enumerate((U-600,U+3600,U+9*3600)):
            self.assertEqual(self.tag(at,i,"AUTO").reason,AMBIGUOUS)
        self.assertEqual(self.states(),[("OPEN",0,T,None)])

    def test_substitution(self):
        self.employee("b")
        self.shift("first","a",D,"09:00","18:00")
        self.shift("orig","b",E,"09:00","18:00",kind="CONTRACTED")
        self.shift("rep","a",E,"09:00","18:00")
        self.write("""INSERT INTO work_schedule_substitutions(substitution_id,original_schedule_id,
             replacement_schedule_id,reason,created_by,workplace_code,reason_code)
             VALUES('link','orig','rep','test',?,'SS_GN1','PERSONAL')""",(self.owner.admin_id,))
        self.record("old","a",T)
        self.assertEqual(self.tag(U,1,"AUTO").reason,ROLLOVER)
        self.check_pair()

    def test_off_day(self):
        self.record("old","a",T)
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,attendance_status)
              VALUES('off','a',?,'OFF','NOT_REQUIRED')""",(E,))
        self.assertEqual(self.tag(U,1,"CHECK_IN").reason,AMBIGUOUS)

    def test_confirmed_day(self):
        self.record("old","a",T)
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,
            attendance_status,confirmed_at,confirmed_by) VALUES('off','a',?,'OFF','NOT_REQUIRED',?,?)""",
            (E,U,self.owner.admin_id))
        self.assertEqual(self.tag(U,1,"CHECK_IN").reason,LOCKED)
        self.assertEqual(self.states(),[("OPEN",0,T,None)])

    def test_rollback_and_retry(self):
        self.record("old","a",T)
        baseline=self.query("SELECT * FROM audit_logs ORDER BY audit_id")
        for table in ("attendance_records","audit_logs"):
            self.write(f"""CREATE TRIGGER fail BEFORE INSERT ON {table}
                BEGIN SELECT RAISE(ABORT,'test fault'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                self.tag(U,1,"CHECK_IN")
            self.assertEqual(self.states(),[("OPEN",0,T,None)])
            self.assertEqual(self.query("SELECT * FROM attendance_events"),[])
            self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY audit_id"),baseline)
            self.write("DROP TRIGGER fail")
        self.tag(U,2,"CHECK_IN")
        self.check_pair()

    def test_process_loss_before_and_after_commit(self):
        self.record("old","a",T)
        code="""
import sys,os
from app.database.connection import get_connection
from app.services.attendance_service import AttendanceService,RFIDInput,ClockMonitor
t=int(sys.argv[2])
s=AttendanceService(get_connection(sys.argv[1]),'b','d',clock_monitor=ClockMonitor(t,100))
if sys.argv[3]=='before':
    insert=s.records.open
    def crash(*args):
        insert(*args)
        os._exit(71)
    s.records.open=crash
r=s.process(RFIDInput('0001234567','0001234567',t,100,'HID'),action='CHECK_IN')
os._exit(72 if r.outcome=='CHECK_IN' else 73)
"""
        for phase,rc in (("before",71),("after",72)):
            p=subprocess.run([sys.executable,"-c",code,str(self.db),str(U),phase],timeout=30)
            self.assertEqual(p.returncode,rc)
            if phase=="before":
                self.assertEqual(self.states(),[("OPEN",0,T,None)])
                self.assertEqual(self.query("SELECT * FROM attendance_events"),[])
        self.check_pair()
        self.assertEqual(self.tag(U+1,1,"AUTO").outcome,"DUPLICATE")

    def test_hardware_rehearsal_with_simulated_scan(self):
        from tempfile import TemporaryDirectory
        from contextlib import closing
        from scripts.next_day_hardware_test import prepare,verify
        from app.infrastructure.cli_deployment import load_config
        from scripts.windows_autostart import check_config
        from app.database.connection import get_connection
        from app.services.attendance_service import AttendanceService,RFIDInput,ClockMonitor
        uid="0001234567"
        with TemporaryDirectory() as root:
            cfg=load_config(prepare(uid,U,root))
            check_config(cfg.db,cfg.branch,cfg.device)
            self.assertFalse(verify(cfg.db,"BR","001"))
            with closing(get_connection(cfg.db)) as c:
                s=AttendanceService(c,"b","d",clock_monitor=ClockMonitor(U,100))
                self.assertEqual(s.process(RFIDInput(uid,uid,U,100,"HID")).reason,ROLLOVER)
            self.assertTrue(verify(cfg.db,"BR","001"))

    def test_early_arrival_not_another_shift(self):
        self.plans()
        self.tag(T-600,1,"AUTO")
        self.assertEqual(self.tag(T+9*3600-60,2,"AUTO").outcome,"CHECK_OUT")

    def test_early_arrival_before_midnight_does_not_close_old(self):
        self.shift("first","a",D,"09:00","18:00")
        self.shift("night","a",E,"00:00","06:00")
        self.record("old","a",T)
        self.assertEqual(self.tag(ts(D+" 23:50"),1,"AUTO").reason,AMBIGUOUS)
        self.assertEqual(self.states(),[("OPEN",0,T,None)])
