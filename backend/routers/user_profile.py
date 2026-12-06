"""
routers/user_profile.py — REST API for Layer-3 User Profile management.

Endpoints
---------
GET  /user-profile          → Return current user's profile + learned patterns
PATCH /user-profile         → Update explicit settings (role, format, focus area)
DELETE /user-profile/patterns → Reset learned patterns for the current user
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import get_current_user
from dependencies import get_current_org
from user_profile_manager import UserProfileManager

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────

class UserProfileResponse(BaseModel):
    user_id: int
    org_id: int
    role: Optional[str] = None
    preferred_output_format: str = "table"
    active_focus_area: Optional[str] = None
    query_count: int = 0
    last_query_at: Optional[str] = None
    frequent_tables: list = []
    frequent_metrics: list = []
    preferred_visualisations: list = []


class UserProfileUpdateRequest(BaseModel):
    role: Optional[str] = None
    preferred_output_format: Optional[str] = None
    active_focus_area: Optional[str] = None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/user-profile", response_model=UserProfileResponse)
async def get_user_profile(
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Return the current user's Layer-3 profile, including learned patterns.
    """
    try:
        upm = UserProfileManager(user_id=user["id"], org_id=org.id)
        profile = upm.get_profile()
        # Coerce last_query_at to string for JSON serialisation
        if profile.get("last_query_at") and not isinstance(profile["last_query_at"], str):
            profile["last_query_at"] = profile["last_query_at"].isoformat()
        return profile
    except Exception as exc:
        logger.error("get_user_profile error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to load user profile")


@router.patch("/user-profile", response_model=UserProfileResponse)
async def update_user_profile(
    payload: UserProfileUpdateRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Update explicit profile settings (role, preferred output format, focus area).
    Learned patterns are not affected.
    """
    try:
        upm = UserProfileManager(user_id=user["id"], org_id=org.id)
        profile = upm.update_profile(
            role=payload.role,
            preferred_output_format=payload.preferred_output_format,
            active_focus_area=payload.active_focus_area,
        )
        if profile.get("last_query_at") and not isinstance(profile["last_query_at"], str):
            profile["last_query_at"] = profile["last_query_at"].isoformat()
        return profile
    except Exception as exc:
        logger.error("update_user_profile error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to update user profile")


@router.delete("/user-profile/patterns", status_code=200)
async def reset_user_patterns(
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Clear all learned query patterns for the current user (keeps explicit settings).
    Useful for a fresh start or after a role change.
    """
    try:
        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            db.execute(
                sa_text(
                    "DELETE FROM user_query_patterns WHERE user_id = :uid AND org_id = :oid"
                ),
                {"uid": user["id"], "oid": org.id},
            )
            db.commit()
        return {"status": "ok", "message": "Learned patterns cleared."}
    except Exception as exc:
        logger.error("reset_user_patterns error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to reset patterns")
