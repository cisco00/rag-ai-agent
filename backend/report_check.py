"""Flags money figures in an analyst answer that cannot be traced to the query result.

The model is told never to invent numbers, but a prompt is not a guarantee. This is the check:
every $ amount in the narrative must appear in the result rows (or be a column total, or be
labelled as an assumption/estimate/scenario). Anything else is reported so the screen can say
"these figures are the AI's estimates, not facts".
"""
import re
from typing import Any, Dict, Iterable, List

_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?([KkMmBb]\b)?")
_MARKED = re.compile(r"assum|estimat|\best\.|scenario|best case|worst case|upside|downside|could|might|projected|approx|~", re.I)
_MULT = {"k": 1e3, "m": 1e6, "b": 1e9}


def _numbers(rows: Iterable[Dict[str, Any]]) -> List[float]:
    out: List[float] = []
    cols: Dict[str, float] = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        for k, v in r.items():
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f == f and abs(f) != float("inf"):
                out.append(abs(f))
                cols[k] = cols.get(k, 0.0) + f
    out.extend(abs(v) for v in cols.values())          # column totals are legitimate derived figures
    return out


def _close(a: float, b: float) -> bool:
    if a == b:
        return True
    tol = max(0.006 * max(abs(a), abs(b)), 0.51 if max(abs(a), abs(b)) >= 100 else 0.011)
    return abs(a - b) <= tol


def ungrounded_figures(text: str, rows: Any, limit: int = 8) -> List[str]:
    """$ figures in `text` that are not in `rows` and not marked as estimates. Empty if rows are unknown."""
    if not text or not isinstance(rows, list) or not rows:
        return []
    known = _numbers(rows)
    if not known:
        return []
    found: List[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if _MARKED.search(sentence):
            continue
        for m in _MONEY.finditer(sentence):
            val = float(m.group(1).replace(",", ""))
            if m.group(2):
                val *= _MULT[m.group(2).lower()]
            if val < 1 or any(_close(val, k) or _close(val, k / 1000) and m.group(2) for k in known):
                continue
            label = m.group(0).strip()
            if label not in found:
                found.append(label)
    return found[:limit]


def figures_note(text: str, rows: Any) -> str:
    bad = ungrounded_figures(text, rows)
    if not bad:
        return ""
    return ("These amounts are not in the query results, so treat them as the AI's own estimates rather than facts: "
            + ", ".join(bad) + ".")
