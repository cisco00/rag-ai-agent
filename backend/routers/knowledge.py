"""
routers/knowledge.py — glossary, segments, goals, decisions, answer verification.

Glossary / segments are injected into every AI prompt (see context_assembler) so the
same question always means the same thing.
"""
import json
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

import knowledge as kb
from auth import get_current_user
from dependencies import get_current_org, require_permission
from friendly_errors import humanize  # plain-language errors

logger = logging.getLogger(__name__)
router = APIRouter()


def _clean(v):
    """Strip; reject text that is only whitespace."""
    if v is None:
        return v
    v = v.strip()
    if not v:
        raise ValueError("This cannot be empty.")
    return v


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


# ═════════════════════ 0. Table list + plain-English drafting ════════════════

class DraftIn(BaseModel):
    kind: str
    description: str = Field(..., min_length=1, max_length=1000)
    table_name: str
    period: str = "all_time"
    date_column: str = ""


@router.get("/schema")
async def schema_for_dropdowns(org=Depends(get_current_org), user=Depends(get_current_user)):
    """Tables and columns so forms can offer dropdowns instead of free text."""
    try:
        return kb.list_schema(org)
    except Exception as exc:
        raise _bad(exc)


@router.post("/ai/draft")
async def ai_draft(body: DraftIn, org=Depends(get_current_org), user=Depends(get_current_user)):
    """Let the AI write (and test) the SQL for a plain-English description."""
    from starlette.concurrency import run_in_threadpool
    try:
        return await run_in_threadpool(kb.draft_sql, org, body.kind, body.description, body.table_name,
                                      None, body.period, body.date_column, user)
    except Exception as exc:
        raise _bad(exc)


# ═════════════════════════════ 1. Glossary ═══════════════════════════════════

class TermIn(BaseModel):
    term: str = Field(..., min_length=1, max_length=120)
    definition: str = Field(..., min_length=1, max_length=2000)
    sql_expression: Optional[str] = Field(None, max_length=1000)
    synonyms: List[str] = Field(default_factory=list, max_length=30)

    @field_validator("term", "definition")
    @classmethod
    def _strip(cls, v):
        return _clean(v)


def _term_out(t: kb.GlossaryTerm) -> dict:
    d = kb.as_dict(t)
    try:
        d["synonyms"] = json.loads(t.synonyms or "[]")
    except Exception:
        d["synonyms"] = []
    return d


@router.get("/glossary")
async def list_terms(org=Depends(get_current_org), user=Depends(get_current_user)):
    with kb.session() as db:
        rows = db.query(kb.GlossaryTerm).filter(kb.GlossaryTerm.org_id == kb.org_id_of(org)) \
                 .order_by(kb.GlossaryTerm.term).all()
        return [_term_out(r) for r in rows]


@router.post("/glossary")
async def create_term(body: TermIn, org=Depends(get_current_org),
                      user=Depends(require_permission("MANAGE_ORG"))):
    oid = kb.org_id_of(org)
    with kb.session() as db:
        dup = db.query(kb.GlossaryTerm).filter(kb.GlossaryTerm.org_id == oid,
                                               kb.GlossaryTerm.term.ilike(body.term.strip())).first()
        if dup:
            raise HTTPException(status_code=409, detail=f"'{body.term}' is already defined. Edit it instead.")
        row = kb.GlossaryTerm(org_id=oid, term=body.term.strip(), definition=body.definition.strip(),
                              sql_expression=(body.sql_expression or "").strip() or None,
                              synonyms=json.dumps([s.strip() for s in body.synonyms if s.strip()]),
                              created_by=kb.user_label(user))
        db.add(row); db.flush()
        return _term_out(row)


@router.put("/glossary/{term_id}")
async def update_term(term_id: int, body: TermIn, org=Depends(get_current_org),
                      user=Depends(require_permission("MANAGE_ORG"))):
    with kb.session() as db:
        row = db.query(kb.GlossaryTerm).filter_by(id=term_id, org_id=kb.org_id_of(org)).first()
        if not row:
            raise HTTPException(status_code=404, detail="Term not found.")
        row.term, row.definition = body.term.strip(), body.definition.strip()
        row.sql_expression = (body.sql_expression or "").strip() or None
        row.synonyms = json.dumps([s.strip() for s in body.synonyms if s.strip()])
        db.flush()
        return _term_out(row)


@router.delete("/glossary/{term_id}")
async def delete_term(term_id: int, org=Depends(get_current_org),
                      user=Depends(require_permission("MANAGE_ORG"))):
    with kb.session() as db:
        n = db.query(kb.GlossaryTerm).filter_by(id=term_id, org_id=kb.org_id_of(org)).delete()
        if not n:
            raise HTTPException(status_code=404, detail="Term not found.")
    return {"status": "deleted"}


@router.get("/glossary/preview")
async def glossary_preview(org=Depends(get_current_org), user=Depends(get_current_user)):
    """Exactly what the AI is told (so admins can see the effect of their definitions)."""
    return {"prompt_block": kb.definitions_block(kb.org_id_of(org))}


# ═════════════════════════════ 6. Segments ═══════════════════════════════════

class SegmentIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=500)
    table_name: str
    where_clause: str

    @field_validator("name")
    @classmethod
    def _strip(cls, v):
        return _clean(v)


def _validated_segment(body: SegmentIn):
    try:
        name = (body.table_name or "").strip()
        if not name or len(name) > 200:
            raise ValueError("Choose a table.")
        return name, kb.safe_condition(body.where_clause)
    except ValueError as exc:
        raise _bad(exc)


@router.get("/segments")
async def list_segments(org=Depends(get_current_org), user=Depends(get_current_user)):
    with kb.session() as db:
        rows = db.query(kb.Segment).filter_by(org_id=kb.org_id_of(org)).order_by(kb.Segment.name).all()
        return [kb.as_dict(r) for r in rows]


@router.post("/segments/preview")
async def preview_segment(body: SegmentIn, org=Depends(get_current_org), user=Depends(get_current_user)):
    """How many rows match, plus a small sample, before saving."""
    table, cond = _validated_segment(body)
    try:
        qt = kb.qtable(org, table)
        total = int(kb.run_scalar(org, f"SELECT COUNT(*) AS n FROM {qt}"))
        matching = kb.count_matching(org, table, cond)
        sample = []
        if not kb.user_has_data_rules(org, user):
            from data_masking import mask_obj
            sample = mask_obj(kb.run_rows(org, f"SELECT * FROM {qt} WHERE ({cond})", max_rows=5))
    except Exception as exc:
        raise _bad(exc)
    return {"matching": matching, "total": total,
            "share_pct": round(100.0 * matching / total, 1) if total else 0.0,
            "sample": sample}


@router.post("/segments")
async def create_segment(body: SegmentIn, org=Depends(get_current_org), user=Depends(require_permission("MANAGE_ORG"))):
    table, cond = _validated_segment(body)
    try:
        kb.count_matching(org, table, cond)          # must run cleanly before we save it
    except Exception as exc:
        raise _bad(exc)
    with kb.session() as db:
        if db.query(kb.Segment).filter(kb.Segment.org_id == kb.org_id_of(org),
                                       kb.Segment.name.ilike(body.name.strip())).first():
            raise HTTPException(status_code=409, detail=f"A segment called '{body.name.strip()}' already exists.")
        row = kb.Segment(org_id=kb.org_id_of(org), name=body.name.strip(), description=body.description,
                         table_name=table, where_clause=cond, created_by=kb.user_label(user))
        db.add(row); db.flush()
        return kb.as_dict(row)


@router.delete("/segments/{segment_id}")
async def delete_segment(segment_id: int, org=Depends(get_current_org), user=Depends(require_permission("MANAGE_ORG"))):
    with kb.session() as db:
        n = db.query(kb.Segment).filter_by(id=segment_id, org_id=kb.org_id_of(org)).delete()
        if not n:
            raise HTTPException(status_code=404, detail="Segment not found.")
    return {"status": "deleted"}


# ═════════════════════════ 2. Data health (quality) ══════════════════════════

def _health_db(org):
    from dependencies import get_org_connection_string
    conn = get_org_connection_string(org)
    if not conn:
        raise HTTPException(status_code=400, detail="No database is connected yet.")
    return kb._manager(org), conn


@router.get("/data-health")
async def data_health_overview(org=Depends(get_current_org), user=Depends(get_current_user)):
    """Health of every table: score, issues in plain language."""
    import data_health
    from starlette.concurrency import run_in_threadpool

    def work():
        db, conn = _health_db(org)
        try:
            out = []
            for t in db.list_tables()[:60]:
                try:
                    out.append(data_health.assess_cached(db, conn, t))
                except Exception as exc:
                    out.append({"table": t, "rows": None, "score": None, "issues": [],
                                "error": humanize(exc)})
            return out
        finally:
            db.close()
    tables = await run_in_threadpool(work)
    scored = [t["score"] for t in tables if t.get("score") is not None]
    return {"tables": tables,
            "overall_score": round(sum(scored) / len(scored)) if scored else None}


@router.post("/data-health/refresh")
async def data_health_refresh(org=Depends(get_current_org), user=Depends(get_current_user)):
    import data_health
    data_health._CACHE.clear()
    return await data_health_overview(org=org, user=user)


# ═════════════════════════ 5. Answer verification ════════════════════════════

class VerifyIn(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


@router.post("/answers/{history_id}/verify")
async def verify_answer(history_id: int, body: VerifyIn, org=Depends(get_current_org),
                        user=Depends(get_current_user)):
    """A person confirms an answer is right: 'verified by Dana, 12 Dec'."""
    if user.get("role") == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot verify answers.")
    from models import QueryHistory
    oid = kb.org_id_of(org)
    with kb.session() as db:
        if not db.query(QueryHistory).filter_by(id=history_id, org_id=oid).first():
            raise HTTPException(status_code=404, detail="Answer not found.")
        row = kb.AnswerVerification(org_id=oid, history_id=history_id,
                                    verified_by=kb.user_label(user), note=body.note)
        db.add(row); db.flush()
        return kb.as_dict(row)


@router.delete("/answers/{history_id}/verify")
async def unverify_answer(history_id: int, org=Depends(get_current_org), user=Depends(get_current_user)):
    if user.get("role") == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot change verification.")
    with kb.session() as db:
        db.query(kb.AnswerVerification).filter_by(org_id=kb.org_id_of(org), history_id=history_id).delete()
    return {"status": "removed"}


@router.get("/answers/{history_id}/verification")
async def get_verification(history_id: int, org=Depends(get_current_org), user=Depends(get_current_user)):
    with kb.session() as db:
        return {"verification": kb._verification_for(db, kb.org_id_of(org), history_id)}


# ═══════════════════════════════ 3. Goals ════════════════════════════════════

class GoalIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: Optional[str] = Field(None, max_length=500)
    metric_sql: str = Field(..., min_length=6, max_length=4000)
    target_value: float = Field(..., allow_inf_nan=False)
    direction: str = "at_least"
    warn_pct: float = Field(10.0, ge=0, le=100, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def _strip(cls, v):
        return _clean(v)


def _check_goal_input(body: GoalIn):
    if body.direction not in ("at_least", "at_most"):
        raise HTTPException(status_code=400, detail="direction must be 'at_least' or 'at_most'.")


@router.get("/goals")
async def list_goals(org=Depends(get_current_org), user=Depends(get_current_user)):
    with kb.session() as db:
        rows = db.query(kb.Goal).filter_by(org_id=kb.org_id_of(org)).order_by(kb.Goal.name).all()
        return [kb.goal_out(g) for g in rows]


@router.post("/goals")
async def create_goal(body: GoalIn, org=Depends(get_current_org), user=Depends(require_permission("MANAGE_ORG"))):
    _check_goal_input(body)
    from starlette.concurrency import run_in_threadpool
    with kb.session() as db:
        if db.query(kb.Goal).filter(kb.Goal.org_id == kb.org_id_of(org), kb.Goal.name.ilike(body.name.strip())).first():
            raise HTTPException(status_code=409, detail=f"A goal called '{body.name.strip()}' already exists.")
        g = kb.Goal(org_id=kb.org_id_of(org), name=body.name.strip(), description=body.description,
                    metric_sql=body.metric_sql.strip().rstrip(";"), target_value=body.target_value,
                    direction=body.direction, warn_pct=body.warn_pct, created_by=kb.user_label(user))
        db.add(g); db.flush()
        await run_in_threadpool(kb.check_goal, org, g)       # evaluate immediately
        if g.last_status == "error":
            raise HTTPException(status_code=400, detail=f"The metric query could not run: {g.last_error}")
        db.flush()
        return kb.goal_out(g)


@router.post("/goals/check")
async def check_goals(org=Depends(get_current_org), user=Depends(get_current_user)):
    from starlette.concurrency import run_in_threadpool
    n = await run_in_threadpool(kb.check_org_goals, org, True)
    return {"checked": n}


@router.get("/goals/digest")
async def goals_digest(org=Depends(get_current_org), user=Depends(get_current_user)):
    """Plain-language 'how are we doing against plan' summary."""
    with kb.session() as db:
        goals = db.query(kb.Goal).filter_by(org_id=kb.org_id_of(org)).all()
        counts = {k: sum(1 for g in goals if g.last_status == k) for k in ("on_track", "at_risk", "off_track", "error")}
        return {"text": kb.digest_text(goals), "counts": counts, "total": len(goals)}


@router.delete("/goals/{goal_id}")
async def delete_goal(goal_id: int, org=Depends(get_current_org), user=Depends(require_permission("MANAGE_ORG"))):
    with kb.session() as db:
        if not db.query(kb.Goal).filter_by(id=goal_id, org_id=kb.org_id_of(org)).delete():
            raise HTTPException(status_code=404, detail="Goal not found.")
    return {"status": "deleted"}


# ═══════════════════════════ 7. Decision log ═════════════════════════════════

class DecisionIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    rationale: Optional[str] = Field(None, max_length=2000)
    source: Optional[str] = Field(None, max_length=1000)
    metric_name: Optional[str] = Field(None, max_length=160)
    metric_sql: Optional[str] = Field(None, max_length=4000)
    expected_direction: Optional[str] = "up"
    review_on: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")

    @field_validator("title")
    @classmethod
    def _strip(cls, v):
        return _clean(v)

    @field_validator("review_on")
    @classmethod
    def _real_date(cls, v):
        if v:
            from datetime import date
            date.fromisoformat(v)          # rejects 2026-02-31
        return v or None


@router.get("/decisions")
async def list_decisions(org=Depends(get_current_org), user=Depends(get_current_user)):
    with kb.session() as db:
        rows = db.query(kb.Decision).filter_by(org_id=kb.org_id_of(org)).order_by(kb.Decision.id.desc()).all()
        return [kb.as_dict(d) for d in rows]


@router.post("/decisions")
async def create_decision(body: DecisionIn, org=Depends(get_current_org), user=Depends(get_current_user)):
    if body.expected_direction not in (None, "up", "down"):
        raise HTTPException(status_code=400, detail="expected_direction must be 'up' or 'down'.")
    from starlette.concurrency import run_in_threadpool
    baseline = None
    sql = (body.metric_sql or "").strip().rstrip(";") or None
    if sql:
        try:
            baseline = await run_in_threadpool(kb.run_scalar, org, sql, True)   # snapshot "before"
        except Exception as exc:
            raise _bad(ValueError(f"The metric query could not run: {humanize(exc)}"))
    with kb.session() as db:
        d = kb.Decision(org_id=kb.org_id_of(org), title=body.title.strip(), rationale=body.rationale,
                        source=body.source, metric_name=body.metric_name, metric_sql=sql,
                        expected_direction=body.expected_direction, baseline_value=baseline,
                        baseline_at=kb._now() if sql else None, review_on=body.review_on,
                        created_by=kb.user_label(user))
        db.add(d); db.flush()
        return kb.as_dict(d)


@router.post("/decisions/{decision_id}/review")
async def review_decision(decision_id: int, org=Depends(get_current_org), user=Depends(get_current_user)):
    """Re-measure the metric and say whether the decision moved it the right way."""
    from starlette.concurrency import run_in_threadpool
    with kb.session() as db:
        d = db.query(kb.Decision).filter_by(id=decision_id, org_id=kb.org_id_of(org)).first()
        if not d:
            raise HTTPException(status_code=404, detail="Decision not found.")
        if not d.metric_sql or d.baseline_value is None:
            raise HTTPException(status_code=400, detail="This decision has no metric to re-measure.")
        try:
            value = await run_in_threadpool(kb.run_scalar, org, d.metric_sql, True)
        except Exception as exc:
            raise _bad(ValueError(f"The metric query could not run: {humanize(exc)}"))
        d.outcome_value, d.outcome_at = value, kb._now()
        d.outcome_verdict = kb.decision_verdict(d.baseline_value, value, d.expected_direction)
        d.status = "reviewed"
        db.flush()
        out = kb.as_dict(d)
        out["change_pct"] = (round(100.0 * (value - d.baseline_value) / abs(d.baseline_value), 1)
                             if d.baseline_value else None)
        return out


@router.delete("/decisions/{decision_id}")
async def delete_decision(decision_id: int, org=Depends(get_current_org), user=Depends(require_permission("MANAGE_ORG"))):
    with kb.session() as db:
        if not db.query(kb.Decision).filter_by(id=decision_id, org_id=kb.org_id_of(org)).delete():
            raise HTTPException(status_code=404, detail="Decision not found.")
    return {"status": "deleted"}


# ═══════════════════════════ 4. What-if scenarios ════════════════════════════

class WhatIfIn(BaseModel):
    base_revenue: Optional[float] = Field(None, ge=0)
    base_variable_cost: Optional[float] = Field(None, ge=0)
    fixed_cost: float = Field(0.0, ge=0)
    revenue_sql: Optional[str] = Field(None, max_length=4000)      # pull "per month" figures from your data
    variable_cost_sql: Optional[str] = Field(None, max_length=4000)
    price_change_pct: float = Field(0.0, gt=-100, le=500)
    volume_change_pct: float = Field(0.0, gt=-100, le=500)
    elasticity: float = Field(0.0, ge=-10, le=10)
    unit_cost_change_pct: float = Field(0.0, gt=-100, le=500)
    monthly_growth_pct: float = Field(0.0, ge=-50, le=100)
    months: int = Field(12, ge=1, le=60)


@router.post("/whatif/scenario")
async def whatif_scenario(body: WhatIfIn, org=Depends(get_current_org), user=Depends(get_current_user)):
    import whatif
    from starlette.concurrency import run_in_threadpool
    rev, vc = body.base_revenue, body.base_variable_cost
    try:
        if body.revenue_sql:
            rev = await run_in_threadpool(kb.run_scalar, org, body.revenue_sql.strip().rstrip(";"), True)
        if body.variable_cost_sql:
            vc = await run_in_threadpool(kb.run_scalar, org, body.variable_cost_sql.strip().rstrip(";"), True)
    except Exception as exc:
        raise _bad(ValueError(f"A base figure could not be read from your data: {humanize(exc)}"))
    if rev is None:
        raise HTTPException(status_code=400, detail="Provide base_revenue or revenue_sql.")
    if rev < 0 or (vc or 0) < 0:
        raise HTTPException(status_code=400, detail="Your data gave a negative revenue or cost for the base month. "
                                                    "Check which rows are counted (refunds, credits).")
    try:
        out = whatif.run(whatif.Scenario(
            base_revenue=rev, base_variable_cost=vc or 0.0, fixed_cost=body.fixed_cost,
            price_change=body.price_change_pct / 100, volume_change=body.volume_change_pct / 100,
            elasticity=body.elasticity, unit_cost_change=body.unit_cost_change_pct / 100,
            monthly_growth=body.monthly_growth_pct / 100, months=body.months))
    except ValueError as exc:
        raise _bad(exc)
    out["base_source"] = {"revenue": "your data" if body.revenue_sql else "entered",
                          "variable_cost": "your data" if body.variable_cost_sql else "entered"}
    return out
