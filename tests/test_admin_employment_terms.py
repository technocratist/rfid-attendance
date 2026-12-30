"""Real SQLite v4 contract repository/service validation and atomicity."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import date
import json
import sqlite3
import unittest
from unittest.mock import patch
from uuid import UUID

from app.database.connection import get_connection
from app.models.auth import SessionRequired
from app.models.employment_term import (
    EmploymentTermInput, EmploymentTermValidationError, EmploymentTermOverlap,
    EmploymentTermConflict, EmploymentTermNotFound, EmploymentTermStateError,
    EmploymentTermUnavailable,
)
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.audit_service import AuditService
from app.services.employee_service import EmployeeService
from app.services.employment_term_policy import normalize_term, affected_windows
from app.services.employment_term_service import EmploymentTermService
from test_admin_employee_management import Fixture, DATA, NOW
from test_admin_login import PASSWORD, NEW_PASSWORD

PROFILE = replace(DATA, workplace_code="SS_GN1")
TERM = EmploymentTermInput("2027-01-01", "2027-04-01", 12000, "FIXED",
                           15*3600, 3, 5, 0, 6, "private note")


class PolicyTests(unittest.TestCase):
    def test_valid_fixed_and_variable(self):
        self.assertEqual(normalize_term(TERM), TERM)
        v = EmploymentTermInput("2028-02-29", None, 1, "VARIABLE")
        self.assertEqual(normalize_term(v), v)
        self.assertIsNone(normalize_term(replace(TERM, effective_to="")).effective_to)
        self.assertEqual(normalize_term(replace(TERM, effective_to="2027-01-02")).effective_to, "2027-01-02")

    def test_bad_values(self):
        for field, value in (
            ("effective_from", "2027-02-29"), ("effective_from", "2027-1-01"),
            ("effective_from", "9999-12-31"), ("effective_from", None),
            ("effective_to", "2027-01-01"), ("effective_to", "2026-12-31"),
            ("hourly_wage_krw", True), ("hourly_wage_krw", 0), ("hourly_wage_krw", -1),
            ("hourly_wage_krw", 12000.0), ("hourly_wage_krw", 2**63),
            ("schedule_type", "BAD"), ("schedule_type", []),
            ("weekly_contract_seconds", 144001), ("weekly_contract_seconds", None),
            ("weekly_contract_seconds", -1), ("weekly_contract_days", 0),
            ("weekly_contract_days", None), ("normal_worker_days_per_week", 8),
            ("week_start_weekday", False), ("week_start_weekday", -1),
            ("weekly_rest_weekday", 7), ("note", "x"*501), ("note", "x\x00y"),
        ):
            with self.subTest(field=field,value=value), self.assertRaises(EmploymentTermValidationError):
                normalize_term(replace(TERM, **{field:value}))

    def test_affected_periods(self):
        self.assertEqual(affected_windows(TERM, replace(TERM,note="new")), [])
        self.assertEqual(affected_windows(TERM, replace(TERM,effective_to=None)), [("2027-04-01",None)])
        self.assertEqual(affected_windows(TERM,replace(TERM,effective_from="2027-02-01")),
                         [("2027-01-01","2027-02-01")])
        self.assertEqual(affected_windows(replace(TERM,effective_to=None), TERM), [("2027-04-01",None)])
        self.assertEqual(affected_windows(TERM, replace(TERM,hourly_wage_krw=13000)),
                         [("2027-01-01","2027-04-01")]*2)


class RepositoryTests(Fixture):
    VERSION = 4

    def setUp(self):
        super().setUp()
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E','Test','2026-01-01')")

    def test_transaction_and_scoping(self):
        with closing(get_connection(self.db)) as conn:
            repo = EmploymentTermRepository(conn)
            with self.assertRaises(RuntimeError):
                repo.insert("b","e","t", TERM)
            conn.execute("BEGIN IMMEDIATE")
            with self.assertRaises(EmploymentTermNotFound):
                repo.insert("other","e","x", TERM)
            term = repo.insert("b","e","t",TERM)
            self.assertEqual(repo.get("b","t"),term)
            self.assertIsNone(repo.get("other","t"))
            self.assertEqual(repo.history("other","e").total,0)
            self.assertIsNone(repo.applicable("other","e","2027-01-01"))
            self.assertFalse(repo.overlaps("other","e","2027-01-01",None))
            with self.assertRaises(EmploymentTermNotFound):
                repo.update("other","t", TERM,expected=term)
            after=repo.update("b","t",replace(TERM,hourly_wage_krw=13000),expected=term)
            self.assertEqual(after.hourly_wage_krw,13000)
            with self.assertRaises(EmploymentTermConflict):
                repo.update("b","t", TERM,expected=term)
            conn.rollback()
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])

    def test_existing_db_triggers_block_overlap_even_without_service(self):
        with closing(get_connection(self.db)) as conn:
            repo=EmploymentTermRepository(conn)
            conn.execute("BEGIN IMMEDIATE")
            term=repo.insert("b","e","t",TERM)
            with self.assertRaises(sqlite3.IntegrityError):
                repo.insert("b","e","t2",replace(TERM,effective_from="2027-02-01"))
            nxt=repo.insert("b","e","t3",replace(TERM,effective_from="2027-04-01",effective_to=None))
            with self.assertRaises(sqlite3.IntegrityError):
                repo.update("b","t",replace(TERM,effective_to=None),expected=term)
            self.assertEqual(repo.applicable("b","e","2027-04-01"),nxt)
            conn.commit()
        self.integrity()

    def test_reads_include_preserved_deleted_history_but_writes_do_not(self):
        owner,access=self.setup_admin()
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            term=EmploymentTermRepository(conn).insert("b","e","t",TERM)
            conn.commit()
        EmployeeService(access).delete("e",expected_revision=1)
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo=EmploymentTermRepository(conn)
            self.assertEqual(repo.get("b","t"),term)
            for call in (lambda:repo.insert("b","e","new",replace(TERM,effective_from="2027-04-01",effective_to=None)),
                         lambda:repo.update("b","t",replace(TERM,note="edited"),expected=term)):
                with self.assertRaises(EmploymentTermNotFound):
                    call()
            conn.rollback()


class ServiceTests(Fixture):
    VERSION = 4

    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.employees=EmployeeService(self.access)
        self.employee=self.employees.register(PROFILE)
        self.e=self.employee.employee_id
        self.service=EmploymentTermService(self.access)

    def logs(self):
        return self.query("""SELECT action,admin_id,target_id,before_json,after_json,reason
              FROM audit_logs WHERE target_table='employment_terms' ORDER BY rowid""")

    def final_payroll(self,start="2027-01-01",end="2027-02-01"):
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
             calc_rule_version,input_snapshot_json) VALUES('p','b',?,?,?,'test','{}')""",(self.e,start,end))
        self.write("UPDATE payroll SET status='FINAL',finalized_at=?,finalized_by=? WHERE payroll_id='p'",
                   (NOW,self.owner.admin_id))

    def test_registration_read_history_and_no_schema_change(self):
        t=self.service.register(self.e,TERM)
        self.assertEqual(str(UUID(t.term_id)),t.term_id)
        self.assertEqual(t.as_input(),TERM)
        self.assertEqual(self.service.get(t.term_id),t)
        self.assertEqual(self.service.history(self.e).items,(t,))
        self.assertEqual(self.query("PRAGMA user_version"),[(4,)])
        logs=self.logs()
        self.assertEqual(logs[0][:3],("CREATE",self.owner.admin_id,t.term_id))
        self.assertEqual(json.loads(logs[0][4])["hourly_wage_krw"],12000)
        self.assertNotIn(TERM.note,repr(logs))
        self.integrity()

    def test_boundaries_gap_current_and_pagination(self):
        t=self.service.register(self.e,TERM)
        n=self.service.register(self.e,replace(TERM,effective_from="2027-05-01",effective_to=None))
        for day,result in (("2026-12-31",None),("2027-01-01",t),("2027-03-31",t),
                           ("2027-04-01",None),("2027-04-30",None),("2027-05-01",n),("2028-01-01",n)):
            self.assertEqual(self.service.applicable(self.e,day),result)
        with patch("app.services.employment_term_service.today_kst",return_value=date(2027,1,3)):
            self.assertEqual(self.service.current(self.e),t)
        self.assertEqual(self.service.history(self.e,limit=1).items,(n,))
        self.assertEqual(self.service.history(self.e,limit=1,offset=1).items,(t,))
        self.assertEqual(self.service.history(self.e,limit=1).total,2)
        for args in ({"limit":0},{"offset":-1},{"limit":True}):
            with self.assertRaises(EmploymentTermValidationError):
                self.service.history(self.e,**args)
        with self.assertRaises(EmploymentTermValidationError):
            self.service.applicable(self.e,"2027-02-30")

    def test_overlap_and_exact_adjacency(self):
        t=self.service.register(self.e,TERM)
        for bad in (TERM,replace(TERM,effective_from="2026-12-01"),
                    replace(TERM,effective_from="2027-03-31",effective_to=None)):
            with self.assertRaises(EmploymentTermOverlap):
                self.service.register(self.e,bad)
        n=self.service.register(self.e,replace(TERM,effective_from="2027-04-01",effective_to=None))
        with self.assertRaises(EmploymentTermOverlap):
            self.service.update(t.term_id,replace(TERM,effective_to="2027-04-02"),expected=t)
        self.assertEqual(self.service.applicable(self.e,"2027-04-01"),n)
        self.assertEqual(len(self.logs()),2)

    def test_correction_noop_stale_and_audit_note_redaction(self):
        t=self.service.register(self.e,TERM)
        self.assertEqual(self.service.update(t.term_id,TERM,expected=t),t)
        self.assertEqual(len(self.logs()),1)
        u=self.service.update(t.term_id,replace(TERM,note="secret changed"),expected=t)
        self.assertEqual(u.term_id,t.term_id)
        self.assertEqual(u.created_at,t.created_at)
        with self.assertRaises(EmploymentTermConflict):
            self.service.update(t.term_id,TERM,expected=t)
        row=self.logs()[1]
        self.assertEqual(json.loads(row[4])["_changed_fields"],["note"])
        self.assertNotIn("secret changed",repr(row))

    def test_condition_change_preserves_prior_period(self):
        t=self.service.register(self.e,TERM)
        n=self.service.change(t.term_id,replace(TERM,effective_from="2027-02-01",hourly_wage_krw=13000),expected=t)
        old=self.service.get(t.term_id)
        self.assertEqual(old.as_input(),replace(TERM,effective_to="2027-02-01"))
        self.assertNotEqual(t.term_id,n.term_id)
        self.assertEqual(self.service.applicable(self.e,"2027-01-31"),old)
        self.assertEqual(self.service.applicable(self.e,"2027-02-01"),n)
        self.assertEqual([r[0] for r in self.logs()],["CREATE","UPDATE","CREATE"])
        self.integrity()

    def test_renew_indefinite_and_then_gap(self):
        t=self.service.register(self.e,replace(TERM,effective_to=None))
        n=self.service.renew(t.term_id,replace(TERM,effective_from="2027-04-01",effective_to="2027-06-01"),expected=t)
        self.assertEqual(self.service.get(t.term_id).effective_to,"2027-04-01")
        g=self.service.renew(n.term_id,replace(TERM,effective_from="2027-07-01",effective_to=None),expected=n)
        self.assertEqual(self.service.get(n.term_id),n)
        self.assertIsNone(self.service.applicable(self.e,"2027-06-30"))
        self.assertEqual(self.service.applicable(self.e,"2027-07-01"),g)
        self.assertEqual(len(self.logs()),4)

    def test_legacy_overlap_is_not_silently_resolved(self):
        t=self.service.register(self.e,TERM)
        trigger=self.query("SELECT sql FROM sqlite_schema WHERE name='employment_terms_overlap_insert'")[0][0]
        self.write("DROP TRIGGER employment_terms_overlap_insert")
        self.write("""INSERT INTO employment_terms(term_id,employee_id,effective_from,effective_to,
                 hourly_wage_krw,schedule_type) VALUES('legacy',?,'2027-02-01',NULL,1,'VARIABLE')""",(self.e,))
        self.write(trigger)
        with self.assertRaises(EmploymentTermUnavailable):
            self.service.applicable(self.e,"2027-02-01")
        self.assertEqual(self.service.history(self.e).total,2)
        self.assertEqual(self.service.applicable(self.e,"2027-01-01"),t)

    def test_bad_successors_do_not_mutate(self):
        t=self.service.register(self.e,TERM)
        for data in (TERM,replace(TERM,effective_from="2027-04-01",effective_to=None),
                     replace(TERM,effective_from="2027-02-01",effective_to=None)):
            with self.assertRaises(EmploymentTermValidationError):
                self.service.change(t.term_id,data,expected=t)
        self.service.register(self.e,replace(TERM,effective_from="2027-05-01",effective_to=None))
        with self.assertRaises(EmploymentTermStateError):
            self.service.renew(t.term_id,replace(TERM,effective_from="2027-04-01",effective_to=None),expected=t)
        self.assertEqual(self.service.get(t.term_id),t)

    def test_employment_period_and_resigned_history(self):
        with self.assertRaises(EmploymentTermValidationError):
            self.service.register(self.e,replace(TERM,effective_from="2025-01-01"))
        self.employees.update(self.e,replace(self.employee.as_input(),status="RESIGNED",resigned_on="2027-03-31"),
                              expected_revision=self.employee.revision)
        t=self.service.register(self.e,TERM)
        for data in (replace(TERM,effective_from="2027-04-01",effective_to=None),
                     replace(TERM,effective_to=None), replace(TERM,effective_to="2027-04-02")):
            with self.assertRaises(EmploymentTermValidationError):
                self.service.register(self.e,data)
        self.assertEqual(self.service.applicable(self.e,"2027-03-31"),t)
        self.assertIsNone(self.service.applicable(self.e,"2027-04-01"))

    def test_existing_indefinite_term_after_resignation_not_effective(self):
        t=self.service.register(self.e,replace(TERM,effective_to=None))
        self.employees.update(self.e,replace(self.employee.as_input(),status="RESIGNED",resigned_on="2027-03-31"),
                              expected_revision=self.employee.revision)
        self.assertEqual(self.service.history(self.e).items,(t,))
        self.assertIsNone(self.service.applicable(self.e,"2027-04-01"))
        self.assertEqual(self.service.update(t.term_id,TERM,expected=t).effective_to,"2027-04-01")

    def test_final_payroll_protection_and_future_split(self):
        t=self.service.register(self.e,replace(TERM,effective_to=None))
        self.final_payroll()
        with self.assertRaises(EmploymentTermStateError):
            self.service.update(t.term_id,replace(t.as_input(),hourly_wage_krw=13000),expected=t)
        with self.assertRaises(EmploymentTermStateError):
            self.service.change(t.term_id,replace(t.as_input(),effective_from="2027-01-15",hourly_wage_krw=13000),expected=t)
        self.assertEqual(self.service.get(t.term_id),t)
        new=self.service.change(t.term_id,replace(t.as_input(),effective_from="2027-02-01",hourly_wage_krw=13000),expected=t)
        self.assertEqual(new.hourly_wage_krw,13000)
        self.assertEqual(self.query("SELECT status FROM payroll"),[("FINAL",)])

    def test_final_payroll_rejects_new_contract_over_final_period(self):
        self.final_payroll()
        with self.assertRaises(EmploymentTermStateError):
            self.service.register(self.e,TERM)
        self.assertEqual(self.service.history(self.e).total,0)

    def test_boundary_or_note_correction_after_final(self):
        t=self.service.register(self.e,replace(TERM,effective_to=None))
        self.final_payroll()
        a=self.service.update(t.term_id,replace(t.as_input(),note="revised"),expected=t)
        b=self.service.update(a.term_id,replace(a.as_input(),effective_to="2027-02-01"),expected=a)
        with self.assertRaises(EmploymentTermStateError):
            self.service.update(b.term_id,replace(b.as_input(),effective_to="2027-01-31"),expected=b)
        self.assertEqual(self.service.get(b.term_id),b)

    def test_general_admin_and_other_branch_isolation(self):
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        auth=self.auth("OTHER")
        access=AdminSessionAccess(auth,auth.login("manager",NEW_PASSWORD))
        other_employee=EmployeeService(access).register(PROFILE)
        other_service=EmploymentTermService(access)
        t=self.service.register(self.e,TERM)
        n=other_service.register(other_employee.employee_id,TERM)
        for call in (lambda:other_service.get(t.term_id),lambda:other_service.history(self.e),
                     lambda:other_service.applicable(self.e,"2027-01-01"),
                     lambda:other_service.update(t.term_id,TERM,expected=t),
                     lambda:other_service.register(self.e,TERM),
                     lambda:self.service.get(n.term_id)):
            with self.assertRaises(EmploymentTermNotFound):
                call()
        self.assertEqual(other_service.history(other_employee.employee_id).items,(n,))

    def test_deleted_employees_hidden_from_admin_but_terms_retained(self):
        t=self.service.register(self.e,TERM)
        self.employees.delete(self.e,expected_revision=1)
        for call in (lambda:self.service.get(t.term_id),lambda:self.service.history(self.e),
                     lambda:self.service.register(self.e,TERM),
                     lambda:self.service.update(t.term_id,TERM,expected=t)):
            with self.assertRaises(EmploymentTermNotFound):
                call()
        self.assertEqual(self.query("SELECT term_id FROM employment_terms"),[(t.term_id,)])

    def test_logout_and_mid_write_expiry(self):
        original=AuditService.track
        @contextmanager
        def advance(audit,*args,**kwargs):
            with original(audit,*args,**kwargs):
                yield
            self.elapsed+=10
        with patch.object(AuditService,"track",advance):
            with self.assertRaises(SessionRequired):
                self.service.register(self.e,TERM)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        self.assertEqual(self.logs(),[])
        with self.assertRaises(SessionRequired):
            self.service.history(self.e)
        with self.assertRaises(SessionRequired):
            EmploymentTermService(None)

    def test_second_audit_failure_rolls_back_entire_renewal(self):
        t=self.service.register(self.e,replace(TERM,effective_to=None))
        self.write("""CREATE TRIGGER reject_contract_create BEFORE INSERT ON audit_logs
              WHEN NEW.target_table='employment_terms' AND NEW.action='CREATE'
              BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(EmploymentTermUnavailable):
            self.service.renew(t.term_id,replace(TERM,effective_from="2027-02-01"),expected=t)
        self.assertEqual(self.service.history(self.e).items,(t,))
        self.assertEqual(len(self.logs()),1)

    def test_concurrent_overlapping_registration(self):
        other_auth=self.auth()
        other=EmploymentTermService(AdminSessionAccess(other_auth,other_auth.login("owner",PASSWORD)))
        def register(service):
            try:
                service.register(self.e,TERM)
                return "ok"
            except EmploymentTermOverlap:
                return "overlap"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(register,(self.service,other))),["ok","overlap"])
        self.assertEqual(self.service.history(self.e).total,1)
        self.assertEqual(len(self.logs()),1)


class SchemaGateTests(Fixture):
    VERSION=3

    def test_old_schema_refused(self):
        _,access=self.setup_admin()
        with self.assertRaises(EmploymentTermUnavailable):
            EmploymentTermService(access).history("unknown")
        self.assertEqual(self.query("PRAGMA user_version"),[(3,)])

    def test_migrated_v3_preserves_existing_contract(self):
        from app.database.employee_profile_migration import migrate
        _,access=self.setup_admin()
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E','Legacy','2026-01-01')")
        self.write("""INSERT INTO employment_terms(term_id,employee_id,effective_from,effective_to,
                 hourly_wage_krw,schedule_type) VALUES('old','e','2027-01-01',NULL,12000,'VARIABLE')""")
        before=self.query("SELECT * FROM employment_terms")
        migrate(self.db)
        self.assertEqual(self.query("SELECT * FROM employment_terms"),before)
        result=EmploymentTermService(access).applicable("e","2027-01-01")
        self.assertEqual((result.term_id,result.hourly_wage_krw),("old",12000))
        self.integrity()
