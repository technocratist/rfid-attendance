"""STEP 14: consistent local SQLite snapshots, retention and non-destructive restore."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
from uuid import uuid4

from app.database.connection import get_connection
from app.database.schema_versions import (CURRENT_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS,
                                          supports_attendance_schema, schema_version)

DEFAULT_INTERVAL_MINUTES = 60
DEFAULT_KEEP = 168
BACKUP_TIMEOUT = 120
MIN_FREE_BYTES = 256 * 1024 * 1024
SCHEMA_VERSION = CURRENT_SCHEMA_VERSION
SCHEMA_FILE = Path(__file__).resolve().parents[1] / "database" / "schema_v1.sql"
BUNDLE_RE = re.compile(r"snapshot-\d{8}T\d{12}Z-[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX32 = re.compile(r"[0-9a-f]{32}")
DB_NAME = "snapshot.db"
MANIFEST_NAME = "manifest.json"


class BackupError(RuntimeError):
    """Snapshot validation, configuration or publication failed."""


class BackupBusy(BackupError):
    """Another process owns the backup/retention lock."""


class BackupCancelled(BackupError):
    """The caller requested cancellation or the time budget was exceeded."""


@dataclass(frozen=True)
class Snapshot:
    folder: Path
    source_key: str
    created_at: str
    size_bytes: int
    sha256: str
    schema_version: int = 1

    @property
    def db(self):
        return self.folder / DB_NAME


@dataclass(frozen=True)
class BackupResult:
    snapshot: Snapshot
    removed: int
    retention_errors: int
    created: bool = True


def _canonical(path):
    return Path(path).expanduser().resolve()


def source_key(db):
    # Separate same-named databases, including production and hardware tests.
    canonical = os.path.normcase(str(_canonical(db)))
    return hashlib.sha256(os.fsencode(canonical)).hexdigest()[:32]


def backup_root(db, backup_dir=None):
    db = _canonical(db)
    root = _canonical(backup_dir) if backup_dir is not None else db.parent / "backups"
    return root / source_key(db)


def _stamp(now):
    return now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


@contextmanager
def _exclusive_lock(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = folder / ".backup.lock"
    if marker.is_symlink():
        raise BackupError("Invalid backup lock")
    with marker.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BackupBusy("Backup already running or lock unavailable") from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise BackupBusy("Backup already running") from exc
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _check_directory(folder):
    if folder.is_symlink():
        raise BackupError("Invalid snapshot directory")
    if folder.exists() and not folder.is_dir():
        raise BackupError("Backup path is not a directory")


def _check_cancel(cancel, deadline):
    if (cancel is not None and cancel()) or time.monotonic() >= deadline:
        raise BackupCancelled("Backup cancelled or timed out")


def _hash(path, check=lambda: None):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while True:
            check()
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()


def _fsync_file(path):
    with path.open("r+b") as f:
        os.fsync(f.fileno())


def _fsync_dir(path):
    # Python has no portable Windows directory fsync. Files are flushed,
    # and atomic directory publication protects against ordinary interruption.
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _required_objects():
    return {(kind.lower(), name) for kind, name in re.findall(
        r"^CREATE\s+(?:UNIQUE\s+)?(TABLE|VIEW|INDEX|TRIGGER)\s+([a-zA-Z_][a-zA-Z_0-9]*)",
        SCHEMA_FILE.read_text(encoding="utf-8"), re.MULTILINE)}


def _validate_database(conn, check=lambda: None):
    check()
    if not supports_attendance_schema(conn):
        raise BackupError("Unsupported SQLite schema version")
    actual = {tuple(row) for row in conn.execute("SELECT type,name FROM sqlite_schema")}
    if not _required_objects().issubset(actual):
        raise BackupError("Required RFID schema objects missing")

    def progress():
        check()
        return 0

    conn.set_progress_handler(progress, 10000)
    try:
        if [row[0] for row in conn.execute("PRAGMA integrity_check")] != ["ok"]:
            raise BackupError("SQLite integrity check failed")
        if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise BackupError("SQLite foreign key check failed")
    finally:
        conn.set_progress_handler(None, 0)
    check()


def _no_sidecars(path):
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(str(path) + suffix):
            raise BackupError("Unexpected SQLite sidecar file")


def _read_manifest(folder):
    folder = Path(folder).absolute()
    if folder.is_symlink() or not folder.is_dir() or not BUNDLE_RE.fullmatch(folder.name):
        raise BackupError("Not a completed STEP14 snapshot folder")
    db = folder / DB_NAME
    manifest = folder / MANIFEST_NAME
    if any(p.is_symlink() or not p.is_file() for p in (db, manifest)):
        raise BackupError("Missing or invalid snapshot files")
    _no_sidecars(db)
    # No unexpected entries: a managed folder must contain exactly these files.
    if {p.name for p in folder.iterdir()} != {DB_NAME, MANIFEST_NAME}:
        raise BackupError("Unexpected files in snapshot")
    if manifest.stat().st_size > 8192:
        raise BackupError("Invalid manifest size")
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or set(data) != {
            "format", "source_key", "created_at_utc", "schema_version", "size_bytes", "sha256"
        }:
            raise ValueError
        if type(data["format"]) is not int or data["format"] != 1:
            raise ValueError
        key, created, size, digest = (data["source_key"], data["created_at_utc"],
                                     data["size_bytes"], data["sha256"])
        if (not isinstance(key, str) or not HEX32.fullmatch(key)
                or not isinstance(digest, str) or not HEX64.fullmatch(digest)
                or type(size) is not int or size <= 0 or size != db.stat().st_size
                or type(data["schema_version"]) is not int or data["schema_version"] not in SUPPORTED_SCHEMA_VERSIONS):
            raise ValueError
        dt = datetime.fromisoformat(created)
        if dt.utcoffset() != timezone.utc.utcoffset(dt) or not folder.name.startswith("snapshot-" + _stamp(dt) + "-"):
            raise ValueError
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise BackupError("Invalid snapshot manifest") from exc
    return Snapshot(folder, key, created, size, digest, data["schema_version"])


def _verify(folder, check=lambda: None):
    snapshot = _read_manifest(folder)
    size, digest = _hash(snapshot.db, check)
    if size != snapshot.size_bytes or not hmac.compare_digest(digest, snapshot.sha256):
        raise BackupError("Snapshot checksum mismatch")
    # Snapshot is a standalone DELETE-mode DB; immutable prevents SQLite from
    # creating sidecars or trying to recover it in the trusted backup folder.
    with closing(sqlite3.connect(snapshot.db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
            raise BackupError("Snapshot is not standalone DELETE mode")
        _validate_database(conn, check)
        if schema_version(conn) != snapshot.schema_version:
            raise BackupError("Snapshot schema version differs from manifest")
    return snapshot


def verify_snapshot(folder):
    return _verify(folder)


def list_snapshots(db, backup_dir=None):
    """Return metadata-valid snapshots and count suspicious managed entries.

    Listing is not a full integrity check. Use verify before relying on a copy.
    """
    root = backup_root(db, backup_dir)
    _check_directory(root)
    if not root.exists():
        return [], 0
    key = source_key(db)
    valid, suspicious = [], 0
    for folder in root.iterdir():
        if not BUNDLE_RE.fullmatch(folder.name):
            continue
        try:
            snapshot = _read_manifest(folder)
            if snapshot.source_key != key:
                raise BackupError("Different source")
            valid.append(snapshot)
        except (BackupError, OSError):
            suspicious += 1
    valid.sort(key=lambda s: s.folder.name, reverse=True)
    return valid, suspicious


def _prune(db, backup_dir, keep, newest, check):
    valid, errors = list_snapshots(db, backup_dir)
    # Preserve the new snapshot even if the operating system clock moved back.
    old = [s for s in valid if s.folder != newest.folder]
    removed = 0
    for snapshot in old[keep - 1:]:
        check()
        try:
            # Delete only completed, verified snapshots belonging to this DB.
            _verify(snapshot.folder, check)
            # No recursive deletion: only the two recognized files.
            (snapshot.folder / MANIFEST_NAME).unlink()
            snapshot.db.unlink()
            snapshot.folder.rmdir()
            removed += 1
        except BackupCancelled:
            raise
        except (BackupError, OSError, sqlite3.Error):
            errors += 1
    return removed, errors


def create_snapshot(db, backup_dir=None, *, keep=DEFAULT_KEEP, min_age_seconds=0,
                    cancel=None, timeout=BACKUP_TIMEOUT):
    """Create an online snapshot, or report a verified recent copy as not created."""
    if type(keep) is not int or keep < 1 or type(min_age_seconds) is not int or min_age_seconds < 0:
        raise ValueError("Invalid backup retention or interval")
    if timeout <= 0:
        raise ValueError("Invalid backup timeout")
    deadline = time.monotonic() + timeout

    def check():
        _check_cancel(cancel, deadline)

    db = _canonical(db)
    if not db.is_file():
        raise FileNotFoundError("Source database missing")
    root = backup_root(db, backup_dir)
    _check_directory(root)
    with _exclusive_lock(root):
        check()
        now = datetime.now(timezone.utc)
        if min_age_seconds:
            with closing(get_connection(db, read_only=True)) as source:
                live_version = schema_version(source)
                if not supports_attendance_schema(source):
                    raise BackupError("Unsupported source schema")
            valid, _ = list_snapshots(db, backup_dir)
            for snapshot in valid:
                if snapshot.schema_version != live_version:
                    continue
                age = (now - datetime.fromisoformat(snapshot.created_at)).total_seconds()
                if 0 <= age < min_age_seconds:
                    try:
                        _verify(snapshot.folder, check)
                        return BackupResult(snapshot, 0, 0, created=False)
                    except BackupCancelled:
                        raise
                    except (BackupError, OSError, sqlite3.Error):
                        continue
        # Private staging directory on the same filesystem as final snapshots.
        staging = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=root))
        published = False
        try:
            destination = staging / DB_NAME
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            with closing(get_connection(db, read_only=True)) as src, \
                    closing(sqlite3.connect(destination, timeout=5, isolation_level=None)) as dst:
                if not supports_attendance_schema(src):
                    raise BackupError("Unsupported source schema")
                pages = src.execute("PRAGMA page_count").fetchone()[0]
                page_size = src.execute("PRAGMA page_size").fetchone()[0]
                if shutil.disk_usage(root).free < MIN_FREE_BYTES + pages * page_size:
                    raise BackupError("Insufficient free space for backup")
                dst.execute("PRAGMA synchronous=FULL")

                def backup_progress(status, remaining, total):
                    check()
                    if shutil.disk_usage(root).free < MIN_FREE_BYTES:
                        raise BackupError("Backup free-space reserve exceeded")

                src.backup(dst, pages=128, sleep=0.1, progress=backup_progress)
                if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                    raise BackupError("Unable to make standalone backup")
                _validate_database(dst, check)
                copied_version = schema_version(dst)
            _no_sidecars(destination)
            _fsync_file(destination)
            size, digest = _hash(destination, check)
            # Completion time, rather than estimated source transaction time.
            now = datetime.now(timezone.utc)
            name = "snapshot-" + _stamp(now) + "-" + uuid4().hex
            manifest = {"format": 1, "source_key": source_key(db),
                        "created_at_utc": now.isoformat(), "schema_version": copied_version,
                        "size_bytes": size, "sha256": digest}
            with (staging / MANIFEST_NAME).open("x", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, ensure_ascii=True)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            _fsync_dir(staging)
            check()
            final = root / name
            if os.path.lexists(final):
                raise BackupError("Snapshot name collision")
            staging.rename(final)
            published = True
            _fsync_dir(root)
            snapshot = _read_manifest(final)
            # Retention is best effort after successful publication.
            try:
                removed, errors = _prune(db, backup_dir, keep, snapshot, check)
            except (BackupError, OSError, sqlite3.Error):
                removed, errors = 0, 1
            return BackupResult(snapshot, removed, errors)
        finally:
            if not published:
                shutil.rmtree(staging, ignore_errors=True)


def restore_snapshot(folder, target):
    """Verify a selected bundle, create a NEW WAL DB; never replace an existing file."""
    snapshot = _verify(folder)
    raw_target = Path(target).expanduser().absolute()
    if raw_target.is_symlink() or os.path.lexists(raw_target):
        raise FileExistsError("Restore destination already exists")
    target = raw_target.resolve()
    if target.suffix.lower() != ".db" or not target.parent.is_dir():
        raise BackupError("Use a new .db file in an existing destination directory")
    if snapshot.folder.resolve() in target.parents:
        raise BackupError("Cannot restore inside the backup bundle")
    _no_sidecars(target)
    fd, name = tempfile.mkstemp(prefix=".restore-", suffix=".db", dir=target.parent)
    os.close(fd)
    temp = Path(name)
    try:
        # Validate the staged bytes, including if source changes after verification.
        shutil.copyfile(snapshot.db, temp)
        size, digest = _hash(temp)
        if size != snapshot.size_bytes or not hmac.compare_digest(digest, snapshot.sha256):
            raise BackupError("Snapshot checksum mismatch during restore")
        with closing(sqlite3.connect(temp, isolation_level=None)) as conn:
            _validate_database(conn)
            conn.execute("PRAGMA synchronous=FULL")
            if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise BackupError("Unable to enable WAL")
        _no_sidecars(temp)
        _fsync_file(temp)
        _no_sidecars(target)
        # Atomic no-clobber publication: link fails if the destination exists.
        # Requires a filesystem supporting hard links (Windows NTFS or Linux).
        os.link(temp, target)
        _fsync_dir(target.parent)
        return target
    finally:
        temp.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            Path(str(temp) + suffix).unlink(missing_ok=True)
