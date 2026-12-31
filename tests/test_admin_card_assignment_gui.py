"""STEP 20.6–20.7: employee lookup, handoff command, page + live SQLite regression."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from unittest.mock import Mock, patch
import unittest

from app.gui.card_assignment import make_command, check_action, employee_row
from app.gui.pages.cards import CardsPage
from app.models.auth import SessionRequired
from app.models.rfid_card import (CardAssignmentError, CardStateError, RfidCardConflict,
                                  RfidCardNotFound, RfidCardUnavailable,RfidCardValidationError)
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.services.rfid_card_policy import candidate_block_reason
from app.services.rfid_card_service import RfidCardService
from test_admin_rfid_card_core import CardFixture, UID, OTHER_UID
from test_admin_employee_management import NOW
from test_admin_employment_terms import PROFILE
from test_admin_login import PASSWORD


class HandoffTests(CardFixture):
    def candidate(self,employee):
        items=self.cards.assignment_employees(keyword=employee.employee_code).items
        return next(item for item in items if item.employee_id==employee.employee_id)

    def command(self,mode,card,employee=None,reason=None):
        page=self.cards.assignment_employees()
        return make_command(mode,self.cards.assignment_target(card.card_id),
            self.candidate(employee) if employee is not None else None,today=page.today,reason=reason)

    def execute(self,command):
        return command.execute(lambda method,*a,**kw:getattr(self.cards,method)(*a,**kw))

    def test_candidate_search_pagination_and_current_card(self):
        a=self.employee("001",name="김테스트",workplace_code="SS_GN1")
        b=self.employee("002",name="김테스트",workplace_code="BT_GN1")
        c=self.employee("003",name="다른직원",status="INACTIVE")
        card=self.card()
        self.cards.assign(card.card_id,a.employee_id)
        self.cards.set_status(card.card_id,"DISABLED",expected=card)
        first=self.cards.assignment_employees(keyword="김테스트",limit=1)
        self.assertEqual(first.total,2)
        self.assertEqual(first.items[0].employee_id,a.employee_id)
        second=self.cards.assignment_employees(keyword="김테스트",limit=1,offset=1)
        self.assertEqual(second.items[0].employee_id,b.employee_id)
        item=first.items[0]
        self.assertEqual((item.current_card_id,item.current_card_number,item.current_card_status),
                         (card.card_id,"001","DISABLED"))
        self.assertIn("001",employee_row(item,first.today)[4])
        self.assertIsNotNone(candidate_block_reason(item,first.today))
        self.assertIsNone(candidate_block_reason(second.items[0],first.today))
        self.assertEqual(self.cards.assignment_employees(keyword="%").total,0)
        self.assertEqual(self.cards.assignment_employees(keyword="002").items[0].employee_id,b.employee_id)
        self.assertIsNotNone(candidate_block_reason(self.candidate(c),first.today))

    def test_candidate_hire_resignation_deleted_and_open_work(self):
        normal=self.employee("001")
        future=self.employee("002",hired_on="2027-01-01")
        inactive=self.employee("003",status="INACTIVE")
        resigned=self.employee("004",status="RESIGNED",resigned_on="2026-02-01")
        expired=self.employee("005",resigned_on="2026-02-01")
        deleted=self.employee("006")
        self.employees.delete(deleted.employee_id,expected_revision=deleted.revision)
        card=self.card()
        self.cards.assign(card.card_id,normal.employee_id)
        self.assertEqual(self.tag(NOW+10,110,"CHECK_IN").outcome,"CHECK_IN")
        page=self.cards.assignment_employees()
        self.assertEqual(page.total,5)
        for item in page.items:
            self.assertIsNotNone(candidate_block_reason(item,page.today))
        self.assertTrue(self.candidate(normal).open_attendance)
        self.assertTrue(self.cards.assignment_target(card.card_id).open_attendance)
        with self.assertRaises(CardAssignmentError):
            self.command("revoke",card,reason="퇴직")

    def test_target_and_assignment_admin_timestamps_revoke_reuse(self):
        a=self.employee("001"); b=self.employee("002")
        card=self.card()
        first=self.execute(self.command("assign",card,a))
        target=self.cards.assignment_target(card.card_id)
        self.assertEqual(target.employee_code,a.employee_code)
        self.assertEqual(target.assignment,first)
        self.assertIn("owner",target.assigned_by_label)
        self.assertEqual(first.assigned_at,NOW)
        self.assertEqual(first.assigned_by,self.owner.admin_id)
        self.assertEqual(self.cards.current_for_employee(a.employee_id),first)
        self.time(NOW+60)
        closed=self.execute(self.command("revoke",card,reason="퇴직으로 반납"))
        self.assertEqual(closed.returned_at,NOW+60)
        self.assertEqual(closed.returned_by,self.owner.admin_id)
        self.assertEqual(closed.return_reason,"퇴직으로 반납")
        self.assertIsNone(self.cards.current_for_employee(a.employee_id))
        self.assertIsNone(self.cards.assignment_target(card.card_id).assignment)
        self.time(NOW+90)
        second=self.execute(self.command("assign",card,b))
        self.assertNotEqual(first.assignment_id,second.assignment_id)
        self.assertEqual(self.cards.history(card_id=card.card_id).total,2)
        self.integrity()

    def test_reassign_keeps_previous_attendance_and_atomic_handoff(self):
        old=self.employee("001"); new=self.employee("002")
        card=self.card()
        first=self.execute(self.command("assign",card,old))
        self.assertEqual(self.tag(NOW+10,110,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        before=self.snapshot()
        self.time(NOW+700)
        second=self.execute(self.command("reassign",card,new,reason="인사이동"))
        after=self.snapshot()
        for table in ("attendance_records","attendance_events","rfid_cards"):
            self.assertEqual(before[table],after[table])
        history=self.cards.history(card_id=card.card_id).items
        self.assertEqual(history[0],second)
        self.assertEqual(history[1].assignment_id,first.assignment_id)
        self.assertEqual(history[1].returned_at,second.assigned_at)
        self.assertEqual(history[1].return_reason,"인사이동")
        self.assertEqual(history[1].returned_by,self.owner.admin_id)
        self.assertEqual(second.employee_id,new.employee_id)
        self.assertEqual(self.query("SELECT employee_id FROM attendance_records"),[(old.employee_id,)])
        self.assertEqual(self.tag(NOW+710,810,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+1300,1400,"CHECK_OUT").outcome,"CHECK_OUT")
        self.assertEqual(set(self.query("SELECT employee_id FROM attendance_records")),{
            (old.employee_id,),(new.employee_id,)})
        self.assertEqual(self.query("SELECT DISTINCT assignment_id FROM attendance_events ORDER BY rowid"),
                         [(first.assignment_id,),(second.assignment_id,)])
        self.integrity()

    def test_failed_reassignment_audit_rolls_back_and_retains_old_holder(self):
        a=self.employee(); b=self.employee("002"); card=self.card()
        first=self.execute(self.command("assign",card,a))
        self.time(NOW+60)
        command=self.command("reassign",card,b,reason="업무 이동")
        before=self.snapshot()
        self.write("""CREATE TRIGGER fail_handoff_audit BEFORE INSERT ON audit_logs
            WHEN NEW.reason='RFID_CARD_REASSIGNED'
            BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(RfidCardUnavailable):
            self.execute(command)
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.cards.current_assignment(card.card_id),first)
        self.integrity()

    def test_duplicate_disabled_invalid_reason_and_same_employee(self):
        a=self.employee(); b=self.employee("002"); c=self.card(); d=self.card(OTHER_UID,"002")
        self.execute(self.command("assign",c,a))
        self.execute(self.command("assign",d,b))
        before=self.snapshot()
        for mode,card,e,reason in (
            ("assign",c,b,None),("reassign",c,a,"변경"),("reassign",c,b,"변경"),
            ("revoke",c,None,""),("revoke",c,None,"\x00"),("revoke",c,None,"a"*501)):
            with self.subTest(mode=mode,reason_length=len(reason or "")),self.assertRaises((CardAssignmentError,RfidCardValidationError)):
                self.command(mode,card,e,reason)
        self.assertEqual(self.snapshot(),before)
        disabled=self.card("AB","003","DISABLED")
        with self.assertRaises(CardStateError):
            self.command("assign",disabled,a)

    def test_stale_assignment_and_card_snapshot(self):
        a=self.employee(); b=self.employee("002"); c=self.card()
        old_command=self.command("assign",c,a)
        changed=self.cards.update(c.card_id,card_number="007",expected=c)
        with self.assertRaises(RfidCardConflict):
            self.execute(old_command)
        ass=self.execute(self.command("assign",changed,a))
        first_revoke=self.command("revoke",changed,reason="취소")
        self.time(NOW+30)
        newer=self.execute(self.command("reassign",changed,b,reason="변경"))
        before=self.snapshot()
        with self.assertRaises(RfidCardConflict):
            self.execute(first_revoke)
        self.assertEqual(self.snapshot(),before)
        self.assertNotEqual(ass.assignment_id,newer.assignment_id)

    def test_stale_employee_revision_and_new_assignment_race(self):
        a=self.employee(); c=self.card(); d=self.card(OTHER_UID,"002")
        command=self.command("assign",c,a)
        self.employees.update(a.employee_id,replace(a.as_input(),name="변경 직원"),expected_revision=a.revision)
        with self.assertRaises(RfidCardConflict):
            self.execute(command)
        command=self.command("assign",c,self.employees.get(a.employee_id))
        self.cards.assign(d.card_id,a.employee_id)
        before=self.snapshot()
        with self.assertRaises(CardAssignmentError):
            self.execute(command)
        self.assertEqual(self.snapshot(),before)

    def test_branch_isolation_and_expired_session(self):
        a=self.employee(); c=self.card()
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        auth=self.auth("OTHER")
        access=AdminSessionAccess(auth,auth.login("owner",PASSWORD))
        other=RfidCardService(access)
        other_emp=EmployeeService(access).register(replace(PROFILE,employee_code="001"))
        self.assertEqual([x.employee_id for x in other.assignment_employees().items],[other_emp.employee_id])
        self.assertNotIn(other_emp.employee_id,[x.employee_id for x in self.cards.assignment_employees().items])
        with self.assertRaises(RfidCardNotFound):
            other.assignment_target(c.card_id)
        command=self.command("assign",c,a)
        before=self.snapshot()
        self.elapsed+=11
        with self.assertRaises(SessionRequired):
            self.execute(command)
        self.assertEqual(self.snapshot(),before)
        with self.assertRaises(SessionRequired):
            self.cards.assignment_employees()

    def test_query_validation(self):
        for params in ({"keyword":None},{"keyword":"a"*129},{"limit":False},{"offset":-1}):
            with self.subTest(params=params),self.assertRaises(RfidCardValidationError):
                self.cards.assignment_employees(**params)

    def test_two_concurrent_confirmed_writes_only_one_winner(self):
        a=self.employee(); b=self.employee("002"); c=self.card()
        commands=[self.command("assign",c,e) for e in (a,b)]
        # Prepare separate authenticated sessions sequentially: the race is
        # specifically the assignment transaction, not the login limiter.
        services=[]
        for _ in commands:
            auth=self.auth()
            services.append(RfidCardService(AdminSessionAccess(auth,auth.login("owner",PASSWORD))))
        barrier=Barrier(2)
        def work(pair):
            command,service=pair
            barrier.wait(timeout=15)
            try:
                return command.execute(lambda method,*args,**kwargs:getattr(service,method)(*args,**kwargs))
            except (CardAssignmentError,RfidCardConflict):
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(work,zip(commands,services)))
        self.assertEqual(sum(result is not None for result in results),1)
        self.assertEqual(self.cards.history(card_id=c.card_id).total,1)
        self.integrity()


class PageHandoffTests(CardFixture):
    candidate=HandoffTests.candidate
    command=HandoffTests.command

    def page(self,card):
        page=object.__new__(CardsPage)
        page.operation=Mock(side_effect=lambda method,*a,**kw:getattr(self.cards,method)(*a,**kw))
        page.authorize=Mock(side_effect=self.access.require_session)
        page._visible=True
        page._branch=("BR","Test")
        page._offset=page._total=0
        page.form=page._lock=None
        page._items={card.card_id:self.cards.search(keyword=card.uid).items[0]}
        for widget in ("list_panel","message","table","new_button","prev_button","next_button","branch_label","keyword"):
            setattr(page,widget,Mock())
        page.table.tree.selection.return_value=(card.card_id,)
        page.theme=Mock()
        page.refresh=Mock(return_value=True)
        page.lock_factory=Mock()
        return page

    def mocked_form(self,command):
        form=Mock()
        form.saving=False
        form.request.return_value=command
        form.set_busy.side_effect=lambda busy:setattr(form,"saving",busy)
        return form

    def test_open_confirmation_cancel_then_commit(self):
        a=self.employee(); card=self.card()
        command=self.command("assign",card,a)
        page=self.page(card)
        form=self.mocked_form(command)
        with patch("app.gui.pages.cards.CardAssignmentForm",return_value=form):
            self.assertTrue(page.open_assignment("assign"))
        page.lock_factory.assert_not_called()
        self.assertEqual(self.snapshot()["card_assignments"],[])
        with patch("app.gui.pages.cards.confirm_save",return_value=False):
            self.assertFalse(page.submit_assignment())
        self.assertEqual(self.snapshot()["card_assignments"],[])
        self.assertIs(page.form,form)
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        self.assertIsNone(page.form)
        form.destroy.assert_called_once()
        page.refresh.assert_called_once()
        self.assertEqual(self.cards.current_assignment(card.card_id).employee_id,a.employee_id)

    def test_navigating_or_expiring_during_confirmation_no_write(self):
        a=self.employee(); card=self.card()
        for trigger in ("hide","expire"):
            with self.subTest(trigger=trigger):
                page=self.page(card)
                page.form=self.mocked_form(self.command("assign",card,a))
                def confirm(*args,**kwargs):
                    if trigger=="hide":
                        page.on_hide()
                    else:
                        self.elapsed+=11
                    return True
                with patch("app.gui.pages.cards.confirm_save",side_effect=confirm):
                    self.assertFalse(page.submit_assignment())
                self.assertEqual(self.query("SELECT count(*) FROM card_assignments"),[(0,)])
                self.assertIsNone(page.form)

    def test_stale_registry_selection_not_opened(self):
        a=self.employee(); card=self.card()
        page=self.page(card)
        self.cards.assign(card.card_id,a.employee_id)
        with patch("app.gui.pages.cards.CardAssignmentForm") as form:
            self.assertFalse(page.open_assignment("assign"))
            form.assert_not_called()
        self.assertIsNone(page.form)
        page.refresh.assert_called_once()

    def test_save_failure_and_success_read_failure_are_distinct(self):
        a=self.employee(); card=self.card()
        page=self.page(card)
        command=self.command("assign",card,a)
        page.form=self.mocked_form(command)
        # Audit failure after proposed insert must not close the form or claim success.
        self.write("""CREATE TRIGGER reject_new_assign BEFORE INSERT ON audit_logs
            WHEN NEW.reason='RFID_CARD_ASSIGNED' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertFalse(page.submit_assignment())
        self.assertEqual(self.snapshot()["card_assignments"],[])
        self.assertIsNotNone(page.form)
        self.write("DROP TRIGGER reject_new_assign")
        page.refresh.return_value=False
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        self.assertIsNone(page.form)
        self.assertIn("갱신 실패",page.message.configure.call_args.kwargs["text"])
        self.assertEqual(self.cards.current_assignment(card.card_id).employee_id,a.employee_id)

    def test_live_conflict_closes_form_and_refreshes(self):
        a=self.employee(); b=self.employee("002"); card=self.card()
        page=self.page(card)
        page.form=self.mocked_form(self.command("assign",card,a))
        self.cards.update(card.card_id,card_number="005",expected=card)
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertFalse(page.submit_assignment())
        self.assertIsNone(page.form)
        page.refresh.assert_called_once()
        self.assertIsNone(self.cards.current_assignment(card.card_id))


class DesktopAssignmentTests(CardFixture):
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
        self.a=self.employee("001",name="김테스트")
        self.b=self.employee("002",name="박테스트")
        self.card_a=self.card()
        self.card_b=self.card(OTHER_UID,"002")
        self.cards.assign(self.card_b.card_id,self.b.employee_id)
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
        self.cards=RfidCardService(AdminSessionAccess(self.access.auth,self.access.auth.require_session()))

    def select_card(self,card):
        self.page.table.tree.selection_set(card.card_id)
        self.root.update()

    def select_employee(self,employee):
        self.page.form.table.tree.selection_set(employee.employee_id)
        self.root.update()

    def test_actual_widgets_search_assignment_revoke_and_reassign(self):
        page=self.page
        self.assertTrue(page.show_available())
        self.assertEqual(page._total,1)
        self.select_card(self.card_a)
        self.assertFalse(page.assign_button.instate(["disabled"]))
        self.assertTrue(page.revoke_button.instate(["disabled"]))
        self.assertTrue(page.open_assignment("assign"))
        self.root.update()
        form=page.form
        self.select_employee(self.b)
        self.assertTrue(form.save_button.instate(["disabled"]))
        form.keyword.set("김테스트")
        self.assertTrue(form.refresh())
        self.root.update()
        self.assertEqual(form._total,1)
        self.select_employee(self.a)
        self.assertFalse(form.save_button.instate(["disabled"]))
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        self.root.update()
        self.assertEqual(page._total,0)
        first=self.cards.current_assignment(self.card_a.card_id)
        self.assertEqual(first.employee_id,self.a.employee_id)
        self.assertTrue(page.reset())
        self.select_card(self.card_b)
        self.assertTrue(page.open_assignment("revoke"))
        page.form.reason.set("반납")
        self.time(NOW+30)
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        self.root.update()
        self.select_card(self.card_a)
        self.assertTrue(page.open_assignment("reassign"))
        self.root.update()
        self.select_employee(self.b)
        page.form.reason.set("인사이동")
        self.time(NOW+60)
        with patch("app.gui.pages.cards.confirm_save",return_value=True):
            self.assertTrue(page.submit_assignment())
        self.root.update()
        self.assertEqual(self.cards.current_assignment(self.card_a.card_id).employee_id,self.b.employee_id)
        self.assertEqual(self.cards.history(card_id=self.card_a.card_id).items[1].assignment_id,first.assignment_id)
        self.assertEqual(self.snapshot()["attendance_records"],[])

    def test_real_logout_discards_unconfirmed_selection(self):
        self.select_card(self.card_a)
        self.assertTrue(self.page.open_assignment("assign"))
        self.select_employee(self.a)
        self.controller.show_login()
        self.root.update()
        self.assertEqual(self.query("SELECT count(*) FROM card_assignments WHERE card_id=?",(self.card_a.card_id,)),[(0,)])


if __name__=="__main__":
    unittest.main()
