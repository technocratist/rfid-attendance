"""STEP 20.11–13: real SQLite transactions and GUI entry-point regressions."""
from dataclasses import replace
from datetime import date
from unittest.mock import patch
import unittest

from app.gui.card_history import history_values
from app.gui.employee_roster import COLUMNS,row_values
from app.infrastructure.system_clock import local_datetime
from app.models.auth import AdminPermissionDenied, SessionRequired
from app.models.rfid_card import (RfidCardInput,RfidCardError,RfidCardConflict,
    RfidCardNotFound,CardAssignmentError,DuplicateCardUID,CardStateError,mask_uid)
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from app.services.rfid_card_service import RfidCardService
from test_admin_rfid_card_core import CardFixture,UID,OTHER_UID,NOW,PASSWORD
from test_admin_employment_terms import PROFILE
from test_admin_login import tk


class IntegrationTests(CardFixture):
    VERSION=8

    def test_enroll_existing_card_and_roster_no_uid_leak(self):
        card=self.card()
        e=self.employees.register(PROFILE,card=card)
        current=self.cards.employee_card_target(e.employee_id)
        self.assertEqual(current.card,card)
        self.assertEqual(current.assignment.assigned_by,self.owner.admin_id)
        row=EmploymentTermService(self.access).roster().items[0]
        cells=dict(zip((col.key for col in COLUMNS),row_values(row),strict=True))
        self.assertEqual(cells["card_number"],card.card_number)
        self.assertEqual(cells["card_uid"],mask_uid(UID))
        self.assertNotIn(UID,str(cells))
        self.assertEqual(self.query("SELECT reason FROM audit_logs WHERE target_table='card_assignments'"),[("RFID_CARD_ASSIGNED",)])
        self.integrity()

    def test_enroll_new_card_atomic_and_attendance(self):
        e=self.employees.register(PROFILE,card=RfidCardInput(UID,"005"))
        self.assertEqual(self.cards.employee_card_target(e.employee_id).card.uid,UID)
        self.tag(NOW+20,120,"CHECK_IN")
        self.tag(NOW+600,700,"CHECK_OUT")
        self.assertEqual(self.query("SELECT employee_id FROM attendance_records"),[(e.employee_id,)])
        self.integrity()

    def test_duplicate_and_stale_choice_rollback_employee_and_audit(self):
        c=self.card()
        holder=self.employee("001")
        self.cards.assign(c.card_id,holder.employee_id)
        before=self.query("SELECT * FROM audit_logs ORDER BY rowid")
        for choice in (c,RfidCardInput(UID,"009"),RfidCardInput(OTHER_UID,"009","DISABLED")):
            with self.subTest(choice=type(choice).__name__), self.assertRaises(RfidCardError):
                self.employees.register(replace(PROFILE,employee_code="002"),card=choice)
            self.assertEqual(self.query("SELECT employee_code FROM employees"),[("001",)])
            self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid"),before)
            self.assertEqual(self.query("SELECT count(*) FROM rfid_cards"),[(1,)])
        self.integrity()

    def test_new_card_assignment_existing_employee_rollback(self):
        e=self.employee()
        with self.assertRaises(RfidCardConflict):
            self.cards.register_and_assign(e.employee_id,RfidCardInput(UID,"003"),
                                           expected_employee_revision=e.revision+1)
        self.assertEqual(self.query("SELECT count(*) FROM rfid_cards"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE target_table='rfid_cards'"),[(0,)])
        a=self.cards.register_and_assign(e.employee_id,RfidCardInput(UID,"003"),
                                         expected_employee_revision=e.revision)
        self.assertEqual(a.employee_id,e.employee_id)
        self.assertEqual(self.cards.employee_card_target(e.employee_id).assignment,a)

    def test_reassign_history_preserves_old_attendance_and_deleted_employee(self):
        e=self.employee("001")
        f=self.employee("002")
        c=self.card()
        a=self.cards.assign(c.card_id,e.employee_id)
        self.tag(NOW+20,120,"CHECK_IN")
        self.tag(NOW+600,700,"CHECK_OUT")
        before=self.query("SELECT * FROM attendance_records")
        self.time(NOW+700)
        b=self.cards.reassign(c.card_id,f.employee_id,expected_assignment_id=a.assignment_id,reason="반납 "+UID)
        self.employees.delete(e.employee_id,expected_revision=e.revision)
        history=self.cards.history_details(card_id=c.card_id)
        self.assertEqual([i.assignment.assignment_id for i in history.items],[b.assignment_id,a.assignment_id])
        old=history.items[1]
        self.assertIn("[삭제됨]",old.employee_name)
        self.assertEqual(old.assignment.returned_at,NOW+700)
        self.assertIn("반납",old.assignment.return_reason)
        self.assertNotIn(UID,str(history_values(old)))
        self.assertIn("owner",old.assigned_by_label)
        self.assertIn("owner",old.returned_by_label)
        self.assertEqual(self.cards.history_details(employee_id=e.employee_id).total,1)
        self.assertEqual(self.cards.history_details(card_id=c.card_id,limit=1,offset=1).items,(old,))
        self.assertEqual(before,self.query("SELECT * FROM attendance_records"))
        self.assertEqual(self.query("SELECT return_reason FROM card_assignments WHERE assignment_id=?",(a.assignment_id,)),[("반납 "+UID,)])
        self.integrity()

    def test_history_period_and_branch_scope(self):
        e=self.employee()
        c=self.card()
        a=self.cards.assign(c.card_id,e.employee_id)
        self.time(NOW+60)
        self.cards.revoke(c.card_id,expected_assignment_id=a.assignment_id,reason="반납")
        day=local_datetime(NOW).date().isoformat()
        with patch("app.infrastructure.system_clock.today_kst",return_value=date(2027,1,31)):
            self.assertEqual(self.cards.history_details(card_id=c.card_id,start=day,end=day).total,1)
            self.assertEqual(self.cards.history_details(card_id=c.card_id,start="2027-01-01").total,0)
            for opts in (dict(start="2030-01-01"),dict(start="2027-01-02",end="2027-01-01"),dict(start="20270101")):
                with self.assertRaises(RfidCardError):
                    self.cards.history_details(card_id=c.card_id,**opts)
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.write("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('other-card','other','ABC','009')")
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('other-e','other','009','Other','2020-01-01')")
        with self.assertRaises(RfidCardNotFound):
            self.cards.history_details(card_id="other-card")
        with self.assertRaises(CardAssignmentError):
            self.cards.history_details(employee_id="other-e")
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.cards.history_details(card_id=c.card_id)

    def test_audit_events_specific_filter_and_employee_scope(self):
        e=self.employee("001")
        f=self.employee("002")
        c=self.card()
        a=self.cards.assign(c.card_id,e.employee_id)
        self.time(NOW+1)
        b=self.cards.reassign(c.card_id,f.employee_id,expected_assignment_id=a.assignment_id,reason="민감정보 "+UID)
        self.cards.revoke(c.card_id,expected_assignment_id=b.assignment_id,reason="반납")
        c=self.cards.set_status(c.card_id,"DISABLED",expected=c)
        self.cards.set_status(c.card_id,"ENABLED",expected=c)
        viewer=AdminAuditQueryService(self.access)
        for reason in ("RFID_CARD_CREATED","RFID_CARD_ASSIGNED","RFID_CARD_REASSIGNED_RETURN",
                       "RFID_CARD_REASSIGNED","RFID_CARD_REVOKED","RFID_CARD_DEACTIVATED","RFID_CARD_ACTIVATED"):
            with self.subTest(reason=reason):
                rows=viewer.load(AuditQuery(action=reason)).rows
                self.assertEqual(len(rows),1)
                self.assertNotIn(UID,str(rows))
                self.assertNotIn("민감정보",str(rows))
        rows=viewer.load(AuditQuery(category="card_assignments",employee_id=e.employee_id)).rows
        self.assertEqual(len(rows),2)
        self.assertEqual({r.event for r in rows},{"카드 할당","재할당 전 회수"})
        self.assertEqual(len(viewer.load(AuditQuery(category="rfid_cards")).rows),3)
        self.assertEqual(viewer.load(AuditQuery(action="RFID_CARD_CREATED",category="employees")).rows,())
        self.assertEqual(len(viewer.load(AuditQuery(action="RFID_CARD_ASSIGNED",search="owner")).rows),1)

    def test_incident_audit_and_replacement_history(self):
        e=self.employee("001")
        c=self.card()
        replacement=self.card(OTHER_UID,"002")
        a=self.cards.assign(c.card_id,e.employee_id)
        self.time(NOW+10)
        self.cards.report_incident(c.card_id,"LOST",expected=c,expected_assignment_id=a.assignment_id,
                                  reason="분실 "+UID,expected_replacement=replacement)
        damaged=self.card("0003333333","003")
        self.cards.report_incident(damaged.card_id,"DAMAGED",
            expected=damaged,expected_assignment_id=None,reason="파손")
        broken=self.card("0004444444","004")
        self.cards.report_incident(broken.card_id,"DEFECTIVE",expected=broken,
                                   expected_assignment_id=None,reason="불량")
        history=self.cards.history_details(employee_id=e.employee_id)
        self.assertEqual(history.total,2)
        self.assertEqual(history.items[0].assignment_event,"RFID_CARD_REPLACEMENT_ASSIGNED")
        self.assertEqual(history.items[1].card.status,"LOST")
        viewer=AdminAuditQueryService(self.access)
        for event in ("RFID_CARD_LOST","RFID_CARD_DAMAGED","RFID_CARD_DEFECTIVE",
                      "RFID_CARD_INCIDENT_RETURN","RFID_CARD_REPLACEMENT_ASSIGNED"):
            rows=viewer.load(AuditQuery(action=event)).rows
            self.assertEqual(len(rows),1,event)
            self.assertNotIn(UID,str(rows))
        self.integrity()

    def test_raw_legacy_card_audit_values_hidden_and_new_sticker_private(self):
        import json
        c=self.card(UID,UID)
        row=self.query("SELECT after_json FROM audit_logs WHERE reason='RFID_CARD_CREATED'")[0][0]
        self.assertNotIn(UID,row)
        changed=self.cards.update(c.card_id,card_number=OTHER_UID,expected=c)
        raw=self.query("SELECT after_json FROM audit_logs WHERE reason='RFID_CARD_UPDATED'")[0][0]
        self.assertNotIn(OTHER_UID,raw)
        self.assertIn("card_number",json.loads(raw)["_changed_fields"])
        self.write("""INSERT INTO audit_logs(audit_id,branch_id,admin_id,actor_type,action,target_table,
                    target_id,after_json,reason) VALUES('legacy-secret','b',?,'ADMIN','UPDATE','rfid_cards',?,?,'legacy private value')""",
                   (self.owner.admin_id,changed.card_id,json.dumps({"uid":UID,"card_number":OTHER_UID,
                    "return_reason":"legacy private value","status":"ENABLED","_changed_fields":["uid","card_number"]})))
        rows=AdminAuditQueryService(self.access).load(AuditQuery(category="rfid_cards")).rows
        self.assertNotIn(UID,str(rows))
        self.assertNotIn(OTHER_UID,str(rows))
        self.assertNotIn("legacy private value",str(rows))

    def test_general_admin_history_allowed_audit_denied(self):
        e=self.employee()
        c=self.card()
        self.cards.assign(c.card_id,e.employee_id)
        self.access.register_additional_admin("manager","Manager",PASSWORD,PASSWORD)
        auth=self.auth()
        access=AdminSessionAccess(auth,auth.login("manager",PASSWORD))
        self.assertEqual(RfidCardService(access).history_details(card_id=c.card_id).total,1)
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(access).load(AuditQuery(category="rfid_cards"))

    def test_sort_and_cards_without_assignments(self):
        e=self.employee("001")
        f=self.employee("002")
        one=self.card(UID,"009")
        two=self.card(OTHER_UID,"002")
        self.cards.assign(one.card_id,e.employee_id)
        self.cards.assign(two.card_id,f.employee_id)
        third=self.employee("003")
        terms=EmploymentTermService(self.access)
        self.assertEqual([x.employee.employee_code for x in terms.roster(sort_by="card_number").items],["002","001","003"])
        self.assertIsNone(terms.roster(sort_by="card_number").items[-1].card)
        self.assertEqual(mask_uid("012"),"****")
        self.assertEqual(mask_uid("0001234567"),"****4567")

    def test_audit_failure_rolls_back_both_employee_and_card(self):
        before=self.query("SELECT * FROM audit_logs ORDER BY rowid")
        from app.repositories.audit_repository import AuditRepository
        original=AuditRepository.append
        def fail(repo,**kwargs):
            if kwargs["table"]=="card_assignments":
                raise RuntimeError("injected audit failure")
            return original(repo,**kwargs)
        with patch.object(AuditRepository,"append",fail),self.assertRaises(RuntimeError):
            self.employees.register(PROFILE,card=RfidCardInput(UID,"012"))
        self.assertEqual(self.query("SELECT count(*) FROM employees"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM rfid_cards"),[(0,)])
        # Fatal infrastructure failure may revoke the session and record that
        # security event in a separate transaction. Only business rows roll back.
        self.assertEqual(self.query("SELECT * FROM audit_logs WHERE target_table IN ('employees','rfid_cards','card_assignments')"),[])
        self.assertTrue(all(row in self.query("SELECT * FROM audit_logs") for row in before))


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealCardGuiTests(CardFixture):
    VERSION=8

    def setUp(self):
        super().setUp()
        # Real lock semantics, isolated from the live attendance launcher.
        root_patch=patch("app.gui.card_registration.ROOT",self.folder)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        try:
            self.root=tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(lambda:self.assertFalse(self.errors))
        self.c=self.card()
        self.access.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        self.controller=AuthController(self.root,self.access.auth,initial="employees",
            context=AdminContext(AdminSettings(self.db,"BR"),self.access.auth))
        self.addCleanup(self.controller.close)
        self.assertIsNone(self.controller.submit_login("owner",PASSWORD))
        self.root.geometry("1200x800")
        self.root.update()
        self.app=self.controller.app
        self.page=self.app.pages["employees"]

    def fill(self):
        from app.models.employee import WORKPLACES
        self.assertTrue(self.page.open_new())
        form=self.page.form
        for key,value in (("employee_code","001"),("name","테스트"),("phone","01012345678"),
                          ("position","아르바이트"),("workplace_code",WORKPLACES["SS_GN1"]),
                          ("hired_on","2026-01-01")):
            form.values[key].set(value)
        return form

    def test_select_existing_register_then_history_and_revoke(self):
        form=self.fill()
        def choose(dialog):
            self.assertEqual(dialog.table.tree.set(self.c.card_id,"uid"),mask_uid(UID))
            dialog.table.tree.selection_set(self.c.card_id)
            dialog.select()
            return dialog.result
        with patch("app.gui.card_history.CardChoiceDialog.show",choose):
            self.assertTrue(self.page._choose_employee_card(False))
        self.assertIsNotNone(form.card_choice)
        self.assertNotIn(UID,form.card_summary.cget("text"))
        with patch("app.gui.pages.employees.confirm_save",return_value=True):
            self.assertTrue(self.page.save())
        eid=self.page.table.selected_ids()[0]
        self.assertEqual(self.page.table.tree.set(eid,"card_uid"),mask_uid(UID))
        self.assertTrue(self.page.open_detail())
        def revoke(dialog):
            self.assertEqual(dialog.total,1)
            self.assertIn(mask_uid(UID),dialog.current.cget("text"))
            with patch("app.gui.card_history.ask_text",return_value="반납"),patch(
                    "app.gui.card_history.confirm_save",return_value=True):
                dialog.revoke()
            self.assertIsNone(dialog.target)
            self.assertEqual(dialog.total,1)
            dialog.cancel()
        with patch("app.gui.card_history.CardHistoryDialog.show",revoke):
            self.assertTrue(self.page._open_employee_cards())
        self.assertTrue(self.page._return_from_terms())
        self.assertEqual(self.page.table.tree.set(eid,"card_status"),"미할당")
        self.app.show_page("cards")
        page=self.app.pages["cards"]
        page.table.tree.selection_set(self.c.card_id)
        def history(dialog):
            self.assertEqual(dialog.total,1)
            self.assertEqual(dialog.table.tree.get_children(),tuple(dialog._rows))
            dialog.cancel()
        with patch("app.gui.card_history.CardHistoryDialog.show",history):
            self.assertTrue(page.open_history())
        self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(0,)])

    def test_new_card_draft_hid_cancel_then_lock_released(self):
        from types import SimpleNamespace
        from app.gui.card_registration import RegistrationLock
        from scripts.windows_autostart import instance_lock,AlreadyRunning
        form=self.fill()
        paths=RegistrationLock(self.db).paths
        self.assertEqual(paths[0], self.folder.resolve()/".runtime"/"attendance.lock")
        def scan(dialog):
            for path in paths:
                with self.assertRaises(AlreadyRunning),instance_lock(path):
                    pass
            for char in OTHER_UID:
                dialog.form.capture.key(SimpleNamespace(keysym=char,char=char,state=8))
            dialog.form.capture.key(SimpleNamespace(keysym="Return",char="\r",state=8))
            dialog.form.number.set("002")
            dialog.select()
            return dialog.result
        with patch("app.gui.card_history.NewCardDraftDialog.show",scan):
            self.assertTrue(self.page._choose_employee_card(True))
        for path in paths:
            with instance_lock(path):
                pass
        self.assertEqual(form.card_choice.uid,OTHER_UID)
        self.assertTrue(self.page.cancel())
        self.assertEqual(self.query("SELECT count(*) FROM employees"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM rfid_cards"),[(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(0,)])


if __name__=="__main__":
    unittest.main()
