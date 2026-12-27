"""STEP 18.3 password hashing, strict parser, failure safety and auth integration.

The fixed v1 vector was generated from the previous project revision with a
synthetic fixture password and deterministic 16-byte salt. Never use it for
real accounts. Actual account creation uses the platform CSPRNG.
"""
from contextlib import closing
from dataclasses import asdict
import hashlib
import hmac
from pathlib import Path
import sqlite3
import tempfile
import traceback
import unittest
from unittest.mock import patch

from app.database.connection import get_connection
from app.infrastructure import password_hasher as crypto
from app.models.auth import AuthUnavailable, PasswordPolicyError, InvalidPassword, SessionRequired
from app.repositories.admin_repository import AdminRepository, THROTTLE_KEY
from app.services.auth_service import AuthService

ROOT = Path(__file__).resolve().parents[1]
LEGACY_PASSWORD = "Step 18.3 legacy fixture!"
NEW_PASSWORD = "A different fixture passphrase 18.3"
LEGACY_SALT = bytes(range(16))
LEGACY_DIGEST = bytes.fromhex("d2565ce8b68ffcba94ff9eacdf02fabce734c16041226bddea7c8f252aaa1c52")
LEGACY_HASH = "scrypt-v1$32768$8$3$000102030405060708090a0b0c0d0e0f$d2565ce8b68ffcba94ff9eacdf02fabce734c16041226bddea7c8f252aaa1c52"
MODULE = "app.infrastructure.password_hasher"


class PasswordHasherTests(unittest.TestCase):
    def test_fixed_parameters_and_existing_storage_format(self):
        self.assertEqual((crypto.N,crypto.R,crypto.P),(32768,8,3))
        self.assertEqual(crypto.MAX_MEMORY,64*1024*1024)
        self.assertEqual((crypto.SALT_BYTES,crypto.DIGEST_BYTES,crypto.ENCODED_LENGTH),(16,32,117))
        self.assertEqual(crypto.PREFIX,"scrypt-v1$32768$8$3")
        self.assertEqual(len(LEGACY_HASH),crypto.ENCODED_LENGTH)
        self.assertIsNone(crypto.check_hash_format(LEGACY_HASH))

    def test_known_legacy_vector_exactly_compatible(self):
        with patch(MODULE+".secrets.token_bytes",return_value=LEGACY_SALT) as rng:
            self.assertEqual(crypto.hash_password(LEGACY_PASSWORD),LEGACY_HASH)
        rng.assert_called_once_with(16)
        self.assertTrue(crypto.verify_password(LEGACY_PASSWORD,LEGACY_HASH))
        self.assertFalse(crypto.verify_password(NEW_PASSWORD,LEGACY_HASH))

    def test_matches_independent_stdlib_derivation(self):
        expected=hashlib.scrypt(LEGACY_PASSWORD.encode("utf-8"),salt=LEGACY_SALT,
                                n=32768,r=8,p=3,maxmem=64*1024*1024,dklen=32)
        self.assertEqual(expected,LEGACY_DIGEST)

    def test_real_salt_is_fresh_per_hash(self):
        first=crypto.hash_password(LEGACY_PASSWORD)
        second=crypto.hash_password(LEGACY_PASSWORD)
        self.assertNotEqual(first,second)
        # Actual OS-backed randomness: collision probability is negligible.
        self.assertNotEqual(first.split("$")[-2],second.split("$")[-2])
        self.assertNotEqual(first.split("$")[-1],second.split("$")[-1])
        for stored in (first,second):
            self.assertEqual(len(bytes.fromhex(stored.split("$")[-2])),16)
            self.assertEqual(len(bytes.fromhex(stored.split("$")[-1])),32)
            self.assertNotIn(LEGACY_PASSWORD,stored)
            self.assertTrue(crypto.verify_password(LEGACY_PASSWORD,stored))

    def test_uses_csprng_and_fixed_kdf_parameters(self):
        with patch(MODULE+".secrets.token_bytes",return_value=LEGACY_SALT) as random_bytes, \
             patch(MODULE+".hashlib.scrypt",return_value=LEGACY_DIGEST) as kdf:
            self.assertEqual(crypto.hash_password(LEGACY_PASSWORD),LEGACY_HASH)
        random_bytes.assert_called_once_with(crypto.SALT_BYTES)
        kdf.assert_called_once_with(LEGACY_PASSWORD.encode("utf-8"),salt=LEGACY_SALT,
                                    n=32768,r=8,p=3,dklen=32,maxmem=64*1024*1024)

    def test_format_check_never_derives_or_generates_salt(self):
        with patch(MODULE+".hashlib.scrypt") as kdf, patch(MODULE+".secrets.token_bytes") as rng:
            crypto.check_hash_format(LEGACY_HASH)
            # Syntax validation doesn't prove possession of a password.
            crypto.check_hash_format(LEGACY_HASH[:-64] + "00"*32)
        kdf.assert_not_called()
        rng.assert_not_called()

    def test_format_parser_rejects_noncanonical_or_untrusted_parameters(self):
        prefix, salt, digest=LEGACY_HASH.rsplit("$",2)
        bad=(
            None,b"data",123,"",LEGACY_PASSWORD,"x"*100000,LEGACY_HASH+"\n",
            LEGACY_HASH[1:],LEGACY_HASH.replace("scrypt-v1","scrypt-v2"),
            LEGACY_HASH.replace("$32768$","$999999999$"),
            LEGACY_HASH.replace("$32768$","$32769$"),
            LEGACY_HASH.replace("$8$3$","$9$3$"),
            LEGACY_HASH.replace("$8$3$","$8$1$"),
            LEGACY_HASH.replace("$32768$","$032768$"),
            f"{prefix}${salt.upper()}${digest}",
            f"{prefix}${salt}${digest.upper()}",
            f"{prefix}${salt[:-1]}g${digest}",
            f"{prefix}${salt[:-2]}${digest}",
            f"{prefix}${salt} ${digest}",
            f"{prefix}${salt}${digest[:-1]} ",
            f"{prefix}${salt}${digest[:-1]}g",
            f"{prefix}${salt}${digest[:-2]}",
            f"{prefix}${salt}${digest[:-1]}\x00",
            f"{prefix}${salt}${digest[:-1]}\n",
            f"{prefix}${salt}${digest[:-1]}$",
        )
        with patch(MODULE+".hashlib.scrypt") as kdf,patch(MODULE+".secrets.token_bytes") as rng:
            for value in bad:
                with self.subTest(kind=type(value).__name__):
                    with self.assertRaises(AuthUnavailable):
                        crypto.check_hash_format(value)
                    with self.assertRaises(AuthUnavailable):
                        crypto.verify_password(LEGACY_PASSWORD,value)
        kdf.assert_not_called()
        rng.assert_not_called()

    def test_password_policy_boundaries_no_implicit_trim(self):
        for value in ("x"*15,"x"*128,"  "+LEGACY_PASSWORD+"  "):
            self.assertEqual(crypto.validate_new_password(value),value)
        for value in ("x"*14,"x"*129," "*15,"",None,True,42,b"bytes","\ud800"*15):
            with self.subTest(kind=type(value).__name__), self.assertRaises(PasswordPolicyError):
                crypto.validate_new_password(value)

    def test_invalid_password_input_no_derivation_or_rng(self):
        with patch(MODULE+".hashlib.scrypt") as kdf,patch(MODULE+".secrets.token_bytes") as rng:
            for invalid in ("short"," "*20,"x"*129,"x"*100000,None,b"password",
                            42,True,"\ud800"*20):
                with self.subTest(kind=type(invalid).__name__):
                    self.assertFalse(crypto.verify_password(invalid,LEGACY_HASH))
                    with self.assertRaises(PasswordPolicyError):
                        crypto.hash_password(invalid)
        kdf.assert_not_called()
        rng.assert_not_called()

    def test_corrupt_storage_fails_even_with_invalid_guess(self):
        with patch(MODULE+".hashlib.scrypt") as kdf:
            with self.assertRaises(AuthUnavailable):
                crypto.verify_password("short","plaintext")
        kdf.assert_not_called()

    def test_unicode_nfc_is_preserved_for_legacy_compatibility(self):
        composed=LEGACY_PASSWORD+"é"
        decomposed=LEGACY_PASSWORD+"e\u0301"
        with patch(MODULE+".secrets.token_bytes",return_value=LEGACY_SALT):
            one=crypto.hash_password(composed)
            two=crypto.hash_password(decomposed)
        self.assertEqual(one,two)
        self.assertTrue(crypto.verify_password(decomposed,one))

    def test_case_and_outer_spaces_are_not_ignored(self):
        self.assertFalse(crypto.verify_password(LEGACY_PASSWORD.lower(),LEGACY_HASH))
        self.assertFalse(crypto.verify_password(" "+LEGACY_PASSWORD,LEGACY_HASH))
        self.assertFalse(crypto.verify_password(LEGACY_PASSWORD+" ",LEGACY_HASH))
        with patch(MODULE+".secrets.token_bytes",return_value=LEGACY_SALT):
            self.assertNotEqual(crypto.hash_password(LEGACY_PASSWORD+" "),LEGACY_HASH)

    def test_compare_digest_used_with_equal_length_binary_digests(self):
        with patch(MODULE+".hmac.compare_digest",wraps=hmac.compare_digest) as compare, \
             patch(MODULE+".secrets.token_bytes") as rng:
            self.assertTrue(crypto.verify_password(LEGACY_PASSWORD,LEGACY_HASH))
        compare.assert_called_once_with(LEGACY_DIGEST,LEGACY_DIGEST)
        self.assertEqual(len(compare.call_args.args[0]),32)
        rng.assert_not_called()

    def assert_sanitized(self, operation, marker):
        try:
            operation()
        except AuthUnavailable as exc:
            self.assertNotIn(marker,str(exc))
            self.assertNotIn(LEGACY_PASSWORD,str(exc))
            self.assertNotIn(LEGACY_HASH,str(exc))
            self.assertNotIn(marker,traceback.format_exc())
            self.assertTrue(exc.__suppress_context__)
        else:
            self.fail("Expected AuthUnavailable")

    def test_rng_failure_has_no_fallback_or_derivation(self):
        marker = "PRIVATE_RNG_DETAIL"
        for error in (OSError(marker), RuntimeError(marker), NotImplementedError(marker)):
            with self.subTest(error_type=type(error).__name__), \
                 patch(MODULE+".secrets.token_bytes",side_effect=error), \
                 patch(MODULE+".hashlib.scrypt") as kdf:
                self.assert_sanitized(lambda:crypto.hash_password(LEGACY_PASSWORD),marker)
                kdf.assert_not_called()

    def test_invalid_rng_result_refused(self):
        for value in (None,"a"*16,b"",b"x"*15,b"x"*17):
            with self.subTest(kind=type(value).__name__), \
                 patch(MODULE+".secrets.token_bytes",return_value=value), \
                 patch(MODULE+".hashlib.scrypt") as kdf:
                with self.assertRaises(AuthUnavailable):
                    crypto.hash_password(LEGACY_PASSWORD)
                kdf.assert_not_called()

    def test_kdf_failure_no_raw_details_for_hash_or_verify(self):
        marker = "PRIVATE_KDF_DETAIL"
        for error in (AttributeError(marker),TypeError(marker),ValueError(marker),
                      OSError(marker),RuntimeError(marker),MemoryError(marker)):
            with self.subTest(error_type=type(error).__name__), \
                 patch(MODULE+".hashlib.scrypt",side_effect=error) as kdf:
                self.assert_sanitized(lambda:crypto.hash_password(LEGACY_PASSWORD),marker)
                self.assert_sanitized(lambda:crypto.verify_password(LEGACY_PASSWORD,LEGACY_HASH),marker)
                self.assertEqual(kdf.call_count,2)  # One attempt per operation, no fallback.

    def test_invalid_kdf_output_not_stored_or_compared(self):
        for value in (None,b"",b"x"*31,b"x"*33,"0"*32):
            with self.subTest(kind=type(value).__name__), \
                 patch(MODULE+".hashlib.scrypt",return_value=value), \
                 patch(MODULE+".hmac.compare_digest") as compare:
                with self.assertRaises(AuthUnavailable):
                    crypto.hash_password(LEGACY_PASSWORD)
                with self.assertRaises(AuthUnavailable):
                    crypto.verify_password(LEGACY_PASSWORD,LEGACY_HASH)
                compare.assert_not_called()

    def test_compare_backend_failure_fails_closed(self):
        marker = "PRIVATE_COMPARE_DETAIL"
        with patch(MODULE+".hashlib.scrypt",return_value=LEGACY_DIGEST), \
             patch(MODULE+".hmac.compare_digest",side_effect=RuntimeError(marker)):
            self.assert_sanitized(lambda:crypto.verify_password(LEGACY_PASSWORD,LEGACY_HASH),marker)


class PasswordPersistenceTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="rfid-password-v1-")
        self.addCleanup(tmp.cleanup)
        self.db=Path(tmp.name)/"fixture.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test Branch')")
            conn.commit()
        self.auth=AuthService(self.db,"BR")
        self.addCleanup(self.auth.logout)

    def query(self,sql,args=()):
        with closing(get_connection(self.db,read_only=True)) as conn:
            return [tuple(row) for row in conn.execute(sql,args)]

    def seed_legacy(self, stored=LEGACY_HASH):
        with closing(get_connection(self.db)) as conn:
            conn.execute("""INSERT INTO admin_users(admin_id,username,password_hash,display_name)
                            VALUES('a','admin',?,'테스트 관리자')""",(stored,))

    def test_existing_db_hash_login_and_change_no_migration(self):
        self.seed_legacy()
        self.auth.check_ready()
        self.assertEqual(self.auth.login(LEGACY_PASSWORD).admin_id,"a")
        self.auth.change_password(LEGACY_PASSWORD,NEW_PASSWORD)
        stored=self.query("SELECT password_hash FROM admin_users WHERE admin_id='a'")[0][0]
        self.assertNotEqual(stored,LEGACY_HASH)
        self.assertTrue(crypto.verify_password(NEW_PASSWORD,stored))
        self.assertFalse(crypto.verify_password(LEGACY_PASSWORD,stored))
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        with self.assertRaises(InvalidPassword):
            self.auth.login(LEGACY_PASSWORD)
        self.assertEqual(self.auth.login(NEW_PASSWORD).admin_id,"a")
        audit=str(self.query("SELECT before_json,after_json,reason FROM audit_logs"))
        for secret in (LEGACY_PASSWORD,NEW_PASSWORD,LEGACY_HASH,stored):
            self.assertNotIn(secret,audit)

    def test_registration_stores_only_hash_and_public_metadata(self):
        result=self.auth.register_first_admin("admin","테스트 관리자",LEGACY_PASSWORD,LEGACY_PASSWORD)
        stored=self.query("SELECT password_hash FROM admin_users")[0][0]
        self.assertTrue(crypto.verify_password(LEGACY_PASSWORD,stored))
        self.assertNotIn(LEGACY_PASSWORD,stored)
        self.assertNotIn("password_hash",asdict(result))
        audit=str(self.query("SELECT after_json FROM audit_logs"))
        self.assertNotIn(stored,audit)
        self.assertNotIn(LEGACY_PASSWORD,audit)

    def test_repository_plaintext_rejected_in_transaction(self):
        with closing(get_connection(self.db)) as conn:
            repo=AdminRepository(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                with self.assertRaises(AuthUnavailable):
                    repo.create_account("a","admin",LEGACY_PASSWORD,"Name")
                self.assertEqual(repo.count_accounts(),0)
            finally:
                conn.rollback()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])

    def test_registration_rng_or_kdf_failure_never_saves_account_or_audit(self):
        for backend in ("secrets.token_bytes","hashlib.scrypt"):
            with self.subTest(backend=backend), \
                 patch(MODULE+"."+backend,side_effect=OSError("PRIVATE_FAILURE")):
                with self.assertRaises(AuthUnavailable) as raised:
                    self.auth.register_first_admin("admin","Name",LEGACY_PASSWORD,LEGACY_PASSWORD)
                self.assertNotIn("PRIVATE_FAILURE",str(raised.exception))
            self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])
            self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),[(0,)])
            self.assertTrue(self.auth.can_register_first_admin())

    def test_corrupted_credential_not_used_or_overwritten(self):
        self.seed_legacy("legacy-plain-or-unknown-format")
        with patch(MODULE+".hashlib.scrypt") as kdf:
            with self.assertRaises(AuthUnavailable):
                self.auth.login(LEGACY_PASSWORD)
            kdf.assert_not_called()
        self.assertEqual(self.query("SELECT password_hash FROM admin_users"),
                         [("legacy-plain-or-unknown-format",)])
        with self.assertRaises(SessionRequired):
            self.auth.require_session()

    def test_login_backend_failure_revokes_session_no_false_failure_count(self):
        self.seed_legacy()
        self.auth.login(LEGACY_PASSWORD)
        with patch(MODULE+".hashlib.scrypt",side_effect=ValueError("PRIVATE_BACKEND")):
            with self.assertRaises(AuthUnavailable) as raised:
                self.auth.login(LEGACY_PASSWORD)
            self.assertNotIn("PRIVATE_BACKEND",str(raised.exception))
        with self.assertRaises(SessionRequired):
            self.auth.require_session()
        self.assertEqual(self.query("SELECT value_json FROM app_settings WHERE setting_key=?",(THROTTLE_KEY,)),[])
        self.assertEqual(self.auth.login(LEGACY_PASSWORD).admin_id,"a")


if __name__ == "__main__":
    unittest.main()
