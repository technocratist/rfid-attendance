"""Local-only v11, independent temporary databases, no external delivery."""
import sqlite3
import threading
import tkinter as tk
from dataclasses import replace
from unittest.mock import patch
from time import perf_counter
from uuid import UUID

from test_admin_attendance_review_gui import ReviewFixture,D,E,T,U
from app.services.attendance_alert import AttendanceAlertService,AttendanceAlertSettings,inspect_branch
from app.services.attendance_decision import LeaveService,CorrectionError
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery
from app.infrastructure.attendance_alert_worker import AttendanceAlertWorker
from app.gui.pages.attendance_alerts import headline
from scripts.windows_autostart import instance_lock,AlreadyRunning

H=3600


class Alerts(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.now=T
        self.api=AttendanceAlertService(self.access,now=lambda:self.now)

    def inspect(self,t):
        self.now=t
        return inspect_branch(self.db,"BR",t)[1]

    def events(self,t):
        return [e["event"] for e in self.inspect(t)]

    def shift_a(self):
        self.shift("s","a",D,"09:00","18:00",kind="CONTRACTED")

    def test_threshold_and_restart(self):
        self.shift_a()
        self.assertEqual(self.events(T+59),[])
        self.assertEqual(self.api.summary()[3],0)
        self.assertEqual(self.events(T+60),[])
        self.assertEqual(self.api.summary()[3],1)
        self.assertEqual(self.events(T+599),[])
        change,=self.inspect(T+600)
        UUID(change["event_uuid"])
        self.assertEqual(change["event"],"MISSING_CHECK_IN")
        self.assertIn("미출근 1건",headline(self.api.summary()))
        self.assertEqual(self.events(T+900),[])
        worker=AttendanceAlertWorker(self.db,"BR",clock=lambda:(T+901,100))
        worker.run(once=True)
        self.assertEqual(len(self.api.search()[0]),1)
        self.tag(T+1020,100,"CHECK_IN")
        done,late=self.inspect(T+1020)
        self.assertEqual((done["event"],late["event"]),("CHECK_IN_RESOLVED","LATE_CHECK_IN"))
        self.assertEqual(done["event_uuid"],change["event_uuid"])
        self.assertEqual(done["revision"],2)
        self.assertEqual(self.events(T+1050),[])
        self.assertEqual(len(self.api.search(D,D,"001","SS_GN1","LATE_CHECK_IN","ACTIVE")[0]),1)
        self.assertFalse(self.api.search(E,E)[0])

    def test_exact_minute(self):
        self.shift_a()
        self.tag(T+600,1,"CHECK_IN")
        self.assertEqual(self.events(T+600),["LATE_CHECK_IN"])
        self.assertEqual(self.api.summary()[3],0)

    def test_same_second_writer_commits_after_scan(self):
        self.shift_a()
        self.inspect(T+600)
        self.tag(T+600,1,"CHECK_IN")
        changes=self.inspect(T+630)
        self.assertEqual([x["event"] for x in changes if x["notify"]],["LATE_CHECK_IN"])
        self.assertEqual(len(self.api.search(status="ACTIVE")[0]),1)

    def test_closed_long_once(self):
        self.record("r","a",T,T+12*H)
        self.assertEqual(self.events(T+12*H+1),["LONG_WORKING","CHECK_OUT_RESOLVED"])
        self.assertEqual(self.events(T+12*H+2),[])
        self.assertFalse(self.api.search(status="ACTIVE")[0])

    def test_split_duties(self):
        self.shift("s","a",D,"09:00","12:00")
        self.shift("t","a",D,"15:00","18:00")
        self.record("r","a",T)
        self.assertCountEqual(self.events(T+7*H),["MISSING_CHECK_IN","MISSING_CHECK_OUT"])

    def test_early(self):
        self.shift_a()
        self.tag(T+599,1,"CHECK_IN")
        self.assertEqual(self.events(T+600),[])

    def test_checkout_and_long(self):
        self.shift_a()
        self.tag(T,1,"CHECK_IN")
        self.assertEqual(self.events(T+9*H+1799),[])
        self.assertEqual(self.events(T+9*H+1800),["MISSING_CHECK_OUT"])
        self.assertEqual(self.events(T+12*H),["LONG_WORKING"])
        self.tag(T+12*H+10,12*H+11,"CHECK_OUT")
        before=self.query("SELECT * FROM attendance_events")
        self.assertEqual(len(self.events(T+12*H+11)),2)
        self.assertFalse(self.api.search(status="ACTIVE")[0])
        self.assertEqual(before,self.query("SELECT * FROM attendance_events"))

    def test_manual_and_recurrence(self):
        self.shift_a()
        a,=self.inspect(T+600)
        uid=a["event_uuid"]
        with self.assertRaises(CorrectionError):
            self.api.acknowledge(uid,1,"")
        self.api.acknowledge(uid,1,"직원 확인")
        with self.assertRaises(CorrectionError):
            self.api.acknowledge(uid,1,"중복")
        self.assertEqual(self.events(T+660),[])
        self.record("r","a",T,T+300)
        self.assertEqual(self.events(T+700),[])
        self.write("UPDATE attendance_records SET status='VOID',review_reason='오류' WHERE record_id='r'")
        b,=self.inspect(T+800)
        self.assertNotEqual(uid,b["event_uuid"])

    def test_settings(self):
        self.shift_a()
        old,allowed=self.api.settings()
        self.assertTrue(allowed)
        with self.assertRaises(CorrectionError):
            replace(old,interval=0)
        new=replace(old,notify_in=False,interval=15,missing=5)
        self.api.configure(old,new,"기준 조정")
        self.assertEqual(inspect_branch(self.db,"BR",T+300)[0],15)
        self.tag(T+330,2,"CHECK_IN")
        done,=self.inspect(T+335)
        self.assertFalse(done["notify"])
        with self.assertRaises(CorrectionError):
            self.api.configure(old,new,"충돌")
        logs=AdminAuditQueryService(self.access).load(AuditQuery(category="attendance_alert_settings"))
        self.assertIn("검사 주기",logs.rows[0].detail)
        self.assertEqual(len(AdminAuditQueryService(self.access).load(AuditQuery(category="attendance_alerts")).rows),2)

    def test_permissions_and_disabled(self):
        self.shift_a()
        _,access,_=self.manager()
        old,_=self.api.settings()
        new=replace(old,check_in=False)
        with self.assertRaises(CorrectionError):
            AttendanceAlertService(access).configure(old,new,"권한")
        self.events(T+600)
        self.api.configure(old,new,"미출근 끄기")
        self.assertEqual(self.events(T+610),["ALERT_CANCELLED"])
        self.assertFalse(self.events(T+650))

    def test_holiday(self):
        self.shift_a()
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type)
            VALUES('day','a',?,'OFF')""",(D,))
        self.assertFalse(self.events(T+600))

    def test_leave(self):
        self.shift_a()
        self.events(T+600)
        LeaveService(self.access,now=lambda:T+620).save("a",D,D,"PAID_LEAVE","APPROVED",1,"승인")
        self.assertEqual(self.api.search()[0][0]["status"],"CANCELLED")
        self.assertFalse(self.events(T+650))
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE action='ALERT_CANCELLED'"),[(1,)])

    def test_cancel(self):
        self.shift_a()
        self.events(T+600)
        self.write("UPDATE work_schedules SET status='CANCELLED',revision=revision+1 WHERE schedule_id='s'")
        self.assertEqual(self.events(T+620),["ALERT_CANCELLED"])

    def substitute(self,start,end):
        self.employee("b")
        self.shift_a()
        self.shift("r","b",D,start,end)
        self.write("""INSERT INTO work_schedule_substitutions(substitution_id,original_schedule_id,
            replacement_schedule_id,reason,created_by,workplace_code,reason_code)
            VALUES('link','s','r','test',?,'SS_GN1','PERSONAL')""",(self.owner.admin_id,))

    def test_full_transfer(self):
        self.substitute("09:00","18:00")
        event,=self.inspect(T+600)
        self.assertEqual(event["employee_id"],"b")

    def test_partial(self):
        self.substitute("09:00","12:00")
        event,=self.inspect(T+600)
        self.assertEqual(event["employee_id"],"b")
        event,=self.inspect(T+3*H+600)
        self.assertEqual((event["employee_id"],event["segment_start"]),("a",T+3*H))

    def test_overnight(self):
        self.shift("s","a",D,"22:00","06:00")
        self.record("r","a",T+13*H)
        self.assertEqual(self.events(T+16*H),[])
        self.assertEqual(self.events(T+21*H+1800),["MISSING_CHECK_OUT"])

    def test_continuous(self):
        self.shift("s","a",D,"09:00","12:00")
        self.shift("t","a",D,"12:00","18:00")
        self.record("r","a",T)
        self.assertFalse(self.events(T+4*H))
        event,=self.inspect(T+10*H)
        self.assertEqual(event["schedule_id"],"t")

    def test_next_day_open(self):
        self.shift_a()
        self.shift("n","a",E,"09:00","18:00")
        self.record("r","a",T)
        self.assertIn("MISSING_CHECK_IN",self.events(U+600))

    def test_worker(self):
        worker=AttendanceAlertWorker(self.db,"BR",clock=lambda:(T,0))
        with instance_lock(worker.lock):
            with self.assertRaises(AlreadyRunning):
                worker.run(once=True)
        done=threading.Event()
        def fail():
            done.set()
            raise sqlite3.OperationalError()
        with patch.object(worker,"tick",side_effect=fail):
            t=threading.Thread(target=worker.run,daemon=True)
            t.start()
            self.assertTrue(done.wait(3))
            worker.stop()
            t.join(3)
            self.assertFalse(t.is_alive())
        worker.run(once=True)

    def test_clock(self):
        self.shift_a()
        it=iter([(T,0),(T+2000,1)])
        w=AttendanceAlertWorker(self.db,"BR",clock=lambda:next(it))
        with self.assertRaises(RuntimeError):
            w.tick()
        self.assertFalse(self.api.search()[0])
        self.events(T+600)
        with self.assertRaises(ValueError):
            self.events(T)
        self.assertEqual(len(self.api.search()[0]),1)

    def test_rollback(self):
        self.shift_a()
        with patch("app.repositories.attendance_alert_repository.AuditRepository.append",
                   side_effect=sqlite3.OperationalError()):
            with self.assertRaises(sqlite3.Error):
                self.inspect(T+600)
        self.assertFalse(self.api.search()[0])
        self.assertEqual(self.events(T+610),["MISSING_CHECK_IN"])
        self.integrity()

    def test_concurrent_reader_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        self.shift_a()
        with ThreadPoolExecutor(max_workers=3) as pool:
            tag=pool.submit(self.tag,T+599,1,"CHECK_IN")
            scan=pool.submit(inspect_branch,self.db,"BR",T+599)
            self.api.search()
            self.assertEqual(tag.result().outcome,"CHECK_IN")
            scan.result()
        self.assertEqual(self.events(T+601),[])
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records"),[(1,)])
        self.integrity()

    def test_60(self):
        self.shift_a()
        for i in range(59):
            e="staff"+str(i)
            self.employee(e)
            self.shift(e,e,D,"09:00","18:00")
        start=perf_counter()
        self.assertEqual(len(self.events(T+600)),60)
        self.assertEqual(self.events(T+630),[])
        self.assertEqual(len(self.api.search()[0]),60)
        elapsed=perf_counter()-start
        print(f"60 staff / two scans + search: {elapsed:.4f}s")
        self.assertLess(elapsed,2)

    def test_cli_worker_entry(self):
        import subprocess,sys
        cmd=[sys.executable,"-m","scripts.attendance_alert_worker","--db",str(self.db),
             "--branch-code","BR","--once"]
        p=subprocess.run(cmd,capture_output=True,timeout=30)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertTrue(self.api.search()[1])
        lock=AttendanceAlertWorker(self.db,"BR").lock
        with instance_lock(lock):
            self.assertEqual(subprocess.run(cmd,capture_output=True,timeout=30).returncode,2)

    def test_expired_session(self):
        from app.models.auth import AuthError
        self.access.auth.logout(expected_session=self.access.session)
        with self.assertRaises(AuthError):
            self.api.summary()
        with self.assertRaises(AuthError):
            self.api.settings()

    def test_other_branch(self):
        self.second_branch()
        self.employee("outside",branch="x")
        self.record("outside","outside",T,branch="x")
        self.inspect(T+13*H)
        self.assertFalse(self.api.search()[0])
        self.assertFalse(self.query("SELECT * FROM attendance_alerts"))

    def test_real_retry(self):
        worker=AttendanceAlertWorker(self.db,"BR",clock=lambda:(T,0))
        with patch("app.services.attendance_alert.get_connection",side_effect=sqlite3.OperationalError()):
            with self.assertRaises(sqlite3.OperationalError):
                worker.tick()
        self.assertEqual(worker.tick(),(30,[]))

    def test_gui(self):
        from app.gui.pages.attendance_review import AttendanceReviewPage
        from app.gui.navigation import PAGES
        from app.gui.theme import Theme
        from datetime import date
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("Display required")
        self.addCleanup(root.destroy)
        self.shift_a()
        self.events(T+600)
        spec=next(s for s in PAGES if s.key=="attendance_review")
        p=AttendanceReviewPage(root,Theme(root),spec,None,service=self.queue,
            run=lambda f:f(),today=lambda:date.fromisoformat(E))
        p.pack(fill="both",expand=True)
        p.on_show()
        p.switch(True)
        root.update()
        self.assertEqual(len(p.alerts.rows),1)
        p.alerts.settings()
        p.dialog.close()
        p.alerts.table.tree.selection_set(next(iter(p.alerts.rows)))
        p.alerts.open_record()
        self.assertEqual(p.keyword.get(),"001")
        self.assertIsNone(p.alerts.timer)
