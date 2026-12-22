import json
import sqlite3
import unittest
from uuid import UUID

from app.models.audit import AuditActor
from app.services.audit_service import AuditService
from scripts.release_clock_hold import release
import test_attendance_service as fixtures


class AuditTests(unittest.TestCase):
    setUp=fixtures.ServiceTests.setUp
    tearDown=fixtures.ServiceTests.tearDown
    tag=fixtures.ServiceTests.tag
    count=fixtures.ServiceTests.count

    def audit(self, actor=None, branch="b"):
        return AuditService(self.db,branch,actor if actor is not None else AuditActor.admin("a"))

    def change_status(self, service=None, value="INACTIVE", reason="Test status change"):
        audit = service if service is not None else self.audit()
        with audit.transaction():
            with audit.track("employees","e","UPDATE",reason):
                self.db.execute("UPDATE employees SET status=? WHERE employee_id='e'",(value,))

    def test_employee_snapshot(self):
        self.change_status()
        row=self.audit().list_logs()[0]
        UUID(row.audit_id)
        self.assertEqual((row.actor_type,row.admin_id,row.branch_id),("ADMIN","a","b"))
        self.assertEqual(json.loads(row.before_json)["status"],"ACTIVE")
        self.assertEqual(json.loads(row.after_json)["status"],"INACTIVE")
        self.assertEqual(json.loads(row.after_json)["_changed_fields"],["status"])

    def test_private_only_change_tracks_fields_not_names_phones(self):
        service=self.audit()
        with service.transaction():
            with service.track("employees","e","UPDATE","Contact correction"):
                self.db.execute("UPDATE employees SET phone=?,name=? WHERE employee_id='e'",("010-secret","private-name"))
        row=service.list_logs()[0]
        self.assertEqual(json.loads(row.after_json)["_changed_fields"],["name","phone"])
        self.assertNotIn("010-secret",row.after_json)
        self.assertNotIn("private-name",row.after_json)
        self.assertNotIn('"phone":',row.after_json)

    def test_password_hash_redacted(self):
        service=self.audit()
        with service.transaction():
            with service.track("admin_users","a","UPDATE","Credential reset"):
                self.db.execute("UPDATE admin_users SET password_hash='NEW_SECRET_HASH' WHERE admin_id='a'")
        row=service.list_logs()[0]
        self.assertEqual(json.loads(row.after_json)["_changed_fields"],["password_hash"])
        self.assertNotIn("NEW_SECRET_HASH",row.after_json)
        self.assertNotIn('"password_hash":',row.before_json)

    def test_creation_uid_redacted(self):
        svc=self.audit()
        with svc.transaction():
            with svc.track("rfid_cards","c2","CREATE","New card"):
                self.db.execute("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('c2','b','SECRETUID','002')")
        row=svc.list_logs()[0]
        self.assertIsNone(row.before_json)
        self.assertNotIn("SECRETUID",row.after_json)

    def test_setting_values(self):
        service=self.audit()
        with service.transaction():
            with service.track("app_settings","duplicate_window_seconds","UPDATE","Adjust tolerance"):
                self.db.execute("UPDATE app_settings SET value_json='4' WHERE setting_key='duplicate_window_seconds'")
        row=service.list_logs()[0]
        self.assertEqual(json.loads(row.before_json)["value"],3)
        self.assertEqual(json.loads(row.after_json)["value"],4)

    def test_arbitrary_json_disallowed_or_redacted(self):
        svc=self.audit()
        with svc.transaction():
            with self.assertRaises(ValueError):
                with svc.track("app_settings","api_token","CREATE","Never log secrets"):
                    self.fail("Unsupported setting reached mutation")
            with svc.track("app_settings","timezone","UPDATE","Test redaction"):
                self.db.execute("UPDATE app_settings SET value_json=? WHERE setting_key='timezone'",
                                (json.dumps({"password":"PRIVATE_TOKEN"}),))
        row=svc.list_logs()[0]
        self.assertEqual(json.loads(row.after_json)["value"],"[REDACTED]")
        self.assertNotIn("PRIVATE_TOKEN",row.after_json)

    def test_transaction_required(self):
        with self.assertRaises(RuntimeError):
            with self.audit().track("employees","e","UPDATE","Reason"):
                self.fail("Write permitted without transaction")
        self.assertEqual(self.count("audit_logs"),0)

    def test_audit_insert_failure_rolls_back_business_change(self):
        self.db.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON audit_logs BEGIN SELECT RAISE(ABORT,'fail'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.change_status()
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT status FROM employees WHERE employee_id='e'").fetchone()[0],"ACTIVE")
        self.assertEqual(self.count("audit_logs"),0)

    def test_caught_audit_failure_still_rolls_back_savepoint(self):
        self.db.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON audit_logs BEGIN SELECT RAISE(ABORT,'fail'); END")
        service=self.audit()
        with service.transaction():
            try:
                with service.track("employees","e","UPDATE","Change"):
                    self.db.execute("UPDATE employees SET status='INACTIVE' WHERE employee_id='e'")
            except sqlite3.IntegrityError:
                pass
        self.assertEqual(self.db.execute("SELECT status FROM employees WHERE employee_id='e'").fetchone()[0],"ACTIVE")
        self.assertEqual(self.count("audit_logs"),0)

    def test_multi_change_atomic_failure(self):
        svc=self.audit()
        with self.assertRaises(RuntimeError):
            with svc.transaction():
                with svc.track("employees","e","UPDATE","Change"):
                    self.db.execute("UPDATE employees SET status='INACTIVE' WHERE employee_id='e'")
                with svc.track("rfid_cards","c","UPDATE","Change"):
                    self.db.execute("UPDATE rfid_cards SET status='DISABLED' WHERE card_id='c'")
                    raise RuntimeError("Abort multi-row change")
        self.assertEqual(self.db.execute("SELECT status FROM employees WHERE employee_id='e'").fetchone()[0],"ACTIVE")
        self.assertEqual(self.db.execute("SELECT status FROM rfid_cards WHERE card_id='c'").fetchone()[0],"ENABLED")
        self.assertEqual(self.count("audit_logs"),0)

    def test_rollback_on_noop_or_blank_reason(self):
        for reason in ("   ","no change"):
            with self.assertRaises(ValueError):
                with self.audit().transaction() as svc:
                    with svc.track("employees","e","UPDATE",reason):
                        pass
        self.assertEqual(self.count("audit_logs"),0)

    def test_inactive_unknown_admin_refused(self):
        self.db.execute("UPDATE admin_users SET is_active=0 WHERE admin_id='a'")
        for actor in (AuditActor.admin("a"),AuditActor.admin("unknown"),AuditActor("SYSTEM","a")):
            with self.assertRaises(ValueError):
                self.change_status(self.audit(actor))
        self.assertEqual(self.count("audit_logs"),0)

    def test_branch_target_scope_and_filtered_read(self):
        self.db.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b2','b2','Other')")
        other=self.audit(branch="b2")
        with self.assertRaises(ValueError):
            self.change_status(other)
        self.change_status()
        self.assertEqual(other.list_logs(),[])
        self.assertEqual(len(self.audit().list_logs()),1)

    def test_inherited_branch_scope(self):
        result=self.tag()
        rid=result.record_id
        self.tag(3600)
        self.db.execute("INSERT INTO break_records(break_id,record_id,duration_seconds,source) VALUES('br',?,60,'MANUAL')",(rid,))
        self.db.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b2','b2','Other')")
        other=self.audit(branch="b2")
        with self.assertRaises(ValueError):
            with other.transaction():
                with other.track("break_records","br","UPDATE","Wrong branch"):
                    self.fail("Other branch's break reached")
        svc=self.audit()
        with svc.transaction():
            with svc.track("break_records","br","UPDATE","Break correction"):
                self.db.execute("UPDATE break_records SET duration_seconds=120 WHERE break_id='br'")
        self.assertEqual(json.loads(svc.list_logs()[0].after_json)["duration_seconds"],120)

    def test_physical_delete_rejected(self):
        svc=self.audit()
        with self.assertRaises(ValueError):
            with svc.transaction():
                with svc.track("app_settings","duplicate_window_seconds","UPDATE","Delete"):
                    self.db.execute("DELETE FROM app_settings WHERE setting_key='duplicate_window_seconds'")
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM app_settings WHERE setting_key='duplicate_window_seconds'").fetchone())

    def test_action_and_table_allowlists(self):
        svc=self.audit()
        with svc.transaction():
            for table,action in [("audit_logs","UPDATE"),("employees; DROP TABLE employees","UPDATE"),("employees","DELETE")]:
                with self.assertRaises(ValueError):
                    with svc.track(table,"e",action,"Invalid"):
                        self.fail("Unsupported target/action proceeded")

    def test_existing_append_only_triggers(self):
        self.change_status()
        for sql in ("UPDATE audit_logs SET reason='changed'","DELETE FROM audit_logs"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql)
        self.assertEqual(self.count("audit_logs"),1)

    def test_filter_paging_and_time_limits(self):
        self.change_status()
        self.change_status(value="ACTIVE")
        svc=self.audit()
        rows=svc.list_logs(target_table="employees",target_id="e",action="UPDATE",admin_id="a",actor_type="ADMIN")
        self.assertEqual(len(rows),2)
        self.assertEqual(len(svc.list_logs(limit=1)),1)
        self.assertNotEqual(svc.list_logs(limit=1)[0].audit_id,svc.list_logs(limit=1,offset=1)[0].audit_id)
        timestamp=rows[0].created_at
        self.assertGreaterEqual(len(svc.list_logs(start_at=timestamp,end_at=timestamp+1)),1)
        self.assertEqual(svc.list_logs(start_at=timestamp+1),[])
        for kwargs in ({"limit":501},{"offset":-1},{"start_at":1,"end_at":1}):
            with self.assertRaises(ValueError):
                svc.list_logs(**kwargs)

    def test_clock_release_existing_contract(self):
        self.tag(3600,received_monotonic=2)
        release(self.db,"b","d","Verified time",now=self.scan.tagged_at+10)
        row=self.audit().list_logs(action="CLOCK_HOLD_RELEASE",actor_type="SYSTEM")[0]
        self.assertIsNone(row.admin_id)
        self.assertEqual(json.loads(row.before_json),{"hold":"CLOCK_DRIFT"})
        self.assertEqual(json.loads(row.after_json),{"hold":None,"quality":"LOCAL"})
        self.assertIsNone(self.service.clock_state.get_hold())

    def test_admin_cannot_use_generic_update_to_clear_clock(self):
        self.tag(3600,received_monotonic=2)
        svc=self.audit()
        with self.assertRaises(ValueError):
            with svc.transaction():
                with svc.track("app_settings","clock_hold:d","UPDATE","Generic clear"):
                    self.service.clock_state.clear()
        self.assertIsNotNone(self.service.clock_state.get_hold())

    def test_attendance_correction_records_both_times(self):
        initial=self.tag()
        self.tag(3600)
        svc=self.audit()
        with svc.transaction():
            with svc.track("attendance_records",initial.record_id,"ADJUST","Correct actual departure"):
                self.db.execute("UPDATE attendance_records SET check_out_at=check_out_at+60,revision=revision+1 WHERE record_id=?",(initial.record_id,))
        row=svc.list_logs(target_table="attendance_records")[0]
        old,new=json.loads(row.before_json),json.loads(row.after_json)
        self.assertEqual(new["check_out_at"]-old["check_out_at"],60)
        self.assertEqual(new["revision"],old["revision"]+1)
        self.assertEqual(self.count("attendance_events"),2)

    def test_all_snapshot_queries_match_schema(self):
        from app.repositories.audit_repository import TARGETS
        repo=self.audit().repo
        for table in TARGETS:
            with self.subTest(table=table):
                self.assertIsNone(repo.snapshot("b",table,"missing-id"))

    def test_query_filter_is_parameterized(self):
        self.change_status()
        self.assertEqual(self.audit().list_logs(target_id="e' OR 1=1 --"),[])
        self.assertEqual(self.count("audit_logs"),1)


if __name__ == "__main__":
    unittest.main()
