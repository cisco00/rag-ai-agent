"""
routers/connectors.py — Customer-Hosted Secure Database Connector API
======================================================================

Endpoints
---------
Admin REST (require_org_admin):
  POST   /connectors/registration-token        → issue one-time reg token
  GET    /connectors/                           → list org connectors
  GET    /connectors/{connector_id}             → connector detail
  GET    /connectors/{connector_id}/schema      → cached schema
  POST   /connectors/{connector_id}/query       → execute read-only SQL
  GET    /connectors/{connector_id}/stats       → query stats
  GET    /connectors/{connector_id}/audit       → audit log
  GET    /connectors/{connector_id}/policy      → data transfer policy
  PUT    /connectors/{connector_id}/policy      → update policy
  POST   /connectors/{connector_id}/credential/rotate → rotate credential
  DELETE /connectors/{connector_id}             → revoke connector
  POST   /connectors/{connector_id}/disconnect  → soft disconnect

Connector REST (connector auth — no JWT):
  POST   /connectors/register                   → one-time token → connector record + credential
  POST   /connectors/heartbeat                  → keep-alive

WebSocket:
  WS     /connectors/ws/{connector_uuid}        → persistent connector session
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

from fastapi import (
    APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect,
    Header, Request
)
from pydantic import BaseModel

from dependencies import require_org_admin
import connector_manager as cm
from connector_manager import ws_manager

logger = logging.getLogger(__name__)

router = APIRouter()


# ── Pydantic bodies ────────────────────────────────────────────────────────────

class RegisterConnectorBody(BaseModel):
    registration_token: str
    name: str
    database_type: str            # postgresql | mysql | sqlite | mssql
    version: Optional[str] = None


class HeartbeatBody(BaseModel):
    connector_uuid: str
    credential: str
    status: Optional[str] = "active"


class QueryBody(BaseModel):
    sql: str
    max_rows: Optional[int] = 1000


class NLQueryBody(BaseModel):
    question: str          # natural-language question
    max_rows: Optional[int] = 1000


class PolicyBody(BaseModel):
    allow_schema_transfer: Optional[bool] = None
    allow_query_results:   Optional[bool] = None
    max_rows_per_query:    Optional[int]  = None
    max_result_bytes:      Optional[int]  = None
    allowed_schemas:       Optional[list] = None
    sensitive_columns:     Optional[list] = None
    allow_ai_analysis:     Optional[bool] = None
    metadata_only_mode:    Optional[bool] = None


# ── SQL safety validator ───────────────────────────────────────────────────────

def _validate_read_only_sql(sql: str):
    """
    Backend-side read-only SQL validation.
    The connector independently validates again; this is defence-in-depth.
    """
    from validators import SQLQueryValidator
    result = SQLQueryValidator.validate(sql)
    if not result.is_valid:
        raise HTTPException(status_code=400,
                            detail=f"SQL validation failed: {result.error}")


# ── Admin endpoints ────────────────────────────────────────────────────────────

@router.post("/registration-token")
async def issue_registration_token(
    _admin: dict = Depends(require_org_admin()),
):
    """Generate a one-time connector registration token (admin only)."""
    org_id   = _admin["org_id"]
    actor_id = _admin["id"]
    token = cm.issue_registration_token(org_id, actor_id)
    return {
        "registration_token": token,
        "expires_in_minutes": cm.REGISTRATION_TOKEN_TTL_MINUTES,
        "instructions": (
            "Set VANTAGE_REGISTRATION_TOKEN in your connector's environment. "
            "This token is single-use and expires in "
            f"{cm.REGISTRATION_TOKEN_TTL_MINUTES} minutes."
        ),
    }


@router.get("/")
async def list_connectors(_admin: dict = Depends(require_org_admin())):
    """List all connectors for the org."""
    return cm.list_connectors(_admin["org_id"])


@router.get("/{connector_id}")
async def get_connector(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")
    c["online"] = ws_manager.get(connector_id) is not None
    c["schema"]  = cm.get_cached_schema(connector_id)
    return c


@router.get("/{connector_id}/schema")
async def get_connector_schema(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")
    schema = cm.get_cached_schema(connector_id)
    if not schema:
        raise HTTPException(status_code=404, detail="Schema not yet discovered.")
    return schema


@router.post("/{connector_id}/schema/refresh")
async def request_schema_refresh(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    """Ask the connected connector to re-discover the schema."""
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")
    session = ws_manager.get(connector_id)
    if not session:
        raise HTTPException(status_code=503, detail="Connector is not connected.")
    try:
        await session.ws.send_json({"type": "discover_schema"})
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not reach connector: {exc}")
    return {"status": "requested"}


@router.post("/{connector_id}/query")
async def execute_connector_query(
    connector_id: int,
    body: QueryBody,
    _admin: dict = Depends(require_org_admin()),
):
    """Execute a read-only SQL query through the connector."""
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")

    _validate_read_only_sql(body.sql)

    result = await cm.dispatch_query(
        connector_id=connector_id,
        org_id=_admin["org_id"],
        user_id=_admin["id"],
        sql=body.sql,
    )
    return result


@router.post("/{connector_id}/nl-query")
async def nl_query_connector(
    connector_id: int,
    body: NLQueryBody,
    _admin: dict = Depends(require_org_admin()),
):
    """
    Natural-language → SQL → connector execution.

    Flow:
    1. Retrieve the cached schema for this connector.
    2. Build a compact schema hint for the LLM.
    3. Call the platform LLM to generate a read-only SQL query.
    4. Validate the generated SQL (backend-side + connector-side).
    5. Dispatch via the connector and return columns + rows + generated SQL.

    The LLM never sees database credentials — it only sees table/column metadata.
    """
    # ── 1. Authorise & connector lookup ───────────────────────────────────────
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")
    if not ws_manager.get(connector_id):
        raise HTTPException(status_code=503, detail="Connector is offline.")

    # ── 2. Schema hint from cache ──────────────────────────────────────────────
    schema_cache = cm.get_cached_schema(connector_id)
    schema_hint  = ""
    db_type      = c.get("database_type") or "SQL"

    if schema_cache and schema_cache.get("tables"):
        lines = [f"Database type: {db_type}\n"]
        for tname, tdef in list(schema_cache["tables"].items())[:60]:   # cap at 60 tables
            cols = tdef.get("columns", [])
            pks  = tdef.get("primary_keys", [])
            col_parts = []
            for col in cols[:30]:                                       # cap at 30 cols per table
                note = " PK" if col["name"] in pks else ""
                col_parts.append(f"    {col['name']} {col.get('type','')}{note}")
            lines.append(f"Table {tname}:\n" + "\n".join(col_parts))
        schema_hint = "\n".join(lines)

    # ── 3. Generate SQL via LLM ────────────────────────────────────────────────
    try:
        from config import get_agent_config
        from llm_client import get_llm_client
        cfg    = get_agent_config()
        client = get_llm_client(cfg.model_provider, cfg)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"LLM not configured: {exc}")

    max_rows = body.max_rows or 1000
    system_msg = (
        "You are a SQL expert. The user will describe what they want to query. "
        "Return ONLY the raw SQL SELECT query — no markdown fences, no explanation, "
        "no commentary. Write read-only SQL (SELECT / WITH only). "
        f"The target database is {db_type}. "
        f"Include a LIMIT clause of at most {max_rows} rows."
        + (f"\n\nAvailable schema:\n{schema_hint}" if schema_hint else "")
    )

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user",   "content": body.question},
    ]

    try:
        resp = client.chat_completion(
            model=cfg.model_name,
            messages=messages,
            max_tokens=512,
        )
        generated_sql = resp.choices[0].message.content.strip()
        # Strip accidental markdown fences
        if generated_sql.startswith("```"):
            generated_sql = "\n".join(
                line for line in generated_sql.splitlines()
                if not line.strip().startswith("```")
            ).strip()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LLM error: {exc}")

    # ── 4. Validate the generated SQL (backend guard) ─────────────────────────
    _validate_read_only_sql(generated_sql)

    # ── 5. Dispatch through connector ─────────────────────────────────────────
    result = await cm.dispatch_query(
        connector_id=connector_id,
        org_id=_admin["org_id"],
        user_id=_admin["id"],
        sql=generated_sql,
    )

    # Return result + the SQL so the frontend can show what was run
    return {
        **result,
        "generated_sql": generated_sql,
        "question":      body.question,
    }


@router.get("/{connector_id}/stats")
async def get_query_stats(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    return cm.get_query_stats(connector_id, _admin["org_id"])


@router.get("/{connector_id}/audit")
async def get_audit_log(
    connector_id: int,
    limit: int = 100,
    _admin: dict = Depends(require_org_admin()),
):
    return cm.get_audit_logs(connector_id, _admin["org_id"], limit)


@router.get("/{connector_id}/policy")
async def get_policy(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")
    return cm.get_data_policy(connector_id)


@router.put("/{connector_id}/policy")
async def update_policy(
    connector_id: int,
    body: PolicyBody,
    _admin: dict = Depends(require_org_admin()),
):
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")
    cm.update_data_policy(
        connector_id, _admin["org_id"], _admin["id"],
        body.model_dump(exclude_none=True),
    )
    return {"status": "updated"}


@router.post("/{connector_id}/credential/rotate")
async def rotate_credential(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    new_cred = cm.rotate_credential(connector_id, _admin["org_id"], _admin["id"])
    return {
        "new_credential": new_cred,
        "notice": (
            "Update VANTAGE_CONNECTOR_CREDENTIAL in your connector environment "
            "and restart the connector."
        ),
    }


@router.delete("/{connector_id}")
async def revoke_connector(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    """Permanently revoke a connector. Drops its WebSocket connection."""
    # Force-close the live session if any
    session = ws_manager.get(connector_id)
    if session:
        try:
            await session.ws.send_json({"type": "revoked",
                                        "message": "This connector has been revoked."})
            await session.ws.close(code=4001, reason="Connector revoked")
        except Exception:
            pass
        await ws_manager.disconnect(connector_id)

    cm.revoke_connector(connector_id, _admin["org_id"], _admin["id"])
    return {"status": "revoked"}


@router.post("/{connector_id}/disconnect")
async def disconnect_connector(
    connector_id: int,
    _admin: dict = Depends(require_org_admin()),
):
    """Temporarily disconnect a connector without revoking its credentials."""
    c = cm.get_connector(connector_id)
    if not c or c["org_id"] != _admin["org_id"]:
        raise HTTPException(status_code=404, detail="Connector not found.")

    session = ws_manager.get(connector_id)
    if session:
        try:
            await session.ws.send_json({"type": "disconnect",
                                        "message": "Disconnected by administrator."})
            await session.ws.close(code=1000)
        except Exception:
            pass
        await ws_manager.disconnect(connector_id)

    cm.mark_disconnected(connector_id)
    cm._audit(c["org_id"], connector_id, _admin["id"], "CONNECTOR_DISCONNECTED", {})
    return {"status": "disconnected"}


# ── Connector self-registration (no JWT — uses one-time token) ────────────────

@router.post("/register")
async def register_connector(body: RegisterConnectorBody):
    """
    Called by the customer-deployed connector during initial setup.
    Consumes the one-time registration token and returns a connector_uuid + credential.
    """
    org_id = cm.consume_registration_token(body.registration_token)
    if org_id is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid, expired, or already-used registration token.",
        )

    result = cm.create_connector(
        org_id=org_id,
        name=body.name,
        database_type=body.database_type,
        version=body.version,
    )
    cm.mark_registered(result["connector_id"])
    cm._audit(org_id, result["connector_id"], None, "CONNECTOR_REGISTERED",
              {"name": body.name, "db_type": body.database_type})

    return {
        "connector_uuid": result["connector_uuid"],
        "credential":     result["credential"],
        "websocket_path": f"/connectors/ws/{result['connector_uuid']}",
        "notice": (
            "Save the credential securely — it is shown only once. "
            "Connect via the WebSocket path using connector_uuid and credential."
        ),
    }


@router.post("/heartbeat")
async def connector_heartbeat(body: HeartbeatBody):
    """
    HTTP heartbeat fallback for connectors that have lost their WebSocket.
    Also used to verify credentials before the WS session.
    """
    row = cm.verify_connector_credential(body.connector_uuid, body.credential)
    if not row:
        raise HTTPException(status_code=401, detail="Invalid connector credentials.")
    if row["status"] == "revoked":
        raise HTTPException(status_code=403, detail="Connector has been revoked.")

    cm.update_heartbeat(row["id"])
    return {"status": "ok", "connector_id": row["id"]}


# ── WebSocket endpoint ────────────────────────────────────────────────────────

@router.websocket("/ws/{connector_uuid}")
async def connector_websocket(
    websocket: WebSocket,
    connector_uuid: str,
    credential: Optional[str] = None,
):
    """
    Persistent outbound WebSocket connection from the customer connector.

    Message protocol (JSON):
      Connector → Vela:
        {"type": "auth",        "connector_uuid": "...", "credential": "..."}
        {"type": "heartbeat"}
        {"type": "schema",      "data": {...}}
        {"type": "query_result","query_id": "...", "columns": [...], "rows": [[...]]}
        {"type": "query_error", "query_id": "...", "error": "..."}

      Vela → Connector:
        {"type": "auth_ok"}
        {"type": "execute_query", "query_id": "...", "sql": "...", "max_rows": N}
        {"type": "cancel_query",  "query_id": "..."}
        {"type": "discover_schema"}
        {"type": "revoked"}
        {"type": "disconnect"}
    """
    await websocket.accept()

    # ── Step 1: auth handshake ────────────────────────────────────────────────
    try:
        raw = await asyncio.wait_for(websocket.receive_json(), timeout=15.0)
    except asyncio.TimeoutError:
        await websocket.close(code=4008, reason="Auth timeout")
        return
    except Exception:
        await websocket.close(code=4000)
        return

    if raw.get("type") != "auth":
        await websocket.close(code=4003, reason="Expected auth message")
        return

    auth_uuid = raw.get("connector_uuid", connector_uuid)
    auth_cred = raw.get("credential", credential or "")

    row = cm.verify_connector_credential(auth_uuid, auth_cred)
    if not row:
        await websocket.send_json({"type": "auth_failed", "error": "Invalid credentials."})
        await websocket.close(code=4003, reason="Invalid credentials")
        return
    if row["status"] == "revoked":
        await websocket.send_json({"type": "revoked"})
        await websocket.close(code=4001, reason="Revoked")
        return

    connector_id = int(row["id"])
    org_id       = int(row["org_id"])

    session = await ws_manager.connect(connector_id, org_id, websocket)
    cm.update_heartbeat(connector_id)
    cm._audit(org_id, connector_id, None, "CONNECTOR_CONNECTED", {})

    await websocket.send_json({"type": "auth_ok", "connector_id": connector_id})
    logger.info(f"Connector {connector_id} (org {org_id}) connected via WebSocket")

    # Trigger schema discovery on (re)connect
    try:
        await websocket.send_json({"type": "discover_schema"})
    except Exception:
        pass

    # ── Step 2: message loop ──────────────────────────────────────────────────
    try:
        while True:
            try:
                msg = await asyncio.wait_for(
                    websocket.receive_json(),
                    timeout=float(cm.HEARTBEAT_TIMEOUT_SECONDS) * 1.5,
                )
            except asyncio.TimeoutError:
                logger.warning(f"Connector {connector_id} heartbeat timeout; closing.")
                break

            msg_type = msg.get("type")

            if msg_type == "heartbeat":
                session.touch()
                cm.update_heartbeat(connector_id)
                await websocket.send_json({"type": "heartbeat_ack"})

            elif msg_type == "schema":
                schema_data = msg.get("data", {})
                cm.cache_schema(connector_id, schema_data)
                cm._audit(org_id, connector_id, None, "SCHEMA_DISCOVERED",
                          {"table_count": len(schema_data.get("tables", {}))})
                logger.info(f"Schema received from connector {connector_id}")

            elif msg_type == "query_result":
                query_id = msg.get("query_id")
                session.resolve_query(query_id, {
                    "columns": msg.get("columns", []),
                    "rows":    msg.get("rows", []),
                })

            elif msg_type == "query_error":
                query_id = msg.get("query_id")
                session.resolve_query(query_id, {"error": msg.get("error", "Unknown error")})

            elif msg_type == "version":
                ver = msg.get("version")
                from sqlalchemy import text
                from models import engine as _eng
                with _eng.connect() as conn:
                    with conn.begin():
                        conn.execute(text(
                            "UPDATE hosted_connectors SET version=:v WHERE id=:id"
                        ), {"v": ver, "id": connector_id})

            else:
                logger.debug(f"Connector {connector_id} unknown msg type: {msg_type}")

    except WebSocketDisconnect:
        logger.info(f"Connector {connector_id} WebSocket disconnected.")
    except Exception as exc:
        logger.error(f"Connector {connector_id} error: {exc}", exc_info=True)
    finally:
        await ws_manager.disconnect(connector_id)
        cm.mark_disconnected(connector_id)
        cm._audit(org_id, connector_id, None, "CONNECTOR_DISCONNECTED", {})
        logger.info(f"Connector {connector_id} session ended.")
