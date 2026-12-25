"""
routers/bi_overview.py — Single aggregator endpoint for the BI Overview dashboard.

GET /bi-overview
    Returns health metrics, recent anomalies, active investigations,
    open recommendations and trend signals in one call — no waterfall
    of parallel requests from the client.
"""

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException

from auth import get_current_user
from dependencies import get_current_org, get_org_connection_string
from friendly_errors import humanize  # plain-language errors

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe(fn, default=None):
    """Call fn(); return default on any exception."""
    try:
        return fn()
    except Exception as exc:
        logger.warning("bi_overview helper failed: %s", exc)
        return default


def _db_health(org) -> Dict[str, Any]:
    """Check whether the org's data DB is reachable."""
    try:
        conn_str = get_org_connection_string(org)
        if not conn_str:
            return {"connected": False, "latency_ms": None, "error": "No connection string configured"}
        from database import DatabaseManager
        import time
        t0 = time.monotonic()
        db = DatabaseManager(connection_string=conn_str)
        tables = db.list_tables()
        db.close()
        latency = round((time.monotonic() - t0) * 1000, 1)
        return {"connected": True, "latency_ms": latency, "table_count": len(tables)}
    except Exception as exc:
        return {"connected": False, "latency_ms": None, "error": humanize(exc)}


def _org_id(org) -> int:
    """Org is an object in web mode and a dict in desktop mode."""
    return org["id"] if isinstance(org, dict) else org.id


def _kpis(org) -> List[Dict[str, Any]]:
    """Headline KPIs (value, trend, sparkline) from the org's own data."""
    conn_str = get_org_connection_string(org)
    if not conn_str:
        return []
    from database import DatabaseManager
    from insight_engine import InsightEngine
    from bi_kpis import compute_kpis
    db = DatabaseManager(connection_string=conn_str)
    try:
        engine = InsightEngine(db, None, _org_id(org))
        return compute_kpis(db, engine._discover_key_metrics())
    finally:
        db.close()


def _top_anomaly(org_id: int) -> Optional[Dict[str, Any]]:
    from insight_engine import InsightEngine
    from bi_kpis import pick_top_anomaly
    return pick_top_anomaly(InsightEngine(None, None, org_id).get_all_insights(limit=50))


def _insight_summary(org_id: int) -> Dict[str, Any]:
    """Recent anomalies, unseen count, severity breakdown."""
    from insight_engine import InsightEngine
    engine = InsightEngine(None, None, org_id)
    all_insights = engine.get_all_insights(limit=100)
    unseen = engine.get_unseen_count()

    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for ins in all_insights:
        sev = ins.get("severity", "low")
        severity_counts[sev] = severity_counts.get(sev, 0) + 1

    # Last 7 days
    cutoff = (datetime.utcnow() - timedelta(days=7)).isoformat()
    recent = [i for i in all_insights if (i.get("created_at") or "") >= cutoff]

    return {
        "total": len(all_insights),
        "unseen": unseen,
        "severity_counts": severity_counts,
        "recent": [
            {
                "id": i["id"],
                "headline": i.get("headline", ""),
                "severity": i.get("severity", "low"),
                "change_pct": i.get("change_pct"),
                "metric_table": i.get("metric_table", ""),
                "metric_column": i.get("metric_column", ""),
                "seen": i.get("seen", 0),
                "created_at": i.get("created_at", ""),
            }
            for i in all_insights[:5]
        ],
    }


def _investigation_summary(org_id: int, only_user_id: Optional[int] = None) -> Dict[str, Any]:
    """Recent investigations with active/completed counts."""
    from investigation_orchestrator import InvestigationOrchestrator
    rows = InvestigationOrchestrator.list_investigations(org_id, limit=50)
    if only_user_id is not None:
        rows = [r for r in rows if r.get("user_id") == only_user_id]

    status_counts: Dict[str, int] = {}
    for r in rows:
        s = r.get("status", "unknown")
        status_counts[s] = status_counts.get(s, 0) + 1

    active = status_counts.get("running", 0) + status_counts.get("queued", 0)

    return {
        "total": len(rows),
        "active": active,
        "status_counts": status_counts,
        "recent": [
            {
                "id": r["id"],
                "question": r.get("question", ""),
                "headline": r.get("headline") or r.get("question", ""),
                "status": r.get("status", ""),
                "confidence": r.get("confidence"),
                "step_count": r.get("step_count", 0),
                "created_at": str(r.get("created_at", "")),
                "completed_at": str(r.get("completed_at", "")) if r.get("completed_at") else None,
            }
            for r in rows[:5]
        ],
    }


def _recommendation_summary(org_id: int) -> Dict[str, Any]:
    """Open recommendations count, priority breakdown, recent items."""
    from recommendations_engine import RecommendationsEngine
    eng = RecommendationsEngine(org_id)

    # Counts by status
    status_counts: Dict[str, int] = {}
    priority_counts: Dict[str, int] = {"high": 0, "medium": 0, "low": 0}

    for status in ("new", "accepted", "in_progress", "completed", "dismissed"):
        result = eng.list_recommendations(status=status, limit=1)
        status_counts[status] = result.get("total", 0)

    # Open = new + accepted + in_progress
    open_total = sum(status_counts.get(s, 0) for s in ("new", "accepted", "in_progress"))

    # Recent open items for display
    open_recs = eng.list_recommendations(limit=5)
    for r in open_recs.get("recommendations", []):
        p = r.get("priority", "low")
        priority_counts[p] = priority_counts.get(p, 0) + 1

    return {
        "total": sum(status_counts.values()),
        "open": open_total,
        "status_counts": status_counts,
        "priority_counts": priority_counts,
        "recent_open": [
            {
                "id": r["id"],
                "action": r.get("action", ""),
                "priority": r.get("priority", "low"),
                "status": r.get("status", "new"),
                "source": r.get("source", "manual"),
                "created_at": r.get("created_at", ""),
            }
            for r in open_recs.get("recommendations", [])
            if r.get("status") in ("new", "accepted", "in_progress")
        ][:5],
    }


def _derive_health_status(
    db: Dict[str, Any],
    insights: Dict[str, Any],
    recommendations: Dict[str, Any],
    investigations: Dict[str, Any],
) -> str:
    """Compute an overall health status from the aggregated signals."""
    if not db.get("connected"):
        return "critical"
    if insights["severity_counts"].get("high", 0) >= 3:
        return "critical"
    if (
        insights["severity_counts"].get("high", 0) >= 1
        or recommendations["priority_counts"].get("high", 0) >= 2
        or investigations["active"] >= 3
    ):
        return "warning"
    return "healthy"


# ── Endpoint ──────────────────────────────────────────────────────────────────

@router.get("/bi-overview")
async def get_bi_overview(
    org=Depends(get_current_org),
    user: dict = Depends(get_current_user),
):
    """
    Single aggregator for the BI Overview dashboard.

    Gathers in parallel (via _safe wrappers):
    - Database connectivity + latency
    - Anomaly/insight counts and severity breakdown
    - Investigation counts and recent activity
    - Recommendation counts and open action items
    - Overall health status derived from the above signals
    """
    org_id = _org_id(org)

    # Each section degrades gracefully — a failure in one block
    # never prevents the rest from returning.
    db_health     = _safe(lambda: _db_health(org),                    {"connected": False, "error": "unavailable"})
    insights      = _safe(lambda: _insight_summary(org_id),           {"total": 0, "unseen": 0, "severity_counts": {}, "recent": []})
    import knowledge as _kb
    _only = ((user or {}).get("id") or -1) if _kb.user_has_data_rules(org, user) else None
    investigations = _safe(lambda: _investigation_summary(org_id, _only), {"total": 0, "active": 0, "status_counts": {}, "recent": []})
    recommendations = _safe(lambda: _recommendation_summary(org_id),  {"total": 0, "open": 0, "status_counts": {}, "priority_counts": {}, "recent_open": []})

    kpis        = _safe(lambda: _kpis(org),          [])
    top_anomaly = _safe(lambda: _top_anomaly(org_id), None)

    health_status = _safe(
        lambda: _derive_health_status(db_health, insights, recommendations, investigations),
        "unknown",
    )

    return {
        "status": "success",
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "health": {
            "status": health_status,
            "database": db_health,
        },
        "kpis": kpis,
        "top_anomaly": top_anomaly,
        "insights": insights,
        "investigations": investigations,
        "recommendations": recommendations,
    }
