"""Real password hashing, isolated SQLite auth integration, persistent throttle."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from io import StringIO
from contextlib import redirect_stdout, redirect_stderr

from app.database.connection import get_connection
from app.infrastructure.password_hasher import hash_password, verify_password, validate_new_password
from app.models.auth import (AuthUnavailable, AuthSetupRequired, LoginLocked,
                             InvalidPassword, SessionRequired, PasswordPolicyError)
from app.repositories.admin_repository import THROTTLE_KEY
from app.services.auth_service import AuthService
from scripts.init_admin import main as init_main

PASSWORD = "Test fixture long password 18"
NEW_PASSWORD = "Another fixture password 18"
WRONG = "Incorrect fixture password 18"
ROOT = Path(__file__).resolve().parents[1]


def make_db(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
        conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
        conn.commit()


class PasswordTests(unittest.TestCase):
    def test_hash_uses_random_salt_and_verifies(self):
        left,right=hash_password(PASSWORD),hash_password(PASSWORD)
        self.assertNotEqual(left,right)
        self.assertNotIn(PASSWORD,left)
        self.assertTrue(verify_password(PASSWORD,left))
        self.assertFalse(verify_password(WRONG,left))

    def test_password_limits(self):
        for value in ("short", " "*15, "a"*129):
            with self.subTest(value_length=len(value)), self.assertRaises(PasswordPolicyError):
                hash_password(value)
        self.assertEqual(validate_new_password("a"*128),"a"*128)

    def test_unicode_nfc_and_no_strip(self):
        composed="비밀번호 예시 길게 설정합니다 e\u0301"
        stored=hash_password(composed)
        self.assertTrue(verify_password(composed.replace("e\u0301","é"),stored))
        self.assertFalse(verify_password(composed+" ",stored))

    def test_reject_unknown_hash_and_unbounded_cost(self):
        for bad in ("plaintext-test", "scrypt-v1$999999999$8$3$"+"0"*32+"$"+"0"*64):
            with self.assertRaises(AuthUnavailable):
                verify_password(PASSWORD,bad)

    def test_oversized_input_rejected(self):
        encoded=hash_password(PASSWORD)
        self.assertFalse(verify_password("x"*100000,encoded))


class AuthServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"test.db"
        make_db(self.db)
        self.time=1800000000
        self.auth=self.service()

    def service(self):
        return AuthService(self.db,now=lambda:self.time)

    def query(self,sql,args=()):
        with closing(get_connection(self.db,read_only=True)) as conn:
            return [tuple(row) for row in conn.execute(sql,args)]

    def write(self,sql,args=()):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql,args)

    def initialize(self):
        return self.auth.initialize(PASSWORD)

    def throttle(self):
        rows=self.query("SELECT value_json FROM app_settings WHERE setting_key=?",(THROTTLE_KEY,))
        return json.loads(rows[0][0]) if rows else None

    def test_no_admin_never_authenticates(self):
        with self.assertRaises(AuthSetupRequired):
            self.auth.login(PASSWORD)
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])

    def test_bootstrap_preserves_inactive_legacy_record_audits(self):
        self.write("INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active) VALUES('old','legacy','legacy-hash','Legacy',0)")
        admin_id=self.initialize()
        self.assertEqual(self.query("SELECT admin_id,username FROM admin_users WHERE is_active=1"),[(admin_id,"admin")])
        self.assertEqual(self.query("SELECT is_active FROM admin_users WHERE admin_id='old'"),[(0,)])
        row=self.query("SELECT actor_type,action,after_json FROM audit_logs")[0]
        self.assertEqual(row[:2],("SYSTEM","CREATE"))
        self.assertNotIn("password_hash",row[2])
        self.assertNotIn(PASSWORD,row[2])
        self.assertNotIn(PASSWORD,self.query("SELECT password_hash FROM admin_users WHERE username='admin'")[0][0])

    def test_bootstrap_cannot_overwrite(self):
        self.initialize()
        before=self.query("SELECT password_hash FROM admin_users")
        with self.assertRaises(AuthUnavailable):
            self.auth.initialize(NEW_PASSWORD)
        self.assertEqual(self.query("SELECT password_hash FROM admin_users"),before)
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(1,)])

    def test_other_active_account_blocks_bootstrap(self):
        self.write("INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('other','legacy','old','Legacy')")
        with self.assertRaises(AuthUnavailable):
            self.initialize()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])

    def test_missing_db_not_created(self):
        absent=self.db.with_name("missing.db")
        with self.assertRaises(AuthUnavailable):
            AuthService(absent)
        self.assertFalse(absent.exists())

    def test_multiple_branches_require_context(self):
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('b2','BR2','Other')")
        with self.assertRaises(AuthUnavailable):
            self.service()
        self.assertEqual(AuthService(self.db,"BR2").branch_id,"b2")
        with self.assertRaises(AuthUnavailable):
            AuthService(self.db,"missing")

    def test_login_identity_and_logout(self):
        admin_id=self.initialize()
        session=self.auth.login(PASSWORD)
        self.assertEqual(session.admin_id,admin_id)
        self.assertEqual(session.branch_id,"b")
        self.assertEqual(self.auth.require_session(),session)
        self.auth.logout()
        with self.assertRaises(SessionRequired):
            self.auth.require_session()

    def test_failed_login_clears_prior_session(self):
        self.initialize(); self.auth.login(PASSWORD)
        with self.assertRaises(InvalidPassword):
            self.auth.login(WRONG)
        with self.assertRaises(SessionRequired):
            self.auth.require_session()

    def test_lockout_persists_across_service_restarts(self):
        self.initialize()
        for i in range(4):
            with self.assertRaises(InvalidPassword):
                self.service().login(WRONG)
            self.assertEqual(self.throttle()["failures"],i+1)
        with self.assertRaises(LoginLocked) as locked:
            self.service().login(WRONG)
        self.assertEqual(locked.exception.seconds,300)
        with self.assertRaises(LoginLocked):
            self.service().login(PASSWORD)
        self.time+=299
        with self.assertRaises(LoginLocked) as locked:
            self.service().login(PASSWORD)
        self.assertEqual(locked.exception.seconds,1)
        self.time+=1
        self.service().login(PASSWORD)
        self.assertIsNone(self.throttle())

    def test_success_resets_failures(self):
        self.initialize()
        with self.assertRaises(InvalidPassword):
            self.auth.login(WRONG)
        self.auth.login(PASSWORD)
        self.assertIsNone(self.throttle())

    def test_parallel_at_fifth_failure_not_bypassed(self):
        self.initialize()
        self.write("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",
                   (THROTTLE_KEY,json.dumps({"failures":4,"locked_until":0})))
        def attempt():
            try:
                self.service().login(WRONG)
            except LoginLocked:
                return "locked"
            return "unexpected"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(lambda _:attempt(),range(2))),["locked","locked"])
        self.assertEqual(self.throttle(),{"failures":5,"locked_until":self.time+300})

    def test_malformed_throttle_fails_closed(self):
        self.initialize()
        self.write("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",
                   (THROTTLE_KEY,'{"failures":0,"locked_until":99}'))
        with self.assertRaises(AuthUnavailable):
            self.auth.login(PASSWORD)

    def test_inactive_revokes_session_and_denies_login(self):
        self.initialize(); self.auth.login(PASSWORD)
        self.write("UPDATE admin_users SET is_active=0")
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        with self.assertRaises(AuthUnavailable):
            self.auth.login(PASSWORD)

    def test_change_requires_session_and_current_password(self):
        self.initialize()
        with self.assertRaises(SessionRequired):
            self.auth.change_password(PASSWORD,NEW_PASSWORD)
        self.auth.login(PASSWORD)
        with self.assertRaises(InvalidPassword):
            self.auth.change_password(WRONG,NEW_PASSWORD)
        self.assertEqual(self.throttle()["failures"],1)
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(1,)])

    def test_change_preserves_id_audits_and_revokes_both_sessions(self):
        admin_id=self.initialize()
        other=self.service()
        other.login(PASSWORD)
        self.auth.login(PASSWORD)
        old=self.query("SELECT password_hash FROM admin_users")[0][0]
        self.auth.change_password(PASSWORD,NEW_PASSWORD)
        for service in (self.auth,other):
            with self.assertRaises(SessionRequired):
                service.require_session()
        new=self.query("SELECT password_hash FROM admin_users")[0][0]
        self.assertNotEqual(old,new)
        actor,aid,action,before,after=self.query(
            "SELECT actor_type,admin_id,action,before_json,after_json FROM audit_logs WHERE action='UPDATE'")[0]
        self.assertEqual((actor,aid,action),("ADMIN",admin_id,"UPDATE"))
        self.assertEqual(json.loads(after)["_changed_fields"],["password_hash"])
        for value in (old,new,PASSWORD,NEW_PASSWORD):
            self.assertNotIn(value,before+after)
        with self.assertRaises(InvalidPassword):
            self.auth.login(PASSWORD)
        self.assertEqual(self.auth.login(NEW_PASSWORD).admin_id,admin_id)

    def test_change_policy_and_same_password(self):
        self.initialize(); self.auth.login(PASSWORD)
        for new in ("short",PASSWORD):
            with self.assertRaises(PasswordPolicyError):
                self.auth.change_password(PASSWORD,new)
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(1,)])
        self.assertEqual(self.auth.require_session().display_name,"관리자")

    def test_change_rollback_when_audit_insert_fails(self):
        self.initialize(); self.auth.login(PASSWORD)
        original=self.query("SELECT password_hash FROM admin_users")
        self.write("CREATE TRIGGER fail_step18_audit BEFORE INSERT ON audit_logs BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(AuthUnavailable):
            self.auth.change_password(PASSWORD,NEW_PASSWORD)
        self.assertEqual(self.query("SELECT password_hash FROM admin_users"),original)
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        self.auth.login(PASSWORD)

    def test_bootstrap_rollback_when_audit_insert_fails(self):
        self.write("CREATE TRIGGER fail_step18_init BEFORE INSERT ON audit_logs BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(AuthUnavailable):
            self.initialize()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])

    def test_existing_malformed_hash_not_overwritten(self):
        self.write("INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('a','admin','legacy-test','Test')")
        with self.assertRaises(AuthUnavailable):
            self.auth.login(PASSWORD)
        with self.assertRaises(AuthUnavailable):
            self.auth.initialize(PASSWORD)
        self.assertEqual(self.query("SELECT password_hash FROM admin_users"),[("legacy-test",)])

    def test_init_cli_refuses_noninteractive(self):
        with patch("sys.stdin.isatty",return_value=False), patch("scripts.init_admin.getpass.getpass") as prompt, redirect_stderr(StringIO()):
            self.assertEqual(init_main(["--db",str(self.db)]),1)
        prompt.assert_not_called()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])

    def test_init_cli_mismatch_then_success_without_password_output(self):
        output=StringIO()
        with patch("sys.stdin.isatty",return_value=True), patch("scripts.init_admin.getpass.getpass",side_effect=[PASSWORD,NEW_PASSWORD]), redirect_stderr(output):
            self.assertEqual(init_main(["--db",str(self.db)]),1)
        with patch("sys.stdin.isatty",return_value=True), patch("scripts.init_admin.getpass.getpass",side_effect=[PASSWORD,PASSWORD]), redirect_stdout(output):
            self.assertEqual(init_main(["--db",str(self.db)]),0)
        self.assertNotIn(PASSWORD,output.getvalue())
        self.assertNotIn(NEW_PASSWORD,output.getvalue())
        self.auth.login(PASSWORD)


if __name__ == "__main__":
    unittest.main()
