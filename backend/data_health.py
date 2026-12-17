"""
data_health.py — quick, plain-language health check of a table, and short notes that
can be attached to an answer ("this uses data up to Tuesday; 4% of orders have no region").

Checks: empty columns, missing values, exact duplicate rows, stale data.
Read-only, bounded (column and row limits), cached for a few minutes.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect, text

MISSING_WARN_PCT = 20.0
STALE_DAYS = 7
MAX_COLUMNS = 40
_DATE_NAME = re.compile(r"(date|time|created|updated|_at$|timestamp|day$)", re.I)
_SAFE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CACHE: Dict[tuple, tuple] = {}
CACHE_SECONDS = 300


def _q(name: str) -> str:
    if not _SAFE.match(name):
        raise ValueError(f"unsupported identifier {name!r}")
    return f'"{name}"'


def _parse_date(v: Any) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        d = v
    else:
        s = str(v).strip().replace("Z", "+00:00")
        try:
            d = datetime.fromisoformat(s[:32])
        except ValueError:
            try:
                d = datetime.strptime(s[:10], "%Y-%m-%d")
            except ValueError:
                return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


_NOT_COMPARABLE = ("json", "xml", "geometry", "geography", "point", "hstore", "nulltype", "box", "polygon", "path", "line", "circle")


def _comparable(col: Dict[str, Any]) -> bool:
    """False for column types a database cannot compare or group by (PostgreSQL json, xml, geometry …)."""
    t = type(col.get("type")).__name__.lower() + " " + str(col.get("type")).lower()
    return not any(k in t for k in _NOT_COMPARABLE)


def assess_table(db, table: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return {table, rows, score, issues:[{level, kind, column, message}]}."""
    now = now or datetime.now(timezone.utc)
    t = _q(table)
    cols = inspect(db.engine).get_columns(table)[:MAX_COLUMNS]
    names = [c["name"] for c in cols if _SAFE.match(c["name"])]
    issues: List[Dict[str, Any]] = []
    with db.engine.connect() as con:
        rows = int(con.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() or 0)
        if rows == 0:
            return {"table": table, "rows": 0, "score": 0,
                    "issues": [{"level": "high", "kind": "empty_table", "column": None,
                                "message": f"{table} has no rows."}]}
        if names:
            exprs = ", ".join(f"SUM(CASE WHEN {_q(n)} IS NULL THEN 1 ELSE 0 END)" for n in names)
            try:
                nulls = con.execute(text(f"SELECT {exprs} FROM {t}")).fetchone()
            except Exception:
                con.rollback()            # one failed check must not abort the others
                nulls = [0] * len(names)
            for n, k in zip(names, nulls):
                pct = 100.0 * (k or 0) / rows
                if pct >= 99.9:
                    issues.append({"level": "high", "kind": "empty_column", "column": n,
                                   "message": f"Column '{n}' is empty."})
                elif pct >= MISSING_WARN_PCT:
                    issues.append({"level": "medium", "kind": "missing_values", "column": n,
                                   "message": f"{pct:.0f}% of '{n}' values are missing."})
                elif pct >= 1:
                    issues.append({"level": "low", "kind": "missing_values", "column": n,
                                   "message": f"{pct:.0f}% of '{n}' values are missing."})
            comparable = [c["name"] for c in cols if _SAFE.match(c["name"]) and _comparable(c)]
            dup = 0
            if comparable:
                group = ", ".join(_q(n) for n in comparable)
                try:
                    dup = con.execute(text(
                        f"SELECT COALESCE(SUM(c - 1), 0) FROM (SELECT COUNT(*) AS c FROM {t} GROUP BY {group} HAVING COUNT(*) > 1) d"
                    )).scalar() or 0
                except Exception:
                    con.rollback()        # e.g. a type the database cannot group by: skip this check only
                    dup = 0
            if dup:
                pct = 100.0 * dup / rows
                issues.append({"level": "medium" if pct >= 5 else "low", "kind": "duplicates", "column": None,
                               "message": f"{int(dup)} duplicate rows ({pct:.1f}% of {table})."})
        for n in names:
            if not _DATE_NAME.search(n):
                continue
            try:
                latest = con.execute(text(f"SELECT MAX({_q(n)}) FROM {t}")).scalar()
            except Exception:
                con.rollback()
                continue
            d = _parse_date(latest)
            if d is None:
                continue
            age = (now - d).days
            if age > STALE_DAYS:
                issues.append({"level": "medium" if age < 30 else "high", "kind": "stale", "column": n,
                               "message": f"Latest '{n}' is {d.date().isoformat()} ({age} days ago) — data may be out of date."})
            break    # first date-like column is enough for freshness
    weight = {"high": 25, "medium": 10, "low": 3}
    score = max(0, 100 - sum(weight[i["level"]] for i in issues))
    return {"table": table, "rows": rows, "score": score, "issues": issues}


def assess_cached(db, conn_key: str, table: str) -> Dict[str, Any]:
    key = (conn_key, table)
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    res = assess_table(db, table)
    _CACHE[key] = (time.monotonic(), res)
    return res


def tables_in_sql(sql: str, known: List[str]) -> List[str]:
    s = sql or ""
    return [t for t in known if re.search(rf'(?<![A-Za-z0-9_]){re.escape(t)}(?![A-Za-z0-9_])', s, re.I)]


def notes_for_sql(db, conn_key: str, sql: str, max_notes: int = 3) -> List[str]:
    """Short notes about the tables this SQL touched (medium/high issues only)."""
    try:
        used = tables_in_sql(sql, db.list_tables())
    except Exception:
        return []
    notes: List[str] = []
    for t in used[:5]:
        try:
            res = assess_cached(db, conn_key, t)
        except Exception:
            continue
        for i in res["issues"]:
            if i["level"] in ("medium", "high"):
                notes.append(i["message"])
    return notes[:max_notes]
