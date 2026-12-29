"""Admin composition root settings; no Tk widgets or database I/O on import."""
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.auth_service import AuthService

from app.database.connection import DEFAULT_DB_PATH
from app.models.auth import DEFAULT_IDLE_TIMEOUT_SECONDS, validate_idle_timeout_seconds


@dataclass(frozen=True)
class AdminSettings:
    db_path: Path
    branch_code: str | None = None
    config_path: Path | None = None
    backup_dir: Path | None = None
    idle_timeout_seconds: int = DEFAULT_IDLE_TIMEOUT_SECONDS

    def __post_init__(self):
        validate_idle_timeout_seconds(self.idle_timeout_seconds)

    @classmethod
    def from_options(cls, *, db=None, branch_code=None, config=None,
                     idle_timeout_seconds=DEFAULT_IDLE_TIMEOUT_SECONDS):
        """Resolve one source of DB settings; never create a database."""
        if config is not None:
            if db is not None or branch_code is not None:
                raise ValueError("--config cannot be combined with --db or --branch-code")
            # Share the existing deployment config, including its relative-path
            # rules. This only reads settings; it does not take attendance locks.
            from app.infrastructure.cli_deployment import load_config
            source = load_config(config)
            return cls(source.db, source.branch, source.path, source.backups, idle_timeout_seconds)
        return cls(Path(db if db is not None else DEFAULT_DB_PATH).expanduser().resolve(),
                   branch_code, idle_timeout_seconds=idle_timeout_seconds)


@dataclass(frozen=True)
class AdminContext:
    """One process-wide dependency container. Authentication remains mandatory.

    Future page factories receive business Services constructed here (or in a
    separate composition module). No SQLite connection is held by this object.
    """
    settings: AdminSettings
    auth: "AuthService"

    @classmethod
    def create(cls, settings: AdminSettings):
        from app.services.auth_service import AuthService
        return cls(settings, AuthService(settings.db_path, settings.branch_code,
                                         idle_timeout_seconds=settings.idle_timeout_seconds))
