"""STEP 18.1 — real schema-v1 SQLite admin account repository tests.

All writes are against isolated disposable DBs; the operating DB is never used.
"""
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.database.connection import get_connection
from app.infrastructure.password_hasher import hash_password, verify_password
from app.models.audit import AuditActor
from app.models.auth import (
    AdminAccount, AdminAccountConflict, AdminAccountNotFound, AuthThrottle,
    AuthUnavailable, DuplicateAdminUsername, LastActiveAdminError,
)
from app.repositories.admin_repository import AdminRepository
from app.services.audit_service import AuditService

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Repository fixture password only"
NEW_PASSWORD = "Repository changed fixture password"


class AdminRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = hash_password(PASSWORD)
        cls.changed = hash_password(NEW_PASSWORD)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-admin-repo-")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "admin-test.db"
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches (branch_id,branch_code,name) VALUES ('b','BR','Test')")
            conn.commit()
        self.conn = get_connection(self.path)
        self.addCleanup(self.conn.close)
        self.repo = AdminRepository(self.conn)

    @contextmanager
    def write(self, conn=None):
        c = self.conn if conn is None else conn
        c.execute("BEGIN IMMEDIATE")
        try:
            yield
            c.commit()
        except BaseException:
            c.rollback()
            raise

    def add(self, admin_id="a", username="Alice", display="테스트 관리자", active=True):
        with self.write():
            return self.repo.create_account(admin_id,username,self.encoded,display,is_active=active)

    def seed_two(self):
        self.add("a","Alice")
        self.add("b","Bob")

    def test_empty_lookup_and_counts(self):
        self.assertIsNone(self.repo.get_account_by_id("missing"))
        self.assertIsNone(self.repo.get_account_by_username("missing"))
        self.assertIsNone(self.repo.get_credential_by_id("missing"))
        self.assertIsNone(self.repo.get_credential_by_username("missing"))
        self.assertFalse(self.repo.username_exists("missing"))
        self.assertEqual(self.repo.list_accounts(),[])
        self.assertEqual(self.repo.count_accounts(),0)
        self.assertEqual(self.repo.count_accounts(active_only=True),0)

    def test_create_and_public_projection(self):
        created=self.add()
        self.assertIsInstance(created,AdminAccount)
        self.assertEqual(asdict(created),{
            "admin_id":"a","username":"Alice","display_name":"테스트 관리자",
            "is_active":True,"created_at":created.created_at,"updated_at":created.updated_at,
            "role":None,"deleted_at":None,"deleted_by":None,
        })
        self.assertEqual(created.created_at,created.updated_at)
        self.assertGreater(created.created_at,0)
        self.assertEqual(self.repo.get_account_by_id("a"),created)
        self.assertEqual(self.repo.get_account_by_username("alice"),created)
        self.assertEqual(self.repo.list_accounts(),[created])
        self.assertNotIn(self.encoded,repr(created))
        self.assertNotIn("password_hash",asdict(created))
        credential=self.repo.get_credential_by_username("ALICE")
        self.assertEqual(credential.account,created)
        self.assertEqual(credential.password_hash,self.encoded)
        self.assertNotIn(self.encoded,repr(credential))
        self.assertTrue(verify_password(PASSWORD,credential.password_hash))

    def test_distinct_admins_and_ordered_list(self):
        self.add("z","Zulu")
        self.add("b","Bob",active=False)
        self.add("a","alice")
        self.assertEqual([a.username for a in self.repo.list_accounts()],["alice","Bob","Zulu"])
        self.assertEqual([a.username for a in self.repo.list_accounts(active_only=True)],["alice","Zulu"])
        self.assertEqual(self.repo.count_accounts(),3)
        self.assertEqual(self.repo.count_accounts(active_only=True),2)

    def test_case_insensitive_duplicate_rejected_without_overwrite(self):
        original=self.add("a","Alice")
        self.assertTrue(self.repo.username_exists("ALICE"))
        with self.write():
            with self.assertRaises(DuplicateAdminUsername) as raised:
                self.repo.create_account("b","aLiCe",self.changed,"새 이름")
            self.assertNotIn("aLiCe",str(raised.exception))
            self.assertNotIn(self.changed,str(raised.exception))
        self.assertEqual(self.repo.count_accounts(),1)
        self.assertEqual(self.repo.get_account_by_id("a"),original)
        self.assertEqual(self.repo.get_credential_by_id("a").password_hash,self.encoded)

    def test_inactive_username_reserved_and_lookup_includes_status(self):
        self.add("a","Alice",active=False)
        self.assertTrue(self.repo.username_exists("alice"))
        self.assertFalse(self.repo.get_credential_by_username("ALICE").account.is_active)
        with self.write(), self.assertRaises(DuplicateAdminUsername):
            self.repo.create_account("b","ALICE",self.changed,"Duplicate")
        self.assertEqual(self.repo.count_accounts(),1)
        self.assertEqual(self.repo.count_accounts(active_only=True),0)

    def test_duplicate_primary_id_rejected_no_raw_value(self):
        self.add()
        with self.write():
            with self.assertRaises(AdminAccountConflict):
                self.repo.create_account("a","Other",self.changed,"Other")
        self.assertEqual(self.repo.count_accounts(),1)

    def test_no_plaintext_or_malformed_hash_written(self):
        for invalid in (PASSWORD,"scrypt-v1$bad","",None,self.encoded.upper()):
            with self.subTest(invalid_type=type(invalid).__name__):
                with self.write():
                    with self.assertRaises(AuthUnavailable) as raised:
                        self.repo.create_account("a","Alice",invalid,"Name")
                    self.assertNotIn(PASSWORD,str(raised.exception))
        self.assertEqual(self.repo.count_accounts(),0)

    def test_required_persistence_fields_reject_empty_nul_and_surrogate(self):
        values = [("", "Alice", "Name"),("a","   ","Name"),("a","Alice",""),
                  ("a","A\x00lice","Name"),("a","Alice","\ud800"),(None,"Alice","Name")]
        for admin_id,username,display in values:
            with self.subTest(admin_id=admin_id,username=repr(username)):
                with self.write(),self.assertRaises(ValueError):
                    self.repo.create_account(admin_id,username,self.encoded,display)
        self.assertEqual(self.repo.count_accounts(),0)

    def test_nul_lookup_rejected_to_avoid_nocase_truncation(self):
        self.add()
        for method in (self.repo.username_exists,self.repo.get_account_by_username,
                       self.repo.get_credential_by_username):
            with self.subTest(method=method.__name__),self.assertRaises(ValueError):
                method("Alice\x00suffix")

    def test_query_parameters_not_sql_fragments(self):
        self.add()
        malicious="' OR 1=1 --"
        self.assertFalse(self.repo.username_exists(malicious))
        self.assertIsNone(self.repo.get_account_by_username(malicious))
        self.assertIsNone(self.repo.get_credential_by_username(malicious))
        with self.write():
            self.repo.create_account("b","Bob",self.encoded,"O'Reilly")
        self.assertEqual(self.repo.get_account_by_id("b").display_name,"O'Reilly")
        self.assertEqual(self.repo.count_accounts(),2)

    def test_display_name_update_preserves_identity_and_hash(self):
        before=self.add()
        with self.write():
            self.conn.execute("UPDATE admin_users SET updated_at=1 WHERE admin_id='a'")
            self.assertTrue(self.repo.update_display_name("a","변경 관리자"))
            self.assertFalse(self.repo.update_display_name("a","변경 관리자"))
        after=self.repo.get_account_by_id("a")
        self.assertEqual((after.admin_id,after.username,after.display_name),("a","Alice","변경 관리자"))
        self.assertEqual(after.created_at,before.created_at)
        self.assertGreater(after.updated_at,1)
        self.assertEqual(self.repo.get_credential_by_id("a").password_hash,self.encoded)

    def test_unknown_account_updates_fail_safely(self):
        with self.write():
            with self.assertRaises(AdminAccountNotFound):
                self.repo.update_display_name("missing","Name")
            with self.assertRaises(AdminAccountNotFound):
                self.repo.set_account_active("missing",is_active=True)
            with self.assertRaises(AdminAccountConflict):
                self.repo.replace_password_hash("missing",self.encoded,self.changed)

    def test_activate_deactivate_and_noop(self):
        self.seed_two()
        with self.write():
            self.assertTrue(self.repo.set_account_active("a",is_active=False))
            self.assertFalse(self.repo.set_account_active("a",is_active=False))
            self.assertTrue(self.repo.set_account_active("a",is_active=True))
            self.assertFalse(self.repo.set_account_active("a",is_active=True))
        self.assertEqual(self.repo.count_accounts(active_only=True),2)
        self.assertTrue(self.repo.get_account_by_id("a").is_active)

    def test_last_active_protected_even_when_inactive_accounts_exist(self):
        self.add()
        self.add("b","Bob",active=False)
        with self.write():
            with self.assertRaises(LastActiveAdminError):
                self.repo.set_account_active("a",is_active=False)
        self.assertEqual(self.repo.count_accounts(active_only=True),1)
        self.assertTrue(self.repo.get_account_by_id("a").is_active)
        self.assertFalse(self.repo.get_account_by_id("b").is_active)

    def test_separate_transactions_cannot_disable_both_admins(self):
        self.seed_two()
        with self.write():
            self.assertTrue(self.repo.set_account_active("a",is_active=False))
        with closing(get_connection(self.path)) as second:
            repo=AdminRepository(second)
            with self.write(second):
                with self.assertRaises(LastActiveAdminError):
                    repo.set_account_active("b",is_active=False)
            self.assertEqual(repo.count_accounts(active_only=True),1)
        self.assertEqual(self.repo.count_accounts(active_only=True),1)

    def test_legacy_invalid_hash_cannot_be_activated(self):
        self.add()
        with self.write():
            self.conn.execute("""INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active)
                VALUES('legacy','legacy','unsupported-old-format','Legacy',0)""")
            with self.assertRaises(AuthUnavailable):
                self.repo.set_account_active("legacy",is_active=True)
        self.assertFalse(self.repo.get_account_by_id("legacy").is_active)
        self.assertEqual(self.repo.count_accounts(active_only=True),1)

    def test_status_requires_bool_no_string_or_integer_coercion(self):
        self.seed_two()
        for flag in ("false",0,1,None):
            with self.write(),self.assertRaises(ValueError):
                self.repo.set_account_active("a",is_active=flag)
        self.assertTrue(self.repo.get_account_by_id("a").is_active)

    def test_password_hash_compare_and_swap(self):
        before=self.add()
        with self.write():
            self.conn.execute("UPDATE admin_users SET updated_at=1 WHERE admin_id='a'")
            self.repo.replace_password_hash("a",self.encoded,self.changed)
            with self.assertRaises(AdminAccountConflict):
                self.repo.replace_password_hash("a",self.encoded,self.changed)
        after=self.repo.get_credential_by_id("a")
        self.assertTrue(verify_password(NEW_PASSWORD,after.password_hash))
        self.assertFalse(verify_password(PASSWORD,after.password_hash))
        self.assertEqual(after.account.created_at,before.created_at)
        self.assertGreater(after.account.updated_at,1)

    def test_inactive_noop_and_plaintext_hash_updates_blocked(self):
        self.seed_two()
        with self.write():
            with self.assertRaises(AuthUnavailable):
                self.repo.replace_password_hash("a",self.encoded,NEW_PASSWORD)
            with self.assertRaises(AdminAccountConflict):
                self.repo.replace_password_hash("a",self.encoded,self.encoded)
            self.repo.set_account_active("a",is_active=False)
            with self.assertRaises(AdminAccountConflict):
                self.repo.replace_password_hash("a",self.encoded,self.changed)
        self.assertEqual(self.repo.get_credential_by_id("a").password_hash,self.encoded)

    def test_mutations_require_transaction(self):
        operations=[
            lambda:self.repo.create_account("a","Alice",self.encoded,"Name"),
            lambda:self.repo.update_display_name("a","Name"),
            lambda:self.repo.set_account_active("a",is_active=False),
            lambda:self.repo.replace_password_hash("a",self.encoded,self.changed),
            lambda:self.repo.insert_admin("a",self.encoded),
            lambda:self.repo.update_password("a",self.encoded,self.changed),
        ]
        for operation in operations:
            with self.assertRaises(RuntimeError):
                operation()
        self.assertEqual(self.repo.count_accounts(),0)

    def test_caller_rollback_undoes_new_create_and_mutations(self):
        self.seed_two()
        baseline=self.repo.list_accounts()
        self.conn.execute("BEGIN IMMEDIATE")
        self.repo.create_account("c","Carol",self.encoded,"Name")
        self.repo.update_display_name("a","Changed")
        self.repo.set_account_active("b",is_active=False)
        self.repo.replace_password_hash("a",self.encoded,self.changed)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(self.repo.list_accounts(),baseline)
        self.assertEqual(self.repo.get_credential_by_id("a").password_hash,self.encoded)
        self.assertIsNone(self.repo.get_account_by_id("c"))

    def test_actual_read_only_connection_can_read_but_not_write(self):
        self.add()
        with closing(get_connection(self.path,read_only=True)) as conn:
            repo=AdminRepository(conn)
            self.assertEqual(repo.get_account_by_id("a"),self.repo.get_account_by_id("a"))
            conn.execute("BEGIN")
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    repo.update_display_name("a","Changed")
            finally:
                conn.rollback()
        self.assertEqual(self.repo.get_account_by_id("a").display_name,"테스트 관리자")

    def test_compatible_with_existing_audit_transaction_and_redaction(self):
        audit=AuditService(self.conn,"b",AuditActor.system())
        with audit.transaction():
            with audit.track("admin_users","a","CREATE","테스트 계정 등록"):
                self.repo.create_account("a","Alice",self.encoded,"Name")
        with AuditService(self.conn,"b",AuditActor.admin("a")).transaction() as a:
            with a.track("admin_users","a","UPDATE","테스트 이름 변경"):
                self.repo.update_display_name("a","Changed")
            with a.track("admin_users","a","UPDATE","테스트 해시 변경"):
                self.repo.replace_password_hash("a",self.encoded,self.changed)
        rows=self.conn.execute("SELECT * FROM audit_logs").fetchall()
        self.assertEqual(len(rows),3)
        content=str([tuple(r) for r in rows])
        self.assertNotIn(PASSWORD,content)
        self.assertNotIn(self.encoded,content)
        self.assertNotIn(self.changed,content)
        self.assertIn("password_hash",content)

    def test_audit_failure_rolls_back_account_insert(self):
        audit=AuditService(self.conn,"b",AuditActor.system())
        with self.assertRaisesRegex(RuntimeError,"test failure"):
            with audit.transaction():
                with audit.track("admin_users","a","CREATE","Test"):
                    self.repo.create_account("a","Alice",self.encoded,"Name")
                    raise RuntimeError("test failure")
        self.assertEqual(self.repo.count_accounts(),0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM audit_logs").fetchone()[0],0)

    def test_legacy_api_remains_fixed_admin_and_throttle(self):
        self.add("b","Bob")
        with self.write():
            self.repo.insert_admin("a",self.encoded)
            self.repo.set_throttle(AuthThrottle(1,0))
        self.assertEqual(self.repo.get_admin().admin_id,"a")
        self.assertTrue(self.repo.other_active_exists())
        self.assertEqual(self.repo.throttle(),AuthThrottle(1,0))
        self.assertEqual(self.repo.branch_id(),"b")
        with self.write():
            with self.assertRaises(AuthUnavailable):
                self.repo.update_password("b",self.encoded,self.changed)
            self.repo.update_password("a",self.encoded,self.changed)
            self.repo.set_throttle(AuthThrottle())
        self.assertEqual(self.repo.get_admin().password_hash,self.changed)
        self.assertEqual(self.repo.get_credential_by_id("b").password_hash,self.encoded)
        self.assertEqual(self.repo.throttle(),AuthThrottle())

    def test_legacy_writes_also_refuse_plaintext(self):
        with self.write(),self.assertRaises(AuthUnavailable):
            self.repo.insert_admin("a",PASSWORD)
        with self.write():
            self.repo.insert_admin("a",self.encoded)
            with self.assertRaises(AuthUnavailable):
                self.repo.update_password("a",self.encoded,NEW_PASSWORD)
        self.assertEqual(self.repo.get_admin().password_hash,self.encoded)

    def test_schema_and_db_settings_unchanged(self):
        before=tuple(self.conn.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY name"))
        self.seed_two()
        with self.write():
            self.repo.update_display_name("a","Changed")
        after=tuple(self.conn.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY name"))
        self.assertEqual([tuple(r) for r in before],[tuple(r) for r in after])
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone()[0],1)
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0],"wal")


if __name__ == "__main__":
    unittest.main()
