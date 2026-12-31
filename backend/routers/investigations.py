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
import secrets
import threading
import time
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from auth import get_current_user
from dependencies import get_current_org, get_org_connection_string, get_cached_schema_summary
from friendly_errors import humanize  # plain-language errors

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

def _guard_owner(org, user, owner_id) -> None:
    """Users under data-permission rules may only open investigations they started themselves.

    Other people's (and system-started) investigations were produced with wider access
    and could contain figures this user is not allowed to see.
    """
    import knowledge as kb
    if kb.user_has_data_rules(org, user) and (owner_id is None or owner_id != user.get("id")):
        raise HTTPException(status_code=403, detail="This investigation was run by someone else. "
                                                    "Your data-access rules only allow you to open your own.")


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
            org_id=_org_id(org),
            user_id=user.get("id"),
            conn_str=conn_str,
            question=request.question.strip(),
            schema_summary=schema_summary,
            user_role=user.get("role"),
        )
        return {
            "investigation_id": inv_id,
            "status": "queued",
            "message": f"Investigation queued. Poll /investigations/{inv_id}/status for progress.",
        }
    else:
        # Synchronous — blocks until complete (useful for testing or simple clients)
        orc = InvestigationOrchestrator(
            org_id=_org_id(org),
            user_id=user.get("id"),
            conn_str=conn_str,
            schema_summary=schema_summary,
            user_role=user.get("role"),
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
    rows = InvestigationOrchestrator.list_investigations(org_id=_org_id(org), limit=min(limit, 100))
    import knowledge as _kb
    if _kb.user_has_data_rules(org, user):
        rows = [r for r in rows if r.get("user_id") == user.get("id")]

    # Coerce datetimes to strings
    for r in rows:
        for f in ("created_at", "completed_at"):
            if r.get(f) and not isinstance(r[f], str):
                r[f] = r[f].isoformat()
    return {"investigations": rows, "total": len(rows)}


# ── SSE stream tickets ───────────────────────────────────────────────────────
# EventSource cannot send Authorization / X-API-KEY headers, and putting the
# real JWT or API key in the URL leaks it into logs.  Instead the client asks
# (authenticated) for a short-lived, single-use ticket bound to one
# investigation, and opens the stream with ?ticket=.  In-process store: fine
# for a single worker; use a shared store if running multiple workers.
_STREAM_TICKET_TTL_S = 60
_stream_tickets: dict = {}
_stream_tickets_lock = threading.Lock()


def _org_id(org) -> int:
    return org["id"] if isinstance(org, dict) else org.id


def _issue_stream_ticket(investigation_id: str, org_id: int) -> str:
    now = time.monotonic()
    with _stream_tickets_lock:
        for k in [k for k, v in _stream_tickets.items() if v["exp"] <= now]:
            del _stream_tickets[k]
        ticket = secrets.token_urlsafe(24)
        _stream_tickets[ticket] = {
            "inv": investigation_id, "org": org_id, "exp": now + _STREAM_TICKET_TTL_S,
        }
    return ticket


def _redeem_stream_ticket(ticket: Optional[str], investigation_id: str) -> int:
    """Consume a ticket (single use). Returns the org_id or raises 401."""
    if not ticket:
        raise HTTPException(status_code=401, detail="Stream ticket required.")
    with _stream_tickets_lock:
        entry = _stream_tickets.pop(ticket, None)
    if (not entry or entry["exp"] <= time.monotonic()
            or entry["inv"] != investigation_id):
        raise HTTPException(status_code=401, detail="Invalid or expired stream ticket.")
    return entry["org"]


class ScheduleRequest(BaseModel):
    question: str
    frequency: str = "weekly"        # daily | weekly | monthly


@router.get("/investigations/suggestions")
async def investigation_suggestions(org=Depends(get_current_org), user=Depends(get_current_user)):
    """Starter questions derived from the connected data."""
    conn_str = get_org_connection_string(org)
    if not conn_str:
        return {"questions": []}
    from investigation_helpers import starter_questions
    qs = await asyncio.to_thread(starter_questions, conn_str)
    return {"questions": qs}


@router.get("/investigations/schedules")
async def list_schedules(org=Depends(get_current_org), user=Depends(get_current_user)):
    from investigation_orchestrator import _ensure_schema
    from models import get_db
    from sqlalchemy import text
    _ensure_schema()
    with get_db() as db:
        rows = db.execute(text(
            "SELECT id, question, frequency, next_run, enabled FROM investigation_schedules "
            "WHERE org_id = :o ORDER BY id DESC"), {"o": _org_id(org)}).fetchall()
    return [{**dict(r._mapping), "next_run": str(r._mapping["next_run"])} for r in rows]


@router.post("/investigations/schedules", status_code=201)
async def create_schedule(req: ScheduleRequest, org=Depends(get_current_org), user=Depends(get_current_user)):
    freq = req.frequency.lower()
    if freq not in ("daily", "weekly", "monthly"):
        raise HTTPException(status_code=422, detail="frequency must be daily, weekly or monthly.")
    if not req.question.strip():
        raise HTTPException(status_code=422, detail="question is required.")
    from investigation_orchestrator import _ensure_schema, next_run_after, _now
    from models import get_db
    from sqlalchemy import text
    _ensure_schema()
    with get_db() as db:
        db.execute(text(
            "INSERT INTO investigation_schedules (org_id, user_id, question, frequency, next_run, enabled, created_at) "
            "VALUES (:o, :u, :q, :f, :n, 1, :c)"),
            {"o": _org_id(org), "u": user.get("id"), "q": req.question.strip(), "f": freq,
             "n": next_run_after(freq), "c": _now()})
        db.commit()
    return {"ok": True, "frequency": freq}


@router.delete("/investigations/schedules/{schedule_id}")
async def delete_schedule(schedule_id: int, org=Depends(get_current_org), user=Depends(get_current_user)):
    from models import get_db
    from sqlalchemy import text
    with get_db() as db:
        db.execute(text("DELETE FROM investigation_schedules WHERE id = :i AND org_id = :o"),
                   {"i": schedule_id, "o": _org_id(org)})
        db.commit()
    return {"ok": True}


def _load_owned(investigation_id: str, org, user) -> dict:
    from investigation_orchestrator import InvestigationOrchestrator
    inv = InvestigationOrchestrator.get_investigation(investigation_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.get("org_id") != _org_id(org):
        raise HTTPException(status_code=403, detail="Access denied.")
    _guard_owner(org, user, inv.get("user_id"))
    return inv


@router.get("/investigations/{investigation_id}/export")
async def export_investigation(investigation_id: str, format: str = "pdf",
                               org=Depends(get_current_org), user=Depends(get_current_user)):
    """Download the report as PDF (default) or Markdown."""
    from fastapi.responses import Response
    import investigation_helpers as h
    inv = _load_owned(investigation_id, org, user)
    if inv.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Only completed investigations can be exported.")
    if format == "md":
        return Response(h.to_markdown(inv), media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="vela-investigation-{investigation_id[:8]}.md"'})
    if format != "pdf":
        raise HTTPException(status_code=422, detail="format must be pdf or md.")
    data = await asyncio.to_thread(h.to_pdf, inv)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="vela-investigation-{investigation_id[:8]}.pdf"'})


@router.post("/investigations/{investigation_id}/share")
async def share_investigation(investigation_id: str, org=Depends(get_current_org), user=Depends(get_current_user)):
    """Create (or return) a read-only public link to the report. No SQL or raw rows are exposed."""
    from models import get_db
    from sqlalchemy import text
    inv = _load_owned(investigation_id, org, user)
    if inv.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Only completed investigations can be shared.")
    with get_db() as db:
        tok = db.execute(text("SELECT share_token FROM investigations WHERE id = :i"), {"i": investigation_id}).scalar()
        if not tok:
            tok = secrets.token_urlsafe(24)
            db.execute(text("UPDATE investigations SET share_token = :t WHERE id = :i"), {"t": tok, "i": investigation_id})
            db.commit()
    return {"path": f"/public/investigations/{tok}"}


@router.delete("/investigations/{investigation_id}/share")
async def unshare_investigation(investigation_id: str, org=Depends(get_current_org), user=Depends(get_current_user)):
    from models import get_db
    from sqlalchemy import text
    _load_owned(investigation_id, org, user)
    with get_db() as db:
        db.execute(text("UPDATE investigations SET share_token = NULL WHERE id = :i"), {"i": investigation_id})
        db.commit()
    return {"ok": True}


@router.get("/public/investigations/{token}")
async def public_investigation(token: str):
    """Read-only shared report (HTML). Unauthenticated by design; the token is the secret."""
    from fastapi.responses import HTMLResponse
    from models import get_db
    from sqlalchemy import text
    from investigation_orchestrator import InvestigationOrchestrator
    import investigation_helpers as h
    if not token or len(token) < 20:
        raise HTTPException(status_code=404, detail="Not found.")
    with get_db() as db:
        inv_id = db.execute(text("SELECT id FROM investigations WHERE share_token = :t"), {"t": token}).scalar()
    inv = InvestigationOrchestrator.get_investigation(inv_id) if inv_id else None
    if not inv or inv.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Not found.")
    for st in inv.get("steps", []):          # keep SQL and rows private
        st.pop("sql_query", None); st.pop("result_rows", None); st.pop("result_summary", None)
    return HTMLResponse(h.to_html(inv), headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@router.post("/investigations/{investigation_id}/stream-ticket")
async def create_stream_ticket(
    investigation_id: str,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Issue a single-use, 60s ticket for opening the SSE stream."""
    from models import get_db
    from sqlalchemy import text as sa_text
    with get_db() as db:
        row = db.execute(
            sa_text("SELECT id, user_id FROM investigations WHERE id = :id AND org_id = :oid"),
            {"id": investigation_id, "oid": _org_id(org)},
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    _guard_owner(org, user, row[1])
    return {"ticket": _issue_stream_ticket(investigation_id, _org_id(org)),
            "expires_in": _STREAM_TICKET_TTL_S}


@router.get("/investigations/{investigation_id}/stream")
async def stream_investigation(
    investigation_id: str,
    ticket: Optional[str] = None,
):
    """
    Server-Sent Events stream for live investigation progress.

    Authenticated by a single-use ``ticket`` from POST .../stream-ticket.
    Emits JSON events (step_completed, progress, completed, failed) and
    closes on a terminal state.
    """
    from models import get_db
    from sqlalchemy import text as sa_text

    org_id = _redeem_stream_ticket(ticket, investigation_id)

    # Verify the investigation exists and belongs to this org
    try:
        with get_db() as db:
            row = db.execute(
                sa_text(
                    "SELECT id, org_id, status FROM investigations "
                    "WHERE id = :id AND org_id = :oid"
                ),
                {"id": investigation_id, "oid": org_id},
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
                    yield _sse({"type": "error", "message": humanize(exc)})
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
                    "SELECT id, org_id, user_id, status, headline, confidence, step_count, "
                    "error_message, created_at, completed_at "
                    "FROM investigations WHERE id = :id AND org_id = :oid"
                ),
                {"id": investigation_id, "oid": _org_id(org)},
            ).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not row:
        raise HTTPException(status_code=404, detail="Investigation not found.")

    d = dict(row._mapping)
    _guard_owner(org, user, d.get("user_id"))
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
    if inv.get("org_id") != _org_id(org):
        raise HTTPException(status_code=403, detail="Access denied.")
    _guard_owner(org, user, inv.get("user_id"))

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
                sa_text("SELECT org_id, status, user_id FROM investigations WHERE id = :id"),
                {"id": investigation_id},
            ).fetchone()

            if not row:
                raise HTTPException(status_code=404, detail="Investigation not found.")
            if row[0] != _org_id(org):
                raise HTTPException(status_code=403, detail="Access denied.")
            _guard_owner(org, user, row[2])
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
                sa_text("SELECT org_id, question, status, user_id FROM investigations WHERE id = :id"),
                {"id": investigation_id},
            ).fetchone()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not row:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if row[0] != _org_id(org):
        raise HTTPException(status_code=403, detail="Access denied.")
    _guard_owner(org, user, row[3])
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
        org_id=_org_id(org),
        user_id=user.get("id"),
        conn_str=conn_str,
        question=question,
        schema_summary=schema_summary,
        investigation_id=investigation_id,
        user_role=user.get("role"),
    )

    return {
        "investigation_id": investigation_id,
        "status": "queued",
        "message": "Investigation restarted.",
    }
