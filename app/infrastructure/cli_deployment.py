"""External configuration and crash journal for the packaged CLI."""
from dataclasses import dataclass
from pathlib import Path
import json
import hashlib
import os
import sys
import tempfile

VERSION = "16.2"
JOURNAL_STATES = {"BOOTING", "IDLE", "IN_FLIGHT", "CLEAN"}


class DeploymentError(RuntimeError):
    pass


def default_config_path():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent.parent / "cli_config.json"
    return Path(__file__).resolve().parents[2] / "cli_config.json"


@dataclass(frozen=True)
class Config:
    path: Path
    fingerprint: str
    db: Path
    branch: str
    device: str
    mode: str
    logs: Path
    backups: Path
    interval: int
    keep: int
    no_sound: bool
    plain: bool
    restart_limit: int
    restart_delay: int

    @property
    def runtime_lock(self):
        # Compatible with the STEP15 source launcher in the same project.
        return self.path.parent / ".runtime" / "attendance.lock"

    @property
    def db_lock(self):
        # Compatible with STEP15 even when the config root differs.
        return self.db.with_name(self.db.name + ".rfid-launcher.lock")

    @property
    def journal(self):
        return self.db.with_name(self.db.name + ".rfid-cli-recovery.json")

    def cli_args(self):
        args = [f"--db={self.db}", f"--branch-code={self.branch}",
                f"--device-code={self.device}", f"--log-dir={self.logs}",
                f"--backup-dir={self.backups}",
                f"--backup-interval-minutes={self.interval}", f"--backup-keep={self.keep}"]
        if self.mode == "HID":
            args.append("--hid")
        if self.no_sound:
            args.append("--no-sound")
        if self.plain:
            args.append("--plain")
        return args


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DeploymentError("Duplicate configuration key")
        result[key] = value
    return result


def _inside(path, folder):
    return path == folder or folder in path.parents


def load_config(path, *, bundle_dir=None):
    path = Path(path).expanduser().resolve()
    # Explicitly keep configuration, operational DB and outputs out of the
    # replaceable exe distribution (including PyInstaller's _internal).
    if bundle_dir is None and getattr(sys, "frozen", False):
        bundle_dir = Path(sys.executable).resolve().parent
    bundle = Path(bundle_dir).resolve() if bundle_dir is not None else None
    if bundle and _inside(path, bundle):
        raise DeploymentError("Configuration must be outside the EXE distribution")
    if not path.is_file() or path.stat().st_size > 65536:
        raise DeploymentError("Missing/invalid cli_config.json")
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_strict_object)
    except (UnicodeError, ValueError) as exc:
        raise DeploymentError("Invalid configuration JSON") from exc
    required = {"db_path", "branch_code", "device_code", "mode"}
    allowed = required | {"log_dir","backup_dir","backup_interval_minutes","backup_keep",
                          "no_sound","plain","restart_limit","restart_delay_seconds"}
    if not isinstance(data, dict) or not required.issubset(data) or not set(data).issubset(allowed):
        raise DeploymentError("Missing or unknown configuration keys")

    def text(key, default=None):
        value = data.get(key, default)
        if not isinstance(value, str) or not value.strip() or any(ord(c)<32 for c in value):
            raise DeploymentError(f"Invalid {key}")
        return value

    def integer(key, default, lo, hi):
        value = data.get(key, default)
        if type(value) is not int or not lo <= value <= hi:
            raise DeploymentError(f"Invalid {key}")
        return value

    def boolean(key):
        value = data.get(key, False)
        if type(value) is not bool:
            raise DeploymentError(f"Invalid {key}")
        return value

    def resolve(key, default=None):
        target = (path.parent / Path(text(key, default)).expanduser()).resolve()
        if bundle and _inside(target, bundle):
            raise DeploymentError(f"{key} must be outside distribution directory")
        return target

    db = resolve("db_path")
    logs = resolve("log_dir", "logs")
    backups = resolve("backup_dir") if "backup_dir" in data else db.parent / "backups"
    if bundle and _inside(backups, bundle):
        raise DeploymentError("Backup path must be outside distribution directory")
    if db.suffix.lower() != ".db" or not db.is_file():
        raise DeploymentError("Existing external .db file is required")
    if logs == backups or db in logs.parents or db in backups.parents or logs == db or backups == db:
        raise DeploymentError("Conflicting DB/log/backup paths")
    if any(p.exists() and not p.is_dir() for p in (logs, backups)):
        raise DeploymentError("Log/backup path is not a directory")
    mode = text("mode")
    if mode not in {"TEST", "HID"}:
        raise DeploymentError("Explicit mode TEST or HID is required")
    return Config(path, hashlib.sha256(raw).hexdigest(), db, text("branch_code"), text("device_code"), mode, logs, backups,
                  integer("backup_interval_minutes",60,1,10080), integer("backup_keep",168,1,10000),
                  boolean("no_sound"), boolean("plain"), integer("restart_limit",3,0,10),
                  integer("restart_delay_seconds",5,1,300))


class CrashJournal:
    """Atomic state file held under the DB launcher lock; no attendance data."""
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        if self.path.is_symlink():
            raise DeploymentError("Recovery journal is a symlink")
        if not self.path.exists():
            return None
        if not self.path.is_file() or self.path.stat().st_size > 4096:
            raise DeploymentError("Invalid recovery journal")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=_strict_object)
            if not isinstance(data, dict) or set(data) != {"version","state"}:
                raise ValueError
            if type(data["version"]) is not int or data["version"] != 1 or data["state"] not in JOURNAL_STATES:
                raise ValueError
            return data["state"]
        except (TypeError, ValueError, UnicodeError) as exc:
            raise DeploymentError("Invalid recovery journal; administrator review required") from exc

    def write(self, state):
        if state not in JOURNAL_STATES or self.path.is_symlink():
            raise DeploymentError("Invalid recovery state")
        fd, name = tempfile.mkstemp(prefix=".rfid-recovery-", dir=self.path.parent)
        temp = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "state": state}, f, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
            if os.name != "nt":
                dfd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
        finally:
            temp.unlink(missing_ok=True)
