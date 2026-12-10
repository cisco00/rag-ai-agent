"""
bi_kpis.py — headline KPIs and the "top anomaly" for the BI Overview page.

Pure helpers: they take an already-connected DatabaseManager (or a list of
insight dicts) so they are easy to test and never open connections themselves.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PERIOD_DAYS = 7          # "current" and "previous" windows, in days-with-data
SPARK_POINTS = 14        # points in the sparkline
MAX_KPIS = 4

# Metrics where a decrease is good news (drives the colour of the trend).
LOWER_IS_BETTER = (
    "churn", "cost", "spend", "refund", "expense", "loss", "cancel",
    "error", "latency", "bounce", "complaint", "defect",
)
# Columns that are averaged rather than summed per day.
AVERAGE_LIKE = ("rate", "price", "margin", "score", "pct", "percent", "avg",
                "average", "ratio")
# Preferred order when choosing which KPIs to headline.
PRIORITY = ("revenue", "sales", "mrr", "arr", "profit", "orders", "customers",
            "users", "signups", "conversions", "sessions", "leads", "churn",
            "transactions", "spend", "cost")

SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}


def _has(name: str, words) -> bool:
    n = name.lower()
    return any(w in n for w in words)


def _priority(column: str) -> int:
    n = column.lower()
    for i, w in enumerate(PRIORITY):
        if w in n:
            return i
    return len(PRIORITY)


def _label(column: str) -> str:
    return column.replace("_", " ").strip().title()


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _num(value: Any) -> Optional[float]:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _kpi_for_metric(db, metric: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    table, column, date_col = metric["table"], metric["column"], metric["date_column"]
    agg = "AVG" if _has(column, AVERAGE_LIKE) else "SUM"
    t, c, d = _quote(table), _quote(column), _quote(date_col)
    sql = (
        f"SELECT DATE({d}) AS day, {agg}({c}) AS val FROM {t} "
        f"WHERE {d} IS NOT NULL AND {c} IS NOT NULL "
        f"GROUP BY DATE({d}) ORDER BY day DESC LIMIT {PERIOD_DAYS * 2 + SPARK_POINTS}"
    )
    rows = db.execute_query(sql)
    points = [(str(r.get("day")), _num(r.get("val"))) for r in rows]
    points = [(d_, v) for d_, v in points if v is not None]
    if len(points) < 2:
        return None
    points.reverse()                                   # oldest -> newest
    values = [v for _, v in points]

    recent = values[-PERIOD_DAYS:]
    previous = values[-PERIOD_DAYS * 2:-PERIOD_DAYS]
    combine = (lambda xs: sum(xs) / len(xs)) if agg == "AVG" else sum
    current_val = combine(recent)
    previous_val = combine(previous) if previous else None
    change = None
    if previous_val not in (None, 0):
        change = round((current_val - previous_val) / abs(previous_val) * 100, 1)

    return {
        "key": f"{table}.{column}",
        "label": _label(column),
        "table": table,
        "value": round(current_val, 2),
        "previous": None if previous_val is None else round(previous_val, 2),
        "change_pct": change,
        "aggregation": "average" if agg == "AVG" else "total",
        "period_days": min(len(recent), PERIOD_DAYS),
        "higher_is_better": not _has(column, LOWER_IS_BETTER),
        "spark": [round(v, 2) for v in values[-SPARK_POINTS:]],
        "as_of": points[-1][0],
    }


def compute_kpis(db, metrics: List[Dict[str, Any]], max_kpis: int = MAX_KPIS) -> List[Dict[str, Any]]:
    """
    Build up to *max_kpis* headline KPIs from discovered metrics.

    Only metrics with a date column are used (a trend needs time). One KPI per
    column name, most "headline-like" first. A metric that fails is skipped.
    """
    candidates = sorted(
        (m for m in metrics if m.get("date_column")),
        key=lambda m: (_priority(m["column"]), m["table"], m["column"]),
    )
    seen_columns, kpis = set(), []
    for metric in candidates:
        if len(kpis) >= max_kpis:
            break
        col_key = metric["column"].lower()
        if col_key in seen_columns:
            continue
        try:
            kpi = _kpi_for_metric(db, metric)
        except Exception as exc:
            logger.warning("KPI %s.%s skipped: %s", metric.get("table"), metric.get("column"), exc)
            continue
        if kpi:
            seen_columns.add(col_key)
            kpis.append(kpi)
    return kpis


def pick_top_anomaly(insights: List[Dict[str, Any]], max_age_days: int = 14) -> Optional[Dict[str, Any]]:
    """
    The single anomaly worth headlining: recent, unseen first, then highest
    severity, then biggest swing.
    """
    cutoff = datetime.utcnow() - timedelta(days=max_age_days)

    def created(ins) -> Optional[datetime]:
        raw = str(ins.get("created_at") or "").replace("Z", "")
        try:
            return datetime.fromisoformat(raw[:19])
        except ValueError:
            return None

    recent = [i for i in insights if (created(i) is None or created(i) >= cutoff)]
    if not recent:
        return None
    best = max(
        recent,
        key=lambda i: (
            0 if i.get("seen") else 1,
            SEVERITY_RANK.get(str(i.get("severity", "")).lower(), 0),
            abs(_num(i.get("change_pct")) or 0.0),
        ),
    )
    return {
        "id": best.get("id"),
        "headline": best.get("headline", ""),
        "severity": best.get("severity", "low"),
        "change_pct": _num(best.get("change_pct")),
        "explanation": best.get("explanation") or "",
        "recommended_action": best.get("recommended_action") or "",
        "seen": bool(best.get("seen")),
        "created_at": best.get("created_at", ""),
    }
