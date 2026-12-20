"""Runs the admin-database migrations (Alembic) at startup, safely.

* Works on SQLite and PostgreSQL, on a fresh database or one that has been running for a year.
* Takes a database-wide lock on PostgreSQL so two app instances starting together do not race.
* A failed migration stops a server (a half-migrated schema is worse than a restart). The desktop app
  logs it and keeps going, because a user cannot fix a boot loop. Override with MIGRATIONS_STRICT=1|0.
"""
import logging
import os
import sys
from typing import Optional

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text

logger = logging.getLogger(__name__)
_LOCK_ID = 727_274_001


def _script_location() -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))   # PyInstaller unpacks here
    return os.path.join(base, "alembic")


def alembic_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", _script_location())
    return cfg


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def current_revision(engine) -> Optional[str]:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def _strict() -> bool:
    v = os.getenv("MIGRATIONS_STRICT")
    if v is not None:
        return v.strip().lower() in ("1", "true", "yes")
    return os.getenv("ENVIRONMENT", "").lower() != "desktop"


def upgrade(engine) -> Optional[str]:
    """Bring the admin database to the latest revision. Returns the revision it ended on."""
    if os.getenv("SKIP_MIGRATIONS") == "1":          # only for schema_tools (it needs the app's own DDL, not ours)
        return None
    try:
        with engine.connect() as conn:
            if conn.dialect.name == "postgresql":
                # transaction-level lock: released on commit/rollback, and safe behind a pooler (Neon, pgbouncer)
                conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_ID})
            try:
                cfg = alembic_config()
                cfg.attributes["connection"] = conn
                before = MigrationContext.configure(conn).get_current_revision()
                command.upgrade(cfg, "head")
                conn.commit()
                after = MigrationContext.configure(conn).get_current_revision()
                if before != after:
                    logger.info("Database migrated: %s -> %s", before or "(new)", after)
                return after
            finally:
                if conn.dialect.name == "postgresql" and conn.in_transaction():
                    conn.rollback()      # no-op after a successful commit; releases the lock after a failure
    except Exception:
        logger.error("DATABASE MIGRATION FAILED", exc_info=True)
        if _strict():
            raise
        logger.warning("Continuing without the latest schema (desktop mode). Some features may not work until this is fixed.")
        return None
