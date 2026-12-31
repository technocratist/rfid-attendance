"""STEP 20.15: role-scoped UID display/search/copy with v8 compatibility."""
from dataclasses import replace
from unittest.mock import Mock
import unittest

from app.gui.pages.cards import CardsPage, row_values
from app.models.auth import AuthError, ADMIN
from app.models.rfid_card import (
    RfidCardInput, RfidCardConflict, RfidCardNotFound, RfidCardPermissionDenied,
    DuplicateCardUID, mask_uid,
)
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.services.rfid_card_service import RfidCardService
from test_admin_rfid_card_core import CardFixture, UID, OTHER_UID, NOW, PASSWORD, NEW_PASSWORD
from test_admin_employment_terms import PROFILE

class UIDPermissionTests(CardFixture):
    VERSION = 8

    def setUp(self):
        super().setUp()
        self.manager = self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        auth = self.auth()
        self.normal_access = AdminSessionAccess(auth, auth.login("manager", NEW_PASSWORD))
        self.normal = RfidCardService(self.normal_access)
        self.assertEqual(self.normal_access.session.role, ADMIN)

    def test_list_and_presentation_include_leading_zeros_only_for_super(self):
        card = self.card()
        short = self.card("ABC", "002")
        self.card("9999994567", "003")
        super_page = self.cards.search()
        normal_page = self.normal.search()
        self.assertTrue(super_page.uid_visible)
        self.assertFalse(normal_page.uid_visible)
        self.assertEqual([i.card.uid for i in super_page.items], [UID, "ABC", "9999994567"])
        self.assertEqual([i.card.uid for i in normal_page.items], [mask_uid(UID), "****", mask_uid(UID)])
        self.assertEqual(row_values(super_page.items[0], reveal_uid=super_page.uid_visible)[0], UID)
        self.assertEqual(row_values(normal_page.items[0], reveal_uid=True)[0], mask_uid(UID))
        self.assertEqual(self.normal.get(card.card_id).uid, mask_uid(UID))
        self.assertEqual(self.normal.get(short.card_id).uid, "****")
        self.assertEqual(self.normal.get_by_number("001")[0].uid, mask_uid(UID))

    def test_search_and_count_do_not_disclose_raw_uid_for_normal(self):
        employee = self.employee()
        c = self.card(UID, "STICKER-001")
        self.card("9999994567", "STICKER-002")
        self.cards.assign(c.card_id, employee.employee_id)
        for term in (UID, UID[:6], UID[-4:], "999999"):
            with self.subTest(term=term):
                result = self.normal.search(keyword=term)
                self.assertEqual((result.total, result.items), (0, ()))
        self.assertEqual(self.cards.search(keyword=UID).total, 1)
        self.assertEqual(self.cards.search(keyword=UID[-4:]).total, 2)
        self.assertEqual(self.normal.search(keyword="STICKER-001").items[0].card.card_id, c.card_id)
        self.assertEqual(self.normal.search(keyword=employee.name).total, 1)
        self.assertEqual(self.normal.search(keyword=employee.employee_code, assigned=True).total, 1)
        self.assertEqual(self.cards.search(sort_by="uid").items[0].card.uid, UID)
        with self.assertRaises(RfidCardPermissionDenied):
            self.normal.search(sort_by="uid")
        for guess in (UID, OTHER_UID, "invalid uid"):
            with self.assertRaises(RfidCardPermissionDenied):
                self.normal.get_by_uid(guess)
        self.assertEqual(self.cards.get_by_uid(UID), c)

    def test_clipboard_authorization_rechecked_and_branch_scoped(self):
        c = self.card()
        self.assertEqual(self.cards.uid_for_copy(c.card_id), UID)
        for card_id in (c.card_id, "missing"):
            with self.assertRaises(RfidCardPermissionDenied):
                self.normal.uid_for_copy(card_id)
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        auth = self.auth("OTHER")
        other = RfidCardService(AdminSessionAccess(auth, auth.login("owner", PASSWORD)))
        with self.assertRaises(RfidCardNotFound):
            other.uid_for_copy(c.card_id)
        self.access.set_admin_active(self.manager.admin_id, is_active=False)
        with self.assertRaises(AuthError):
            self.normal.get(c.card_id)
        self.access.auth.logout()
        with self.assertRaises(AuthError):
            self.cards.uid_for_copy(c.card_id)

    def test_general_card_mutations_keep_optimistic_snapshots_and_database_uid(self):
        c = self.normal.register(RfidCardInput(UID, "001"))
        self.assertEqual(c.uid, mask_uid(UID))
        self.assertEqual(self.normal.update(c.card_id, card_number="001", expected=c), c)
        updated = self.normal.update(c.card_id, card_number="002", expected=c)
        self.assertEqual(updated.uid, mask_uid(UID))
        with self.assertRaises(RfidCardConflict):
            self.normal.set_status(c.card_id, "DISABLED", expected=c)
        off = self.normal.set_status(c.card_id, "DISABLED", expected=updated)
        self.assertEqual(off.uid, mask_uid(UID))
        self.assertEqual(self.normal.set_status(c.card_id, "DISABLED", expected=off), off)
        on = self.normal.set_status(c.card_id,"ENABLED",expected=off)
        self.assertEqual(on.uid,mask_uid(UID))
        self.assertEqual(self.cards.get(c.card_id).uid, UID)
        with self.assertRaises(DuplicateCardUID) as ctx:
            self.normal.register(RfidCardInput(UID,"999"))
        self.assertNotIn(UID, str(ctx.exception))
        audit = self.query("SELECT before_json,after_json,reason FROM audit_logs WHERE target_table='rfid_cards'")
        self.assertNotIn(UID, repr(audit))
        self.assertEqual(self.query("PRAGMA user_version"), [(8,)])
        self.integrity()

    def test_normal_assignment_reassignment_incident_and_employee_enrollment(self):
        e, f = self.employee("001"), self.employee("002")
        c = self.card()
        replacement = self.card(OTHER_UID, "002")
        projected = self.normal.assignment_target(c.card_id).card
        a = self.normal.assign(c.card_id,e.employee_id,expected_card=projected)
        self.assertEqual(self.normal.employee_card_target(e.employee_id).card.uid, mask_uid(UID))
        self.time(NOW+10)
        b = self.normal.reassign(c.card_id,f.employee_id,expected_assignment_id=a.assignment_id,
            reason="move",expected_card=self.normal.assignment_target(c.card_id).card)
        self.time(NOW+20)
        target = self.normal.incident_target(c.card_id)
        self.assertEqual(target.target.card.uid, mask_uid(UID))
        incident = self.normal.report_incident(c.card_id,"LOST",expected=target.target.card,
            expected_assignment_id=b.assignment_id,reason="lost",
            expected_replacement=self.normal.get(replacement.card_id))
        self.assertIsNotNone(incident.replacement_assignment_id)
        self.assertEqual(self.normal.employee_card_target(f.employee_id).card.uid,mask_uid(OTHER_UID))
        self.time(NOW+30)
        assignment=self.normal.register_and_assign(e.employee_id,RfidCardInput("0003333333","003"),
            expected_employee_revision=e.revision)
        self.assertEqual(self.normal.get(assignment.card_id).uid,"****3333")
        self.normal.revoke(assignment.card_id,expected_assignment_id=assignment.assignment_id,
            expected_card=self.normal.get(assignment.card_id),reason="return")
        # Registration+assignment is an atomic employee-service flow, including ordinary admins.
        employee_service=EmployeeService(self.normal_access)
        employee=employee_service.register(replace(PROFILE,employee_code="003"), 
            card=RfidCardInput("0004444444","004"))
        self.assertEqual(self.normal.employee_card_target(employee.employee_id).card.uid,"****4444")
        self.integrity()

    def test_page_copy_uses_service_even_if_ui_flag_stale(self):
        c=self.card()
        page=object.__new__(CardsPage)
        page._ready=lambda:True
        page._uid_visible=True
        page._selected_card=lambda:self.cards.search().items[0]
        page.clipboard_clear=Mock()
        page.clipboard_append=Mock()
        page._message=Mock()
        page.operation=lambda method,*args:getattr(self.cards,method)(*args)
        self.assertTrue(page.copy_uid())
        page.clipboard_append.assert_called_once_with(UID)
        self.assertNotIn(UID,repr(page._message.call_args))
        page.clipboard_clear.reset_mock()
        page.clipboard_append.reset_mock()
        page.operation=lambda method,*args:getattr(self.normal,method)(*args)
        self.assertFalse(page.copy_uid())
        page.clipboard_clear.assert_not_called()
        page.clipboard_append.assert_not_called()
        page._uid_visible=False
        page.operation=Mock()
        self.assertFalse(page.copy_uid())
        page.operation.assert_not_called()


# Reuse the same real desktop bootstrap without inheriting its test methods.
class UIDDesktopTests(CardFixture):
    VERSION=8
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
        self.card()
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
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


    def test_super_then_general_roster_copy_and_search_permissions(self):
        c=self.page.operation("search").items[0].card
        self.page.refresh()
        self.assertEqual(self.page.table.tree.set(c.card_id,"uid"),UID)
        self.page.table.tree.selection_set(c.card_id)
        self.page._buttons()
        self.assertFalse(self.page.copy_uid_button.instate(["disabled"]))
        self.assertTrue(self.page.copy_uid())
        self.assertEqual(self.root.clipboard_get(),UID)
        self.controller.show_login()
        self.root.update()
        self.controller.submit_login("manager",NEW_PASSWORD)
        self.root.update()
        self.controller.app.show_page("cards")
        self.root.update()
        page=self.controller.app.pages["cards"]
        self.assertEqual(page.table.tree.set(c.card_id,"uid"),mask_uid(UID))
        self.assertNotIn("UID",page.search_label.cget("text"))
        page.table.tree.selection_set(c.card_id)
        page._buttons()
        self.assertTrue(page.copy_uid_button.instate(["disabled"]))
        self.assertFalse(page.copy_uid())
        self.assertFalse(page.sort_column("uid"))
        page.keyword.set(UID)
        self.assertTrue(page.refresh())
        self.assertEqual(page._total,0)
