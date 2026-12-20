"""
user_profile_manager.py — Layer 3 of Vela's three-layer context architecture.

Tracks per-user behaviour (role, query patterns, preferred output format,
active focus area) and injects a personalised context block into the LLM
prompt, so each user's answers improve over time without manual configuration.

Layer 1 — Business Profile  → OrgContextManager
Layer 2 — Schema + RAG      → AnalyticsAgent (built-in)
Layer 3 — User Profile      → UserProfileManager  ← this file
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Column, DateTime, Integer, String, Text, UniqueConstraint,
    text as sa_text,
)
from sqlalchemy.exc import IntegrityError

logger = logging.getLogger(__name__)

try:
    from database_utils import get_db
except ImportError:
    from models import get_db  # type: ignore

# ---------------------------------------------------------------------------
# Schema bootstrap — creates tables if they don't exist yet
# ---------------------------------------------------------------------------
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS user_profiles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL UNIQUE,
    org_id      INTEGER NOT NULL,
    role        TEXT,
    preferred_output_format TEXT DEFAULT 'table',
    active_focus_area       TEXT,
    query_count INTEGER DEFAULT 0,
    last_query_at  DATETIME,
    created_at     DATETIME NOT NULL,
    updated_at     DATETIME NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_user_profiles_org_id ON user_profiles (org_id);

CREATE TABLE IF NOT EXISTS user_query_patterns (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    org_id       INTEGER NOT NULL,
    pattern_type TEXT NOT NULL,
    pattern_key  TEXT NOT NULL,
    count        INTEGER DEFAULT 1,
    last_seen    DATETIME NOT NULL,
    UNIQUE(user_id, pattern_type, pattern_key)
);

CREATE INDEX IF NOT EXISTS ix_uqp_user_id ON user_query_patterns (user_id);
"""

_schema_initialized = False


def _ensure_schema() -> None:
    global _schema_initialized
    if _schema_initialized:
        return
    try:
        with get_db() as db:
            for stmt in _SCHEMA_SQL.strip().split(";"):
                stmt = stmt.strip()
                if stmt:
                    db.execute(sa_text(stmt))
            db.commit()
        _schema_initialized = True
        logger.info("UserProfile schema ensured.")
    except Exception as exc:
        logger.warning("UserProfile schema bootstrap failed (non-fatal): %s", exc)


# ---------------------------------------------------------------------------
# Lightweight row helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _get_profile_row(db, user_id: int) -> Optional[dict]:
    row = db.execute(
        sa_text("SELECT * FROM user_profiles WHERE user_id = :uid"),
        {"uid": user_id},
    ).fetchone()
    return dict(row._mapping) if row else None


def _create_profile_row(db, user_id: int, org_id: int) -> dict:
    now = _now()
    db.execute(
        sa_text(
            "INSERT INTO user_profiles "
            "(user_id, org_id, query_count, created_at, updated_at) "
            "VALUES (:uid, :oid, 0, :now, :now) ON CONFLICT DO NOTHING"
        ),
        {"uid": user_id, "oid": org_id, "now": now},
    )
    db.commit()
    return _get_profile_row(db, user_id) or {
        "user_id": user_id, "org_id": org_id, "query_count": 0
    }


def _get_or_create_profile(db, user_id: int, org_id: int) -> dict:
    row = _get_profile_row(db, user_id)
    if row is None:
        row = _create_profile_row(db, user_id, org_id)
    return row


def _top_patterns(db, user_id: int, pattern_type: str, limit: int = 5) -> list[str]:
    rows = db.execute(
        sa_text(
            "SELECT pattern_key FROM user_query_patterns "
            "WHERE user_id = :uid AND pattern_type = :pt "
            "ORDER BY count DESC LIMIT :lim"
        ),
        {"uid": user_id, "pt": pattern_type, "lim": limit},
    ).fetchall()
    return [r[0] for r in rows]


def _bump_pattern(db, user_id: int, org_id: int, pattern_type: str, key: str) -> None:
    if not key:
        return
    now = _now()
    db.execute(
        sa_text(
            "INSERT INTO user_query_patterns (user_id, org_id, pattern_type, pattern_key, count, last_seen) "
            "VALUES (:uid, :oid, :pt, :key, 1, :now) "
            "ON CONFLICT(user_id, pattern_type, pattern_key) DO UPDATE SET "
            "count = count + 1, last_seen = :now"
        ),
        {"uid": user_id, "oid": org_id, "pt": pattern_type, "key": key, "now": now},
    )


# ---------------------------------------------------------------------------
# Heuristic extractors
# ---------------------------------------------------------------------------

_VIZ_KEYWORDS = {
    "bar": "bar chart", "line": "line chart", "pie": "pie chart",
    "scatter": "scatter plot", "table": "table", "metric": "metric card",
    "trend": "line chart", "breakdown": "bar chart",
}


def _extract_viz_preference(sql: str, visualization: Optional[dict]) -> Optional[str]:
    """Infer preferred viz type from the agent's chosen visualization."""
    if visualization and isinstance(visualization, dict):
        vtype = visualization.get("type") or visualization.get("chartType")
        if vtype:
            return str(vtype).lower()
    if sql:
        sql_lower = sql.lower()
        for kw, label in _VIZ_KEYWORDS.items():
            if kw in sql_lower:
                return label
    return None


def _extract_tables(sql: str) -> list[str]:
    """Very simple FROM/JOIN table extractor for pattern tracking."""
    import re
    if not sql:
        return []
    # Match FROM <table> and JOIN <table>
    matches = re.findall(r'(?:FROM|JOIN)\s+"?(\w+)"?', sql, re.IGNORECASE)
    return list(set(matches))


def _extract_metrics(query_text: str) -> list[str]:
    """Extract business-metric nouns from the natural-language query."""
    import re
    # Simple heuristic: look for things like "total X", "average X", "X by Y"
    hits = re.findall(r'\b(?:total|sum|avg|average|count|revenue|sales|profit|cost|churn|conversion|retention|margin)\b\s*(\w*)', query_text, re.IGNORECASE)
    return [h.strip().lower() for h in hits if h.strip()]


# ---------------------------------------------------------------------------
# Public class
# ---------------------------------------------------------------------------

class UserProfileManager:
    """
    Manages a single user's Layer-3 profile: role, query history patterns,
    preferred output format, and active focus area.

    Typical usage
    -------------
    At query time (builds the personalised prompt block):
        upm = UserProfileManager(user_id=42, org_id=7)
        enriched = upm.inject_into_prompt(existing_prompt)

    After a successful query (learns from behaviour):
        upm.record_query(query="show monthly revenue", sql=sql, visualization=viz)
    """

    def __init__(self, user_id: int, org_id: int) -> None:
        self.user_id = user_id
        self.org_id = org_id
        _ensure_schema()

    # ------------------------------------------------------------------
    # Prompt injection
    # ------------------------------------------------------------------

    def get_context_for_prompt(self) -> str:
        """Return the Layer-3 context block (empty string if no data yet)."""
        try:
            with get_db() as db:
                profile = _get_profile_row(db, self.user_id)
                if not profile:
                    return ""

                lines: list[str] = []

                if profile.get("role"):
                    lines.append(f"User Role: {profile['role']}")

                if profile.get("active_focus_area"):
                    lines.append(f"Current Focus Area: {profile['active_focus_area']}")

                preferred_fmt = profile.get("preferred_output_format") or "table"
                lines.append(f"Preferred Output Format: {preferred_fmt}")

                # Frequent tables
                freq_tables = _top_patterns(db, self.user_id, "table", limit=5)
                if freq_tables:
                    lines.append(f"Frequently Queried Tables: {', '.join(freq_tables)}")

                # Frequent metrics
                freq_metrics = _top_patterns(db, self.user_id, "metric", limit=5)
                if freq_metrics:
                    lines.append(f"Common Metrics of Interest: {', '.join(freq_metrics)}")

                # Preferred viz
                freq_viz = _top_patterns(db, self.user_id, "viz_type", limit=1)
                if freq_viz:
                    lines.append(f"Preferred Visualisation: {freq_viz[0]}")

                qcount = profile.get("query_count", 0)
                if qcount:
                    lines.append(f"Previous Query Count: {qcount}")

                if not lines:
                    return ""

                return (
                    "━━━ USER PROFILE CONTEXT ━━━\n"
                    + "\n".join(lines)
                    + "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                )
        except Exception as exc:
            logger.warning("UserProfileManager.get_context_for_prompt failed: %s", exc)
            return ""

    def inject_into_prompt(self, base_prompt: str) -> str:
        """Append Layer-3 context to base_prompt, returns enriched prompt."""
        ctx = self.get_context_for_prompt()
        if not ctx:
            return base_prompt
        return base_prompt + "\n\n" + ctx

    # ------------------------------------------------------------------
    # Feedback loop — called after every successful query
    # ------------------------------------------------------------------

    def record_query(
        self,
        query: str,
        sql: str = "",
        visualization: Optional[dict] = None,
        response: str = "",
    ) -> None:
        """
        Learn from a completed query. Updates pattern counts and query_count.
        Fire-and-forget — exceptions are logged, never raised.
        """
        try:
            with get_db() as db:
                _get_or_create_profile(db, self.user_id, self.org_id)
                now = _now()

                # Bump query count + last_query_at
                db.execute(
                    sa_text(
                        "UPDATE user_profiles SET "
                        "query_count = query_count + 1, "
                        "last_query_at = :now, updated_at = :now "
                        "WHERE user_id = :uid"
                    ),
                    {"now": now, "uid": self.user_id},
                )

                # Learn from tables touched
                for tbl in _extract_tables(sql):
                    _bump_pattern(db, self.user_id, self.org_id, "table", tbl)

                # Learn from metrics mentioned
                for metric in _extract_metrics(query):
                    _bump_pattern(db, self.user_id, self.org_id, "metric", metric)

                # Learn viz preference
                viz_pref = _extract_viz_preference(sql, visualization)
                if viz_pref:
                    _bump_pattern(db, self.user_id, self.org_id, "viz_type", viz_pref)

                db.commit()
        except Exception as exc:
            logger.warning("UserProfileManager.record_query failed: %s", exc)

    def record_feedback(
        self,
        query: str,
        response: str,
        feedback_text: str,
        vote: str = "",
    ) -> None:
        """
        React to explicit user feedback (thumbs up/down or correction text).
        Currently bumps metric learning; future: fine-tune focus area.
        """
        try:
            with get_db() as db:
                _get_or_create_profile(db, self.user_id, self.org_id)
                for metric in _extract_metrics(query):
                    _bump_pattern(db, self.user_id, self.org_id, "metric", metric)
                db.commit()
        except Exception as exc:
            logger.warning("UserProfileManager.record_feedback failed: %s", exc)

    # ------------------------------------------------------------------
    # Profile read / update (for the user profile API)
    # ------------------------------------------------------------------

    def get_profile(self) -> dict:
        """Return the full profile dict for the /user-profile API endpoint."""
        try:
            with get_db() as db:
                profile = _get_or_create_profile(db, self.user_id, self.org_id)
                freq_tables = _top_patterns(db, self.user_id, "table", limit=10)
                freq_metrics = _top_patterns(db, self.user_id, "metric", limit=10)
                freq_viz = _top_patterns(db, self.user_id, "viz_type", limit=3)
                return {
                    "user_id": self.user_id,
                    "org_id": self.org_id,
                    "role": profile.get("role"),
                    "preferred_output_format": profile.get("preferred_output_format", "table"),
                    "active_focus_area": profile.get("active_focus_area"),
                    "query_count": profile.get("query_count", 0),
                    "last_query_at": profile.get("last_query_at"),
                    "frequent_tables": freq_tables,
                    "frequent_metrics": freq_metrics,
                    "preferred_visualisations": freq_viz,
                    "created_at": profile.get("created_at"),
                    "updated_at": profile.get("updated_at"),
                }
        except Exception as exc:
            logger.warning("UserProfileManager.get_profile failed: %s", exc)
            return {"user_id": self.user_id, "org_id": self.org_id}

    def update_profile(
        self,
        role: Optional[str] = None,
        preferred_output_format: Optional[str] = None,
        active_focus_area: Optional[str] = None,
    ) -> dict:
        """
        Persist explicit profile updates from the user (settings panel).
        Returns the updated profile dict.
        """
        try:
            with get_db() as db:
                _get_or_create_profile(db, self.user_id, self.org_id)
                now = _now()
                updates: dict = {"updated_at": now, "uid": self.user_id}
                set_clauses: list[str] = ["updated_at = :updated_at"]

                if role is not None:
                    updates["role"] = role
                    set_clauses.append("role = :role")
                if preferred_output_format is not None:
                    updates["preferred_output_format"] = preferred_output_format
                    set_clauses.append("preferred_output_format = :preferred_output_format")
                if active_focus_area is not None:
                    updates["active_focus_area"] = active_focus_area
                    set_clauses.append("active_focus_area = :active_focus_area")

                if len(set_clauses) > 1:
                    db.execute(
                        sa_text(
                            f"UPDATE user_profiles SET {', '.join(set_clauses)} WHERE user_id = :uid"
                        ),
                        updates,
                    )
                    db.commit()
        except Exception as exc:
            logger.warning("UserProfileManager.update_profile failed: %s", exc)

        return self.get_profile()
