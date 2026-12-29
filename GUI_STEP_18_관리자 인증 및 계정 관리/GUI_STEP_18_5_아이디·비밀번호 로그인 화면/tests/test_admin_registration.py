"""STEP 18.2 registration policy and real SQLite service integration."""
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from app.database.connection import get_connection
from app.infrastructure.password_hasher import hash_password, verify_password
from app.models.auth import (
    AdminAccount, AuthUnavailable, DuplicateAdminUsername, PasswordConfirmationError,
    PasswordPolicyError, RegistrationClosed, RegistrationInputError, SessionRequired,
)
from app.repositories.admin_repository import AdminRepository, THROTTLE_KEY
from app.services.admin_registration_policy import (
    normalize_username, normalize_display_name, validate_registration_password,
)
from app.services.auth_service import AuthService

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Registration fixture password"
OTHER_PASSWORD = "Second fixture password here"


class RegistrationPolicyTests(unittest.TestCase):
    def test_username_ascii_boundaries_canonicalization(self):
        for value, expected in (
            ("ABC","abc"), ("A"*32,"a"*32), ("  Team.Admin_01-2  ","team.admin_01-2"),
            ("123","123"),
        ):
            with self.subTest(value=value):
                self.assertEqual(normalize_username(value),expected)

    def test_username_invalid_values(self):
        for value in ("","  ","ab","a"*33,"관리자","Ålice","_abc","abc def",
                      "abc@domain","abc\n","abc\x00",None,42):
            with self.subTest(value=repr(value)), self.assertRaises(RegistrationInputError) as raised:
                normalize_username(value)
            self.assertEqual(raised.exception.field,"username")

    def test_name_unicode_trim_and_boundary(self):
        self.assertEqual(normalize_display_name("  김 관리자  "),"김 관리자")
        self.assertEqual(normalize_display_name("e\u0301"),"é")
        self.assertEqual(normalize_display_name("가"*50),"가"*50)

    def test_name_empty_control_and_length_rejected(self):
        for value in ("","  ","a"*51,"김\n관리자","x\x00y","name\u202ey","\ud800",None,1):
            with self.subTest(value=repr(value)),self.assertRaises(RegistrationInputError) as raised:
                normalize_display_name(value)
            self.assertEqual(raised.exception.field,"display_name")

    def test_password_policy_and_exact_confirmation(self):
        for value in (" ","x"*14,"x"*129," "*15,None):
            with self.subTest(value_type=type(value).__name__),self.assertRaises(PasswordPolicyError):
                validate_registration_password(value,value)
        for value in ("x"*15,"x"*128,"   " + PASSWORD + "  "):
            self.assertEqual(validate_registration_password(value,value),value)
        composed=PASSWORD+"é"
        decomposed=PASSWORD+"e\u0301"
        self.assertEqual(validate_registration_password(decomposed,decomposed),composed)
        for other in (OTHER_PASSWORD,None,"x"*129,PASSWORD+" "):
            with self.assertRaises(PasswordConfirmationError) as raised:
                validate_registration_password(PASSWORD,other)
            self.assertNotIn(PASSWORD,str(raised.exception))
        with self.assertRaises(PasswordConfirmationError):
            validate_registration_password(composed,decomposed)


class RegistrationServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_hash=hash_password(PASSWORD)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="rfid-admin-registration-")
        self.addCleanup(tmp.cleanup)
        self.db=Path(tmp.name)/"registration.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
            conn.commit()
        self.auth=AuthService(self.db,"BR")

    def query(self,sql,args=()):
        with closing(get_connection(self.db,read_only=True)) as conn:
            return [tuple(r) for r in conn.execute(sql,args)]

    def write(self,sql,args=()):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql,args)

    def first(self,username="admin",name="총관리자",password=PASSWORD):
        return self.auth.register_first_admin(username,name,password,password)

    def login_legacy_or_registered_admin(self):
        account=self.first()
        self.auth.login(PASSWORD)
        return account

    def assert_no_registration(self):
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(0,)])

    def test_first_registration_uses_real_db_hash_and_system_audit(self):
        self.assertTrue(self.auth.can_register_first_admin())
        result=self.first("  First.Admin  ","  김 관리자  ")
        self.assertIsInstance(result,AdminAccount)
        self.assertEqual(result.username,"first.admin")
        self.assertEqual(result.display_name,"김 관리자")
        self.assertTrue(result.is_active)
        self.assertEqual(str(UUID(result.admin_id)),result.admin_id)
        self.assertNotIn("password_hash",asdict(result))
        with closing(get_connection(self.db,read_only=True)) as conn:
            credential=AdminRepository(conn).get_credential_by_id(result.admin_id)
        self.assertEqual(credential.account,result)
        self.assertTrue(verify_password(PASSWORD,credential.password_hash))
        self.assertNotIn(PASSWORD,credential.password_hash)
        row=self.query("""SELECT actor_type,admin_id,branch_id,action,target_table,target_id,after_json
                          FROM audit_logs""")[0]
        self.assertEqual(row[:6],("SYSTEM",None,"b","CREATE","admin_users",result.admin_id))
        self.assertNotIn(PASSWORD,row[6])
        self.assertNotIn(credential.password_hash,row[6])
        self.assertFalse(self.auth.can_register_first_admin())
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        # STEP 18.5: a registered custom ID is now ready for named login.
        self.auth.check_ready()
        self.assertEqual(self.auth.login("first.admin", PASSWORD).admin_id, result.admin_id)

    def test_first_registration_does_not_sign_in_implicitly_even_admin_id(self):
        account=self.first()
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        self.assertEqual(self.auth.login(PASSWORD).admin_id,account.admin_id)

    def test_required_fields_and_password_errors_make_no_changes_or_kdf(self):
        cases=[
            ("", "Name",PASSWORD,PASSWORD,RegistrationInputError),
            ("admin","",PASSWORD,PASSWORD,RegistrationInputError),
            ("admin","Name","short","short",PasswordPolicyError),
            ("admin","Name",PASSWORD,OTHER_PASSWORD,PasswordConfirmationError),
        ]
        with patch("app.services.auth_service.hash_password") as derive:
            for user,name,password,confirmation,error in cases:
                with self.subTest(error=error.__name__),self.assertRaises(error):
                    self.auth.register_first_admin(user,name,password,confirmation)
            derive.assert_not_called()
        self.assert_no_registration()
        self.assertTrue(self.auth.can_register_first_admin())

    def test_public_registration_blocked_even_different_username_and_no_kdf(self):
        result=self.first()
        with patch("app.services.auth_service.hash_password") as derive:
            for username in ("other","ADMIN"):
                with self.assertRaises(RegistrationClosed):
                    self.auth.register_first_admin(username,"Other",OTHER_PASSWORD,OTHER_PASSWORD)
            derive.assert_not_called()
        self.assertEqual(self.query("SELECT admin_id FROM admin_users"),[(result.admin_id,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(1,)])

    def test_inactive_account_also_closes_public_signup_and_old_cli_for_real_hash(self):
        account=self.first("custom")
        self.write("UPDATE admin_users SET is_active=0 WHERE admin_id=?",(account.admin_id,))
        self.assertFalse(self.auth.can_register_first_admin())
        with self.assertRaises(RegistrationClosed):
            self.first("other")
        with self.assertRaises(AuthUnavailable):
            self.auth.check_initializable()
        with self.assertRaises(AuthUnavailable):
            self.auth.initialize(OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT username,is_active FROM admin_users"),[("custom",0)])

    def test_inactive_unsupported_old_fixture_closes_public_signup_only(self):
        self.write("""INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active)
                      VALUES('old','legacy','test-only','Fixture',0)""")
        self.assertFalse(self.auth.can_register_first_admin())
        with self.assertRaises(RegistrationClosed):
            self.first()
        # Retain existing explicit operator CLI compatibility. No destructive migration.
        self.auth.check_initializable()
        self.auth.initialize(PASSWORD)
        self.assertEqual(self.query("SELECT is_active FROM admin_users WHERE admin_id='old'"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(2,)])

    def test_legacy_active_or_malformed_admin_closes_public_signup(self):
        self.write("""INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active)
                      VALUES('old','admin','unsupported','Fixture',1)""")
        self.assertFalse(self.auth.can_register_first_admin())
        with self.assertRaises(RegistrationClosed):
            self.first()
        self.assertEqual(self.query("SELECT password_hash FROM admin_users"),[("unsupported",)])

    def test_first_registration_rechecks_inside_write_transaction(self):
        other=AuthService(self.db,"BR")
        won=[]
        def interleave(password):
            # Deterministic preflight/write race across separate connections:
            # another service registers while our KDF is in progress.
            with patch("app.services.auth_service.hash_password",wraps=hash_password):
                won.append(other.register_first_admin("winner","Winner",OTHER_PASSWORD,OTHER_PASSWORD))
            return hash_password(password)
        with patch("app.services.auth_service.hash_password",side_effect=interleave):
            with self.assertRaises(RegistrationClosed):
                self.first("loser")
        self.assertEqual(self.query("SELECT username FROM admin_users"),[("winner",)])
        self.assertEqual(self.query("SELECT target_id FROM audit_logs"),[(won[0].admin_id,)])

    def test_first_registration_audit_error_rolls_back(self):
        self.write("""CREATE TRIGGER fail_registration_audit BEFORE INSERT ON audit_logs
                      BEGIN SELECT RAISE(ABORT,'PRIVATE_AUDIT_FAILURE'); END""")
        with self.assertRaises(AuthUnavailable) as raised:
            self.first()
        self.assertNotIn("PRIVATE_AUDIT_FAILURE",str(raised.exception))
        self.assert_no_registration()
        self.assertTrue(self.auth.can_register_first_admin())

    def test_corrupt_throttle_fails_closed_without_hashing(self):
        self.write("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",(THROTTLE_KEY,'{"failures":0,"locked_until":99}'))
        with patch("app.services.auth_service.hash_password") as derive:
            with self.assertRaises(AuthUnavailable):
                self.auth.can_register_first_admin()
            with self.assertRaises(AuthUnavailable):
                self.first()
            derive.assert_not_called()
        self.assert_no_registration()

    def test_valid_old_throttle_is_cleared_on_success_only(self):
        value=json.dumps({"failures":1,"locked_until":0})
        self.write("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",(THROTTLE_KEY,value))
        with self.assertRaises(PasswordConfirmationError):
            self.auth.register_first_admin("admin","Name",PASSWORD,OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT value_json FROM app_settings WHERE setting_key=?",(THROTTLE_KEY,)),[(value,)])
        self.first()
        self.assertEqual(self.query("SELECT value_json FROM app_settings WHERE setting_key=?",(THROTTLE_KEY,)),[])

    def test_additional_registration_denies_no_session_before_hash(self):
        self.first()
        with patch("app.services.auth_service.hash_password") as derive:
            with self.assertRaises(SessionRequired):
                self.auth.register_additional_admin("extra","Name",OTHER_PASSWORD,OTHER_PASSWORD)
            derive.assert_not_called()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])

    def test_authenticated_additional_registration_preserves_session_and_actor(self):
        actor=self.login_legacy_or_registered_admin()
        session=self.auth.require_session()
        extra=self.auth.register_additional_admin("Manager-01","추가 관리자",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertEqual(extra.username,"manager-01")
        self.assertTrue(extra.is_active)
        self.assertNotEqual(extra.admin_id,actor.admin_id)
        self.assertIs(self.auth.require_session(),session)
        with closing(get_connection(self.db,read_only=True)) as conn:
            credential=AdminRepository(conn).get_credential_by_id(extra.admin_id)
        self.assertTrue(verify_password(OTHER_PASSWORD,credential.password_hash))
        log=self.query("""SELECT actor_type,admin_id,branch_id,action,target_id,after_json
                          FROM audit_logs WHERE target_id=?""",(extra.admin_id,))[0]
        self.assertEqual(log[:5],("ADMIN",actor.admin_id,"b","CREATE",extra.admin_id))
        self.assertNotIn(OTHER_PASSWORD,log[5])
        self.assertNotIn(credential.password_hash,log[5])
        self.assertFalse(self.auth.can_register_first_admin())

    def test_old_console_admin_can_register_additional_account(self):
        actor=self.auth.initialize(PASSWORD)
        self.auth.login(PASSWORD)
        extra=self.auth.register_additional_admin("other","Other",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT admin_id FROM audit_logs WHERE target_id=?",(extra.admin_id,)),[(actor,)])

    def test_additional_duplicate_case_and_inactive_are_reserved(self):
        self.login_legacy_or_registered_admin()
        extra=self.auth.register_additional_admin("second","Name",OTHER_PASSWORD,OTHER_PASSWORD)
        self.write("UPDATE admin_users SET is_active=0 WHERE admin_id=?",(extra.admin_id,))
        with patch("app.services.auth_service.hash_password") as derive:
            for name in ("ADMIN","SECOND"):
                with self.assertRaises(DuplicateAdminUsername):
                    self.auth.register_additional_admin(name,"Name",OTHER_PASSWORD,OTHER_PASSWORD)
            derive.assert_not_called()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(2,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(2,)])

    def test_additional_duplicate_rechecked_after_hash(self):
        self.login_legacy_or_registered_admin()
        other=AuthService(self.db,"BR")
        other.login(PASSWORD)
        def interleave(password):
            with patch("app.services.auth_service.hash_password",wraps=hash_password):
                other.register_additional_admin("RACE","Winner",OTHER_PASSWORD,OTHER_PASSWORD)
            return hash_password(password)
        with patch("app.services.auth_service.hash_password",side_effect=interleave):
            with self.assertRaises(DuplicateAdminUsername):
                self.auth.register_additional_admin("race","Loser",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT display_name FROM admin_users WHERE username='race'"),[("Winner",)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(2,)])

    def test_revoked_admin_during_hash_cannot_register(self):
        actor=self.login_legacy_or_registered_admin()
        def interleave(password):
            self.write("UPDATE admin_users SET is_active=0 WHERE admin_id=?",(actor.admin_id,))
            return hash_password(password)
        with patch("app.services.auth_service.hash_password",side_effect=interleave):
            with self.assertRaises(SessionRequired):
                self.auth.register_additional_admin("extra","Name",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(1,)])

    def test_password_changed_during_hash_cannot_register(self):
        actor=self.login_legacy_or_registered_admin()
        def interleave(password):
            self.write("UPDATE admin_users SET password_hash=? WHERE admin_id=?",
                       (hash_password(OTHER_PASSWORD),actor.admin_id))
            return hash_password(password)
        with patch("app.services.auth_service.hash_password",side_effect=interleave):
            with self.assertRaises(SessionRequired):
                self.auth.register_additional_admin("extra","Name",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])

    def test_relogin_during_hash_rejects_prior_request(self):
        self.login_legacy_or_registered_admin()
        def interleave(password):
            self.auth.logout()
            self.auth.login(PASSWORD)
            return hash_password(password)
        with patch("app.services.auth_service.hash_password",side_effect=interleave):
            with self.assertRaises(SessionRequired):
                self.auth.register_additional_admin("extra","Name",OTHER_PASSWORD,OTHER_PASSWORD)
        self.auth.require_session()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])

    def test_additional_audit_error_rolls_back_and_clears_uncertain_session(self):
        self.login_legacy_or_registered_admin()
        self.write("""CREATE TRIGGER fail_extra_audit BEFORE INSERT ON audit_logs
                      BEGIN SELECT RAISE(ABORT,'PRIVATE_AUDIT_FAILURE'); END""")
        with self.assertRaises(AuthUnavailable) as raised:
            self.auth.register_additional_admin("extra","Name",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertNotIn("PRIVATE_AUDIT_FAILURE",str(raised.exception))
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(1,)])
        with self.assertRaises(SessionRequired):
            self.auth.require_session()

    def test_hash_error_safe_no_first_registration(self):
        with patch("app.services.auth_service.hash_password",side_effect=AuthUnavailable("비밀번호 처리 실패")):
            with self.assertRaises(AuthUnavailable):
                self.first()
        self.assert_no_registration()

    def test_schema_mismatch_blocks_signup_and_hint(self):
        self.write("PRAGMA user_version=99")
        with self.assertRaises(AuthUnavailable):
            self.auth.can_register_first_admin()
        with self.assertRaises(AuthUnavailable):
            self.first()
        self.assert_no_registration()

    def test_deleted_branch_blocks_signup(self):
        self.write("DELETE FROM branches WHERE branch_id='b'")
        with self.assertRaises(AuthUnavailable):
            self.auth.can_register_first_admin()
        with self.assertRaises(AuthUnavailable):
            self.first()
        self.assert_no_registration()

    def test_db_schema_version_and_wal_unchanged(self):
        before=self.query("SELECT type,name,sql FROM sqlite_schema ORDER BY name")
        self.login_legacy_or_registered_admin()
        self.auth.register_additional_admin("extra","Name",OTHER_PASSWORD,OTHER_PASSWORD)
        self.assertEqual(self.query("SELECT type,name,sql FROM sqlite_schema ORDER BY name"),before)
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])
        self.assertEqual(self.query("PRAGMA journal_mode"),[("wal",)])


if __name__ == "__main__":
    unittest.main()
