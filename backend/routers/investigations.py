"""
routers/investigations.py — REST API for autonomous business investigations.

Endpoints
---------
POST   /investigations              Trigger a new investigation (async background)
GET    /investigations              List investigations for the org
GET    /investigations/{id}         Full investigation + steps
GET    /investigations/{id}/status  Lightweight status poll
DELETE /investigations/{id}         Cancel / delete an investigation
POST   /investigations/{id}/retry   Re-run a failed investigation
"""

import logging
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
