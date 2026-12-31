"""STEP 20.01/02: real SQLite v7 card repository/service tests; no GUI/hardware."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import sqlite3
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import UUID

from app.database.connection import get_connection
from app.database.schema_versions import card_schema_complete
from app.models.auth import SessionRequired
from app.models.rfid_card import (
    RfidCardInput, RfidCardValidationError, RfidCardConflict, RfidCardNotFound,
    RfidCardUnavailable, CardStateError, CardAssignmentError, DuplicateCardUID, DuplicateCardNumber,
)
from app.repositories.card_repository import CardRepository, RfidCardRepository
from app.repositories.assignment_repository import AssignmentRepository, CardAssignmentRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.services.rfid_card_service import RfidCardService
from app.services.rfid_card_policy import uid_value
from app.infrastructure.rfid_reader import parse_rfid_input
from test_admin_employee_management import Fixture, NOW
from test_admin_employment_terms import PROFILE
from test_admin_login import NEW_PASSWORD, PASSWORD

UID="0001234567"
OTHER_UID="0007654321"
CLOCK="app.services.rfid_card_service.capture_clock"


class UIDTests(unittest.TestCase):
    def test_reader_parity_and_leading_zeros(self):
        for raw,expected in (("0001234567",UID),("  000aBc\r\n","000ABC"),("0"*128,"0"*128)):
            with self.subTest(raw_length=len(raw)):
                self.assertEqual(uid_value(raw),expected)
                self.assertEqual(parse_rfid_input(raw,input_source="HID").normalized_uid,expected)

    def test_invalid_uids(self):
        for value in (None,123,True,""," ","a g","123-456","１２３","0"*129,"00\x00","ß"):
            with self.subTest(value_type=type(value)),self.assertRaises(RfidCardValidationError):
                uid_value(value)


class CardFixture(Fixture):
    VERSION=7

    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.cards=RfidCardService(self.access)
        self.employees=EmployeeService(self.access)
        self.clock=patch(CLOCK,return_value=(NOW,100))
        self.mock_clock=self.clock.start()
        self.addCleanup(self.clock.stop)

    def employee(self, code="001", **changes):
        return self.employees.register(replace(PROFILE,employee_code=code,**changes))

    def card(self, uid=UID, number="001", status="ENABLED"):
        return self.cards.register(RfidCardInput(uid,number,status))

    def time(self, at):
        self.mock_clock.return_value=(at,at-NOW+100)

    def snapshot(self):
        return {t:self.query(f"SELECT * FROM {t} ORDER BY rowid") for t in
                ("rfid_cards","card_assignments","attendance_records","attendance_events")} | {
            "audit":self.query("SELECT * FROM audit_logs WHERE target_table IN ('rfid_cards','card_assignments') ORDER BY rowid")}


class RepositoryTests(CardFixture):
    def test_existing_schema_and_transaction_owned_insert_update_return(self):
        e=self.employee()
        with closing(get_connection(self.db)) as conn:
            self.assertTrue(card_schema_complete(conn))
            c=RfidCardRepository(conn);a=CardAssignmentRepository(conn)
            data=RfidCardInput(UID,"001")
            with self.assertRaises(RuntimeError):
                c.insert("b","c",data)
            with self.assertRaises(RuntimeError):
                a.insert("b","as","c",e.employee_id,NOW,self.owner.admin_id)
            conn.execute("BEGIN IMMEDIATE")
            card=c.insert("b","c",data)
            assignment=a.insert("b","as",card.card_id,e.employee_id,NOW,self.owner.admin_id)
            self.assertEqual(c.by_uid("b",UID),card)
            self.assertEqual(c.get("other","c"),None)
            self.assertEqual(a.current_for_card("b","c"),assignment)
            self.assertEqual(a.current_for_employee("b",e.employee_id),assignment)
            self.assertEqual(a.get("other","as"),None)
            self.assertEqual(c.registry("b",assigned=True).items[0].employee_name,e.name)
            # Existing readers retain sqlite3.Row shape for AttendanceService.
            self.assertEqual(CardRepository(conn).get_card_by_uid("b",UID)["card_id"],"c")
            self.assertEqual(AssignmentRepository(conn).get_active_assignment("b","c")["assignment_id"],"as")
            updated=c.update("b","c",card_number="009",status="ENABLED",expected=card)
            self.assertEqual(updated.card_number,"009")
            closed=a.close("b","as",NOW+10,self.owner.admin_id,"fixture")
            self.assertEqual(closed.returned_at,NOW+10)
            self.assertEqual(a.history("b",card_id="c").items,(closed,))
            self.assertIsNone(a.current_for_card("b","c"))
            with self.assertRaises(RfidCardConflict):
                a.close("b","as",NOW+11,self.owner.admin_id,"again")
            conn.rollback()
        self.assertEqual(self.query("SELECT count(*) FROM rfid_cards"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM card_assignments"),[(0,)])

    def test_existing_db_unique_and_immutable_history_guards(self):
        e=self.employee();f=self.employee("002")
        card=self.card();second=self.card(OTHER_UID,"002")
        ass=self.cards.assign(card.card_id,e.employee_id)
        # Raw SQL bypasses service validation, so DB must reject.
        for sql,params in (
            ("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('dup','b',?,'003')",(UID,)),
            ("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('dup','b','ABC','001')",()),
            ("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('dup','b',?,?,?,?)",
             (card.card_id,f.employee_id,NOW,self.owner.admin_id)),
            ("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('dup','b',?,?,?,?)",
             (second.card_id,e.employee_id,NOW,self.owner.admin_id)),
            ("UPDATE rfid_cards SET uid='ABC' WHERE card_id=?",(card.card_id,)),
            ("UPDATE card_assignments SET employee_id=? WHERE assignment_id=?",(f.employee_id,ass.assignment_id)),
        ):
            with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):
                self.write(sql,params)
        self.time(NOW+20)
        closed=self.cards.revoke(card.card_id,expected_assignment_id=ass.assignment_id,reason="fixture")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE card_assignments SET returned_at=returned_at+1 WHERE assignment_id=?",(closed.assignment_id,))
        self.integrity()

    def test_missing_guard_rejects_admin_operations(self):
        self.write("DROP INDEX uq_assignment_active_employee")
        with self.assertRaises(RfidCardUnavailable):
            self.card()
        self.assertEqual(self.query("SELECT count(*) FROM rfid_cards"),[(0,)])


class ServiceTests(CardFixture):
    def test_register_lookup_update_noop_and_duplicate(self):
        c=self.card(" 000aBc\r\n")
        self.assertEqual(str(UUID(c.card_id)),c.card_id)
        self.assertEqual(c.uid,"000ABC")
        self.assertEqual(self.cards.get_by_uid("000abc"),c)
        self.assertEqual(self.cards.get_by_number("001"),(c,))
        self.assertEqual(self.cards.branch_info()[0],"BR")
        before=self.snapshot()
        with self.assertRaises(DuplicateCardUID):
            self.card("000ABC","002")
        with self.assertRaises(DuplicateCardNumber):
            self.card(OTHER_UID,"001")
        with self.assertRaises(RfidCardValidationError):
            self.card("123","003","LOST")
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.cards.update(c.card_id,card_number="001",expected=c),c)
        self.assertEqual(self.snapshot(),before)
        updated=self.cards.update(c.card_id,card_number="009",expected=c)
        self.assertEqual(updated.uid,c.uid)
        self.assertEqual(updated.card_number,"009")
        with self.assertRaises(RfidCardConflict):
            self.cards.update(c.card_id,card_number="010",expected=c)
        self.assertEqual(self.cards.get(c.card_id),updated)
        self.assertEqual(self.query("PRAGMA user_version"),[(7,)])
        self.integrity()

    def test_legacy_noncanonical_uid_not_double_registered(self):
        self.write("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('legacy','b',' 00abc ','001')")
        with self.assertRaises(DuplicateCardUID):
            self.card("00ABC","002")
        self.assertEqual(self.query("SELECT uid FROM rfid_cards"),[(" 00abc ",)])

    def test_assign_revoke_reassign_history_and_attendance_preserved(self):
        a=self.employee("001"); b=self.employee("002")
        c=self.card()
        first=self.cards.assign(c.card_id,a.employee_id)
        self.assertEqual(first.assigned_at,NOW)
        self.assertEqual(first.assigned_by,self.owner.admin_id)
        self.assertEqual(self.cards.current_for_employee(a.employee_id),first)
        self.assertEqual(self.tag(NOW+10,110,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        past_records=self.query("SELECT * FROM attendance_records")
        past_events=self.query("SELECT * FROM attendance_events")
        self.time(NOW+900)
        second=self.cards.reassign(c.card_id,b.employee_id,expected_assignment_id=first.assignment_id,reason="인사 이동")
        self.assertNotEqual(second.assignment_id,first.assignment_id)
        self.assertEqual(second.employee_id,b.employee_id)
        self.assertEqual(self.cards.current_assignment(c.card_id),second)
        prior=self.cards.history(employee_id=a.employee_id).items[0]
        self.assertEqual((prior.assignment_id,prior.returned_at,prior.returned_by,prior.return_reason),
                         (first.assignment_id,NOW+900,self.owner.admin_id,"인사 이동"))
        self.assertEqual(self.query("SELECT * FROM attendance_records"),past_records)
        self.assertEqual(self.query("SELECT * FROM attendance_events"),past_events)
        self.assertEqual(self.cards.history(card_id=c.card_id).total,2)
        self.assertEqual(self.tag(NOW+910,1010,"CHECK_IN").employee_id,b.employee_id)
        self.assertEqual(self.tag(NOW+1500,1600,"CHECK_OUT").outcome,"CHECK_OUT")
        self.time(NOW+1600)
        closed=self.cards.revoke(c.card_id,expected_assignment_id=second.assignment_id,reason="회수")
        self.assertEqual(closed.returned_by,self.owner.admin_id)
        self.assertIsNone(self.cards.current_assignment(c.card_id))
        self.assertIsNone(self.cards.current_for_employee(b.employee_id))
        self.assertNotEqual(self.tag(NOW+1610,1710,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records"),[(2,)])
        self.integrity()

    def test_duplicate_assignments_employee_state_and_stale_revoke(self):
        a=self.employee();b=self.employee("002")
        inactive=self.employee("003",status="INACTIVE")
        resigned=self.employee("004",status="RESIGNED",resigned_on="2026-02-01")
        future=self.employee("005",hired_on="2027-01-01")
        expired=self.employee("006",resigned_on="2026-02-01")
        c=self.card();d=self.card(OTHER_UID,"002")
        first=self.cards.assign(c.card_id,a.employee_id)
        before=self.snapshot()
        for fn in (lambda:self.cards.assign(c.card_id,b.employee_id),
                   lambda:self.cards.assign(d.card_id,a.employee_id),
                   *(lambda e=e:self.cards.assign(d.card_id,e.employee_id) for e in (inactive,resigned,future,expired))):
            with self.assertRaises(CardAssignmentError):
                fn()
            self.assertEqual(self.snapshot(),before)
        with self.assertRaises(RfidCardConflict):
            self.cards.revoke(c.card_id,expected_assignment_id="stale",reason="회수")
        self.assertEqual(self.snapshot(),before)
        disabled=self.card("AB","003","DISABLED")
        with self.assertRaises(CardStateError):
            self.cards.assign(disabled.card_id,b.employee_id)
        self.assertEqual(self.cards.current_assignment(c.card_id),first)

    def test_registry_filters_and_history_pagination(self):
        a=self.employee(name="Alpha")
        c=self.card();d=self.card(OTHER_UID,"002","DISABLED")
        one=self.cards.assign(c.card_id,a.employee_id)
        found=self.cards.search(keyword="Alp",status="ENABLED",assigned=True)
        self.assertEqual(found.total,1)
        self.assertEqual(found.items[0].assignment,one)
        self.assertEqual(found.items[0].employee_code,a.employee_code)
        self.assertEqual(found.items[0].workplace_code,a.workplace_code)
        self.assertEqual(found.items[0].display_status,"ASSIGNED")
        self.assertEqual(self.cards.search(keyword="000765",assigned=False).items[0].card,d)
        self.assertEqual(self.cards.search(keyword="%").total,0)
        self.assertEqual(self.cards.search(limit=1,offset=1).total,2)
        self.time(NOW+20)
        self.cards.revoke(c.card_id,expected_assignment_id=one.assignment_id,reason="회수")
        self.time(NOW+40)
        two=self.cards.assign(c.card_id,a.employee_id)
        self.assertEqual(self.cards.history(card_id=c.card_id,limit=1).items,(two,))
        self.assertEqual(self.cards.history(employee_id=a.employee_id,limit=1,offset=1).items[0].assignment_id,one.assignment_id)

    def test_open_attendance_blocks_return_reassign_and_disable(self):
        a=self.employee();b=self.employee("002")
        c=self.card();first=self.cards.assign(c.card_id,a.employee_id)
        self.assertEqual(self.tag(NOW+10,110,"CHECK_IN").outcome,"CHECK_IN")
        before=self.snapshot()
        self.time(NOW+20)
        for fn in (lambda:self.cards.revoke(c.card_id,expected_assignment_id=first.assignment_id,reason="회수"),
                   lambda:self.cards.reassign(c.card_id,b.employee_id,expected_assignment_id=first.assignment_id,reason="교체")):
            with self.assertRaises(CardAssignmentError):
                fn()
        with self.assertRaises(CardStateError):
            self.cards.set_status(c.card_id,"DISABLED",expected=c)
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")

    def test_status_disable_restore_and_lost_number_reuse(self):
        a=self.employee();c=self.card();first=self.cards.assign(c.card_id,a.employee_id)
        disabled=self.cards.set_status(c.card_id,"DISABLED",expected=c)
        self.assertEqual(self.cards.current_assignment(c.card_id),first)
        self.assertEqual(self.tag(NOW+10,110,"CHECK_IN").outcome,"INACTIVE")
        enabled=self.cards.set_status(c.card_id,"ENABLED",expected=disabled)
        self.assertEqual(self.tag(NOW+20,120,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        with self.assertRaises(CardStateError):
            self.cards.set_status(c.card_id,"LOST",expected=enabled)
        self.time(NOW+700)
        self.cards.revoke(c.card_id,expected_assignment_id=first.assignment_id,reason="분실")
        lost=self.cards.set_status(c.card_id,"LOST",expected=enabled)
        replacement=self.card(OTHER_UID,"001")
        self.assertEqual(len(self.cards.get_by_number("001")),2)
        self.assertEqual(self.tag(NOW+710,810,"CHECK_IN").outcome,"INACTIVE")
        with self.assertRaises(DuplicateCardUID):
            self.card(UID,"003")
        with self.assertRaises(DuplicateCardNumber):
            self.cards.set_status(lost.card_id,"ENABLED",expected=lost)
        retired=self.cards.set_status(replacement.card_id,"RETIRED",expected=replacement)
        with self.assertRaises(CardStateError):
            self.cards.set_status(retired.card_id,"ENABLED",expected=retired)
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records"),[(1,)])
        self.integrity()

    def test_clock_rollback_cannot_break_history(self):
        a=self.employee();c=self.card()
        self.time(NOW+100)
        ass=self.cards.assign(c.card_id,a.employee_id)
        self.time(NOW)
        with self.assertRaises(CardAssignmentError):
            self.cards.revoke(c.card_id,expected_assignment_id=ass.assignment_id,reason="회수")
        self.time(NOW+120)
        self.cards.revoke(c.card_id,expected_assignment_id=ass.assignment_id,reason="회수")
        self.time(NOW+110)
        with self.assertRaises(CardAssignmentError):
            self.cards.assign(c.card_id,a.employee_id)

    def test_reassignment_second_audit_failure_rolls_back_everything(self):
        a=self.employee();b=self.employee("002")
        c=self.card();ass=self.cards.assign(c.card_id,a.employee_id)
        before=self.snapshot()
        self.write("""CREATE TRIGGER reject_card_reassign BEFORE INSERT ON audit_logs
                   WHEN NEW.reason='RFID_CARD_REASSIGNED'
                   BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        self.time(NOW+60)
        with self.assertRaises(RfidCardUnavailable):
            self.cards.reassign(c.card_id,b.employee_id,expected_assignment_id=ass.assignment_id,reason="변경")
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.cards.current_assignment(c.card_id),ass)
        self.write("DROP TRIGGER reject_card_reassign")
        self.cards.reassign(c.card_id,b.employee_id,expected_assignment_id=ass.assignment_id,reason="변경")
        self.integrity()

    def test_registration_audit_failure_rolls_back(self):
        self.write("""CREATE TRIGGER reject_card_create BEFORE INSERT ON audit_logs
                   WHEN NEW.reason='RFID_CARD_CREATED' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        before=self.snapshot()
        with self.assertRaises(RfidCardUnavailable):
            self.card()
        self.assertEqual(self.snapshot(),before)

    def test_audit_actor_fixed_events_no_uid_or_free_text(self):
        a=self.employee();m=self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        auth=self.auth()
        service=RfidCardService(AdminSessionAccess(auth,auth.login("manager",NEW_PASSWORD)))
        c=service.register(RfidCardInput(UID,"001"))
        first=service.assign(c.card_id,a.employee_id)
        self.time(NOW+20)
        service.revoke(c.card_id,expected_assignment_id=first.assignment_id,reason="PRIVATE-RETURN-TEXT")
        rows=self.query("""SELECT admin_id,action,reason,before_json,after_json
                         FROM audit_logs WHERE target_table IN ('rfid_cards','card_assignments') ORDER BY rowid""")
        self.assertEqual([(r[0],r[1],r[2]) for r in rows],[(m.admin_id,"CREATE","RFID_CARD_CREATED"),
                         (m.admin_id,"ASSIGN","RFID_CARD_ASSIGNED"),(m.admin_id,"RETURN","RFID_CARD_REVOKED")])
        self.assertNotIn(UID,repr(rows))
        self.assertNotIn("PRIVATE-RETURN-TEXT",repr(rows))
        self.assertEqual(self.cards.history(card_id=c.card_id).items[0].return_reason,"PRIVATE-RETURN-TEXT")

    def test_branch_isolation_and_session_expiry(self):
        a=self.employee();c=self.card()
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        auth=self.auth("OTHER")
        other=RfidCardService(AdminSessionAccess(auth,auth.login("owner",PASSWORD)))
        self.assertEqual(other.search().total,0)
        same=other.register(RfidCardInput(UID,"001"))
        self.assertNotEqual(same.card_id,c.card_id)
        with self.assertRaises(RfidCardNotFound):
            other.get(c.card_id)
        with self.assertRaises(CardAssignmentError):
            other.assign(same.card_id,a.employee_id)
        self.assertEqual(self.cards.search().total,1)
        before=self.snapshot()
        self.elapsed+=11
        with self.assertRaises(SessionRequired):
            self.cards.assign(c.card_id,a.employee_id)
        with self.assertRaises(SessionRequired):
            self.cards.search()
        self.assertEqual(self.snapshot(),before)

def test_concurrent_assignments_must_have_one_winner(self):
    a = self.employee()
    b = self.employee("002")
    c = self.card()

    barrier = Barrier(2, timeout=30)

    # 관리자 인증을 사전에 수행
    def create_service():
        auth = self.auth()
        session = auth.login("owner", PASSWORD)

        return RfidCardService(
            AdminSessionAccess(auth, session)
        )

    service_a = create_service()
    service_b = create_service()

    # 카드 할당 작업만 동시 실행
    def work(service, employee_id):
        barrier.wait()

        try:
            return service.assign(c.card_id, employee_id)
        except CardAssignmentError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        future_a = executor.submit(
            work, service_a, a.employee_id
        )
        future_b = executor.submit(
            work, service_b, b.employee_id
        )

        outcomes = [
            future_a.result(),
            future_b.result()
        ]

    self.assertEqual(
        sum(x is not None for x in outcomes), 1
    )

    self.assertEqual(
        self.cards.history(card_id=c.card_id).total, 1
    )

    self.integrity()
    
    def test_deleted_employee_history_stays_visible(self):
        a=self.employee();c=self.card();ass=self.cards.assign(c.card_id,a.employee_id)
        self.time(NOW+30)
        returned=self.cards.revoke(c.card_id,expected_assignment_id=ass.assignment_id,reason="retirement")
        self.employees.delete(a.employee_id,expected_revision=a.revision)
        self.assertEqual(self.cards.history(employee_id=a.employee_id).items,(returned,))
        with self.assertRaises(CardAssignmentError):
            self.cards.assign(c.card_id,a.employee_id)

    def test_invalid_queries_and_reason_leave_state_unchanged(self):
        a=self.employee();c=self.card();ass=self.cards.assign(c.card_id,a.employee_id)
        before=self.snapshot()
        for opts in ({"limit":True},{"offset":-1},{"status":"ACTIVE"},{"assigned":1},{"keyword":None}):
            with self.assertRaises(RfidCardValidationError):
                self.cards.search(**opts)
        for reason in ("","\x00",123,"a"*501):
            with self.assertRaises(RfidCardValidationError):
                self.cards.revoke(c.card_id,expected_assignment_id=ass.assignment_id,reason=reason)
        self.assertEqual(self.snapshot(),before)


if __name__=="__main__":
    unittest.main()
