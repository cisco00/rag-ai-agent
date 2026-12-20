"""
connector_manager.py — Customer-Hosted Secure Database Connector
================================================================

Manages the full lifecycle of customer-hosted connectors:

- DB table setup (hosted_connectors, connector_credentials,
  connector_queries, connector_audit_logs)
- One-time registration token issuance and validation
- Connector credential issuance and rotation
- WebSocket connection registry (active connector sessions)
- Schema cache (received from connector after discovery)
- Query dispatch (send query instruction → connector → results)
- Revocation and disconnection
- Audit logging

Security notes
--------------
- Registration tokens are single-use, TTL-enforced, org-scoped
- Connector credentials are stored as bcrypt hashes only
- DB passwords never reach this service; they live in the connector
- Every operation is org-scoped; cross-org access is blocked
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt
from fastapi import WebSocket
from sqlalchemy import text

logger = logging.getLogger(__name__)

# ── Import admin engine ────────────────────────────────────────────────────────
from models import engine as _admin_engine

# ── Constants ─────────────────────────────────────────────────────────────────
REGISTRATION_TOKEN_TTL_MINUTES: int = int(os.getenv("CONNECTOR_REG_TOKEN_TTL", "60"))
CONNECTOR_CREDENTIAL_TTL_DAYS: int  = int(os.getenv("CONNECTOR_CRED_TTL_DAYS",  "30"))
HEARTBEAT_TIMEOUT_SECONDS: int      = int(os.getenv("CONNECTOR_HB_TIMEOUT",      "90"))
QUERY_TIMEOUT_SECONDS: int          = int(os.getenv("CONNECTOR_QUERY_TIMEOUT",   "60"))
MAX_RESULT_ROWS: int                 = int(os.getenv("CONNECTOR_MAX_ROWS",      "5000"))


# ── In-process WebSocket registry ─────────────────────────────────────────────

class ConnectorSession:
    """Represents one live connector WebSocket connection."""

    def __init__(self, connector_id: int, org_id: int, ws: WebSocket):
        self.connector_id = connector_id
        self.org_id       = org_id
        self.ws           = ws
        self.connected_at = datetime.now(timezone.utc)
        self.last_hb      = time.monotonic()
        # pending query futures: query_id → asyncio.Future
        self._pending: dict[str, asyncio.Future] = {}

    def touch(self):
        self.last_hb = time.monotonic()

    def is_alive(self) -> bool:
        return (time.monotonic() - self.last_hb) < HEARTBEAT_TIMEOUT_SECONDS

    def register_query(self, query_id: str) -> asyncio.Future:
        loop = asyncio.get_event_loop()
        fut  = loop.create_future()
        self._pending[query_id] = fut
        return fut

    def resolve_query(self, query_id: str, payload: dict):
        fut = self._pending.pop(query_id, None)
        if fut and not fut.done():
            fut.set_result(payload)

    def cancel_pending_queries(self):
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()


class ConnectorWSManager:
    """Global registry of active connector WebSocket sessions."""

    def __init__(self):
        self._sessions: dict[int, ConnectorSession] = {}  # connector_id → session
        self._lock = asyncio.Lock()

    async def connect(self, connector_id: int, org_id: int, ws: WebSocket) -> ConnectorSession:
        async with self._lock:
            # Drop any stale session for the same connector
            old = self._sessions.get(connector_id)
            if old:
                try:
                    await old.ws.close(code=1001, reason="Replaced by new connection")
                except Exception:
                    pass
                old.cancel_pending_queries()

            session = ConnectorSession(connector_id, org_id, ws)
            self._sessions[connector_id] = session
            return session

    async def disconnect(self, connector_id: int):
        async with self._lock:
            session = self._sessions.pop(connector_id, None)
            if session:
                session.cancel_pending_queries()

    def get(self, connector_id: int) -> Optional[ConnectorSession]:
        return self._sessions.get(connector_id)

    def is_online(self, connector_id: int) -> bool:
        """Return True if there is an active session for this connector."""
        session = self._sessions.get(connector_id)
        return session is not None and session.is_alive()

    def close_session(self, connector_id: int) -> None:
        """Synchronously cancel pending queries and remove the session.

        Called from synchronous contexts (e.g. revoke_connector).  The
        underlying WebSocket close is scheduled as a background task when an
        event loop is running; otherwise it is left to natural timeout.
        """
        session = self._sessions.pop(connector_id, None)
        if session is None:
            return
        session.cancel_pending_queries()
        # Schedule ws.close without blocking — harmless if no loop is running
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(session.ws.close(code=1001, reason="Connector revoked"))
        except RuntimeError:
            pass

    def get_by_org(self, org_id: int) -> list[ConnectorSession]:
        return [s for s in self._sessions.values() if s.org_id == org_id]


# Global singleton
ws_manager = ConnectorWSManager()


# ── Schema cache ──────────────────────────────────────────────────────────────
#
# Schema is stored in `connector_schema_cache` as one row per table.
# This avoids serialising a giant JSON blob on every discovery cycle and
# allows partial refreshes (future enhancement) and efficient lookups.
#
# Table key format: "<schema>.<table>" or just "<table>" for the default schema.


def cache_schema(connector_id: int, schema_data: dict):
    """
    Persist the schema received from the connector daemon into the DB.

    The incoming `schema_data` dict must follow the connector's format:
    {
        "database_type": str,
        "tables": { "<key>": { …table meta… }, … },
        "inferred_relationships": [ … ],
        "schema_count": int,
        "table_count": int,
    }

    Each table is stored as a separate row so large schemas (thousands of
    tables) don't require a single huge JSON serialisation on every write.
    """
    now = _now()
    db_type  = schema_data.get("database_type", "unknown")
    tables   = schema_data.get("tables", {})
    inferred = schema_data.get("inferred_relationships", [])
    meta = json.dumps({
        "database_type":          db_type,
        "inferred_relationships": inferred,
        "schema_count":           schema_data.get("schema_count", 0),
        "table_count":            schema_data.get("table_count", len(tables)),
    })

    with _admin_engine.connect() as conn:
        with conn.begin():
            # Drop stale rows for this connector
            conn.execute(text(
                "DELETE FROM connector_schema_cache WHERE connector_id = :cid"
            ), {"cid": connector_id})

            # Insert one row per table
            for table_key, table_def in tables.items():
                conn.execute(text("""
                    INSERT INTO connector_schema_cache
                        (connector_id, table_key, table_data, metadata, updated_at)
                    VALUES (:cid, :tkey, :tdata, :meta, :now)
                """), {
                    "cid":   connector_id,
                    "tkey":  table_key,
                    "tdata": json.dumps(table_def),
                    "meta":  meta,
                    "now":   now,
                })

            # Also update the top-level connector row's updated_at timestamp
            conn.execute(text(
                "UPDATE hosted_connectors SET updated_at = :now WHERE id = :cid"
            ), {"now": now, "cid": connector_id})

    logger.debug(f"Schema cached for connector {connector_id}: {len(tables)} tables.")


def get_cached_schema(connector_id: int) -> Optional[dict]:
    """
    Reconstruct the full schema dict from per-table rows.
    Returns None if no schema has been cached for this connector.
    """
    with _admin_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT table_key, table_data, metadata, updated_at
            FROM connector_schema_cache
            WHERE connector_id = :cid
            ORDER BY table_key
        """), {"cid": connector_id}).fetchall()

    if not rows:
        return None

    tables: dict = {}
    meta_parsed: dict = {}
    latest_updated: str = ""

    for row in rows:
        table_key, table_data_json, metadata_json, updated_at = row
        tables[table_key] = json.loads(table_data_json)
        if not meta_parsed:
            try:
                meta_parsed = json.loads(metadata_json)
            except Exception:
                meta_parsed = {}
        if updated_at > latest_updated:
            latest_updated = updated_at

    return {
        "database_type":          meta_parsed.get("database_type", "unknown"),
        "tables":                 tables,
        "inferred_relationships": meta_parsed.get("inferred_relationships", []),
        "schema_count":           meta_parsed.get("schema_count", 0),
        "table_count":            len(tables),
        "updated_at":             latest_updated,
    }


def evict_schema(connector_id: int):
    """Remove all cached schema rows for a connector (e.g. on revocation)."""
    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text(
                "DELETE FROM connector_schema_cache WHERE connector_id = :cid"
            ), {"cid": connector_id})


# ── DB table setup ────────────────────────────────────────────────────────────

def ensure_connector_tables():
    """Create connector tables on startup (idempotent)."""
    dialect = _admin_engine.dialect.name
    if dialect == "postgresql":
        serial = "SERIAL"
        ai     = ""
    else:
        serial = "INTEGER"
        ai     = "AUTOINCREMENT"

    ddl = f"""
    CREATE TABLE IF NOT EXISTS hosted_connectors (
        id               {serial} PRIMARY KEY {ai},
        org_id           INTEGER NOT NULL,
        name             TEXT NOT NULL,
        connector_uuid   TEXT NOT NULL UNIQUE,
        database_type    TEXT,
        status           TEXT NOT NULL DEFAULT 'pending',
        version          TEXT,
        last_heartbeat   TEXT,
        registered_at    TEXT,
        revoked_at       TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS connector_registration_tokens (
        id             {serial} PRIMARY KEY {ai},
        org_id         INTEGER NOT NULL,
        token_hash     TEXT NOT NULL UNIQUE,
        expires_at     TEXT NOT NULL,
        used           INTEGER NOT NULL DEFAULT 0,
        created_at     TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS connector_credentials (
        id             {serial} PRIMARY KEY {ai},
        connector_id   INTEGER NOT NULL,
        credential_hash TEXT NOT NULL,
        expires_at     TEXT NOT NULL,
        rotated_at     TEXT,
        revoked_at     TEXT,
        created_at     TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS connector_queries (
        id                 {serial} PRIMARY KEY {ai},
        org_id             INTEGER NOT NULL,
        connector_id       INTEGER NOT NULL,
        user_id            INTEGER,
        query_text         TEXT,
        query_status       TEXT NOT NULL DEFAULT 'pending',
        execution_duration REAL,
        row_count          INTEGER,
        error_message      TEXT,
        created_at         TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS connector_audit_logs (
        id             {serial} PRIMARY KEY {ai},
        org_id         INTEGER NOT NULL,
        connector_id   INTEGER,
        actor_id       INTEGER,
        event_type     TEXT NOT NULL,
        event_metadata TEXT,
        created_at     TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS connector_data_policies (
        id                     {serial} PRIMARY KEY {ai},
        connector_id           INTEGER NOT NULL UNIQUE,
        allow_schema_transfer  INTEGER NOT NULL DEFAULT 1,
        allow_query_results    INTEGER NOT NULL DEFAULT 1,
        max_rows_per_query     INTEGER NOT NULL DEFAULT 5000,
        max_result_bytes       INTEGER NOT NULL DEFAULT 10485760,
        allowed_schemas        TEXT,
        sensitive_columns      TEXT,
        allow_ai_analysis      INTEGER NOT NULL DEFAULT 1,
        metadata_only_mode     INTEGER NOT NULL DEFAULT 0,
        created_at             TEXT NOT NULL,
        updated_at             TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS connector_schema_cache (
        id             {serial} PRIMARY KEY {ai},
        connector_id   INTEGER NOT NULL,
        table_key      TEXT NOT NULL,
        table_data     TEXT NOT NULL,
        metadata       TEXT NOT NULL DEFAULT '{{}}',
        updated_at     TEXT NOT NULL,
        UNIQUE(connector_id, table_key)
    );
    """

    with _admin_engine.connect() as conn:
        with conn.begin():
            for statement in ddl.strip().split(";"):
                s = statement.strip()
                if s:
                    conn.execute(text(s))

    logger.info("Connector tables ensured.")


# ── Helper ────────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _hash_credential(raw: str) -> str:
    return bcrypt.hashpw(raw.encode(), bcrypt.gensalt()).decode()


def _verify_credential(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(raw.encode(), hashed.encode())
    except Exception:
        return False


# ── Registration token ────────────────────────────────────────────────────────

def issue_registration_token(org_id: int, actor_id: int) -> str:
    """Generate a one-time registration token for an org admin."""
    raw   = secrets.token_urlsafe(32)
    h     = _hash_token(raw)
    exp   = (datetime.now(timezone.utc) + timedelta(minutes=REGISTRATION_TOKEN_TTL_MINUTES)).isoformat()
    now   = _now()

    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("""
                INSERT INTO connector_registration_tokens
                    (org_id, token_hash, expires_at, used, created_at)
                VALUES (:org, :h, :exp, 0, :now)
            """), {"org": org_id, "h": h, "exp": exp, "now": now})

    _audit(org_id, None, actor_id, "REGISTRATION_TOKEN_ISSUED", {})
    logger.info(f"Registration token issued org_id={org_id}")
    return raw


def consume_registration_token(raw: str) -> Optional[int]:
    """
    Validate and consume a one-time token.
    Returns org_id on success, None if invalid/expired/used.
    """
    h   = _hash_token(raw)
    now = datetime.now(timezone.utc).isoformat()

    with _admin_engine.connect() as conn:
        with conn.begin():
            row = conn.execute(text("""
                SELECT id, org_id, expires_at, used
                FROM connector_registration_tokens
                WHERE token_hash = :h
            """), {"h": h}).mappings().first()

            if not row:
                return None
            if row["used"]:
                return None
            if row["expires_at"] < now:
                return None

            conn.execute(text("""
                UPDATE connector_registration_tokens SET used=1 WHERE id=:id
            """), {"id": row["id"]})

    return int(row["org_id"])


# ── Connector CRUD ────────────────────────────────────────────────────────────

def create_connector(org_id: int, name: str, database_type: str,
                     version: Optional[str] = None) -> dict:
    """Create a connector record and return its credential."""
    c_uuid = str(uuid.uuid4())
    now    = _now()

    with _admin_engine.connect() as conn:
        with conn.begin():
            dialect = _admin_engine.dialect.name
            if dialect == "postgresql":
                row = conn.execute(text("""
                    INSERT INTO hosted_connectors
                        (org_id, name, connector_uuid, database_type, status, version,
                         created_at, updated_at)
                    VALUES (:org, :name, :uuid, :db_type, 'active', :ver, :now, :now)
                    RETURNING id
                """), {"org": org_id, "name": name, "uuid": c_uuid,
                       "db_type": database_type, "ver": version, "now": now})
                connector_id = row.scalar()
            else:
                conn.execute(text("""
                    INSERT INTO hosted_connectors
                        (org_id, name, connector_uuid, database_type, status, version,
                         created_at, updated_at)
                    VALUES (:org, :name, :uuid, :db_type, 'active', :ver, :now, :now)
                """), {"org": org_id, "name": name, "uuid": c_uuid,
                       "db_type": database_type, "ver": version, "now": now})
                connector_id = conn.execute(
                    text("SELECT id FROM hosted_connectors WHERE connector_uuid=:u"),
                    {"u": c_uuid}
                ).scalar()

    # Issue initial credential
    raw_cred = _issue_credential(connector_id)

    # Create default data policy
    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("""
                INSERT INTO connector_data_policies
                    (connector_id, created_at, updated_at)
                VALUES (:cid, :now, :now)
                ON CONFLICT DO NOTHING
            """), {"cid": connector_id, "now": now})

    return {
        "connector_id":   connector_id,
        "connector_uuid": c_uuid,
        "credential":     raw_cred,   # shown ONCE; store securely
    }


def _issue_credential(connector_id: int) -> str:
    """Issue a new credential for a connector. Returns the raw secret."""
    raw = secrets.token_urlsafe(48)
    h   = _hash_credential(raw)
    exp = (datetime.now(timezone.utc) + timedelta(days=CONNECTOR_CREDENTIAL_TTL_DAYS)).isoformat()
    now = _now()

    with _admin_engine.connect() as conn:
        with conn.begin():
            # Revoke existing active credentials
            conn.execute(text("""
                UPDATE connector_credentials
                SET revoked_at=:now
                WHERE connector_id=:cid AND revoked_at IS NULL
            """), {"cid": connector_id, "now": now})

            conn.execute(text("""
                INSERT INTO connector_credentials
                    (connector_id, credential_hash, expires_at, created_at)
                VALUES (:cid, :h, :exp, :now)
            """), {"cid": connector_id, "h": h, "exp": exp, "now": now})

    return raw


def rotate_credential(connector_id: int, org_id: int, actor_id: int) -> str:
    """Rotate the connector credential. Returns new raw secret."""
    _assert_connector_org(connector_id, org_id)
    raw = _issue_credential(connector_id)
    _audit(org_id, connector_id, actor_id, "CREDENTIAL_ROTATED", {})
    return raw


def verify_connector_credential(connector_uuid: str, raw_cred: str) -> Optional[dict]:
    """
    Verify connector_uuid + credential.
    Returns connector row dict on success, None on failure.
    """
    now = _now()
    with _admin_engine.connect() as conn:
        row = conn.execute(text("""
            SELECT c.id, c.org_id, c.status, c.revoked_at,
                   cr.id AS cred_id, cr.credential_hash, cr.expires_at
            FROM hosted_connectors c
            JOIN connector_credentials cr ON cr.connector_id = c.id
            WHERE c.connector_uuid = :uuid
              AND cr.revoked_at IS NULL
              AND cr.expires_at > :now
            ORDER BY cr.id DESC
            LIMIT 1
        """), {"uuid": connector_uuid, "now": now}).mappings().first()

    if not row:
        return None
    if row["status"] == "revoked":
        return None
    if not _verify_credential(raw_cred, row["credential_hash"]):
        return None

    return dict(row)


# ── Connector queries ─────────────────────────────────────────────────────────

def get_connector(connector_id: int) -> Optional[dict]:
    with _admin_engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM hosted_connectors WHERE id=:id"),
            {"id": connector_id}
        ).mappings().first()
    return dict(row) if row else None


def get_connector_by_uuid(connector_uuid: str) -> Optional[dict]:
    with _admin_engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM hosted_connectors WHERE connector_uuid=:u"),
            {"u": connector_uuid}
        ).mappings().first()
    return dict(row) if row else None


def list_connectors(org_id: int) -> list[dict]:
    with _admin_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT * FROM hosted_connectors WHERE org_id=:org ORDER BY created_at DESC"),
            {"org": org_id}
        ).mappings().all()
    result = []
    for r in rows:
        d = dict(r)
        d["online"] = ws_manager.get(d["id"]) is not None
        result.append(d)
    return result


def _assert_connector_org(connector_id: int, org_id: int):
    c = get_connector(connector_id)
    if not c or c["org_id"] != org_id:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Connector not found.")


def update_heartbeat(connector_id: int):
    now = _now()
    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("""
                UPDATE hosted_connectors
                SET last_heartbeat=:now, updated_at=:now, status='active'
                WHERE id=:id
            """), {"now": now, "id": connector_id})


def mark_registered(connector_id: int):
    now = _now()
    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("""
                UPDATE hosted_connectors
                SET registered_at=:now, status='active', updated_at=:now
                WHERE id=:id
            """), {"now": now, "id": connector_id})


def mark_disconnected(connector_id: int):
    now = _now()
    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("""
                UPDATE hosted_connectors
                SET status='disconnected', updated_at=:now
                WHERE id=:id AND revoked_at IS NULL
            """), {"now": now, "id": connector_id})


def revoke_connector(connector_id: int, org_id: int, actor_id: int):
    _assert_connector_org(connector_id, org_id)
    now = _now()
    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("""
                UPDATE hosted_connectors
                SET status='revoked', revoked_at=:now, updated_at=:now
                WHERE id=:id
            """), {"now": now, "id": connector_id})
            conn.execute(text("""
                UPDATE connector_credentials
                SET revoked_at=:now
                WHERE connector_id=:cid AND revoked_at IS NULL
            """), {"now": now, "cid": connector_id})

    evict_schema(connector_id)
    ws_manager.close_session(connector_id)   # cancel in-flight queries + drop WS session
    _audit(org_id, connector_id, actor_id, "CONNECTOR_REVOKED", {})
    logger.info(f"Connector {connector_id} revoked by user {actor_id}")


# ── Data policy ───────────────────────────────────────────────────────────────

def get_data_policy(connector_id: int) -> dict:
    with _admin_engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM connector_data_policies WHERE connector_id=:cid"),
            {"cid": connector_id}
        ).mappings().first()
    if not row:
        return {"connector_id": connector_id,
                "allow_schema_transfer": True,
                "allow_query_results":   True,
                "max_rows_per_query":    MAX_RESULT_ROWS,
                "metadata_only_mode":    False}
    return dict(row)


def update_data_policy(connector_id: int, org_id: int, actor_id: int, patch: dict):
    _assert_connector_org(connector_id, org_id)
    now = _now()
    # Allowed fields
    allowed = {
        "allow_schema_transfer", "allow_query_results", "max_rows_per_query",
        "max_result_bytes", "allowed_schemas", "sensitive_columns",
        "allow_ai_analysis", "metadata_only_mode",
    }
    updates = {k: v for k, v in patch.items() if k in allowed}
    if not updates:
        return

    # Serialize list fields
    for field in ("allowed_schemas", "sensitive_columns"):
        if field in updates and isinstance(updates[field], list):
            updates[field] = json.dumps(updates[field])

    set_clause = ", ".join(f"{k}=:{k}" for k in updates)
    updates["connector_id"] = connector_id
    updates["now"] = now

    with _admin_engine.connect() as conn:
        with conn.begin():
            conn.execute(text(f"""
                UPDATE connector_data_policies
                SET {set_clause}, updated_at=:now
                WHERE connector_id=:connector_id
            """), updates)
    _audit(org_id, connector_id, actor_id, "POLICY_UPDATED", updates)


# ── Audit ─────────────────────────────────────────────────────────────────────

def _audit(org_id: int, connector_id: Optional[int], actor_id: Optional[int],
           event_type: str, metadata: dict):
    try:
        with _admin_engine.connect() as conn:
            with conn.begin():
                conn.execute(text("""
                    INSERT INTO connector_audit_logs
                        (org_id, connector_id, actor_id, event_type, event_metadata, created_at)
                    VALUES (:org, :cid, :actor, :ev, :meta, :now)
                """), {
                    "org":   org_id,
                    "cid":   connector_id,
                    "actor": actor_id,
                    "ev":    event_type,
                    "meta":  json.dumps(metadata),
                    "now":   _now(),
                })
    except Exception as exc:
        logger.warning(f"Connector audit log failed: {exc}")


def get_audit_logs(connector_id: int, org_id: int,
                   limit: int = 100) -> list[dict]:
    _assert_connector_org(connector_id, org_id)
    with _admin_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT * FROM connector_audit_logs
            WHERE connector_id=:cid
            ORDER BY created_at DESC
            LIMIT :lim
        """), {"cid": connector_id, "lim": limit}).mappings().all()
    return [dict(r) for r in rows]


# ── Query record ──────────────────────────────────────────────────────────────

def record_query(org_id: int, connector_id: int, user_id: Optional[int],
                 query_text: str, status: str,
                 duration: Optional[float] = None,
                 row_count: Optional[int] = None,
                 error: Optional[str] = None) -> int:
    now = _now()
    with _admin_engine.connect() as conn:
        with conn.begin():
            dialect = _admin_engine.dialect.name
            if dialect == "postgresql":
                r = conn.execute(text("""
                    INSERT INTO connector_queries
                        (org_id, connector_id, user_id, query_text, query_status,
                         execution_duration, row_count, error_message, created_at)
                    VALUES (:org, :cid, :uid, :q, :st, :dur, :rc, :err, :now)
                    RETURNING id
                """), {"org": org_id, "cid": connector_id, "uid": user_id,
                       "q": query_text, "st": status, "dur": duration,
                       "rc": row_count, "err": error, "now": now})
                return r.scalar()
            else:
                conn.execute(text("""
                    INSERT INTO connector_queries
                        (org_id, connector_id, user_id, query_text, query_status,
                         execution_duration, row_count, error_message, created_at)
                    VALUES (:org, :cid, :uid, :q, :st, :dur, :rc, :err, :now)
                """), {"org": org_id, "cid": connector_id, "uid": user_id,
                       "q": query_text, "st": status, "dur": duration,
                       "rc": row_count, "err": error, "now": now})
                return conn.execute(text("SELECT last_insert_rowid()")).scalar()


def get_query_stats(connector_id: int, org_id: int) -> dict:
    _assert_connector_org(connector_id, org_id)
    with _admin_engine.connect() as conn:
        row = conn.execute(text("""
            SELECT
                COUNT(*) AS total_queries,
                SUM(CASE WHEN query_status='success' THEN 1 ELSE 0 END) AS successful,
                SUM(CASE WHEN query_status='error'   THEN 1 ELSE 0 END) AS failed,
                AVG(execution_duration) AS avg_duration_s,
                MAX(created_at) AS last_query_at
            FROM connector_queries
            WHERE connector_id=:cid AND org_id=:org
        """), {"cid": connector_id, "org": org_id}).mappings().first()
    return dict(row) if row else {}


# ── Query dispatch ────────────────────────────────────────────────────────────

async def dispatch_query(connector_id: int, org_id: int,
                         user_id: Optional[int],
                         sql: str,
                         timeout: int = QUERY_TIMEOUT_SECONDS) -> dict:
    """
    Send a SQL query to the connector over WebSocket and await the result.
    Returns {"columns": [...], "rows": [[...], ...], "row_count": N}
    Raises HTTPException on error/timeout.
    """
    from fastapi import HTTPException

    session = ws_manager.get(connector_id)
    if not session:
        raise HTTPException(status_code=503, detail="Connector is not connected.")

    policy = get_data_policy(connector_id)
    if policy.get("metadata_only_mode"):
        raise HTTPException(status_code=403, detail="Connector is in metadata-only mode.")
    if not policy.get("allow_query_results", True):
        raise HTTPException(status_code=403, detail="Query results are disabled by policy.")

    max_rows = min(int(policy.get("max_rows_per_query", MAX_RESULT_ROWS)), MAX_RESULT_ROWS)

    query_id = str(uuid.uuid4())
    t_start  = time.monotonic()
    qrec_id  = record_query(org_id, connector_id, user_id, sql, "pending")

    fut = session.register_query(query_id)

    # Send instruction to connector
    msg = {
        "type":     "execute_query",
        "query_id": query_id,
        "sql":      sql,
        "max_rows": max_rows,
    }
    try:
        await session.ws.send_json(msg)
    except Exception as exc:
        fut.cancel()
        logger.error(f"Failed to send query to connector {connector_id}: {exc}")
        raise HTTPException(status_code=503, detail="Failed to deliver query to connector.")

    try:
        result = await asyncio.wait_for(fut, timeout=timeout)
    except asyncio.TimeoutError:
        logger.warning(f"Connector query {query_id} timed out.")
        # Try to cancel on the connector side
        try:
            await session.ws.send_json({"type": "cancel_query", "query_id": query_id})
        except Exception:
            pass
        dur = time.monotonic() - t_start
        record_query(org_id, connector_id, user_id, sql, "timeout", dur, None, "Query timed out")
        raise HTTPException(status_code=504, detail="Query timed out.")
    except asyncio.CancelledError:
        raise HTTPException(status_code=503, detail="Connector disconnected during query.")

    dur = time.monotonic() - t_start

    if result.get("error"):
        record_query(org_id, connector_id, user_id, sql, "error",
                     dur, None, result["error"])
        raise HTTPException(status_code=400, detail=result["error"])

    rows      = result.get("rows", [])
    columns   = result.get("columns", [])
    row_count = len(rows)
    record_query(org_id, connector_id, user_id, sql, "success",
                 dur, row_count, None)

    _audit(org_id, connector_id, user_id, "QUERY_EXECUTED",
           {"row_count": row_count, "duration_s": round(dur, 3)})
    return {"columns": columns, "rows": rows, "row_count": row_count}
