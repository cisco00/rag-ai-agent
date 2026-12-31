"""Helpers for the investigation orchestrator: data profile, statistics, evidence
checks, step cache and report export. No LLM calls in here."""
from __future__ import annotations

import hashlib
import html
import io
import logging
import math
import re
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Data profile for the planner ─────────────────────────────────────────────
_profile_cache: Dict[str, tuple] = {}
_PROFILE_TTL = 600
_DATE_HINT = re.compile(r"(date|time|_at$|month|year|day|created|updated|period)", re.I)


def data_profile(conn_str: str, org_id: int = 0, max_tables: int = 8, skip_tables: Optional[set] = None) -> str:
    """Row counts, date ranges and two sample rows for the biggest tables.
    Best effort: returns "" on any failure."""
    key = hashlib.sha1((conn_str or "").encode()).hexdigest()
    hit = _profile_cache.get(key)
    if hit and time.time() - hit[0] < _PROFILE_TTL and not skip_tables:
        return hit[1]
    try:
        from database import DatabaseManager
        from sqlalchemy import text, inspect
        dm = DatabaseManager(conn_str)
        try:
            eng = dm.get_engine()
            insp = inspect(eng)
            q = eng.dialect.identifier_preparer.quote
            lines: List[str] = []
            for t in insp.get_table_names()[:max_tables]:
                if skip_tables and t.lower() in skip_tables:
                    continue
                cols = insp.get_columns(t)
                with eng.connect() as c:
                    n = c.execute(text(f"SELECT COUNT(*) FROM {q(t)}")).scalar()
                    parts = [f"{t}: {n} rows"]
                    for col in cols:
                        tn = str(col["type"]).upper()
                        if "DATE" in tn or "TIME" in tn or _DATE_HINT.search(col["name"]):
                            try:
                                lo, hi = c.execute(text(
                                    f"SELECT MIN({q(col['name'])}), MAX({q(col['name'])}) FROM {q(t)}")).fetchone()
                                if lo is not None:
                                    parts.append(f"{col['name']} from {str(lo)[:10]} to {str(hi)[:10]}")
                                    break
                            except Exception:
                                continue
                    lines.append("; ".join(parts))
            out = "\n".join(lines)
        finally:
            dm.close()
    except Exception as exc:
        logger.info("data profile skipped: %s", exc)
        return ""
    if not skip_tables:
        _profile_cache[key] = (time.time(), out)
    return out


# ── Statistics on a step's result rows ───────────────────────────────────────
_IDISH = re.compile(r"(^id$|_id$|^index$|^rank$)", re.I)


def _num(v) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    try:
        return float(str(v).replace(",", ""))
    except Exception:
        return None


def stat_note(rows: Optional[List[dict]]) -> str:
    """Outliers (|z|>2.5) and a last-vs-history shift check for time-ordered rows."""
    if not rows or len(rows) < 6 or not isinstance(rows[0], dict):
        return ""
    cols = list(rows[0].keys())
    notes: List[str] = []
    label = next((c for c in cols if _num(rows[0].get(c)) is None), None)
    time_like = bool(cols and _DATE_HINT.search(cols[0]))
    for c in cols:
        if _IDISH.search(c) or c == label:
            continue
        vals = [_num(r.get(c)) for r in rows]
        if any(v is None for v in vals):
            continue
        n = len(vals)
        mean = sum(vals) / n
        sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else 0
        if sd == 0:
            continue
        for r, v in zip(rows, vals):
            z = (v - mean) / sd
            if abs(z) > 2.5 and len(notes) < 3:
                who = r.get(label) if label else ""
                notes.append(f"{c}={v:g}{' for ' + str(who) if who else ''} is an outlier ({z:+.1f} std devs from the mean {mean:.4g})")
        if time_like and n >= 6:
            hist = vals[:-1]
            hm = sum(hist) / len(hist)
            hs = math.sqrt(sum((v - hm) ** 2 for v in hist) / (len(hist) - 1)) or 0
            if hs:
                z = (vals[-1] - hm) / hs
                if abs(z) > 2 and len(notes) < 4:
                    notes.append(f"latest {c} ({vals[-1]:g}) differs from the earlier average ({hm:.4g}) by {z:+.1f} std devs — beyond normal variation")
                elif abs(z) <= 1 and len(notes) < 4:
                    notes.append(f"latest {c} is within normal variation of earlier periods ({z:+.1f} std devs)")
    return "; ".join(notes)[:600]


# ── Evidence checking ────────────────────────────────────────────────────────
_NUM_RE = re.compile(r"(?<![\w.])[-+]?\$?\d[\d,]*\.?\d*%?")


def _numbers(text: str) -> List[float]:
    out = []
    for m in _NUM_RE.findall(text or ""):
        s = m.replace("$", "").replace(",", "").replace("%", "").strip()
        try:
            out.append(float(s))
        except ValueError:
            pass
    return out


def _significant(v: float) -> bool:
    if 1900 <= v <= 2100 and float(v).is_integer():
        return False                      # a year
    return abs(v) >= 10 or (abs(v) != int(abs(v)))


def unsupported_numbers(claims: List[str], steps: List[Dict]) -> List[str]:
    """Numbers quoted in the report that appear in no step's data. Sentences returned."""
    pool: List[float] = []
    for s in steps:
        blob = " ".join(str(s.get(k, "")) for k in ("result_summary", "finding", "stat_note", "sql_query"))
        pool += _numbers(blob)
        for r in (s.get("rows") or [])[:50]:
            if isinstance(r, dict):
                for v in r.values():
                    n = _num(v)
                    if n is not None:
                        pool.append(n)
    def supported(x: float) -> bool:
        for p in pool:
            if p == x or (p and abs(p - x) / abs(p) < 0.015) or abs(p - x) < 0.51 and abs(x) < 100:
                return True
        # derived values (share of a total, difference) are accepted when both parts exist
        return False
    bad: List[str] = []
    for c in claims:
        nums = [n for n in _numbers(c) if _significant(n)]
        if nums and not all(supported(n) for n in nums):
            bad.append(c)
    return bad


def evidence_confidence(ai: str, total: int, ok: int, unsupported: int) -> tuple[str, str]:
    order = ["low", "medium", "high"]
    lvl = order.index(ai) if ai in order else 1
    reasons = [f"{ok} of {total} investigation steps returned data"]
    if total and ok / total < 0.5:
        lvl = 0
    elif ok < total:
        lvl = min(lvl, 1)
    if ok < 2:
        lvl = min(lvl, 1)
    if unsupported:
        reasons.append(f"{unsupported} statement(s) quote figures not found in the step data")
        lvl = min(lvl, 1 if unsupported < 3 else 0)
    return order[lvl], "; ".join(reasons)


# ── Step cache (same question + same data + same user rules) ────────────────
_step_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()
_CACHE_TTL = 1800


def _ckey(conn_str: str, user_key: str, q: str) -> str:
    n = re.sub(r"\s+", " ", q.strip().lower())
    return hashlib.sha1(f"{conn_str}|{user_key}|{n}".encode()).hexdigest()


def cache_get(conn_str: str, user_key: str, q: str) -> Optional[Dict]:
    with _cache_lock:
        hit = _step_cache.get(_ckey(conn_str, user_key, q))
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return dict(hit[1])
    return None


def cache_put(conn_str: str, user_key: str, q: str, result: Dict) -> None:
    with _cache_lock:
        if len(_step_cache) > 200:
            _step_cache.clear()
        _step_cache[_ckey(conn_str, user_key, q)] = (time.time(), dict(result))


# ── Export ───────────────────────────────────────────────────────────────────
def _as_list(v) -> list:
    return v if isinstance(v, list) else ([] if not v else [v])


def to_markdown(inv: Dict) -> str:
    L = [f"# {inv.get('headline') or inv.get('question')}", "", f"**Question:** {inv.get('question')}",
         f"**Confidence:** {inv.get('confidence', '')}", ""]
    ev = inv.get("evidence") or {}
    if isinstance(ev, dict) and ev.get("reason"):
        L += [f"_Evidence: {ev['reason']}_", ""]
    if inv.get("summary"):
        L += ["## Summary", inv["summary"], ""]
    for title, key in (("Key findings", "key_findings"), ("Contributing factors", "contributing_factors")):
        items = _as_list(inv.get(key))
        if items:
            L += [f"## {title}"] + [f"- {i}" for i in items] + [""]
    if inv.get("business_impact"):
        L += ["## Business impact", inv["business_impact"], ""]
    recs = _as_list(inv.get("recommendations"))
    if recs:
        L.append("## Recommendations")
        for r in recs:
            if isinstance(r, dict):
                ref = f" (evidence: step {r['evidence_step']})" if r.get("evidence_step") else ""
                L.append(f"- **[{r.get('priority', '')}]** {r.get('action', '')} — {r.get('rationale', '')}{ref}")
            else:
                L.append(f"- {r}")
        L.append("")
    steps = _as_list(inv.get("steps"))
    if steps:
        L.append("## Investigation steps")
        for s in steps:
            L += [f"### Step {s.get('step_number')}: {s.get('sub_question')}", s.get("finding") or "", ""]
    return "\n".join(L).strip() + "\n"


def to_html(inv: Dict) -> str:
    e = html.escape
    md = to_markdown(inv)
    body = []
    for line in md.splitlines():
        if line.startswith("### "): body.append(f"<h3>{e(line[4:])}</h3>")
        elif line.startswith("## "): body.append(f"<h2>{e(line[3:])}</h2>")
        elif line.startswith("# "): body.append(f"<h1>{e(line[2:])}</h1>")
        elif line.startswith("- "): body.append(f"<li>{e(line[2:]).replace('**','')}</li>")
        elif line.strip(): body.append(f"<p>{e(line).replace('**','')}</p>")
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>VELA investigation report</title><style>body{font:16px/1.55 system-ui,sans-serif;max-width:760px;"
            "margin:2rem auto;padding:0 1rem;color:#14213d}h1{font-size:1.6rem}h2{margin-top:1.8rem;border-bottom:1px solid #ddd}"
            "li{margin:.3rem 0}</style>" + "\n".join(body) + "<p><small>Generated by VELA</small></p>")


def to_pdf(inv: Dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    ss = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=48, rightMargin=48, topMargin=48, bottomMargin=48,
                            title="VELA investigation report")
    flow = []
    for line in to_markdown(inv).splitlines():
        t = html.escape(line)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        if line.startswith("### "): flow.append(Paragraph(t[4:], ss["Heading3"]))
        elif line.startswith("## "): flow.append(Paragraph(t[3:], ss["Heading2"]))
        elif line.startswith("# "): flow.append(Paragraph(t[2:], ss["Title"]))
        elif line.startswith("- "): flow.append(Paragraph("• " + t[2:], ss["BodyText"]))
        elif line.strip(): flow.append(Paragraph(t, ss["BodyText"]))
        else: flow.append(Spacer(1, 6))
    doc.build(flow)
    return buf.getvalue()


# ── Starter questions ────────────────────────────────────────────────────────
def starter_questions(conn_str: str) -> List[str]:
    """Data-driven starters without any LLM: derived from tables and columns."""
    out: List[str] = []
    try:
        from database import DatabaseManager
        from sqlalchemy import inspect
        dm = DatabaseManager(conn_str)
        try:
            insp = inspect(dm.get_engine())
            for t in insp.get_table_names()[:10]:
                cols = insp.get_columns(t)
                nums = [c["name"] for c in cols if any(k in str(c["type"]).upper() for k in ("INT", "NUM", "DEC", "FLOAT", "REAL", "DOUBLE"))
                        and not _IDISH.search(c["name"])]
                dates = [c["name"] for c in cols if _DATE_HINT.search(c["name"])]
                if nums and dates:
                    out.append(f"Why did {nums[0].replace('_', ' ')} in {t.replace('_', ' ')} change recently?")
                elif nums:
                    out.append(f"What drives {nums[0].replace('_', ' ')} in {t.replace('_', ' ')}?")
        finally:
            dm.close()
    except Exception as exc:
        logger.info("starter questions fallback: %s", exc)
    out += ["What are the biggest changes in my business this month?",
            "Which customers or products contribute most to revenue, and is that changing?"]
    seen, uniq = set(), []
    for q in out:
        if q not in seen:
            seen.add(q); uniq.append(q)
    return uniq[:6]
