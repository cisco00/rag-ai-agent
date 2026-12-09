"""
routers/investigations.py — REST API for autonomous business investigations.

Endpoints
---------
POST   /investigations                   Trigger a new investigation (async background)
GET    /investigations                   List investigations for the org
GET    /investigations/{id}              Full investigation + steps
GET    /investigations/{id}/status       Lightweight status poll
GET    /investigations/{id}/stream       SSE stream — live step-by-step progress
DELETE /investigations/{id}              Cancel / delete an investigation
POST   /investigations/{id}/retry        Re-run a failed investigation
"""

import asyncio
import json
import logging
import time
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from auth import get_current_user
from dependencies import get_current_org, get_org_connection_string, get_cached_schema_summary

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────

class InvestigationRequest(BaseModel):
    question: str
    async_mode: bool = True          # False = block until complete (dev/testing)


class InvestigationListItem(BaseModel):
    id: str
    question: str
    status: str
    headline: Optional[str] = None
    confidence: Optional[str] = None
    step_count: int = 0
    created_at: Optional[str] = None
    completed_at: Optional[str] = None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/investigations", status_code=202)
async def trigger_investigation(
    request: InvestigationRequest,
    background_tasks: BackgroundTasks,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Trigger a new multi-step autonomous investigation.

    Returns immediately with the investigation_id for polling.
    Set async_mode=false to block until complete (useful for testing).
    """
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured for this organisation.")

    if not request.question or not request.question.strip():
        raise HTTPException(status_code=422, detail="question is required.")

    schema_summary = get_cached_schema_summary(conn_str)

    from investigation_orchestrator import InvestigationOrchestrator

    if request.async_mode:
        inv_id = InvestigationOrchestrator.run_in_background(
            org_id=org.id,
            user_id=user.get("id"),
            conn_str=conn_str,
            question=request.question.strip(),
            schema_summary=schema_summary,
        )
        return {
            "investigation_id": inv_id,
            "status": "running",
            "message": f"Investigation started. Poll /investigations/{inv_id}/status for progress.",
        }
    else:
        # Synchronous — blocks until complete (useful for testing or simple clients)
        orc = InvestigationOrchestrator(
            org_id=org.id,
            user_id=user.get("id"),
            conn_str=conn_str,
            schema_summary=schema_summary,
        )
        try:
            result = orc.run(request.question.strip())
            return result
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Investigation failed: {exc}")


@router.get("/investigations")
async def list_investigations(
    limit: int = 20,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """List recent investigations for this organisation."""
    from investigation_orchestrator import InvestigationOrchestrator
    rows = InvestigationOrchestrator.list_investigations(org_id=org.id, limit=min(limit, 100))

    # Coerce datetimes to strings
    for r in rows:
        for f in ("created_at", "completed_at"):
            if r.get(f) and not isinstance(r[f], str):
                r[f] = r[f].isoformat()
    return {"investigations": rows, "total": len(rows)}


async def _sse_user(
    token: Optional[str] = None,
    authorization: Optional[str] = None,
):
    """Auth dependency that accepts a Bearer token in a query param for SSE clients."""
    from auth import decode_access_token, get_user_by_id
    import os

    _env = os.getenv("ENVIRONMENT", "development").lower()
    if _env == "desktop":
        return {"id": 1, "email": "desktop@local", "role": "owner", "org_id": 1}

    # Prefer the Authorization header; fall back to ?token= query param for SSE
    raw = None
    if authorization and authorization.startswith("Bearer "):
        raw = authorization.split(" ", 1)[1]
    elif token:
        raw = token

    if not raw:
        raise HTTPException(status_code=401, detail="No token provided.")

    payload = decode_access_token(raw)
    user = get_user_by_id(int(payload["sub"]))
    if not user or not user["is_active"]:
        raise HTTPException(status_code=401, detail="User not found or deactivated.")
    return user


@router.get("/investigations/{investigation_id}/stream")
async def stream_investigation(
    investigation_id: str,
    token: Optional[str] = None,         # SSE clients can't set headers; token in query param
    authorization: Optional[str] = None,
    org=Depends(get_current_org),
):
    """
    Server-Sent Events stream for live investigation progress.

    Emits one JSON event per second while the investigation runs, then
    sends a final ``completed`` or ``failed`` event and closes the stream.
    The client can reconnect at any time — the stream replays completed
    steps before continuing from the current state.

    Event format::

        data: {"type": "step_completed", "step": 2, "finding": "..."}\\n\\n
    """
    from models import get_db
    from sqlalchemy import text as sa_text

    # Authenticate via header or query param (SSE can't send headers)
    from fastapi import Header as _Header
    user = await _sse_user(token=token, authorization=authorization)

    # Verify the investigation exists and belongs to this org
    try:
        with get_db() as db:
            row = db.execute(
                sa_text(
                    "SELECT id, org_id, status FROM investigations "
                    "WHERE id = :id AND org_id = :oid"
                ),
                {"id": investigation_id, "oid": org.id},
            ).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not row:
        raise HTTPException(status_code=404, detail="Investigation not found.")

    async def _event_generator():
        """
        Yields SSE-formatted lines.  Polls the DB every second for new steps
        and status changes so we don't need a pub-sub bus.
        """
        last_step_sent = 0
        POLL_INTERVAL = 1.0   # seconds between DB polls
        MAX_WAIT_S    = 360   # give up after 6 min even if still running

        started = time.monotonic()

        def _sse(payload: dict) -> str:
            return f"data: {json.dumps(payload)}\n\n"

        try:
            while True:
                elapsed = time.monotonic() - started

                # --- fetch current investigation row ---
                try:
                    with get_db() as db:
                        inv_row = db.execute(
                            sa_text(
                                "SELECT status, headline, step_count, error_message, "
                                "key_findings, recommendations, confidence "
                                "FROM investigations WHERE id = :id"
                            ),
                            {"id": investigation_id},
                        ).fetchone()

                        # Fetch any new steps since we last sent
                        new_steps = db.execute(
                            sa_text(
                                "SELECT step_number, sub_question, finding, status "
                                "FROM investigation_steps "
                                "WHERE investigation_id = :id "
                                "AND step_number > :last "
                                "AND status = 'completed' "
                                "ORDER BY step_number ASC"
                            ),
                            {"id": investigation_id, "last": last_step_sent},
                        ).fetchall()
                except Exception as exc:
                    yield _sse({"type": "error", "message": str(exc)})
                    break

                if not inv_row:
                    yield _sse({"type": "error", "message": "Investigation not found."})
                    break

                inv = dict(inv_row._mapping)
                status = inv["status"]

                # --- emit completed steps ---
                for step in new_steps:
                    s = dict(step._mapping)
                    yield _sse({
                        "type":         "step_completed",
                        "step":         s["step_number"],
                        "sub_question": s["sub_question"],
                        "finding":      s["finding"] or "",
                    })
                    last_step_sent = s["step_number"]

                # --- terminal states ---
                if status == "completed":
                    # Parse stored JSON fields safely
                    def _load(field):
                        try:
                            return json.loads(inv.get(field) or "[]")
                        except Exception:
                            return []

                    yield _sse({
                        "type":            "completed",
                        "headline":        inv.get("headline") or "",
                        "key_findings":    _load("key_findings"),
                        "recommendations": _load("recommendations"),
                        "confidence":      inv.get("confidence", "medium"),
                        "step_count":      inv.get("step_count", 0),
                    })
                    break

                if status in ("failed", "cancelled"):
                    yield _sse({
                        "type":    status,
                        "message": inv.get("error_message") or "",
                    })
                    break

                # --- heartbeat so the client knows we're alive ---
                yield _sse({
                    "type":       "progress",
                    "status":     status,
                    "step_count": inv.get("step_count", 0),
                    "elapsed_s":  round(elapsed, 1),
                })

                # Safety valve — don't stream forever
                if elapsed > MAX_WAIT_S:
                    yield _sse({"type": "timeout", "message": "Stream timeout — poll /status instead."})
                    break

                await asyncio.sleep(POLL_INTERVAL)

        except asyncio.CancelledError:
            pass  # client disconnected — clean shutdown

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",   # nginx: disable proxy buffering
            "Connection":       "keep-alive",
        },
    )


@router.get("/investigations/{investigation_id}/status")
async def get_investigation_status(
    investigation_id: str,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Lightweight status poll — returns status, step_count, headline."""
    from investigation_orchestrator import InvestigationOrchestrator
    from models import get_db
    from sqlalchemy import text as sa_text

    try:
        with get_db() as db:
            row = db.execute(
                sa_text(
                    "SELECT id, org_id, status, headline, confidence, step_count, "
                    "error_message, created_at, completed_at "
                    "FROM investigations WHERE id = :id AND org_id = :oid"
                ),
                {"id": investigation_id, "oid": org.id},
            ).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not row:
        raise HTTPException(status_code=404, detail="Investigation not found.")

    d = dict(row._mapping)
    for f in ("created_at", "completed_at"):
        if d.get(f) and not isinstance(d[f], str):
            d[f] = d[f].isoformat()
    return d


@router.get("/investigations/{investigation_id}")
async def get_investigation(
    investigation_id: str,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Full investigation including all steps and synthesis."""
    from investigation_orchestrator import InvestigationOrchestrator

    inv = InvestigationOrchestrator.get_investigation(investigation_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.get("org_id") != org.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    # Coerce datetimes
    for f in ("created_at", "started_at", "completed_at"):
        if inv.get(f) and not isinstance(inv[f], str):
            inv[f] = inv[f].isoformat()
    for step in inv.get("steps", []):
        for f in ("created_at", "completed_at"):
            if step.get(f) and not isinstance(step[f], str):
                step[f] = step[f].isoformat()

    return inv


@router.delete("/investigations/{investigation_id}", status_code=200)
async def delete_investigation(
    investigation_id: str,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Delete an investigation and its steps."""
    from models import get_db
    from sqlalchemy import text as sa_text

    try:
        with get_db() as db:
            row = db.execute(
                sa_text("SELECT org_id, status FROM investigations WHERE id = :id"),
                {"id": investigation_id},
            ).fetchone()

            if not row:
                raise HTTPException(status_code=404, detail="Investigation not found.")
            if row[0] != org.id:
                raise HTTPException(status_code=403, detail="Access denied.")
            if row[1] == "running":
                # Mark cancelled — the background thread will persist its final state
                db.execute(
                    sa_text("UPDATE investigations SET status = 'cancelled' WHERE id = :id"),
                    {"id": investigation_id},
                )
            else:
                db.execute(
                    sa_text("DELETE FROM investigation_steps WHERE investigation_id = :id"),
                    {"id": investigation_id},
                )
                db.execute(
                    sa_text("DELETE FROM investigations WHERE id = :id"),
                    {"id": investigation_id},
                )
            db.commit()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return {"status": "ok", "message": "Investigation deleted."}


@router.post("/investigations/{investigation_id}/retry", status_code=202)
async def retry_investigation(
    investigation_id: str,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Re-run a failed or cancelled investigation."""
    from models import get_db
    from sqlalchemy import text as sa_text
    from investigation_orchestrator import InvestigationOrchestrator

    try:
        with get_db() as db:
            row = db.execute(
                sa_text("SELECT org_id, question, status FROM investigations WHERE id = :id"),
                {"id": investigation_id},
            ).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not row:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if row[0] != org.id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if row[2] == "running":
        raise HTTPException(status_code=409, detail="Investigation is already running.")

    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")

    schema_summary = get_cached_schema_summary(conn_str)
    question = row[1]

    # Reset the existing row
    try:
        with get_db() as db:
            db.execute(
                sa_text(
                    "UPDATE investigations SET status='pending', error_message=NULL, "
                    "summary=NULL, headline=NULL, key_findings=NULL, "
                    "contributing_factors=NULL, business_impact=NULL, "
                    "recommendations=NULL, step_count=0, started_at=NULL, completed_at=NULL "
                    "WHERE id = :id"
                ),
                {"id": investigation_id},
            )
            db.execute(
                sa_text("DELETE FROM investigation_steps WHERE investigation_id = :id"),
                {"id": investigation_id},
            )
            db.commit()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    InvestigationOrchestrator.run_in_background(
        org_id=org.id,
        user_id=user.get("id"),
        conn_str=conn_str,
        question=question,
        schema_summary=schema_summary,
        investigation_id=investigation_id,
    )

    return {
        "investigation_id": investigation_id,
        "status": "running",
        "message": "Investigation restarted.",
    }
