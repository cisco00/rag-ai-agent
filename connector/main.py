"""
Vantage AI Customer-Hosted Connector
=====================================

This service runs inside the customer's own cloud/on-premises environment.
It initiates an outbound encrypted WebSocket connection to the Vantage AI
platform. DATABASE CREDENTIALS NEVER LEAVE THIS PROCESS.

Startup sequence
----------------
1. If VANTAGE_REGISTRATION_TOKEN is set, self-register with Vantage AI.
   The registration token is consumed; the connector receives a UUID and a
   long-lived credential that it stores in VANTAGE_CONNECTOR_UUID /
   VANTAGE_CONNECTOR_CREDENTIAL (or in the .connector_state file).
2. Connect to Vantage AI via WSS using connector_uuid + credential.
3. Wait for instructions; handle heartbeat, schema discovery, queries.

Environment variables
---------------------
Required on first run:
  VANTAGE_API_URL             e.g. https://api.vantage.example.com
  VANTAGE_REGISTRATION_TOKEN  one-time token from the Vantage AI web UI
  CONNECTOR_NAME              human-readable name (e.g. "prod-postgres")
  DB_TYPE                     postgresql | mysql | sqlite | mssql

After first run (auto-persisted to .connector_state):
  VANTAGE_CONNECTOR_UUID
  VANTAGE_CONNECTOR_CREDENTIAL

Database (choose one pattern):
  DB_CONNECTION_STRING        full SQLAlchemy URL (highest priority)
  DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD / DB_TYPE
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Optional

import httpx
import websockets
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vantage-connector")

# ── Configuration ──────────────────────────────────────────────────────────────

VANTAGE_API_URL       = os.getenv("VANTAGE_API_URL", "").rstrip("/")
CONNECTOR_NAME        = os.getenv("CONNECTOR_NAME", "unnamed-connector")
DB_TYPE               = os.getenv("DB_TYPE", "postgresql")
VERSION               = "1.0.0"
STATE_FILE            = Path(os.getenv("CONNECTOR_STATE_FILE", ".connector_state"))
HEARTBEAT_INTERVAL_S  = int(os.getenv("HEARTBEAT_INTERVAL", "30"))
RECONNECT_DELAY_S     = int(os.getenv("RECONNECT_DELAY", "5"))
MAX_RECONNECT_DELAY_S = int(os.getenv("MAX_RECONNECT_DELAY", "60"))
MAX_RESULT_ROWS       = int(os.getenv("MAX_RESULT_ROWS", "5000"))
QUERY_TIMEOUT_S       = int(os.getenv("QUERY_TIMEOUT", "60"))


def _build_connection_string() -> str:
    """Build DB connection string from env vars."""
    explicit = os.getenv("DB_CONNECTION_STRING", "").strip()
    if explicit:
        return explicit

    db_type   = os.getenv("DB_TYPE", "postgresql").lower()
    host      = os.getenv("DB_HOST", "localhost")
    port      = os.getenv("DB_PORT", "5432")
    name      = os.getenv("DB_NAME", "")
    user      = os.getenv("DB_USER", "")
    password  = os.getenv("DB_PASSWORD", "")

    if not name:
        raise ValueError("DB_NAME is required when DB_CONNECTION_STRING is not set.")

    if db_type == "sqlite":
        return f"sqlite:///{name}"
    elif db_type in ("postgresql", "postgres"):
        return f"postgresql://{user}:{password}@{host}:{port}/{name}"
    elif db_type == "mysql":
        return f"mysql+pymysql://{user}:{password}@{host}:{port}/{name}"
    elif db_type in ("mssql", "sqlserver"):
        return f"mssql+pyodbc://{user}:{password}@{host}:{port}/{name}?driver=ODBC+Driver+18+for+SQL+Server"
    else:
        raise ValueError(f"Unsupported DB_TYPE: {db_type}")


# ── Credential persistence ─────────────────────────────────────────────────────

def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {}


def _save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2))
    STATE_FILE.chmod(0o600)


def _get_credentials() -> tuple[Optional[str], Optional[str]]:
    """Return (connector_uuid, credential) from env or state file."""
    uuid_env = os.getenv("VANTAGE_CONNECTOR_UUID")
    cred_env = os.getenv("VANTAGE_CONNECTOR_CREDENTIAL")
    if uuid_env and cred_env:
        return uuid_env, cred_env

    state = _load_state()
    return state.get("connector_uuid"), state.get("credential")


# ── Self-registration ──────────────────────────────────────────────────────────

async def register_with_vantage() -> tuple[str, str]:
    """
    Call Vantage AI to register this connector using the one-time token.
    Returns (connector_uuid, credential).
    """
    reg_token = os.getenv("VANTAGE_REGISTRATION_TOKEN", "").strip()
    if not reg_token:
        raise ValueError("VANTAGE_REGISTRATION_TOKEN is required for first-time registration.")

    url = f"{VANTAGE_API_URL}/connectors/register"
    payload = {
        "registration_token": reg_token,
        "name":               CONNECTOR_NAME,
        "database_type":      DB_TYPE,
        "version":            VERSION,
    }

    logger.info(f"Registering connector '{CONNECTOR_NAME}' with Vantage AI at {url} ...")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            body = resp.text[:300]
            raise RuntimeError(f"Registration failed ({resp.status_code}): {body}")
        data = resp.json()

    c_uuid = data["connector_uuid"]
    cred   = data["credential"]

    # Persist so we can survive restarts without the registration token
    state = _load_state()
    state["connector_uuid"] = c_uuid
    state["credential"]     = cred
    _save_state(state)

    logger.info(f"Registered. connector_uuid={c_uuid}")
    return c_uuid, cred


# ── Database handler ───────────────────────────────────────────────────────────

class LocalDB:
    """
    Thin wrapper around SQLAlchemy for local read-only query execution.
    DB credentials live here — they never leave this process.
    """

    # ── Fallback regex guard (used only when sqlglot is unavailable) ──────────
    _DANGEROUS = __import__("re").compile(
        r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|"
        r"EXEC|EXECUTE|MERGE|REPLACE|COPY|CALL|XP_CMDSHELL|LO_IMPORT|LO_EXPORT|"
        r"PG_READ_FILE|PG_WRITE_FILE|DBLINK|LOAD_FILE|LOAD\s+DATA|UTL_HTTP)\b",
        __import__("re").IGNORECASE,
    )
    _MULTI_STMT = __import__("re").compile(
        r";\s*(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|"
        r"EXEC|EXECUTE|COPY|CALL)\b",
        __import__("re").IGNORECASE,
    )

    # ── sqlglot node types that indicate a write / DDL / dangerous operation ─
    # Populated lazily on first use; None means sqlglot is not installed.
    _SQLGLOT_WRITE_NODES: "type | tuple | None" = None  # filled in _ensure_sqlglot()

    @staticmethod
    def _ensure_sqlglot() -> bool:
        """Try to import sqlglot and cache the disallowed AST node types.
        Returns True if sqlglot is available."""
        if LocalDB._SQLGLOT_WRITE_NODES is not None:
            return True
        try:
            import sqlglot.expressions as exp  # noqa: F401

            # Every AST node that represents a write, DDL, or privileged op.
            # Node names differ between sqlglot releases (Alter/AlterTable, Truncate/TruncateTable),
            # so resolve them by name and skip any this version does not define.
            _names = (
                # DML
                "Insert", "Update", "Delete", "Merge",
                # DDL – table lifecycle
                "Create", "Drop", "Alter", "AlterTable",
                # DCL
                "Grant", "Revoke",
                # Utility / dangerous
                "Command",            # EXEC / EXECUTE / arbitrary commands
                "Copy",               # COPY … TO/FROM
                "Truncate", "TruncateTable",
                "Use",                # USE <database>
                "Transaction",        # BEGIN / COMMIT / ROLLBACK
                "Commit", "Rollback",
            )
            LocalDB._SQLGLOT_WRITE_NODES = tuple(
                getattr(exp, n) for n in _names if hasattr(exp, n))
            return True
        except ImportError:
            LocalDB._SQLGLOT_WRITE_NODES = ()  # mark as checked; fall through to regex
            return False

    def __init__(self, connection_string: str):
        from sqlalchemy import create_engine, inspect as sa_inspect
        engine_kwargs: dict = {"pool_pre_ping": True}
        if connection_string.startswith("sqlite"):
            engine_kwargs["connect_args"] = {"check_same_thread": False}

        # Hide password from logs
        safe = connection_string.split("@")[-1] if "@" in connection_string else connection_string
        logger.info(f"Connecting to database: ...@{safe}")

        self._engine   = create_engine(connection_string, **engine_kwargs)
        self._inspect  = sa_inspect(self._engine)
        self._conn_str = connection_string   # stays in this process only
        logger.info("Database connection established.")

    def _validate_sql(self, sql: str) -> tuple[bool, str]:
        """
        Read-only independent validation — defence-in-depth.

        Returns (is_valid: bool, reason: str).

        Strategy (layered):
        1. sqlglot AST parse — walks every node in the parse tree and rejects
           any write / DDL / privileged expression, regardless of quoting or
           comment tricks.  Also enforces single-statement via parse count.
        2. Fallback regex — used only when sqlglot is not installed.  Less
           precise but still blocks the obvious cases.

        Both layers require the query to start with SELECT or WITH.
        """
        stripped = sql.strip()
        upper    = stripped.lstrip().upper()

        # ── Layer 1: sqlglot AST ───────────────────────────────────────────────
        if self._ensure_sqlglot():
            try:
                import sqlglot
                import sqlglot.expressions as exp

                # Parse without strict dialect — be permissive on input so we
                # don't accidentally reject valid queries; the node walk below
                # is what enforces read-only semantics.
                statements = sqlglot.parse(stripped)

                # Reject empty parse (sqlglot couldn't understand the SQL at all)
                if not statements or statements[0] is None:
                    return False, "Query could not be parsed — it may be malformed."

                # Reject multiple statements
                if len(statements) > 1 or (
                    len(statements) == 1 and
                    isinstance(statements[0], exp.Semicolon)
                ):
                    return False, "Multiple statements in a single request are not allowed."

                stmt = statements[0]

                # Top-level must be a SELECT or a CTE (With) that resolves to SELECT
                if not isinstance(stmt, (exp.Select, exp.With, exp.Subquery)):
                    return False, (
                        f"Only SELECT / WITH queries are permitted. "
                        f"Got: {type(stmt).__name__}"
                    )

                # Walk every AST node — if any write/DDL node appears anywhere
                # (e.g. inside a CTE, a subquery, or a VALUES clause), reject.
                write_nodes = self._SQLGLOT_WRITE_NODES
                for node in stmt.walk():
                    if isinstance(node, write_nodes):
                        return False, (
                            f"Disallowed operation detected in query: "
                            f"{type(node).__name__}"
                        )

                # Also block dangerous function calls by name, regardless of quoting
                for func in stmt.find_all(exp.Anonymous, exp.Func):
                    name = getattr(func, "name", "") or ""
                    _DANGEROUS_FUNCS = {
                        "xp_cmdshell", "lo_import", "lo_export",
                        "pg_read_file", "pg_write_file", "dblink",
                        "load_file", "utl_http", "utl_file",
                        "execute", "exec",
                    }
                    if name.lower() in _DANGEROUS_FUNCS:
                        return False, f"Disallowed function: {name}"

                return True, ""

            except Exception as parse_err:
                # sqlglot parse error — fall through to regex as safety net,
                # but log the parse failure so we can improve over time.
                logger.debug(f"sqlglot parse failed ({parse_err}); falling back to regex validator.")

        # ── Layer 2: regex fallback ────────────────────────────────────────────
        if not (upper.startswith("SELECT") or upper.startswith("WITH")):
            return False, "Only SELECT / WITH queries are allowed."
        if self._DANGEROUS.search(stripped):
            return False, "Query contains disallowed statements or functions."
        if self._MULTI_STMT.search(stripped):
            return False, "Multi-statement queries are not allowed."
        if stripped.count(";") > 1:
            return False, "Multiple statements are not allowed."

        return True, ""

    def execute_query(self, sql: str, max_rows: int = 5000) -> dict:
        """Execute a validated read-only query and return columns + rows."""
        ok, reason = self._validate_sql(sql)
        if not ok:
            raise ValueError(reason)

        from sqlalchemy import text
        with self._engine.connect() as conn:
            result = conn.execute(text(sql))
            columns = list(result.keys())
            rows    = []
            for i, row in enumerate(result):
                if i >= max_rows:
                    break
                # Serialize non-JSON-serializable values
                rows.append([_serialize(v) for v in row])

        return {"columns": columns, "rows": rows}

    def discover_schema(self) -> dict:
        """Introspect the database and return schema metadata."""
        from sqlalchemy import inspect as sa_inspect
        insp = sa_inspect(self._engine)
        schema_names = insp.get_schema_names()
        tables: dict = {}

        for schema in schema_names:
            if schema in ("information_schema", "pg_catalog"):
                continue
            try:
                tbl_names = insp.get_table_names(schema=schema)
            except Exception:
                tbl_names = []

            for tbl in tbl_names:
                key = f"{schema}.{tbl}" if schema != "public" else tbl
                try:
                    cols    = insp.get_columns(tbl, schema=schema)
                    pk      = insp.get_pk_constraint(tbl, schema=schema)
                    fks     = insp.get_foreign_keys(tbl, schema=schema)
                    indexes = insp.get_indexes(tbl, schema=schema)

                    # Estimate row count (best-effort)
                    row_count = None
                    try:
                        from sqlalchemy import text
                        with self._engine.connect() as conn:
                            q = f'SELECT COUNT(*) FROM "{tbl}"'
                            row_count = conn.execute(text(q)).scalar()
                    except Exception:
                        pass

                    tables[key] = {
                        "schema":     schema,
                        "name":       tbl,
                        "columns":    [
                            {
                                "name":     c["name"],
                                "type":     str(c["type"]),
                                "nullable": c.get("nullable", True),
                            }
                            for c in cols
                        ],
                        "primary_keys": pk.get("constrained_columns", []) if pk else [],
                        "foreign_keys": [
                            {
                                "columns":        fk["constrained_columns"],
                                "referred_table": fk["referred_table"],
                                "referred_cols":  fk["referred_columns"],
                                "confirmed":      True,
                            }
                            for fk in fks
                        ],
                        "indexes": [
                            {"name": ix.get("name"), "columns": ix.get("column_names", [])}
                            for ix in indexes
                        ],
                        "row_count":   row_count,
                        "column_count": len(cols),
                    }
                except Exception as exc:
                    logger.warning(f"Schema error for {key}: {exc}")

        # Infer relationships from column name patterns (not FK constraints)
        inferred = _infer_relationships(tables)

        return {
            "database_type": str(self._engine.dialect.name),
            "tables":        tables,
            "inferred_relationships": inferred,
            "schema_count":  len(schema_names),
            "table_count":   len(tables),
        }

    def test_connection(self) -> bool:
        try:
            from sqlalchemy import text
            with self._engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False


def _serialize(v):
    """Make a value JSON-safe."""
    if v is None:
        return None
    if isinstance(v, (int, float, bool, str)):
        return v
    # datetime / date / Decimal / etc.
    try:
        return str(v)
    except Exception:
        return None


def _infer_relationships(tables: dict) -> list[dict]:
    """
    Infer potential relationships by matching column names like
    '<table>_id' to known primary-key tables.
    """
    pk_tables = {}
    for key, t in tables.items():
        for pk_col in t.get("primary_keys", []):
            if pk_col == "id":
                pk_tables[t["name"]] = key

    inferred = []
    for key, t in tables.items():
        for col in t["columns"]:
            cname = col["name"]
            if not cname.endswith("_id"):
                continue
            ref = cname[:-3]   # strip _id
            if ref in pk_tables and pk_tables[ref] != key:
                inferred.append({
                    "from_table":  key,
                    "from_column": cname,
                    "to_table":    pk_tables[ref],
                    "to_column":   "id",
                    "confirmed":   False,
                    "note":        "Inferred from column naming convention",
                })
    return inferred


# ── Health-check server ────────────────────────────────────────────────────────

async def _health_server():
    """Minimal HTTP health-check endpoint on port 8080."""
    from aiohttp import web

    async def handle(_req):
        body = json.dumps({"status": "ok", "version": VERSION})
        return web.Response(text=body, content_type="application/json")

    app = web.Application()
    app.router.add_get("/health", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("HEALTH_PORT", "8080")))
    await site.start()
    logger.info("Health server listening on :8080")


# ── Main connector loop ────────────────────────────────────────────────────────

async def run_connector(db: LocalDB, connector_uuid: str, credential: str):
    """Main loop: connect, auth, handle messages, reconnect on failure."""
    ws_base = VANTAGE_API_URL.replace("https://", "wss://").replace("http://", "ws://")
    ws_url  = f"{ws_base}/connectors/ws/{connector_uuid}"

    reconnect_delay = RECONNECT_DELAY_S

    while True:
        logger.info(f"Connecting to Vantage AI WebSocket at {ws_url} ...")
        try:
            async with websockets.connect(
                ws_url,
                ping_interval=None,          # we handle heartbeats manually
                close_timeout=5,
                max_size=10 * 1024 * 1024,   # 10 MB max message
            ) as ws:
                reconnect_delay = RECONNECT_DELAY_S   # reset on success

                # ── Auth handshake ────────────────────────────────────────────
                await ws.send(json.dumps({
                    "type":           "auth",
                    "connector_uuid": connector_uuid,
                    "credential":     credential,
                    "version":        VERSION,
                }))

                resp_raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
                resp     = json.loads(resp_raw)

                if resp.get("type") == "auth_failed":
                    logger.error("Authentication rejected by Vantage AI. Check credentials.")
                    sys.exit(1)
                if resp.get("type") == "revoked":
                    logger.error("This connector has been revoked. Re-register to continue.")
                    sys.exit(1)
                if resp.get("type") != "auth_ok":
                    raise RuntimeError(f"Unexpected auth response: {resp}")

                logger.info("Authenticated. Connector is live.")

                # ── Message loop ──────────────────────────────────────────────
                heartbeat_task = asyncio.create_task(_heartbeat_loop(ws))
                try:
                    await _message_loop(ws, db)
                finally:
                    heartbeat_task.cancel()
                    try:
                        await heartbeat_task
                    except asyncio.CancelledError:
                        pass

        except websockets.exceptions.ConnectionClosedError as exc:
            logger.warning(f"Connection closed: {exc}. Reconnecting in {reconnect_delay}s ...")
        except (OSError, ConnectionRefusedError) as exc:
            logger.warning(f"Connection error: {exc}. Reconnecting in {reconnect_delay}s ...")
        except Exception as exc:
            logger.error(f"Unexpected error: {exc}. Reconnecting in {reconnect_delay}s ...")

        await asyncio.sleep(reconnect_delay)
        reconnect_delay = min(reconnect_delay * 2, MAX_RECONNECT_DELAY_S)


async def _heartbeat_loop(ws):
    """Send periodic heartbeat messages."""
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL_S)
        try:
            await ws.send(json.dumps({"type": "heartbeat"}))
        except Exception:
            break


async def _message_loop(ws, db: LocalDB):
    """Receive and dispatch messages from Vantage AI."""
    async for raw in ws:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            continue

        msg_type = msg.get("type")
        logger.debug(f"Received: {msg_type}")

        if msg_type == "heartbeat_ack":
            pass  # already handled

        elif msg_type == "discover_schema":
            asyncio.create_task(_handle_discover_schema(ws, db))

        elif msg_type == "execute_query":
            asyncio.create_task(_handle_query(ws, db, msg))

        elif msg_type == "cancel_query":
            # Cancellation is best-effort — SQLAlchemy doesn't expose per-query cancel
            logger.info(f"Cancel requested for query {msg.get('query_id')} (best-effort)")

        elif msg_type in ("revoked", "disconnect"):
            logger.warning(f"Received '{msg_type}' from Vantage AI — closing.")
            await ws.close()
            if msg_type == "revoked":
                sys.exit(1)
            break

        else:
            logger.debug(f"Unknown message type: {msg_type}")


async def _handle_discover_schema(ws, db: LocalDB):
    logger.info("Schema discovery requested.")
    try:
        schema = await asyncio.get_event_loop().run_in_executor(None, db.discover_schema)
        await ws.send(json.dumps({"type": "schema", "data": schema}))
        logger.info(f"Schema sent: {schema['table_count']} tables")
    except Exception as exc:
        logger.error(f"Schema discovery failed: {exc}")
        await ws.send(json.dumps({"type": "schema_error", "error": str(exc)}))


async def _handle_query(ws, db: LocalDB, msg: dict):
    query_id = msg.get("query_id")
    sql      = msg.get("sql", "")
    max_rows = min(int(msg.get("max_rows", 1000)), MAX_RESULT_ROWS)

    logger.info(f"Query {query_id}: {sql[:80]}...")
    try:
        result = await asyncio.wait_for(
            asyncio.get_event_loop().run_in_executor(
                None, lambda: db.execute_query(sql, max_rows)
            ),
            timeout=QUERY_TIMEOUT_S,
        )
        await ws.send(json.dumps({
            "type":     "query_result",
            "query_id": query_id,
            "columns":  result["columns"],
            "rows":     result["rows"],
        }))
        logger.info(f"Query {query_id} returned {len(result['rows'])} rows")
    except asyncio.TimeoutError:
        await ws.send(json.dumps({
            "type":     "query_error",
            "query_id": query_id,
            "error":    "Query execution timed out.",
        }))
    except Exception as exc:
        await ws.send(json.dumps({
            "type":     "query_error",
            "query_id": query_id,
            "error":    str(exc),
        }))


# ── Entry point ────────────────────────────────────────────────────────────────

async def main():
    if not VANTAGE_API_URL:
        logger.error("VANTAGE_API_URL is required.")
        sys.exit(1)

    # Build DB connection string (credentials stay local)
    try:
        conn_str = _build_connection_string()
    except ValueError as exc:
        logger.error(f"Database configuration error: {exc}")
        sys.exit(1)

    # Initialise local DB (test connection early)
    try:
        db = LocalDB(conn_str)
        if not db.test_connection():
            raise RuntimeError("Database connection test failed.")
    except Exception as exc:
        logger.error(f"Cannot connect to local database: {exc}")
        sys.exit(1)

    logger.info("Local database connection OK.")

    # Get or create credentials
    connector_uuid, credential = _get_credentials()
    if not connector_uuid or not credential:
        try:
            connector_uuid, credential = await register_with_vantage()
        except Exception as exc:
            logger.error(f"Registration failed: {exc}")
            sys.exit(1)

    # Start health server (non-fatal if aiohttp missing)
    try:
        asyncio.create_task(_health_server())
    except Exception:
        pass

    # Run connector (reconnects automatically)
    await run_connector(db, connector_uuid, credential)


if __name__ == "__main__":
    asyncio.run(main())
