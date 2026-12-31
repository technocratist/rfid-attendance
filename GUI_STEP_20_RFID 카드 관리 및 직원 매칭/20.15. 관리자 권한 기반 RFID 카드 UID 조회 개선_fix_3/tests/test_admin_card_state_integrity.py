"""STEP 20.8-20.10: v8 migration, emergency replacement, raw SQL and GUI guards."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock,patch
import gc
import sqlite3
import unittest

from app.database.card_state_migration import migrate,check_migration
from app.database.admin_roles_migration import MigrationError
from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema,card_state_schema_complete
from app.gui.card_state import make_command
from app.gui.pages.cards import CardsPage
from app.infrastructure.system_clock import ClockMonitor
from app.models.auth import SessionRequired, AuthUnavailable
from app.models.rfid_card import (RfidCardInput, RfidCardConflict, CardAssignmentError, CardStateError,
    RfidCardUnavailable, DuplicateCardUID, RfidCardNotFound, RfidCardValidationError)
from app.models.rfid_input import RFIDInput
from app.services.admin_session_access import AdminSessionAccess
from app.services.attendance_service import AttendanceService
from app.services.backup_service import create_snapshot,verify_snapshot,restore_snapshot
from app.services.rfid_card_service import RfidCardService
from app.cli.error_handler import _reason as safe_reason
from test_admin_rfid_card_core import CardFixture,UID,OTHER_UID,NOW,PASSWORD

THIRD="0001111111"


class MigrationTests(CardFixture):
    def test_migrate_real_history_and_backup_identical(self):
        emp=self.employee();card=self.card();ass=self.cards.assign(card.card_id,emp.employee_id)
        self.tag(NOW+20,120,"CHECK_IN");self.tag(NOW+600,700,"CHECK_OUT")
        self.time(NOW+700);self.cards.revoke(card.card_id,expected_assignment_id=ass.assignment_id,reason="반납")
        tables=[r[0] for r in self.query("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before={t:self.query(f'SELECT * FROM "{t}" ORDER BY rowid') for t in tables}
        self.assertEqual(check_migration(self.db),(7,1))
        result=migrate(self.db)
        self.assertTrue(result.migrated);self.assertTrue(result.backup.is_file())
        self.assertEqual(check_migration(self.db),(8,1))
        for table,rows in before.items():
            self.assertEqual(self.query(f'SELECT * FROM "{table}" ORDER BY rowid'),rows,table)
            self.assertEqual(self.query(f'SELECT * FROM "{table}" ORDER BY rowid',db=result.backup),rows,table)
        self.assertEqual(self.query("PRAGMA user_version",db=result.backup),[(7,)])
        self.assertFalse(migrate(self.db).migrated)
        self.assertEqual(len(list(self.folder.glob("*.pre_v8_*.db"))),1)
        self.integrity()
        # Existing authentication/employee and card services keep working.
        self.assertEqual(self.employees.get(emp.employee_id),emp)
        self.assertEqual(self.cards.get(card.card_id),card)
        self.assertEqual(self.cards.history(card_id=card.card_id).total,1)

    def test_canonical_duplicate_preflight_does_not_modify(self):
        self.card("ABC","001")
        self.write("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('raw','b','abc','002')")
        before=self.snapshot()
        with self.assertRaises(MigrationError):
            migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(7,)])
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(list(self.folder.glob("*.pre_v8_*.db")),[])

    def test_migration_rollback_preserves_original_objects(self):
        card=self.card()
        before=self.snapshot()
        from app.database.card_state_migration import _rebuild
        def fail(conn):
            _rebuild(conn)
            raise RuntimeError("fixture")
        with patch("app.database.card_state_migration._rebuild",side_effect=fail),self.assertRaises(RuntimeError):
            migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(7,)])
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.cards.get(card.card_id),card)
        self.integrity()
        self.assertEqual(len(list(self.folder.glob("*.pre_v8_*.db"))),1)

    def test_v7_graceful_incident_rejection(self):
        card=self.card()
        with self.assertRaises(CardStateError):
            self.cards.report_incident(card.card_id,"DAMAGED",expected=card,expected_assignment_id=None,reason="파손")
        self.assertEqual(self.cards.get(card.card_id),card)


class StateFixture(CardFixture):
    VERSION=8

    def snapshot(self):
        return super().snapshot()|{"incidents":self.query("SELECT * FROM rfid_card_incidents ORDER BY rowid")}

    def tag_uid(self,uid,at,action):
        mono=at-NOW+100
        with closing(get_connection(self.db)) as conn:
            return AttendanceService(conn,"b","d",clock_monitor=ClockMonitor(at,mono)).process(
                RFIDInput(uid,uid,at,mono,"HID"),action=action)

    def incident(self,card,status="LOST",replacement=None):
        current=self.cards.current_assignment(card.card_id)
        return self.cards.report_incident(card.card_id,status,expected=card,
            expected_assignment_id=current.assignment_id if current else None,
            reason="테스트 사고 처리",expected_replacement=replacement)

    def replace(self,card,incident,replacement):
        return self.cards.replace_incident(card.card_id,expected=self.cards.get(card.card_id),
            expected_incident_id=incident.incident_id,expected_replacement=replacement)


class StateTests(StateFixture):
    def test_fresh_schema_and_missing_guard(self):
        with closing(get_connection(self.db)) as conn:
            self.assertTrue(card_state_schema_complete(conn))
            self.assertTrue(supports_attendance_schema(conn))
        self.write("DROP INDEX uq_card_canonical_uid")
        with closing(get_connection(self.db)) as conn:
            self.assertFalse(supports_attendance_schema(conn))
        with self.assertRaises((RfidCardUnavailable,AuthUnavailable)):
            self.card()

    def test_v8_backup_and_restore_incident_data(self):
        employee=self.employee();card=self.card()
        self.cards.assign(card.card_id,employee.employee_id)
        self.time(NOW+10);self.incident(card,"DAMAGED")
        backup=create_snapshot(self.db,self.folder/"snapshots")
        snap=verify_snapshot(backup.snapshot.folder)
        self.assertEqual(snap.schema_version,8)
        target=self.folder/"restored.db"
        restore_snapshot(snap.folder,target)
        self.assertEqual(self.query("SELECT * FROM rfid_card_incidents",db=target),
                         self.query("SELECT * FROM rfid_card_incidents"))
        self.assertEqual(self.query("PRAGMA foreign_key_check",db=target),[])

    def test_disable_restore_assignment_and_attendance(self):
        emp=self.employee();card=self.card();old=self.cards.assign(card.card_id,emp.employee_id)
        disabled=self.cards.set_status(card.card_id,"DISABLED",expected=card,expected_assignment_id=old.assignment_id)
        result=self.tag_uid(UID,NOW+10,"CHECK_IN")
        self.assertEqual((result.outcome,result.reason),("INACTIVE","CARD_DISABLED"))
        self.assertEqual(self.cards.current_assignment(card.card_id),old)
        restored=self.cards.set_status(card.card_id,"ENABLED",expected=disabled,expected_assignment_id=old.assignment_id)
        with self.assertRaises(RfidCardConflict):
            self.cards.set_status(card.card_id,"DISABLED",expected=card)
        self.assertEqual(self.tag_uid(UID,NOW+20,"CHECK_IN").outcome,"CHECK_IN")
        with self.assertRaises(CardStateError):
            self.cards.set_status(card.card_id,"DISABLED",expected=restored)
        self.assertEqual(self.tag_uid(UID,NOW+600,"CHECK_OUT").outcome,"CHECK_OUT")
        self.integrity()

    def test_all_incident_states_block_and_no_resurrection(self):
        for idx,status in enumerate(("LOST","DAMAGED","DEFECTIVE")):
            with self.subTest(status=status):
                card=self.card(f"00000{idx}","00"+str(idx))
                self.time(NOW+idx*100)
                incident=self.incident(card,status)
                self.assertEqual(incident.status,status)
                self.assertEqual(self.cards.search(status=status).total,1)
                result=self.tag_uid(card.uid,NOW+idx*100+10,"CHECK_IN")
                self.assertEqual((result.outcome,result.reason),("INACTIVE","CARD_"+status))
                self.assertEqual(safe_reason(result.reason),result.reason)
                with self.assertRaises(CardStateError):
                    self.cards.set_status(card.card_id,"ENABLED",expected=self.cards.get(card.card_id))
                with self.assertRaises(sqlite3.IntegrityError):
                    self.write("UPDATE rfid_cards SET status='ENABLED' WHERE card_id=?",(card.card_id,))
                self.assertFalse(self.cards.incident_target(card.card_id).replacement_possible)
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records"),[(0,)])
        self.integrity()

    def test_open_shift_atomic_replacement_same_employee_and_original_evidence(self):
        emp=self.employee();card=self.card();replacement=self.card(OTHER_UID,"002")
        old=self.cards.assign(card.card_id,emp.employee_id)
        entered=self.tag_uid(UID,NOW+10,"CHECK_IN")
        self.assertEqual(entered.outcome,"CHECK_IN")
        record=self.query("SELECT * FROM attendance_records")
        self.time(NOW+60)
        inc=self.incident(card,"LOST",replacement)
        self.assertEqual(self.query("SELECT * FROM attendance_records"),record)
        self.assertEqual(self.cards.history(card_id=card.card_id).items[0].returned_at,NOW+60)
        self.assertEqual(self.cards.current_assignment(replacement.card_id).assignment_id,inc.replacement_assignment_id)
        self.assertEqual(self.cards.current_for_employee(emp.employee_id).card_id,replacement.card_id)
        self.assertEqual(self.tag_uid(UID,NOW+70,"CHECK_OUT").reason,"CARD_LOST")
        exited=self.tag_uid(OTHER_UID,NOW+600,"CHECK_OUT")
        self.assertEqual((exited.outcome,exited.record_id),("CHECK_OUT",entered.record_id))
        self.assertEqual(self.query("SELECT check_in_event_id,check_out_event_id FROM attendance_records"),
                         [(entered.event_id,exited.event_id)])
        self.assertEqual(self.query("SELECT assignment_id FROM attendance_events WHERE event_id=?",(entered.event_id,)),
                         [(old.assignment_id,)])
        self.assertEqual(self.query("SELECT assignment_id FROM attendance_events WHERE event_id=?",(exited.event_id,)),
                         [(inc.replacement_assignment_id,)])
        self.integrity()

    def test_report_now_replace_later_with_reused_number(self):
        emp=self.employee();card=self.card();old=self.cards.assign(card.card_id,emp.employee_id)
        self.assertEqual(self.tag_uid(UID,NOW+10,"CHECK_IN").outcome,"CHECK_IN")
        self.time(NOW+20);inc=self.incident(card,"DAMAGED")
        self.assertIsNone(self.cards.current_for_employee(emp.employee_id))
        self.assertEqual(self.cards.get(card.card_id).status,"DAMAGED")
        self.assertEqual(self.tag_uid(UID,NOW+30,"CHECK_OUT").reason,"CARD_DAMAGED")
        self.assertTrue(self.cards.incident_target(card.card_id).replacement_possible)
        replacement=self.card(OTHER_UID,"001")
        self.time(NOW+40);done=self.replace(card,inc,replacement)
        self.assertEqual(done.assignment_id,old.assignment_id)
        self.assertEqual(self.tag_uid(OTHER_UID,NOW+600,"CHECK_OUT").outcome,"CHECK_OUT")
        with self.assertRaises(CardAssignmentError):
            self.replace(card,inc,self.card(THIRD,"003"))
        self.integrity()

    def test_audit_failure_rolls_back_atomic_incident_and_replacement(self):
        emp=self.employee();card=self.card();replacement=self.card(OTHER_UID,"002")
        self.cards.assign(card.card_id,emp.employee_id)
        self.time(NOW+30)
        before=self.snapshot()
        self.write("""CREATE TRIGGER reject_replacement BEFORE INSERT ON audit_logs
          WHEN NEW.reason='RFID_CARD_REPLACEMENT_ASSIGNED' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(RfidCardUnavailable):
            self.incident(card,"DEFECTIVE",replacement)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.cards.get(card.card_id).status,"ENABLED")
        self.integrity()

    def test_later_replacement_failure_keeps_report_committed(self):
        emp=self.employee();other=self.employee("002");card=self.card();replacement=self.card(OTHER_UID,"002")
        self.cards.assign(card.card_id,emp.employee_id)
        self.time(NOW+20);inc=self.incident(card)
        self.cards.assign(replacement.card_id,other.employee_id)
        before=self.snapshot()
        with self.assertRaises(CardAssignmentError):
            self.replace(card,inc,replacement)
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.cards.get(card.card_id).status,"LOST")

    def test_stale_assignment_and_reason_validation(self):
        emp=self.employee();card=self.card();self.cards.assign(card.card_id,emp.employee_id)
        before=self.snapshot()
        with self.assertRaises(RfidCardConflict):
            self.cards.report_incident(card.card_id,"LOST",expected=card,expected_assignment_id=None,reason="분실")
        for reason in ("","a"*501,"\x00"):
            with self.assertRaises(RfidCardValidationError):
                self.cards.report_incident(card.card_id,"LOST",expected=card,
                    expected_assignment_id=self.cards.current_assignment(card.card_id).assignment_id,reason=reason)
        self.assertEqual(self.snapshot(),before)

    def test_intervening_ordinary_assignment_disallows_old_incident(self):
        emp=self.employee();card=self.card();replacement=self.card(OTHER_UID,"002")
        self.cards.assign(card.card_id,emp.employee_id)
        self.time(NOW+10);inc=self.incident(card)
        self.time(NOW+20);other=self.cards.assign(replacement.card_id,emp.employee_id)
        self.time(NOW+30);self.cards.revoke(replacement.card_id,expected_assignment_id=other.assignment_id,reason="반납")
        self.assertFalse(self.cards.incident_target(card.card_id).replacement_possible)
        with self.assertRaises(CardAssignmentError):
            self.replace(card,inc,self.card(THIRD,"003"))

    def test_branch_scope_and_expiry(self):
        card=self.card()
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        auth=self.auth("OTHER");other=RfidCardService(AdminSessionAccess(auth,auth.login("owner",PASSWORD)))
        with self.assertRaises(RfidCardNotFound):
            other.incident_target(card.card_id)
        self.elapsed+=11
        with self.assertRaises(SessionRequired):
            self.incident(card)

    def test_raw_db_uniqueness_and_incident_guards(self):
        emp=self.employee();other=self.employee("002");card=self.card("ABC","001");second=self.card("DEF","002")
        ass=self.cards.assign(card.card_id,emp.employee_id)
        for sql,args in (
            ("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('dup','b',' abc ','003')",()),
            ("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('dup','b','ABC','003')",()),
            ("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('dup','b',?,?,?,?)",(card.card_id,other.employee_id,NOW,self.owner.admin_id)),
            ("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('dup','b',?,?,?,?)",(second.card_id,emp.employee_id,NOW,self.owner.admin_id)),
            ("UPDATE rfid_cards SET status='DEFECTIVE' WHERE card_id=?",(card.card_id,)),
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                self.write(sql,args)
        self.time(NOW+10);inc=self.incident(card)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("DELETE FROM rfid_card_incidents WHERE incident_id=?",(inc.incident_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE rfid_card_incidents SET reason='change' WHERE incident_id=?",(inc.incident_id,))
        self.integrity()

    def test_concurrent_duplicate_registration_and_assignment(self):
        services=[]
        for _ in range(2):
            auth=self.auth();services.append(RfidCardService(AdminSessionAccess(auth,auth.login("owner",PASSWORD))))
        barrier=Barrier(2)
        def register(pair):
            i,svc=pair;barrier.wait(timeout=15)
            try:
                return svc.register(RfidCardInput("abc" if i else " ABC ",f"00{i}"))
            except DuplicateCardUID:
                return None
        # Collect unreachable cycles from previous desktop/Tk tests on the
        # unittest main thread, before starting DB worker threads. Tk variable
        # finalizers may marshal to their owning thread and stall a worker.
        # Leave automatic GC enabled and keep the real DB race unchanged.
        gc.collect()
        with ThreadPoolExecutor(max_workers=2) as pool:
            registered=list(pool.map(register,enumerate(services)))
        self.assertEqual(sum(x is not None for x in registered),1)
        card=next(x for x in registered if x is not None)
        second=self.card("DEF","003");employee=self.employee()
        barrier=Barrier(2)
        def assign(pair):
            c,svc=pair;barrier.wait(timeout=15)
            try:
                return svc.assign(c.card_id,employee.employee_id)
            except CardAssignmentError:
                return None
        # Collect unreachable cycles from previous desktop/Tk tests on the
        # unittest main thread, before starting DB worker threads. Tk variable
        # finalizers may marshal to their owning thread and stall a worker.
        # Leave automatic GC enabled and keep the real DB race unchanged.
        gc.collect()
        with ThreadPoolExecutor(max_workers=2) as pool:
            assigned=list(pool.map(assign,zip((card,second),services)))
        self.assertEqual(sum(x is not None for x in assigned),1)
        self.integrity()

    def test_pure_gui_command_and_old_selection(self):
        emp=self.employee();card=self.card();replacement=self.card(OTHER_UID,"002")
        old=self.cards.assign(card.card_id,emp.employee_id)
        info=self.cards.incident_target(card.card_id)
        command=make_command("incident",info,status="DEFECTIVE",reason="불량",replacement=replacement)
        done=command.execute(lambda method,*a,**kw:getattr(self.cards,method)(*a,**kw))
        self.assertIsNotNone(done.replacement_assignment_id)
        self.assertIn("불량",command.confirmation())
        with self.assertRaises(RfidCardConflict):
            command.execute(lambda method,*a,**kw:getattr(self.cards,method)(*a,**kw))

    def test_page_confirmation_cancel_and_expire_do_not_commit(self):
        a=self.employee();card=self.card();self.cards.assign(card.card_id,a.employee_id)
        info=self.cards.incident_target(card.card_id)
        command=make_command("incident",info,status="LOST",reason="분실")
        page=object.__new__(CardsPage)
        page._visible=True;page._lock=None;page.theme=Mock();page.form=Mock()
        page.form.saving=False;page.form.request.return_value=command
        page.authorize=Mock(side_effect=self.access.require_session)
        page.operation=Mock(side_effect=lambda method,*a,**kw:getattr(self.cards,method)(*a,**kw))
        page._close_form=Mock(side_effect=lambda:setattr(page,"form",None))
        page._message=Mock();page.refresh=Mock(return_value=True)
        page._items={};page._buttons=Mock()
        before=self.snapshot()
        with patch("app.gui.pages.cards.confirm_save",return_value=False):
            self.assertFalse(page.submit_assignment())
        self.assertEqual(self.snapshot(),before)
        def expire(*_args,**_kwargs):
            page._visible=False
            page.form=None
            return True
        with patch("app.gui.pages.cards.confirm_save",side_effect=expire):
            self.assertFalse(page.submit_assignment())
        self.assertEqual(self.snapshot(),before)
        page.operation.assert_not_called()

    def test_concurrent_incident_replacement_only_one_winner(self):
        e=self.employee();card=self.card();self.cards.assign(card.card_id,e.employee_id)
        self.time(NOW+20);incident=self.incident(card)
        retired=self.cards.get(card.card_id)
        replacements=[self.card(OTHER_UID,"002"),self.card(THIRD,"003")]
        services=[]
        for _ in replacements:
            auth=self.auth();services.append(RfidCardService(AdminSessionAccess(auth,auth.login("owner",PASSWORD))))
        barrier=Barrier(2)
        def work(pair):
            svc,replacement=pair;barrier.wait(timeout=15)
            try:
                return svc.replace_incident(card.card_id,expected=retired,
                    expected_incident_id=incident.incident_id,expected_replacement=replacement)
            except (CardAssignmentError,RfidCardConflict):
                return None
        # Collect unreachable cycles from previous desktop/Tk tests on the
        # unittest main thread, before starting DB worker threads. Tk variable
        # finalizers may marshal to their owning thread and stall a worker.
        # Leave automatic GC enabled and keep the real DB race unchanged.
        gc.collect()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(work,zip(services,replacements)))
        self.assertEqual(sum(x is not None for x in results),1)
        self.assertEqual(self.cards.history(employee_id=e.employee_id).total,2)
        self.integrity()


class DesktopTests(StateFixture):
    def test_actual_state_incident_and_replacement_forms(self):
        import tkinter as tk
        try:
            root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        # AuthController.close() owns root destruction after construction.
        # Register one cleanup early, so setup failures also release the root.
        controller = None

        def cleanup_gui():
            if controller is None:
                root.destroy()
            else:
                controller.close()

        self.addCleanup(cleanup_gui)
        from app.gui.context import AdminContext,AdminSettings
        from app.gui.auth_controller import AuthController
        emp=self.employee();card=self.card();replacement=self.card(OTHER_UID,"002")
        self.cards.assign(card.card_id,emp.employee_id)
        self.access.auth.logout()
        ctx=AdminContext(AdminSettings(self.db,"BR"),self.access.auth)
        controller=AuthController(root,self.access.auth,context=ctx)
        root.update();controller.submit_login("owner",PASSWORD);root.update()
        app=controller.app;app.show_page("cards");root.update();page=app.pages["cards"]
        page.table.tree.selection_set(card.card_id);root.update()
        self.assertTrue(page.open_state("state"))
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        root.update()
        self.assertTrue(page.open_state("incident"))
        page.form.status.set("불량");page.form.reason.set("불량 확인")
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        root.update()
        self.assertTrue(page.open_state("replacement"))
        page.form.table.tree.selection_set(replacement.card_id);root.update()
        self.time(NOW+20)
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        self.assertEqual(self.query("SELECT status FROM rfid_cards WHERE card_id=?",(card.card_id,)),[("DEFECTIVE",)])
        self.assertEqual(self.query("SELECT employee_id FROM card_assignments WHERE card_id=? AND returned_at IS NULL",(replacement.card_id,)),[(emp.employee_id,)])


if __name__=="__main__":
    unittest.main()
