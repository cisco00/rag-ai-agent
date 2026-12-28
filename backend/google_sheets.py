"""
google_sheets.py — Feature #8: Google Sheets / Excel Live Sync

Provides:
  • OAuth 2.0 flow (get URL → exchange code → store tokens)
  • Push arbitrary row data to a named worksheet in a Google Sheet
  • Per-org sync configs table: store query + sheet + schedule
  • Manual and scheduled sync execution
"""

import base64
import hashlib
import hmac
import json
import math
import os
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import text

from models import engine as admin_engine
from logging_config import get_logger

logger = get_logger(__name__)

# ── Env vars ──────────────────────────────────────────────────────────────────

GOOGLE_CLIENT_ID     = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")

# GOOGLE_REDIRECT_URI may be set explicitly; if not, it is derived at request
# time from APP_URL so the same deployment works on localhost and on Railway
# without any additional env var.  Format: <APP_URL>/sheets/callback
_APP_URL            = os.getenv("APP_URL", "http://localhost:8000").rstrip("/")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", f"{_APP_URL}/sheets/callback")

# google-auth-oauthlib refuses http:// redirect URIs unless this is set.
# Required for any local / non-TLS deployment (localhost, Docker, etc.).
# Production deployments using https:// are unaffected.
if GOOGLE_REDIRECT_URI.startswith("http://"):
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]

GOOGLE_CONFIGURED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)

# Biggest sync we will push in one go (Google Sheets itself caps a file at 10 million cells).
MAX_SYNC_ROWS = int(os.getenv("SHEETS_MAX_ROWS", "50000"))

if GOOGLE_CONFIGURED and "localhost" in GOOGLE_REDIRECT_URI and os.getenv("ENVIRONMENT", "").lower() == "production":
    logger.warning(
        "Google Sheets: the redirect address is %s. Set GOOGLE_REDIRECT_URI to your BACKEND address "
        "(https://<backend>/sheets/callback) and add the same address in Google Cloud Console.",
        GOOGLE_REDIRECT_URI,
    )


# ── Sign-in 'state': proves the code we get back belongs to the person who started the sign-in ──

def make_state(org_id: int) -> str:
    import auth as _auth
    payload = f"{org_id}:{int(time.time()) + 900}"
    sig = hmac.new(str(_auth.JWT_SECRET).encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(f"{payload}:{sig}".encode()).decode()


def check_state(state: str, org_id: int) -> bool:
    import auth as _auth
    try:
        raw = base64.urlsafe_b64decode(state.encode()).decode()
        oid, exp, sig = raw.split(":")
        good = hmac.new(str(_auth.JWT_SECRET).encode(), f"{oid}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(sig, good) and int(oid) == org_id and int(exp) >= time.time()
    except Exception:
        return False


# ── Query safety + cell conversion ────────────────────────────────────────────

def validate_query(sql: str) -> str:
    """A sync may only read data: one SELECT/WITH statement. Returns the cleaned SQL."""
    q = (sql or "").strip().rstrip(";").strip()
    if not q:
        raise ValueError("Enter a SQL query to sync, for example: SELECT * FROM sales")
    if not q.upper().lstrip("( \n\t").startswith(("SELECT", "WITH")):
        raise ValueError("Only read-only SELECT queries can be synced to a sheet.")
    try:
        from worker import SQLQueryValidator
        SQLQueryValidator.validate_safe(q)
    except Exception as e:
        raise ValueError("That query isn't allowed for syncing: it must only read data.") from e
    try:
        import sqlglot
        if len([t for t in sqlglot.parse(q) if t is not None]) != 1:
            raise ValueError("Use a single SELECT statement.")
    except ImportError:
        if ";" in q:
            raise ValueError("Use a single SELECT statement.")
    except ValueError:
        raise
    except Exception:
        pass  # dialect sqlglot can't parse: the checks above still apply
    return q


def validate_cron(expr: Optional[str]) -> Optional[str]:
    if not expr or not expr.strip():
        return None
    from apscheduler.triggers.cron import CronTrigger
    try:
        CronTrigger.from_crontab(expr.strip())
    except Exception:
        raise ValueError("The schedule must be a cron expression like '0 8 * * *' (every day at 08:00).")
    return expr.strip()


def _cell(v):
    """Keep numbers and booleans as real values so Sheets can sum and chart them."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, (float, Decimal)):
        f = float(v)
        return "" if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(v, (datetime, date)):
        return v.isoformat(sep=" ") if isinstance(v, datetime) else v.isoformat()
    return str(v)


# ── Schema ────────────────────────────────────────────────────────────────────

def ensure_sheets_tables() -> None:
    """Create sheet_syncs table (idempotent)."""
    dialect = admin_engine.dialect.name
    serial = "SERIAL" if dialect == "postgresql" else "INTEGER"
    ai     = "" if dialect == "postgresql" else "AUTOINCREMENT"

    ddl = f"""
        CREATE TABLE IF NOT EXISTS sheet_syncs (
            id             {serial} PRIMARY KEY {ai},
            org_id         INTEGER  NOT NULL,
            user_id        INTEGER,
            name           TEXT     NOT NULL,
            query_text     TEXT     NOT NULL,
            spreadsheet_id TEXT     NOT NULL,
            spreadsheet_url TEXT,
            worksheet_name TEXT     NOT NULL DEFAULT 'Vela Sync',
            cron_schedule  TEXT,
            access_token   TEXT,
            refresh_token  TEXT,
            token_expiry   TEXT,
            last_run_at    TEXT,
            last_run_status TEXT,
            last_row_count INTEGER,
            is_active      INTEGER  NOT NULL DEFAULT 1,
            created_at     TEXT     NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at     TEXT     NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """
    with admin_engine.begin() as conn:
        conn.execute(text(ddl))


# ── OAuth helpers ─────────────────────────────────────────────────────────────

def get_auth_url(state: str = "") -> str:
    """Build the Google OAuth consent URL."""
    if not GOOGLE_CONFIGURED:
        raise RuntimeError("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET not set")
    try:
        from google_auth_oauthlib.flow import Flow
        flow = Flow.from_client_config(
            {
                "web": {
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [GOOGLE_REDIRECT_URI],
                }
            },
            scopes=SCOPES,
            redirect_uri=GOOGLE_REDIRECT_URI,
        )
        url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            state=state,
        )
        return url
    except ImportError:
        raise RuntimeError("google-auth-oauthlib not installed")


def exchange_code(code: str) -> dict:
    """Exchange auth code for tokens. Returns {access_token, refresh_token, expiry}."""
    try:
        from google_auth_oauthlib.flow import Flow
        flow = Flow.from_client_config(
            {
                "web": {
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [GOOGLE_REDIRECT_URI],
                }
            },
            scopes=SCOPES,
            redirect_uri=GOOGLE_REDIRECT_URI,
        )
        flow.fetch_token(code=code)
        creds = flow.credentials
        return {
            "access_token":  creds.token,
            "refresh_token": creds.refresh_token,
            "expiry":        creds.expiry.isoformat() if creds.expiry else None,
        }
    except ImportError:
        raise RuntimeError("google-auth-oauthlib not installed")


def _build_credentials(access_token: str, refresh_token: str):
    """Reconstruct google.oauth2 Credentials from stored tokens."""
    from google.oauth2.credentials import Credentials
    return Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        scopes=SCOPES,
    )


# ── Sheet push ────────────────────────────────────────────────────────────────

def push_to_sheet(
    spreadsheet_id: str,
    worksheet_name: str,
    rows: list[list],          # header row + data rows
    access_token: str,
    refresh_token: str,
) -> dict:
    """
    Clear the target worksheet and write `rows` (header + data) into it.
    Returns {"rows_written": N, "spreadsheet_url": "..."}
    """
    try:
        import gspread
    except ImportError:
        raise RuntimeError("gspread not installed — run: pip install gspread")

    creds = _build_credentials(access_token, refresh_token)

    # gspread.authorize() was removed in gspread 6.0.
    # Build an AuthorizedSession explicitly so google-auth handles token
    # refresh automatically (access tokens expire after ~1 hour).
    from google.auth.transport.requests import AuthorizedSession
    authed_session = AuthorizedSession(creds)
    client        = gspread.Client(auth=creds, session=authed_session)
    spreadsheet   = client.open_by_key(spreadsheet_id)

    # Create worksheet if it doesn't exist
    try:
        ws = spreadsheet.worksheet(worksheet_name)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=worksheet_name, rows=1000, cols=50)

    ws.clear()
    if rows:
        # value_input_option="RAW" prevents gspread 6 from interpreting values
        # as formulas or dates (default changed to USER_ENTERED in 6.x).
        ws.update(rows, "A1", value_input_option="RAW")
        # Bold the header
        try:
            ws.format("A1:ZZ1", {"textFormat": {"bold": True}})
        except Exception:
            pass

    return {
        "rows_written": len(rows) - 1 if rows else 0,
        "spreadsheet_url": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


def create_new_sheet(name: str, access_token: str, refresh_token: str) -> dict:
    """Create a brand-new Google Sheet and return its id + url."""
    try:
        import gspread
    except ImportError:
        raise RuntimeError("gspread not installed")

    creds  = _build_credentials(access_token, refresh_token)
    from google.auth.transport.requests import AuthorizedSession
    client = gspread.Client(auth=creds, session=AuthorizedSession(creds))
    spreadsheet = client.create(name)
    return {
        "spreadsheet_id":  spreadsheet.id,
        "spreadsheet_url": spreadsheet.url,
    }


# ── Sync config CRUD ──────────────────────────────────────────────────────────

def _row_to_dict(row) -> dict:
    keys = [
        "id", "org_id", "user_id", "name", "query_text",
        "spreadsheet_id", "spreadsheet_url", "worksheet_name",
        "cron_schedule", "last_run_at", "last_run_status", "last_row_count",
        "is_active", "created_at",
    ]
    d = dict(zip(keys, row))
    d["is_active"] = bool(d.get("is_active", 1))
    return d


def list_syncs(org_id: int) -> list[dict]:
    sql = """
        SELECT id, org_id, user_id, name, query_text,
               spreadsheet_id, spreadsheet_url, worksheet_name,
               cron_schedule, last_run_at, last_run_status, last_row_count,
               is_active, created_at
        FROM sheet_syncs
        WHERE org_id = :org_id
        ORDER BY created_at DESC
    """
    with admin_engine.connect() as conn:
        rows = conn.execute(text(sql), {"org_id": org_id}).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_sync(sync_id: int, org_id: int) -> Optional[dict]:
    sql = """
        SELECT id, org_id, user_id, name, query_text,
               spreadsheet_id, spreadsheet_url, worksheet_name,
               cron_schedule, last_run_at, last_run_status, last_row_count,
               is_active, created_at,
               access_token, refresh_token
        FROM sheet_syncs
        WHERE id = :id AND org_id = :org_id
    """
    with admin_engine.connect() as conn:
        row = conn.execute(text(sql), {"id": sync_id, "org_id": org_id}).fetchone()
    if not row:
        return None
    keys = [
        "id", "org_id", "user_id", "name", "query_text",
        "spreadsheet_id", "spreadsheet_url", "worksheet_name",
        "cron_schedule", "last_run_at", "last_run_status", "last_row_count",
        "is_active", "created_at", "access_token", "refresh_token",
    ]
    d = dict(zip(keys, row))
    from utils import decrypt_string
    d["access_token"] = decrypt_string(d.get("access_token") or "")
    d["refresh_token"] = decrypt_string(d.get("refresh_token") or "")
    return d


from utils import encrypt_string  # noqa: E402


def create_sync(org_id: int, user_id: Optional[int], data: dict) -> dict:
    sql = """
        INSERT INTO sheet_syncs
            (org_id, user_id, name, query_text, spreadsheet_id, spreadsheet_url,
             worksheet_name, cron_schedule, access_token, refresh_token, is_active)
        VALUES
            (:org_id, :user_id, :name, :query_text, :spreadsheet_id, :spreadsheet_url,
             :worksheet_name, :cron_schedule, :access_token, :refresh_token, 1)
    """
    data = dict(data, query_text=validate_query(data["query_text"]))
    params = {
        "org_id":          org_id,
        "user_id":         user_id,
        "name":            data["name"],
        "query_text":      data["query_text"],
        "spreadsheet_id":  data["spreadsheet_id"],
        "spreadsheet_url": data.get("spreadsheet_url", ""),
        "worksheet_name":  data.get("worksheet_name", "Vela Sync"),
        "cron_schedule":   validate_cron(data.get("cron_schedule")),
        "access_token":    encrypt_string(data.get("access_token", "")),
        "refresh_token":   encrypt_string(data.get("refresh_token", "")),
    }
    with admin_engine.begin() as conn:
        result = conn.execute(text(sql), params)
        if admin_engine.dialect.name == "postgresql":
            sync_id = conn.execute(text("SELECT lastval()")).scalar()
        else:
            sync_id = result.lastrowid
    return get_sync(sync_id, org_id)  # type: ignore[return-value]


def update_sync_status(sync_id: int, status: str, row_count: Optional[int] = None) -> None:
    sql = """
        UPDATE sheet_syncs
        SET last_run_at = :now, last_run_status = :status, last_row_count = :row_count,
            updated_at = :now
        WHERE id = :id
    """
    with admin_engine.begin() as conn:
        conn.execute(text(sql), {
            "id": sync_id, "now": datetime.utcnow().isoformat(),
            "status": status, "row_count": row_count,
        })


def delete_sync(sync_id: int, org_id: int) -> bool:
    sql = "DELETE FROM sheet_syncs WHERE id = :id AND org_id = :org_id"
    with admin_engine.begin() as conn:
        result = conn.execute(text(sql), {"id": sync_id, "org_id": org_id})
    if result.rowcount > 0:
        unschedule_sync(sync_id)
    return result.rowcount > 0


# ── Run a sync ────────────────────────────────────────────────────────────────

def run_sync(sync_id: int, org_id: int, org_db_url: str) -> dict:
    """
    Execute the sync: run the query against the org's DB, then push to Sheets.
    Returns {"rows_written": N, "spreadsheet_url": "..."}
    """
    sync = get_sync(sync_id, org_id)
    if not sync:
        raise ValueError(f"Sync {sync_id} not found")

    from sqlalchemy import create_engine

    eng = None
    try:
        query = validate_query(sync["query_text"])
        eng = create_engine(org_db_url)
        with eng.connect() as conn:
            result = conn.execute(text(query))
            col_names = list(result.keys())
            fetched = result.fetchmany(MAX_SYNC_ROWS + 1)
        truncated = len(fetched) > MAX_SYNC_ROWS
        data_rows = [list(r) for r in fetched[:MAX_SYNC_ROWS]]

        rows = [col_names] + [[_cell(v) for v in row] for row in data_rows]

        push_result = push_to_sheet(
            spreadsheet_id=sync["spreadsheet_id"],
            worksheet_name=sync["worksheet_name"],
            rows=rows,
            access_token=sync["access_token"],
            refresh_token=sync["refresh_token"],
        )

        update_sync_status(
            sync_id,
            f"success (first {MAX_SYNC_ROWS:,} rows only)" if truncated else "success",
            push_result["rows_written"],
        )
        push_result["truncated"] = truncated
        return push_result

    except Exception as e:
        update_sync_status(sync_id, f"error: {str(e)[:200]}")
        raise
    finally:
        if eng is not None:
            eng.dispose()


# ── Scheduled syncs ───────────────────────────────────────────────────────────

def _job_id(sync_id: int) -> str:
    return f"sheet_sync_{sync_id}"


def _run_scheduled(sync_id: int, org_id: int) -> None:
    try:
        from models import get_org_by_id
        from dependencies import get_org_connection_string
        org = get_org_by_id(org_id)
        url = get_org_connection_string(org) if org else None
        if not url:
            update_sync_status(sync_id, "error: no data source connected")
            return
        run_sync(sync_id, org_id, url)
    except Exception as e:
        logger.warning("Scheduled sheet sync %s failed: %s", sync_id, e)


def schedule_sync(sync: dict) -> None:
    """(Re)register the cron job for one sync; no-op if it has no schedule."""
    from apscheduler.triggers.cron import CronTrigger
    from scheduler import scheduler
    unschedule_sync(sync["id"])
    cron = sync.get("cron_schedule")
    if not cron or not sync.get("is_active", True):
        return
    scheduler.add_job(
        _run_scheduled, CronTrigger.from_crontab(cron), args=[sync["id"], sync["org_id"]],
        id=_job_id(sync["id"]), replace_existing=True, misfire_grace_time=600, coalesce=True,
    )


def unschedule_sync(sync_id: int) -> None:
    try:
        from scheduler import scheduler
        if scheduler.get_job(_job_id(sync_id)):
            scheduler.remove_job(_job_id(sync_id))
    except Exception:
        pass


def schedule_all_syncs() -> int:
    """Called at startup: put every active scheduled sync back on the clock."""
    n = 0
    with admin_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, org_id, cron_schedule, is_active FROM sheet_syncs "
            "WHERE cron_schedule IS NOT NULL AND cron_schedule <> ''")).fetchall()
    for r in rows:
        try:
            schedule_sync({"id": r[0], "org_id": r[1], "cron_schedule": r[2], "is_active": bool(r[3])})
            n += 1
        except Exception as e:
            logger.warning("Could not schedule sheet sync %s: %s", r[0], e)
    return n
