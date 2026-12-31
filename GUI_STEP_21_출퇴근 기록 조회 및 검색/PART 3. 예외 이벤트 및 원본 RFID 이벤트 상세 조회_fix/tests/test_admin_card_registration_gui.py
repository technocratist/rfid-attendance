"""STEP 20.3–20.5: HID framing, registration exclusion, registry and Tk integration."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import subprocess
import json
import sys
import tempfile
import unittest

from app.employee_gui.rfid_input import HIDBuffer
from app.gui.card_registration import RegistrationCapture, RegistrationLock
from app.gui.pages.cards import CardsPage, row_values
from app.models.rfid_card import RfidCardValidationError, RfidCardInput, DuplicateCardUID
from app.models.auth import SessionRequired
from scripts.windows_autostart import instance_lock, AlreadyRunning
from test_admin_rfid_card_core import CardFixture, UID, OTHER_UID
from test_admin_login import PASSWORD


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.t = 100.
        self.uid = ""
        self.status = []
        self.capture = RegistrationCapture(windowing_system="win32",
            on_uid=lambda uid: setattr(self,"uid",uid),
            on_status=lambda msg,ok: self.status.append((msg,ok)),
            buffer=HIDBuffer(monotonic=lambda:self.t))

    def key(self,char="",key=None,state=8):
        return self.capture.key(SimpleNamespace(keysym=key or char,char=char,state=state))

    def scan(self,uid=UID,enter="Return"):
        for char in uid:
            self.assertEqual(self.key(char),"break")
        self.assertEqual(self.key("\r",enter),"break")

    def test_numlock_enter_and_leading_zero(self):
        for key in ("Return","KP_Enter"):
            self.scan("000aBc",key)
            self.assertEqual(self.uid,"000ABC")
            self.assertTrue(self.status[-1][1])

    def test_not_complete_before_enter_and_empty_enter(self):
        self.key("0")
        self.assertEqual(self.uid,"")
        self.key("\r","Return")
        self.assertEqual(self.uid,"0")
        self.key("\r","Return")
        self.assertEqual(self.uid,"")

    def test_invalid_overflow_timeout_and_interruption(self):
        for value in ("123-456","１２３","0"*129):
            self.scan(value)
            self.assertEqual(self.uid,"")
            self.assertFalse(self.status[-1][1])
        self.key("0")
        self.t+=1.5
        self.scan("001")
        self.assertEqual(self.uid,"")
        self.key("0")
        self.capture.focus_lost()
        self.scan("001")
        self.assertEqual(self.uid,"")
        self.capture.reset()
        self.scan()
        self.assertEqual(self.uid,UID)

    def test_keypad_fallback_and_shortcut(self):
        self.key("",key="KP_0")
        self.key("",key="KP_1")
        self.key("\r","KP_Enter")
        self.assertEqual(self.uid,"01")
        self.key("0")
        self.key("a",state=4)
        self.scan("001")
        self.assertEqual(self.uid,"")

    def test_close_disables_capture(self):
        self.capture.close()
        self.scan()
        self.assertEqual(self.uid,"")


class LockTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=self.root/"test.db"
        self.config=self.root/"other"/"cli_config.json"
        self.patch=patch("app.gui.card_registration.ROOT",self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_registration_locks_same_db_and_runtime(self):
        lock=RegistrationLock(self.db,self.config)
        lock.acquire()
        self.addCleanup(lock.close)
        for path in lock.paths:
            with self.assertRaises(AlreadyRunning),instance_lock(path):
                pass
        lock.close()
        lock.close()
        for path in lock.paths:
            with instance_lock(path):
                pass

    def test_partial_acquisition_releases_runtime(self):
        lock=RegistrationLock(self.db,self.config)
        with instance_lock(lock.paths[-1]):
            with self.assertRaises(AlreadyRunning):
                lock.acquire()
            for path in lock.paths[:-1]:
                with instance_lock(path):
                    pass
        lock.acquire()
        lock.close()

    def test_cross_process_and_crash_releases(self):
        lock=RegistrationLock(self.db,self.config)
        script=("from scripts.windows_autostart import instance_lock,AlreadyRunning; "
                "import sys;\ntry:\n with instance_lock(sys.argv[1]): print('acquired',flush=True)\n"
                "except AlreadyRunning: sys.exit(4)\n")
        lock.acquire()
        try:
            proc=subprocess.run([sys.executable,"-c",script,str(lock.paths[-1])],capture_output=True,timeout=15)
            self.assertEqual(proc.returncode,4,proc.stderr)
        finally:
            lock.close()
        script=("from scripts.windows_autostart import instance_lock; import sys,time;\n"
                "with instance_lock(sys.argv[1]):\n print('READY',flush=True); time.sleep(60)\n")
        proc=subprocess.Popen([sys.executable,"-c",script,str(lock.paths[-1])],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(),"READY")
            with self.assertRaises(AlreadyRunning):
                lock.acquire()
        finally:
            proc.kill()
            proc.communicate(timeout=15)
        lock.acquire()
        lock.close()


class RegistryTests(CardFixture):
    def setUp(self):
        super().setUp()
        # Keep real OS locking, but never contend with live attendance runtime.
        root_patch=patch("app.gui.card_registration.ROOT",self.folder)
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def test_search_filter_sort_pagination(self):
        a=self.employee("001",name="김테스트",workplace_code="SS_GN1")
        b=self.employee("002",name="박테스트",workplace_code="BT_GN1")
        one=self.card(UID,"003")
        two=self.card(OTHER_UID,"001")
        three=self.card("0000000001","002","DISABLED")
        self.cards.assign(one.card_id,a.employee_id)
        self.cards.assign(two.card_id,b.employee_id)
        self.assertEqual(self.cards.search(keyword="테스트",assigned=True).total,2)
        self.assertEqual(self.cards.search(keyword="000123").items[0].card.uid,UID)
        self.assertEqual(self.cards.search(keyword="001",workplace="BT_GN1").items[0].card,two)
        self.assertEqual(self.cards.search(assigned=False,status="DISABLED").items[0].card,three)
        self.assertEqual(self.cards.search(workplace="SS_GN1",assigned=True).items[0].card,one)
        self.assertEqual(self.cards.search(workplace="SS_GN1",assigned=False).total,0)
        for descending,expected in ((False,[two,three,one]),(True,[one,three,two])):
            actual=[]
            for i in range(3):
                p=self.cards.search(sort_by="number",descending=descending,limit=1,offset=i)
                self.assertEqual(p.total,3)
                actual.append(p.items[0].card)
            self.assertEqual(actual,expected)
        self.assertEqual(self.cards.search(sort_by="uid").items[0].card,three)
        # NULL employees sort last in both directions.
        for desc in (False,True):
            self.assertEqual(self.cards.search(sort_by="employee",descending=desc).items[-1].card,three)
        self.assertEqual(row_values(self.cards.search(keyword=UID).items[0])[:4],("****"+UID[-4:],"003","김테스트","001"))

    def test_sort_filter_invalid_and_authenticated(self):
        for params in ({"sort_by":"uid; DROP TABLE rfid_cards"},{"sort_by":[]},
                       {"descending":1},{"workplace":"unknown"},{"workplace":[]}):
            with self.subTest(params=params),self.assertRaises(RfidCardValidationError):
                self.cards.search(**params)
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.cards.search()

    def test_registration_has_no_attendance_mutation(self):
        before=self.snapshot()
        data=RfidCardInput(UID,"001")
        card=self.cards.register(data)
        with self.assertRaises(DuplicateCardUID):
            self.cards.register(RfidCardInput(UID,"002"))
        after=self.snapshot()
        self.assertEqual((card.uid,card.card_number),(UID,"001"))
        for table in ("attendance_records","attendance_events","card_assignments"):
            self.assertEqual(after[table],before[table])
        self.assertEqual(len(after["audit"])-len(before["audit"]),1)
        self.integrity()

    def test_employee_gui_supervisor_rejects_registration_lock(self):
        config=self.folder/"cli_config.json"
        config.write_text(json.dumps({"db_path":str(self.db),"branch_code":"BR",
            "device_code":"DEV","mode":"HID","log_dir":"logs","restart_limit":0}),encoding="utf-8")
        lock=RegistrationLock(self.db,config)
        self.assertEqual(lock.paths[0],self.folder.resolve()/".runtime"/"attendance.lock")
        lock.acquire()
        try:
            result=subprocess.run([sys.executable,"attendance_gui.py","--config",str(config),
                "--no-sound","--no-auto-backup"],capture_output=True,timeout=15)
            self.assertEqual(result.returncode,4,result.stderr)
            self.assertIn(b"STARTUP_ALREADY_RUNNING",result.stderr)
        finally:
            lock.close()
        self.assertEqual(self.snapshot()["attendance_events"],[])

    def test_real_cli_rejects_registration_lock(self):
        lock=RegistrationLock(self.db)
        self.assertEqual(lock.paths[0],self.folder.resolve()/".runtime"/"attendance.lock")
        lock.acquire()
        try:
            # run_direct imports ROOT from windows_autostart at call time.
            # Patch only this test subprocess; execute the real script entry.
            bootstrap=(
                "import runpy,sys; from pathlib import Path; "
                "from scripts import windows_autostart; "
                "windows_autostart.ROOT=Path(sys.argv.pop(1)); "
                "sys.argv[0]='attendance_cli.py'; "
                "runpy.run_path('attendance_cli.py',run_name='__main__')"
            )
            result=subprocess.run([sys.executable,"-c",bootstrap,str(self.folder),
                "--db",str(self.db),"--branch-code","BR","--device-code","DEV",
                "--hid","--no-sound","--no-auto-backup"],
                capture_output=True,timeout=15)
            self.assertEqual(result.returncode,4,result.stderr)
            self.assertIn(b"STARTUP_ALREADY_RUNNING",result.stderr)
        finally:
            lock.close()
        self.assertEqual(self.snapshot()["attendance_events"],[])


class PageLifecycleTests(unittest.TestCase):
    """Headless exercise of the same page callbacks as desktop Tk."""
    def page(self):
        page=object.__new__(CardsPage)
        page.operation=Mock()
        page.authorize=Mock()
        page.lock_factory=Mock()
        page._visible=True
        page._branch=("BR","Test")
        page.form=page._lock=None
        page._offset=page._total=0
        for name in ("list_panel","message","table","new_button","prev_button","next_button","branch_label","keyword"):
            setattr(page,name,Mock())
        page.theme=Mock()
        page.reset=Mock(return_value=True)
        return page

    def test_failed_lock_no_form_and_no_service_write(self):
        page=self.page()
        page.lock_factory.return_value.acquire.side_effect=AlreadyRunning()
        with patch("app.gui.pages.cards.CardRegistrationForm") as factory:
            self.assertFalse(page.open_new())
            factory.assert_not_called()
        page.operation.assert_not_called()
        self.assertIsNone(page._lock)

    def test_save_and_release_and_cancelled_confirmation(self):
        page=self.page()
        with patch("app.gui.pages.cards.CardRegistrationForm") as factory:
            form=factory.return_value
            form.saving=False
            form.data.return_value=RfidCardInput(UID,"001")
            self.assertTrue(page.open_new())
            lock=page._lock
            with patch("app.gui.pages.cards.confirm_save",return_value=False):
                self.assertFalse(page.save())
                page.operation.assert_not_called()
                lock.close.assert_not_called()
            with patch("app.gui.pages.cards.confirm_save",return_value=True):
                self.assertTrue(page.save())
            page.operation.assert_called_once_with("register",form.data.return_value)
            lock.close.assert_called_once()
            form.destroy.assert_called_once()
            self.assertIsNone(page.form)

    def test_navigation_during_confirmation_cancels_write(self):
        page=self.page()
        with patch("app.gui.pages.cards.CardRegistrationForm") as factory:
            factory.return_value.saving=False
            self.assertTrue(page.open_new())
            lock=page._lock
            def navigate(*args):
                page.on_hide()
                return True
            with patch("app.gui.pages.cards.confirm_save",side_effect=navigate):
                self.assertFalse(page.save())
            page.operation.assert_not_called()
            lock.close.assert_called_once()

    def test_form_constructor_failure_and_logout_release(self):
        page=self.page()
        with patch("app.gui.pages.cards.CardRegistrationForm",side_effect=RuntimeError):
            self.assertFalse(page.open_new())
        page.lock_factory.return_value.close.assert_called_once()
        page=self.page()
        with patch("app.gui.pages.cards.CardRegistrationForm"):
            self.assertTrue(page.open_new())
            lock=page._lock
            page.on_close()
            page.on_close()
            lock.close.assert_called_once()


class DesktopCardTests(CardFixture):
    def setUp(self):
        import tkinter as tk
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        def cleanup_root():
            try:
                if self.root.winfo_exists():
                    self.root.destroy()
            except tk.TclError:
                pass
        self.addCleanup(cleanup_root)
        super().setUp()
        root_patch=patch("app.gui.card_registration.ROOT",self.folder)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.access.auth.logout()
        from app.gui.context import AdminContext,AdminSettings
        from app.gui.auth_controller import AuthController
        context=AdminContext(AdminSettings(self.db,"BR"),self.access.auth)
        self.controller=AuthController(self.root,self.access.auth,context=context)
        self.addCleanup(self.controller.close)
        self.root.update()
        self.controller.submit_login("owner",PASSWORD)
        self.root.update()
        self.app=self.controller.app
        self.app.show_page("cards")
        self.root.update()
        self.page=self.app.pages["cards"]

    def test_real_form_capture_filter_and_navigation_release(self):
        self.assertTrue(self.page.open_new(), self.page.message.cget("text"))
        self.root.update()
        form=self.page.form
        for char in UID:
            form.capture.key(SimpleNamespace(keysym=char,char=char,state=8))
        form.capture.key(SimpleNamespace(keysym="Return",char="\r",state=8))
        self.assertEqual(form.uid.get(),UID)
        form.number.set("001")
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(self.page.save())
        self.root.update()
        self.assertEqual(len(self.page.table.tree.get_children()),1)
        self.page.keyword.set("not-found")
        self.page.refresh()
        self.assertEqual(self.page._total,0)
        self.page.reset()
        self.page.sort_column("uid")
        self.assertEqual(self.page._total,1)
        self.assertTrue(self.page.open_new(), self.page.message.cget("text"))
        paths=RegistrationLock(self.db).paths
        self.assertEqual(paths[0],self.folder.resolve()/".runtime"/"attendance.lock")
        for path in paths:
            with self.assertRaises(AlreadyRunning),instance_lock(path):
                pass
        self.app.show_page("home")
        self.root.update()
        self.assertIsNone(self.page.form)
        for path in paths:
            with instance_lock(path):
                pass
        self.assertEqual(self.snapshot()["attendance_events"],[])

    def test_real_logout_releases_registration(self):
        self.assertTrue(self.page.open_new(), self.page.message.cget("text"))
        self.controller.show_login()
        self.root.update()
        for path in RegistrationLock(self.db).paths:
            with instance_lock(path):
                pass
