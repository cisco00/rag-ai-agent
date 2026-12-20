"""Housekeeping: delete old, low-value log rows so the admin database stays small.

Only high-volume *log* tables are trimmed. Audit trails, goals, glossary, decisions,
catalog notes and everything the user wrote are never touched.

Defaults (days) can be changed with env vars, e.g. RETENTION_ACTIVITY_LOGS_DAYS=90.
Setting one to 0 keeps that table forever.
"""
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

logger = logging.getLogger(__name__)

# table -> (timestamp column, column kind, default days)
POLICIES = {
    "activity_logs":       ("created_at",   "text",     365),
    "alert_history":       ("triggered_at", "text",     180),
    "analytics_snapshots": ("created_at",   "datetime", 365),
}


def _days(table: str, default: int) -> int:
    raw = os.getenv(f"RETENTION_{table.upper()}_DAYS")
    try:
        return int(raw) if raw not in (None, "") else default
    except ValueError:
        return default


def run(engine=None, now: datetime | None = None) -> dict:
    """Delete rows older than each table's limit. Returns {table: rows_deleted}."""
    if engine is None:
        from models import engine as _e
        engine = _e
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    out = {}
    with engine.begin() as con:
        for table, (col, kind, default) in POLICIES.items():
            days = _days(table, default)
            if days <= 0:
                continue
            cutoff = now - timedelta(days=days)
            param = cutoff if kind == "datetime" else cutoff.strftime("%Y-%m-%d %H:%M:%S")
            try:
                with con.begin_nested():
                    r = con.execute(text(f"DELETE FROM {table} WHERE {col} < :c"), {"c": param})
                out[table] = r.rowcount or 0
            except Exception as exc:  # table missing on an old install: skip it
                logger.warning("retention: skipped %s (%s)", table, exc)
    if any(out.values()):
        logger.info("retention removed: %s", out)
    return out


def start_daily(engine=None) -> threading.Thread:
    def loop():
        time.sleep(120)
        while True:
            try:
                run(engine)
            except Exception:
                logger.exception("retention run failed")
            time.sleep(24 * 3600)
    t = threading.Thread(target=loop, name="retention", daemon=True)
    t.start()
    return t
