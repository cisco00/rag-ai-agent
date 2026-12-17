"""
routers/recommendations.py — REST API for the Recommendations Engine.

Endpoints
---------
GET    /recommendations                   List (filterable by status/priority/source)
POST   /recommendations                   Create a manual recommendation
GET    /recommendations/{id}              Get one
PATCH  /recommendations/{id}              Edit action/rationale/priority
PATCH  /recommendations/{id}/status       Transition status
PATCH  /recommendations/{id}/assign       Assign to a user
DELETE /recommendations/{id}              Delete
POST   /recommendations/from-investigation  Bulk import from an investigation
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from auth import get_current_user
from dependencies import get_current_org

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────

class CreateRecommendationRequest(BaseModel):
    action: str
    rationale: str = ""
    priority: str = "medium"
    business_impact: str = ""


class UpdateRecommendationRequest(BaseModel):
    action: Optional[str] = None
    rationale: Optional[str] = None
    priority: Optional[str] = None
    business_impact: Optional[str] = None


class StatusUpdateRequest(BaseModel):
    status: str
    dismissed_reason: Optional[str] = None
    outcome_notes: Optional[str] = None


class AssignRequest(BaseModel):
    assigned_to: int


class FromInvestigationRequest(BaseModel):
    investigation_id: str


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/recommendations")
async def list_recommendations(
    status: Optional[str] = None,
    priority: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    return await run_in_threadpool(
        eng.list_recommendations,
        status=status,
        priority=priority,
        source=source,
        limit=min(limit, 200),
        offset=offset,
    )


@router.post("/recommendations", status_code=201)
async def create_recommendation(
    request: CreateRecommendationRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    return await run_in_threadpool(
        eng.create,
        action=request.action,
        rationale=request.rationale,
        priority=request.priority,
        source="manual",
        business_impact=request.business_impact,
    )


@router.post("/recommendations/from-investigation", status_code=201)
async def import_from_investigation(
    request: FromInvestigationRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Import recommendations surfaced by an investigation.
    Reads the recommendations JSON from the investigation record.
    """
    from investigation_orchestrator import InvestigationOrchestrator
    from recommendations_engine import RecommendationsEngine

    inv = await run_in_threadpool(InvestigationOrchestrator.get_investigation, request.investigation_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    if inv.get("org_id") != org.id:
        raise HTTPException(status_code=403, detail="Access denied.")
    import knowledge as _kb
    if _kb.user_has_data_rules(org, user) and inv.get("user_id") != user.get("id"):
        raise HTTPException(status_code=403, detail="This investigation was run by someone else.")

    recs = inv.get("recommendations") or []
    if not recs:
        return {"created": 0, "recommendations": []}

    eng = RecommendationsEngine(org_id=org.id)
    created = await run_in_threadpool(
        eng.create_from_investigation,
        investigation_id=request.investigation_id,
        recommendations=recs,
    )
    return {"created": len(created), "recommendations": created}


@router.get("/recommendations/{recommendation_id}")
async def get_recommendation(
    recommendation_id: int,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    rec = await run_in_threadpool(eng.get, recommendation_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Recommendation not found.")
    if rec.get("org_id") != org.id:
        raise HTTPException(status_code=403, detail="Access denied.")
    return rec


@router.patch("/recommendations/{recommendation_id}")
async def update_recommendation(
    recommendation_id: int,
    request: UpdateRecommendationRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    try:
        return await run_in_threadpool(
            eng.update,
            rec_id=recommendation_id,
            action=request.action,
            rationale=request.rationale,
            priority=request.priority,
            business_impact=request.business_impact,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied.")


@router.patch("/recommendations/{recommendation_id}/status")
async def update_recommendation_status(
    recommendation_id: int,
    request: StatusUpdateRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    try:
        return await run_in_threadpool(
            eng.update_status,
            rec_id=recommendation_id,
            status=request.status,
            user_id=user.get("id"),
            dismissed_reason=request.dismissed_reason,
            outcome_notes=request.outcome_notes,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied.")


@router.patch("/recommendations/{recommendation_id}/assign")
async def assign_recommendation(
    recommendation_id: int,
    request: AssignRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    try:
        return await run_in_threadpool(
            eng.assign,
            rec_id=recommendation_id,
            assigned_to=request.assigned_to,
            assigned_by=user.get("id"),
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied.")


@router.delete("/recommendations/{recommendation_id}", status_code=200)
async def delete_recommendation(
    recommendation_id: int,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=org.id)
    try:
        deleted = await run_in_threadpool(eng.delete, recommendation_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Recommendation not found.")
        return {"status": "ok", "message": "Recommendation deleted."}
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied.")
