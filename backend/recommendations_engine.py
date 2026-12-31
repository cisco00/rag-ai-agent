"""
recommendations_engine.py — First-class Recommendation management.

Recommendations are no longer a single text field inside an insight.
They are persistent objects with a full status lifecycle, priority,
assignment, and outcome tracking.

Status lifecycle
----------------
  new → accepted → in_progress → completed
      ↘ dismissed

Sources
-------
  - investigation  : surfaced by InvestigationOrchestrator synthesis
  - insight        : surfaced by InsightEngine anomaly detection
  - manual         : created directly by a user

Usage
-----
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id=7)
    eng.create_from_investigation(investigation_id="abc", recommendations=[...])
    eng.list_recommendations()
    eng.update_status(rec_id=1, status="accepted", user_id=42)
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Schema bootstrap
# ---------------------------------------------------------------------------

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS recommendations (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id           INTEGER NOT NULL,
    source           TEXT NOT NULL DEFAULT 'manual',
    source_id        TEXT,
    action           TEXT NOT NULL,
    rationale        TEXT,
    priority         TEXT DEFAULT 'medium',
    status           TEXT DEFAULT 'new',
    business_impact  TEXT,
    assigned_to      INTEGER,
    assigned_by      INTEGER,
    assigned_at      DATETIME,
    outcome_notes    TEXT,
    dismissed_reason TEXT,
    created_at       DATETIME NOT NULL,
    updated_at       DATETIME NOT NULL,
    completed_at     DATETIME
);

CREATE INDEX IF NOT EXISTS ix_rec_org_id  ON recommendations (org_id);
CREATE INDEX IF NOT EXISTS ix_rec_status  ON recommendations (org_id, status);
CREATE INDEX IF NOT EXISTS ix_rec_source  ON recommendations (source, source_id);
"""

_schema_initialized = False


def _ensure_schema() -> None:
    global _schema_initialized
    if _schema_initialized:
        return
    try:
        from models import get_db
        from sqlalchemy import text as sa_text
        from admin_sql import portable_ddl
        with get_db() as db:
            for stmt in portable_ddl(_SCHEMA_SQL).strip().split(";"):
                stmt = stmt.strip()
                if stmt:
                    db.execute(sa_text(stmt))
            db.commit()
        _schema_initialized = True
    except Exception as exc:
        logger.warning("Recommendations schema bootstrap failed: %s", exc)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


VALID_STATUSES = {"new", "accepted", "in_progress", "completed", "dismissed"}
VALID_PRIORITIES = {"high", "medium", "low"}


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class RecommendationsEngine:
    """
    Manages recommendations for one organisation.
    All methods are synchronous (called from FastAPI via run_in_threadpool
    or directly from background jobs).
    """

    def __init__(self, org_id: int) -> None:
        self.org_id = org_id
        _ensure_schema()

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------

    def create(
        self,
        action: str,
        rationale: str = "",
        priority: str = "medium",
        source: str = "manual",
        source_id: Optional[str] = None,
        business_impact: str = "",
    ) -> Dict:
        """Create a single recommendation. Returns the created record."""
        priority = priority if priority in VALID_PRIORITIES else "medium"
        now = _now()

        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            result = db.execute(sa_text("""
                INSERT INTO recommendations
                    (org_id, source, source_id, action, rationale, priority,
                     status, business_impact, created_at, updated_at)
                VALUES
                    (:org_id, :source, :source_id, :action, :rationale, :priority,
                     'new', :business_impact, :now, :now)
                RETURNING id
            """), {
                "org_id": self.org_id,
                "source": source,
                "source_id": source_id,
                "action": action,
                "rationale": rationale,
                "priority": priority,
                "business_impact": business_impact,
                "now": now,
            })
            rec_id = result.scalar()      # `lastrowid` does not exist on PostgreSQL
            db.commit()

        return self._get_by_id(rec_id) or {}

    def create_from_investigation(
        self,
        investigation_id: str,
        recommendations: List[Dict],
    ) -> List[Dict]:
        """
        Bulk-create recommendations surfaced by the investigation orchestrator.
        Each item: {"action": "...", "rationale": "...", "priority": "high|medium|low"}
        Skips duplicates already linked to this investigation.
        """
        # Check if we already imported from this investigation
        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            existing = db.execute(sa_text(
                "SELECT COUNT(*) FROM recommendations "
                "WHERE org_id = :oid AND source = 'investigation' AND source_id = :sid"
            ), {"oid": self.org_id, "sid": investigation_id}).scalar()

        if existing:
            logger.info("Recommendations already exist for investigation %s — skipping", investigation_id)
            return []

        created = []
        for rec in recommendations:
            if not rec.get("action"):
                continue
            created.append(self.create(
                action=rec["action"],
                rationale=rec.get("rationale", ""),
                priority=rec.get("priority", "medium"),
                source="investigation",
                source_id=investigation_id,
                business_impact=rec.get("business_impact", ""),
            ))

        logger.info("Created %d recommendations from investigation %s", len(created), investigation_id)
        return created

    def create_from_insight(
        self,
        insight_id: str,
        recommended_action: str,
        priority: str = "medium",
    ) -> Optional[Dict]:
        """Create a recommendation from an InsightEngine finding."""
        if not recommended_action:
            return None

        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            existing = db.execute(sa_text(
                "SELECT id FROM recommendations "
                "WHERE org_id = :oid AND source = 'insight' AND source_id = :sid"
            ), {"oid": self.org_id, "sid": insight_id}).fetchone()

        if existing:
            return None

        return self.create(
            action=recommended_action,
            priority=priority,
            source="insight",
            source_id=insight_id,
        )

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def list_recommendations(
        self,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        source: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict:
        """Return a paginated list of recommendations with total count."""
        from models import get_db
        from sqlalchemy import text as sa_text

        conditions = ["org_id = :org_id"]
        params: Dict[str, Any] = {"org_id": self.org_id, "limit": limit, "offset": offset}

        if status:
            conditions.append("status = :status")
            params["status"] = status
        if priority:
            conditions.append("priority = :priority")
            params["priority"] = priority
        if source:
            conditions.append("source = :source")
            params["source"] = source

        where = " AND ".join(conditions)

        with get_db() as db:
            total = db.execute(
                sa_text(f"SELECT COUNT(*) FROM recommendations WHERE {where}"),
                params,
            ).scalar() or 0

            rows = db.execute(
                sa_text(
                    f"SELECT * FROM recommendations WHERE {where} "
                    "ORDER BY CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, "
                    "created_at DESC LIMIT :limit OFFSET :offset"
                ),
                params,
            ).fetchall()

        items = [self._coerce(dict(r._mapping)) for r in rows]
        return {"recommendations": items, "total": total, "limit": limit, "offset": offset}

    def get(self, rec_id: int) -> Optional[Dict]:
        """Get a single recommendation by id."""
        return self._get_by_id(rec_id)

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------

    def update_status(
        self,
        rec_id: int,
        status: str,
        user_id: Optional[int] = None,
        dismissed_reason: Optional[str] = None,
        outcome_notes: Optional[str] = None,
    ) -> Dict:
        """Transition a recommendation to a new status."""
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{status}'. Must be one of {VALID_STATUSES}.")

        rec = self._get_by_id(rec_id)
        if not rec:
            raise LookupError(f"Recommendation {rec_id} not found.")
        if rec["org_id"] != self.org_id:
            raise PermissionError("Access denied.")

        now = _now()
        updates: Dict[str, Any] = {"status": status, "updated_at": now}

        if status == "dismissed" and dismissed_reason:
            updates["dismissed_reason"] = dismissed_reason
        if status == "completed":
            updates["completed_at"] = now
            if outcome_notes:
                updates["outcome_notes"] = outcome_notes

        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            sets = ", ".join(f"{k} = :{k}" for k in updates)
            updates["rec_id"] = rec_id
            db.execute(sa_text(f"UPDATE recommendations SET {sets} WHERE id = :rec_id"), updates)
            db.commit()

        return self._get_by_id(rec_id) or {}

    def assign(
        self,
        rec_id: int,
        assigned_to: int,
        assigned_by: Optional[int] = None,
    ) -> Dict:
        """Assign a recommendation to a user."""
        rec = self._get_by_id(rec_id)
        if not rec:
            raise LookupError(f"Recommendation {rec_id} not found.")
        if rec["org_id"] != self.org_id:
            raise PermissionError("Access denied.")

        now = _now()
        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            db.execute(sa_text(
                "UPDATE recommendations SET assigned_to=:at, assigned_by=:ab, "
                "assigned_at=:now, updated_at=:now, "
                "status=CASE WHEN status='new' THEN 'accepted' ELSE status END "
                "WHERE id=:id"
            ), {"at": assigned_to, "ab": assigned_by, "now": now, "id": rec_id})
            db.commit()

        return self._get_by_id(rec_id) or {}

    def update(
        self,
        rec_id: int,
        action: Optional[str] = None,
        rationale: Optional[str] = None,
        priority: Optional[str] = None,
        business_impact: Optional[str] = None,
    ) -> Dict:
        """Update editable fields of a recommendation."""
        rec = self._get_by_id(rec_id)
        if not rec:
            raise LookupError(f"Recommendation {rec_id} not found.")
        if rec["org_id"] != self.org_id:
            raise PermissionError("Access denied.")

        updates: Dict[str, Any] = {"updated_at": _now()}
        if action is not None:
            updates["action"] = action
        if rationale is not None:
            updates["rationale"] = rationale
        if priority and priority in VALID_PRIORITIES:
            updates["priority"] = priority
        if business_impact is not None:
            updates["business_impact"] = business_impact

        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            sets = ", ".join(f"{k} = :{k}" for k in updates)
            updates["rec_id"] = rec_id
            db.execute(sa_text(f"UPDATE recommendations SET {sets} WHERE id = :rec_id"), updates)
            db.commit()

        return self._get_by_id(rec_id) or {}

    def delete(self, rec_id: int) -> bool:
        rec = self._get_by_id(rec_id)
        if not rec:
            return False
        if rec["org_id"] != self.org_id:
            raise PermissionError("Access denied.")

        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            db.execute(sa_text("DELETE FROM recommendations WHERE id = :id"), {"id": rec_id})
            db.commit()
        return True

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _get_by_id(self, rec_id: int) -> Optional[Dict]:
        from models import get_db
        from sqlalchemy import text as sa_text
        try:
            with get_db() as db:
                row = db.execute(
                    sa_text("SELECT * FROM recommendations WHERE id = :id"),
                    {"id": rec_id},
                ).fetchone()
                return self._coerce(dict(row._mapping)) if row else None
        except Exception as exc:
            logger.error("_get_by_id(%s) failed: %s", rec_id, exc)
            return None

    @staticmethod
    def _coerce(d: Dict) -> Dict:
        """Coerce datetime fields to ISO strings."""
        for f in ("created_at", "updated_at", "assigned_at", "completed_at"):
            if d.get(f) and not isinstance(d[f], str):
                d[f] = d[f].isoformat()
        return d
