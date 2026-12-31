"""
investigation_orchestrator.py — Autonomous multi-step investigation engine.

When a user asks a complex business question ("why did revenue decline this
month?"), the orchestrator:

  1. Plans   — LLM generates 3-7 focused sub-questions given business context
  2. Executes — AnalyticsAgent runs each sub-question against the actual DB
  3. Evaluates — after every step the LLM decides: continue / modify / conclude
  4. Synthesises — produces a structured finding: headline, key findings,
                   contributing factors, business impact, recommendations,
                   confidence level

Runs synchronously (for direct API calls) or in a background thread
(for async trigger-and-poll workflows). Status is persisted to SQLite
after every step so clients can poll progress.

Usage
-----
    from investigation_orchestrator import InvestigationOrchestrator

    orc = InvestigationOrchestrator(org_id=7, user_id=42, conn_str="sqlite:///...")
    result = orc.run(question="Why did revenue decline last month?")
"""

from __future__ import annotations

import json
import os
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

from data_masking import mask_text as _mask_text
from friendly_errors import humanize  # plain-language errors

# ---------------------------------------------------------------------------
# Cost / safety constants
# ---------------------------------------------------------------------------

#: Hard cap on sub-questions per investigation
MAX_STEPS = 7
#: How many times dynamic replanning may fire
MAX_REPLAN_CYCLES = 2
#: Independent plan steps that may run at the same time
MAX_PARALLEL_STEPS = 3
#: Estimated tokens used by one data-agent call (its own LLM usage isn't reported back)
STEP_TOKEN_ESTIMATE = 3_000
#: Approximate token budget for an entire investigation (planning + steps + synthesis).
#: Each LLM call tallies its usage; when cumulative input+output tokens exceed this,
#: the loop is cut short and synthesis runs on whatever was collected.
TOKEN_BUDGET = 60_000
#: Wall-clock timeout in seconds — the investigation is aborted if exceeded.
INVESTIGATION_TIMEOUT_S = 300  # 5 minutes
#: Maximum tokens per single LLM call (planning, eval, synthesis)
LLM_CALL_MAX_TOKENS = 2_500
INVESTIGATION_WORKERS = 2   # max investigations running at once; extras stay 'queued'

# ---------------------------------------------------------------------------
# Schema — self-bootstrapping SQLite tables
# ---------------------------------------------------------------------------

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS investigations (
    id               TEXT PRIMARY KEY,
    org_id           INTEGER NOT NULL,
    user_id          INTEGER,
    question         TEXT NOT NULL,
    status           TEXT DEFAULT 'pending',
    plan             TEXT,
    summary          TEXT,
    headline         TEXT,
    key_findings     TEXT,
    contributing_factors TEXT,
    business_impact  TEXT,
    recommendations  TEXT,
    confidence       TEXT DEFAULT 'medium',
    step_count       INTEGER DEFAULT 0,
    created_at       DATETIME NOT NULL,
    started_at       DATETIME,
    completed_at     DATETIME,
    error_message    TEXT,
    evidence         TEXT,
    follow_ups       TEXT,
    share_token      TEXT
);

CREATE INDEX IF NOT EXISTS ix_investigations_org_id ON investigations (org_id);
CREATE INDEX IF NOT EXISTS ix_investigations_status  ON investigations (status);

CREATE TABLE IF NOT EXISTS investigation_steps (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id TEXT NOT NULL,
    step_number      INTEGER NOT NULL,
    sub_question     TEXT NOT NULL,
    reasoning        TEXT,
    sql_query        TEXT,
    result_summary   TEXT,
    result_rows      TEXT,
    finding          TEXT,
    status           TEXT DEFAULT 'pending',
    created_at       DATETIME NOT NULL,
    completed_at     DATETIME
);

CREATE INDEX IF NOT EXISTS ix_isteps_inv_id ON investigation_steps (investigation_id);

CREATE TABLE IF NOT EXISTS investigation_schedules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id      INTEGER NOT NULL,
    user_id     INTEGER,
    question    TEXT NOT NULL,
    frequency   TEXT NOT NULL,
    next_run    DATETIME NOT NULL,
    enabled     INTEGER DEFAULT 1,
    created_at  DATETIME NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_investigation_schedules_org_id ON investigation_schedules (org_id);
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
            # add columns introduced after the first release
            from sqlalchemy import inspect as sa_inspect
            have = {c["name"] for c in sa_inspect(db.get_bind()).get_columns("investigations")}
            for col in ("evidence", "follow_ups", "share_token"):
                if col not in have:
                    db.execute(sa_text(f"ALTER TABLE investigations ADD COLUMN {col} TEXT"))
            db.commit()
        _schema_initialized = True
    except Exception as exc:
        logger.warning("Investigation schema bootstrap failed: %s", exc)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _j(obj: Any) -> str:
    """Safe JSON serialiser — never raises."""
    try:
        return json.dumps(obj, default=str)
    except Exception:
        return "[]"


def _parse_json(text: str, fallback: Any = None) -> Any:
    """Extract the first JSON object / array from a string."""
    import re
    # Try direct parse first
    try:
        return json.loads(text)
    except Exception:
        pass
    # Try extracting from code fences
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    # Try bare JSON object
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return fallback


# ---------------------------------------------------------------------------
# DB persistence helpers
# ---------------------------------------------------------------------------

def _create_investigation_row(db, inv_id: str, org_id: int, user_id: Optional[int], question: str) -> None:
    from sqlalchemy import text as sa_text
    db.execute(sa_text("""
        INSERT INTO investigations
            (id, org_id, user_id, question, status, created_at)
        VALUES
            (:id, :org_id, :user_id, :question, 'pending', :now)
    """), {"id": inv_id, "org_id": org_id, "user_id": user_id, "question": question, "now": _now()})
    db.commit()


def _update_investigation(db, inv_id: str, **kwargs) -> None:
    from sqlalchemy import text as sa_text
    if not kwargs:
        return
    sets = ", ".join(f"{k} = :{k}" for k in kwargs)
    kwargs["inv_id"] = inv_id
    db.execute(sa_text(f"UPDATE investigations SET {sets} WHERE id = :inv_id"), kwargs)
    db.commit()


def _insert_step(db, inv_id: str, step_number: int, sub_question: str, reasoning: str) -> int:
    from sqlalchemy import text as sa_text
    result = db.execute(sa_text("""
        INSERT INTO investigation_steps
            (investigation_id, step_number, sub_question, reasoning, status, created_at)
        VALUES
            (:iid, :sn, :sq, :r, 'running', :now)
        RETURNING id
    """), {"iid": inv_id, "sn": step_number, "sq": sub_question, "r": reasoning, "now": _now()})
    step_id = result.scalar()      # `lastrowid` does not exist on PostgreSQL
    db.commit()
    return step_id


def _update_step(db, step_id: int, **kwargs) -> None:
    from sqlalchemy import text as sa_text
    if not kwargs:
        return
    sets = ", ".join(f"{k} = :{k}" for k in kwargs)
    kwargs["sid"] = step_id
    db.execute(sa_text(f"UPDATE investigation_steps SET {sets} WHERE id = :sid"), kwargs)
    db.commit()


# ---------------------------------------------------------------------------
# LLM caller — uses the same client the agent uses
# ---------------------------------------------------------------------------

def _llm_call(
    messages: List[Dict],
    max_tokens: int = LLM_CALL_MAX_TOKENS,
    tags: Optional[List[str]] = None,
    fast: bool = False,
) -> tuple[str, int]:
    """Direct LLM call for planning and synthesis (no tool use).

    Returns (content, tokens_used) so callers can track spend.
    """
    from config import get_agent_config
    from llm_client import get_llm_client
    config = get_agent_config()
    client = get_llm_client(config.model_provider, config)
    # Cheap model for planning / per-step summaries when INVESTIGATION_FAST_MODEL is set
    model = (os.getenv("INVESTIGATION_FAST_MODEL") or config.model_name) if fast else config.model_name
    response = client.chat_completion(
        model=model,
        messages=messages,
        tools=None,
        max_tokens=max_tokens,
        observability_tags=tags or [],
    )
    content = response.choices[0].message.content or ""
    # Tally tokens if the client exposes usage
    usage = getattr(response, "usage", None)
    tokens = 0
    if usage:
        tokens = getattr(usage, "total_tokens", 0) or (
            getattr(usage, "prompt_tokens", 0) + getattr(usage, "completion_tokens", 0)
        )
    return content, tokens


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------

_pool: Optional[ThreadPoolExecutor] = None
_pool_lock = threading.Lock()


def _get_pool() -> ThreadPoolExecutor:
    """Lazily create the bounded worker pool shared by all investigations."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(
                max_workers=INVESTIGATION_WORKERS,
                thread_name_prefix="investigation",
            )
        return _pool


def shutdown_investigation_pool() -> None:
    """Stop accepting work and drop queued (not yet started) investigations."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)

def _clean_steps(raw) -> List[Dict]:
    """Normalise plan steps from the model (strings, alternative keys, junk)."""
    steps: List[Dict] = []
    for st in raw or []:
        if isinstance(st, str) and st.strip():
            steps.append({"sub_question": st.strip(), "reasoning": "", "priority": len(steps) + 1, "independent": False})
        elif isinstance(st, dict):
            sq = st.get("sub_question") or st.get("question") or st.get("step")
            if isinstance(sq, str) and sq.strip():
                steps.append({"sub_question": sq.strip(), "reasoning": st.get("reasoning", "") or "",
                              "priority": st.get("priority", len(steps) + 1),
                              "independent": st.get("independent") is True})
    return steps


_CHANGE_WORDS = ("why", "drop", "decrease", "decline", "fell", "fall", "increase", "grew", "growth",
                 "change", "spike", "down", "up ", "lower", "higher", "dip", "versus", " vs ")

_ROOT_CAUSE_HINT = (
    "\nThis looks like a 'what changed and why' question. Use this structure:\n"
    "1. Measure the headline metric for the recent period and the previous period of equal length "
    "(use the date ranges in the data profile) and compute the absolute and % change.\n"
    "2. Break the change down by each relevant dimension (product/category, region, customer segment, channel) "
    "and rank which segments contribute most to it.\n"
    "3. Check whether the cause is volume (count of orders/customers) or value (price/average order size).\n"
    "4. Look for outliers or one-off events. Mark steps 2-3 as independent when they do not need earlier results.\n"
)


class InvestigationOrchestrator:
    """
    Runs a multi-step autonomous business investigation.

    Parameters
    ----------
    org_id    : Organisation whose data will be queried.
    user_id   : User triggering the investigation (None for system-triggered).
    conn_str  : Database connection string.
    schema_summary : Pre-fetched schema (speeds up each sub-query).
    on_progress    : Optional callback(event_dict) for real-time updates.
    """

    def __init__(
        self,
        org_id: int,
        user_id: Optional[int],
        conn_str: str,
        schema_summary: Optional[str] = None,
        on_progress: Optional[Callable[[Dict], None]] = None,
        user_role: Optional[str] = None,
    ) -> None:
        self.org_id = org_id
        self.user_id = user_id
        self.user_role = user_role
        self.conn_str = conn_str
        self.schema_summary = schema_summary
        self.on_progress = on_progress
        self._tags = [f"org:{org_id}", "investigation"]
        # Cost tracking
        self._tokens_used: int = 0
        self._started_at: float = 0.0
        self._charge_lock = threading.Lock()
        _ensure_schema()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self, question: str, investigation_id: Optional[str] = None,
            row_exists: bool = False) -> Dict:
        """
        Execute a full investigation synchronously.

        Returns the investigation dict (same as get_investigation()).
        """
        inv_id = investigation_id or str(uuid.uuid4())

        from models import get_db
        with get_db() as db:
            if not row_exists:
                _create_investigation_row(db, inv_id, self.org_id, self.user_id, question)
            _update_investigation(db, inv_id, status="running", started_at=_now())

        self._emit({"type": "started", "investigation_id": inv_id, "question": question})

        try:
            result = self._run_investigation(inv_id, question)
        except Exception as exc:
            logger.error("Investigation %s failed: %s", inv_id, exc, exc_info=True)
            from models import get_db
            with get_db() as db:
                _update_investigation(
                    db, inv_id,
                    status="failed",
                    error_message=humanize(exc),
                    completed_at=_now(),
                )
            self._emit({"type": "failed", "investigation_id": inv_id, "error": humanize(exc)})
            raise

        return result

    @staticmethod
    def run_in_background(
        org_id: int,
        user_id: Optional[int],
        conn_str: str,
        question: str,
        schema_summary: Optional[str] = None,
        on_progress: Optional[Callable] = None,
        investigation_id: Optional[str] = None,
        user_role: Optional[str] = None,
    ) -> str:
        """
        Start the investigation in a daemon thread and return the investigation_id
        immediately so the caller can poll status.
        """
        is_retry = investigation_id is not None   # caller already owns the row
        inv_id = investigation_id or str(uuid.uuid4())

        # Persist the row as 'queued' right away so the UI shows it even if
        # every worker is busy.
        _ensure_schema()
        from models import get_db
        with get_db() as db:
            if not is_retry:
                _create_investigation_row(db, inv_id, org_id, user_id, question)
            _update_investigation(db, inv_id, status="queued")

        def _run():
            orc = InvestigationOrchestrator(
                org_id=org_id,
                user_id=user_id,
                conn_str=conn_str,
                schema_summary=schema_summary,
                on_progress=on_progress,
                user_role=user_role,
            )
            try:
                orc.run(question, investigation_id=inv_id, row_exists=True)
            except Exception:
                pass  # already persisted as failed

        _get_pool().submit(_run)
        return inv_id

    @staticmethod
    def recover_interrupted() -> int:
        """
        Called at startup: any investigation still 'queued'/'running' belongs to
        a previous process that died, so it can never finish. Mark them failed
        (the existing /retry endpoint can re-run them). Returns the count.
        """
        _ensure_schema()
        from models import get_db
        from sqlalchemy import text as sa_text
        with get_db() as db:
            res = db.execute(sa_text(
                "UPDATE investigations SET status = 'failed', "
                "error_message = :msg, completed_at = :now "
                "WHERE status IN ('queued', 'running')"
            ), {"msg": "Interrupted by a server restart — use Retry to run it again.",
                "now": _now()})
            db.commit()
            return res.rowcount or 0

    # ------------------------------------------------------------------
    # Budget helpers
    # ------------------------------------------------------------------

    def _charge(self, tokens: int) -> None:
        """Add *tokens* to the running spend counter."""
        with self._charge_lock:
            self._tokens_used += tokens

    def _over_budget(self) -> bool:
        """True when token budget OR wall-clock timeout is exceeded."""
        if self._tokens_used >= TOKEN_BUDGET:
            logger.warning(
                "Investigation token budget exhausted (%d/%d tokens).",
                self._tokens_used, TOKEN_BUDGET,
            )
            return True
        elapsed = time.monotonic() - self._started_at
        if elapsed >= INVESTIGATION_TIMEOUT_S:
            logger.warning(
                "Investigation timeout after %.0fs (limit %ds).", elapsed, INVESTIGATION_TIMEOUT_S
            )
            return True
        return False

    def _llm(self, messages: List[Dict], max_tokens: int = LLM_CALL_MAX_TOKENS, fast: bool = False) -> str:
        """Wrapper that calls _llm_call, charges tokens, and returns content."""
        content, tokens = _llm_call(messages, max_tokens=max_tokens, tags=self._tags, fast=fast)
        self._charge(tokens)
        return content

    # ------------------------------------------------------------------
    # Core investigation loop
    # ------------------------------------------------------------------

    def _run_investigation(self, inv_id: str, question: str) -> Dict:
        self._started_at = time.monotonic()
        self._tokens_used = 0

        # --- Step 0: make sure the database can be reached at all ---
        self._emit({"type": "progress", "stage": "checking_connection"})
        self._precheck()

        # --- Step A: build business context + a quick profile of the data ---
        self._emit({"type": "progress", "stage": "retrieving_context"})
        business_context = self._get_business_context()
        schema_info = self.schema_summary or ""
        try:
            from investigation_helpers import data_profile
            skip = None
            if self.user_id:
                from row_policy import load_row_policies
                skip = set((load_row_policies(self.org_id, self.user_role or "viewer", self.user_id) or {}).keys()) or None
            prof = data_profile(self.conn_str, self.org_id, skip_tables=skip)
            if prof:
                schema_info += "\n\nData profile (row counts and date ranges):\n" + prof
        except Exception as exc:
            logger.info("data profile unavailable: %s", exc)

        # --- Step B: generate investigation plan ---
        self._emit({"type": "progress", "stage": "planning"})
        plan = self._generate_plan(question, business_context, schema_info)

        from models import get_db
        with get_db() as db:
            _update_investigation(db, inv_id, plan=_j(plan), status="running")

        self._emit({"type": "plan_ready", "steps": [s["sub_question"] for s in plan]})

        # --- Step C: execute steps (independent steps run in parallel) ---
        completed_steps: List[Dict] = []
        data_steps = 0            # steps that actually returned data
        failed_steps = 0
        last_step_error = ""
        replan_cycles = 0
        idx = 0

        while idx < len(plan) and len(completed_steps) < MAX_STEPS:
            if self._over_budget():
                self._emit({"type": "budget_exceeded", "tokens_used": self._tokens_used,
                            "steps_completed": len(completed_steps)})
                break

            # a wave = this step plus following steps flagged independent (max 3 at once)
            wave = [plan[idx]]
            while (idx + len(wave) < len(plan) and len(wave) < MAX_PARALLEL_STEPS
                   and plan[idx + len(wave)].get("independent") is True
                   and len(completed_steps) + len(wave) < MAX_STEPS):
                wave.append(plan[idx + len(wave)])

            base_no = len(completed_steps)
            step_ids = []
            for k, sp in enumerate(wave):
                self._emit({"type": "step_started", "step": base_no + k + 1, "sub_question": sp["sub_question"]})
                with get_db() as db:
                    step_ids.append(_insert_step(db, inv_id, base_no + k + 1, sp["sub_question"], sp.get("reasoning", "")))

            snapshot = list(completed_steps)
            if len(wave) == 1:
                results = [self._execute_step_with_retry(wave[0]["sub_question"], snapshot)]
            else:
                with ThreadPoolExecutor(max_workers=len(wave)) as ex:
                    futs = [ex.submit(self._execute_step_with_retry, sp["sub_question"], snapshot) for sp in wave]
                    results = [f.result() for f in futs]

            for k, (sp, step_result, step_id) in enumerate(zip(wave, results, step_ids)):
                sub_question = sp["sub_question"]
                failed = step_result.get("status") == "error" or not (step_result.get("text") or "").strip()
                if failed:
                    failed_steps += 1
                    last_step_error = (step_result.get("text") or "no answer returned")[:300]
                else:
                    data_steps += 1

                rows = (step_result.get("last_result_rows") or [])[:200]
                from investigation_helpers import stat_note
                note = "" if failed else stat_note(rows)
                finding = ("This step could not be completed." if failed
                           else self._evaluate_step(sub_question, step_result, completed_steps, note))

                completed_steps.append({
                    "step_number": base_no + k + 1,
                    "sub_question": sub_question,
                    "reasoning": sp.get("reasoning", ""),
                    "sql_query": step_result.get("sql_query", ""),
                    "result_summary": step_result.get("text", ""),
                    "finding": finding,
                    "stat_note": note,
                    "rows": rows,
                    "failed": failed,
                })

                with get_db() as db:
                    _update_step(db, step_id,
                        sql_query=step_result.get("sql_query", "")[:2000],
                        result_summary=step_result.get("text", "")[:2000],
                        result_rows=_j(rows[:20]),
                        finding=(finding[:1000] if finding else ""),
                        status="failed" if failed else "completed",
                        completed_at=_now(),
                    )
                    _update_investigation(db, inv_id, step_count=len(completed_steps))
                self._emit({"type": "step_completed", "step": base_no + k + 1, "finding": finding,
                            "failed": failed})

            idx += len(wave)

            # Dynamic replanning — continue, modify, add follow-ups, or conclude?
            if replan_cycles < MAX_REPLAN_CYCLES and not self._over_budget() and data_steps:
                decision = self._decide_next(question, completed_steps, plan[idx:])
                if decision["action"] == "conclude":
                    self._emit({"type": "progress", "stage": "concluding_early"})
                    break
                elif decision["action"] == "modify" and decision.get("updated_steps"):
                    room = MAX_STEPS - len(completed_steps)
                    new_steps = _clean_steps(decision["updated_steps"])[:max(room, 0)]
                    if new_steps:
                        plan[idx:] = new_steps
                        replan_cycles += 1
                        self._emit({"type": "replanned", "remaining_steps": len(plan) - idx})

        # If no step produced anything, a "report" would be made up from nothing
        # (this produced "no investigation steps were provided" reports). Fail clearly.
        if data_steps == 0:
            reason = last_step_error or (
                "The investigation stopped before running any step "
                f"(tokens used: {self._tokens_used}, time limit {INVESTIGATION_TIMEOUT_S}s)."
            )
            raise RuntimeError(
                "The investigation could not get any data from your database. "
                f"Last problem: {reason}"
            )

        # --- Step D: synthesise findings ---
        self._emit({"type": "progress", "stage": "synthesising"})
        synthesis = self._synthesise(question, completed_steps, business_context)

        # Evidence check: figures in the report must appear in the step data
        from investigation_helpers import unsupported_numbers, evidence_confidence
        claims = ([synthesis.get("headline", "")] + [str(x) for x in synthesis.get("key_findings", [])]
                  + [str(x) for x in synthesis.get("contributing_factors", [])])
        bad = unsupported_numbers([c for c in claims if c], [c for c in completed_steps if not c.get("failed")])
        conf, reason = evidence_confidence(synthesis.get("confidence", "medium"),
                                           len(completed_steps), data_steps, len(bad))
        evidence = {
            "steps_total": len(completed_steps), "steps_ok": data_steps, "steps_failed": failed_steps,
            "unsupported": bad[:5], "reason": reason, "partial": failed_steps > 0,
            "tokens_used": self._tokens_used,
        }
        follow_ups = [str(q) for q in (synthesis.get("follow_up_questions") or []) if isinstance(q, str)][:3]

        from models import get_db
        with get_db() as db:
            _update_investigation(
                db, inv_id,
                status="completed",
                summary=synthesis.get("summary", ""),
                headline=synthesis.get("headline", ""),
                key_findings=_j(synthesis.get("key_findings", [])),
                contributing_factors=_j(synthesis.get("contributing_factors", [])),
                business_impact=synthesis.get("business_impact", ""),
                recommendations=_j(synthesis.get("recommendations", [])),
                confidence=conf,
                evidence=_j(evidence),
                follow_ups=_j(follow_ups),
                completed_at=_now(),
            )

        # Auto-promote recommendations to the recommendations table
        if synthesis.get("recommendations"):
            try:
                from recommendations_engine import RecommendationsEngine
                eng = RecommendationsEngine(org_id=self.org_id)
                eng.create_from_investigation(
                    investigation_id=inv_id,
                    recommendations=synthesis["recommendations"],
                )
            except Exception as exc:
                logger.warning("Auto-import recommendations failed (non-fatal): %s", exc)

        elapsed_s = round(time.monotonic() - self._started_at, 1)
        self._emit({
            "type": "completed",
            "investigation_id": inv_id,
            "tokens_used": self._tokens_used,
            "elapsed_s": elapsed_s,
        })
        logger.info(
            "Investigation %s completed: %d steps, %d tokens, %.1fs",
            inv_id, len(completed_steps), self._tokens_used, elapsed_s,
        )
        return self.get_investigation(inv_id)

    # ------------------------------------------------------------------
    # LLM planning
    # ------------------------------------------------------------------

    def _get_business_context(self) -> str:
        try:
            from org_context_manager import OrgContextManager
            ctx = OrgContextManager(self.org_id)
            return ctx.get_context_for_prompt() or ""
        except Exception:
            return ""

    def _generate_plan(self, question: str, business_context: str, schema_info: str) -> List[Dict]:
        system = (
            "You are a senior business intelligence analyst. "
            "Your job is to plan a rigorous multi-step investigation into a business question.\n\n"
            "Rules:\n"
            "- Generate 3 to 7 focused sub-questions that together will answer the main question.\n"
            "- Each sub-question must be answerable with a SQL query against the available data.\n"
            "- Order the sub-questions from most fundamental to most detailed.\n"
            "- Do not duplicate effort — each sub-question should reveal something different.\n"
            "- Return ONLY valid JSON in this exact format:\n"
            '{"plan_reasoning": "one sentence explaining the investigation approach", '
            '"steps": [{"sub_question": "...", "reasoning": "why this step matters", "priority": 1, '
            '"independent": false}]}\n'
            '- Set "independent": true only when a step does NOT need the results of earlier steps '
            "(independent steps run in parallel).\n"
            "- Use the data profile (row counts, date ranges) to choose realistic time periods."
        )
        if any(w in question.lower() for w in _CHANGE_WORDS):
            system += _ROOT_CAUSE_HINT

        context_block = ""
        if business_context:
            context_block += f"\nBusiness Context:\n{business_context}\n"
        if schema_info:
            context_block += f"\nDatabase Schema Summary:\n{schema_info[:4500]}\n"

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": (
                f"Main question: {question}\n"
                f"{context_block}\n"
                "Generate the investigation plan."
            )},
        ]

        raw = self._llm(messages, max_tokens=1500, fast=True)
        parsed = _parse_json(raw)

        if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
            steps = _clean_steps(parsed["steps"])
            if steps:
                steps[0]["independent"] = False
                return steps

        # Fallback: treat the question as a single step
        logger.warning("Plan generation returned unexpected format — using fallback single-step plan")
        return [{"sub_question": question, "reasoning": "Direct investigation", "priority": 1}]

    # ------------------------------------------------------------------
    # Step execution
    # ------------------------------------------------------------------

    def _execute_step(self, sub_question: str, completed_steps: List[Dict]) -> Dict:
        """Run sub_question via AnalyticsAgent and return its result dict."""
        try:
            from main import AnalyticsAgent
            from context_assembler import assemble_context
            import asyncio

            # Build history from completed steps so the agent has context
            history: List[Dict] = []
            for prev in completed_steps[-3:]:  # last 3 steps for context
                history.append({"role": "user", "content": prev["sub_question"]})
                history.append({"role": "assistant", "content": _mask_text(prev.get("result_summary", ""))})

            # Assemble enriched prompt (runs synchronously here)
            try:
                from config import get_agent_config
                loop = asyncio.new_event_loop()
                enriched_prompt = loop.run_until_complete(
                    assemble_context(
                        # Must be the agent's own system prompt (tool-use and SQL rules):
                        # the enriched text REPLACES it, so an empty base left the agent
                        # with only business-glossary text and no instructions.
                        base_prompt=get_agent_config().system_prompt,
                        org_id=self.org_id,
                        user_id=self.user_id or 0,
                        conn_str=self.conn_str,
                        schema_summary=self.schema_summary,
                    )
                )
                loop.close()
            except Exception:
                enriched_prompt = None

            agent = AnalyticsAgent(
                connection_string=self.conn_str,
                schema_summary=self.schema_summary,
                system_prompt_override=enriched_prompt or None,
                observability_tags=self._tags,
            )
            try:
                # Row-level access: run every step as the person who started the investigation.
                # System-started investigations (no user) keep organisation-wide access.
                # Fails closed: if the rules cannot be loaded the step is refused.
                if self.user_id:
                    from row_policy import load_row_policies
                    pol = load_row_policies(self.org_id, self.user_role or "viewer", self.user_id)
                    agent.db.row_policies = pol or None
                result = agent.run_query(sub_question, history)
                # Result rows are shown in the report and used for statistics: apply the
                # same column/row permissions and masking as the query endpoint (fail closed).
                rows = result.get("last_result_rows")
                if rows:
                    try:
                        if self.user_id and result.get("sql_query"):
                            from data_permissions import apply_permissions
                            _, rows = apply_permissions(sql=result["sql_query"], rows=rows,
                                                        org_id=self.org_id, role=self.user_role or "viewer",
                                                        user_id=self.user_id)
                        from data_masking import mask_obj
                        rows = mask_obj(rows)
                    except Exception as exc:
                        logger.warning("Dropping step rows (permission check failed): %s", exc)
                        rows = []
                    result["last_result_rows"] = rows
                return result
            finally:
                agent.close()

        except Exception as exc:
            logger.warning("Step execution failed for '%s': %s", sub_question[:80], exc)
            return {
                "text": f"Unable to retrieve data for this step: {exc}",
                "sql_query": "",
                "status": "error",
                "last_result_rows": None,
            }

    def _precheck(self) -> None:
        """Fail fast, with a plain message, if the database cannot be reached or is empty."""
        try:
            from database import DatabaseManager
            dm = DatabaseManager(self.conn_str)
            try:
                tables = dm.list_tables()
            finally:
                dm.close()
        except Exception as exc:
            raise RuntimeError(
                "VELA couldn't reach your database, so the investigation was not started. "
                + humanize(exc)
            )
        if not tables:
            raise RuntimeError("Your database has no tables to investigate yet. Upload data or connect a database first.")

    def _user_key(self) -> str:
        return f"{self.user_id or 0}:{self.user_role or ''}"

    def _execute_step_with_retry(self, sub_question: str, completed_steps: List[Dict]) -> Dict:
        """Cached lookup, then run the step; on failure retry once with the error fed back."""
        from investigation_helpers import cache_get, cache_put
        cached = cache_get(self.conn_str, self._user_key(), sub_question)
        if cached:
            cached["cached"] = True
            return cached

        def bad(r: Dict) -> bool:
            return r.get("status") == "error" or not (r.get("text") or "").strip()

        result = self._execute_step(sub_question, completed_steps)
        self._charge(STEP_TOKEN_ESTIMATE)
        if bad(result) and not self._over_budget():
            why = (result.get("text") or "no answer was returned")[:300]
            retry_q = (
                f"{sub_question}\n\n(Your previous attempt did not work: {why} "
                "Check the table and column names in the schema, correct the SQL and try again. "
                "You must run a query against the database and report the actual numbers.)"
            )
            second = self._execute_step(retry_q, completed_steps)
            self._charge(STEP_TOKEN_ESTIMATE)
            if not bad(second):
                result = second
        if not bad(result):
            cache_put(self.conn_str, self._user_key(), sub_question, result)
        return result

    # ------------------------------------------------------------------
    # Step evaluation — what did we learn?
    # ------------------------------------------------------------------

    def _evaluate_step(self, sub_question: str, step_result: Dict, completed_steps: List[Dict], stat_note: str = "") -> str:
        """Ask the LLM to extract the key business finding from a step's data."""
        result_text = step_result.get("text", "")
        if not result_text:
            return "No data returned for this step."

        messages = [
            {"role": "system", "content": (
                "You are a business analyst extracting insights from data. "
                "Given a sub-question and the analytical result, state the key finding "
                "in one or two plain-English sentences. Be specific — include numbers "
                "when available. Do not add speculation."
            )},
            {"role": "user", "content": (
                f"Sub-question: {sub_question}\n\n"
                f"Result:\n{result_text[:2000]}\n\n"
                + (f"Statistical check (computed, not guessed): {stat_note}\n\n" if stat_note else "")
                + "What is the key finding?"
            )},
        ]

        try:
            return self._llm(messages, max_tokens=300, fast=True).strip()
        except Exception:
            return result_text[:500]

    # ------------------------------------------------------------------
    # Dynamic replanning
    # ------------------------------------------------------------------

    def _decide_next(
        self,
        question: str,
        completed_steps: List[Dict],
        remaining_steps: List[Dict],
    ) -> Dict:
        """
        After each step, ask the LLM whether to continue, modify, or conclude.
        Returns {"action": "continue" | "modify" | "conclude", "updated_steps": [...]}
        """
        findings_summary = "\n".join(
            f"Step {s['step_number']}: {s['sub_question']}\nFinding: {s['finding']}"
            + (f"\nStatistical check: {s['stat_note']}" if s.get("stat_note") else "")
            for s in completed_steps
        )
        remaining_summary = "\n".join(
            f"- {s['sub_question']}" for s in remaining_steps
        ) or "(none)"

        messages = [
            {"role": "system", "content": (
                "You are directing a business investigation. "
                "Based on what has been found so far, decide whether to:\n"
                "  'continue' — proceed with the remaining planned steps unchanged\n"
                "  'modify' — change the remaining steps, or ADD follow-up steps when a finding is surprising "
                "or unexplained (provide the full updated_steps list; may be used even if no steps remain)\n"
                "  'conclude' — we have enough information to answer the question\n\n"
                "Return ONLY JSON: "
                '{"action": "continue|modify|conclude", "reasoning": "...", '
                '"updated_steps": [{"sub_question": "...", "reasoning": "..."}]}'
            )},
            {"role": "user", "content": (
                f"Main question: {question}\n\n"
                f"Findings so far:\n{findings_summary}\n\n"
                f"Remaining planned steps:\n{remaining_summary}\n\n"
                "Should we continue, modify, or conclude?"
            )},
        ]

        try:
            raw = self._llm(messages, max_tokens=600, fast=True)
            parsed = _parse_json(raw)
            if parsed and parsed.get("action") in ("continue", "modify", "conclude"):
                return parsed
        except Exception as exc:
            logger.warning("Replanning LLM call failed: %s", exc)

        return {"action": "continue"}

    # ------------------------------------------------------------------
    # Synthesis
    # ------------------------------------------------------------------

    def _synthesise(self, question: str, completed_steps: List[Dict], business_context: str) -> Dict:
        """Generate the final structured investigation report."""
        steps_text = "\n\n".join(
            f"Step {s['step_number']}: {s['sub_question']}"
            + (" [FAILED - no data]" if s.get("failed") else "") + "\n"
            f"Finding: {_mask_text(s['finding'])}\n"
            + (f"Statistical check: {s['stat_note']}\n" if s.get("stat_note") else "")
            + f"Data: {_mask_text(s.get('result_summary', '')[:500])}"
            for s in completed_steps
        )

        system = (
            "You are a senior business intelligence analyst writing an executive investigation report.\n\n"
            "Based on the investigation steps provided, synthesise a comprehensive report.\n"
            "Be specific, factual, and grounded in the data. Distinguish confirmed findings "
            "from possible explanations. Do NOT invent numbers or relationships not in the data.\n\n"
            "Return ONLY valid JSON in this exact format:\n"
            "{\n"
            '  "headline": "One sentence capturing the main finding",\n'
            '  "summary": "2-3 paragraph executive summary",\n'
            '  "key_findings": ["Finding 1", "Finding 2", ...],\n'
            '  "contributing_factors": ["Factor 1", "Factor 2", ...],\n'
            '  "business_impact": "Description of business impact",\n'
            '  "recommendations": [\n'
            '    {"action": "...", "rationale": "...", "priority": "high|medium|low", "evidence_step": 1},\n'
            '    ...\n'
            "  ],\n"
            '  "follow_up_questions": ["a natural next investigation question", "..."],\n'
            '  "confidence": "high|medium|low",\n'
            '  "confidence_reasoning": "Why this confidence level"\n'
            "}"
        )

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": (
                f"Original question: {question}\n\n"
                + (f"Business context:\n{business_context[:1000]}\n\n" if business_context else "")
                + f"Investigation steps and findings:\n{steps_text}"
            )},
        ]

        try:
            raw = self._llm(messages, max_tokens=2500)
            parsed = _parse_json(raw)
            if parsed and parsed.get("headline"):
                return parsed
        except Exception as exc:
            logger.error("Synthesis LLM call failed: %s", exc)

        # Fallback summary
        return {
            "headline": f"Investigation complete — {len(completed_steps)} steps executed",
            "summary": "\n".join(s.get("finding", "") for s in completed_steps),
            "key_findings": [s.get("finding", "") for s in completed_steps],
            "contributing_factors": [],
            "business_impact": "",
            "recommendations": [],
            "confidence": "low",
            "confidence_reasoning": "Synthesis failed — raw findings provided.",
        }

    # ------------------------------------------------------------------
    # Progress callback
    # ------------------------------------------------------------------

    def _emit(self, event: Dict) -> None:
        if self.on_progress:
            try:
                self.on_progress(event)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Read-back helpers (used by API)
    # ------------------------------------------------------------------

    @staticmethod
    def get_investigation(inv_id: str) -> Optional[Dict]:
        try:
            from models import get_db
            from sqlalchemy import text as sa_text
            with get_db() as db:
                row = db.execute(
                    sa_text("SELECT * FROM investigations WHERE id = :id"),
                    {"id": inv_id}
                ).fetchone()
                if not row:
                    return None
                inv = dict(row._mapping)
                inv.pop("share_token", None)      # never expose the token in API payloads

                # Parse JSON fields
                for field in ("plan", "key_findings", "contributing_factors", "recommendations", "evidence", "follow_ups"):
                    if inv.get(field):
                        try:
                            inv[field] = json.loads(inv[field])
                        except Exception:
                            pass

                # Fetch steps
                steps = db.execute(
                    sa_text(
                        "SELECT * FROM investigation_steps "
                        "WHERE investigation_id = :id ORDER BY step_number"
                    ),
                    {"id": inv_id}
                ).fetchall()

                inv["steps"] = []
                for s in steps:
                    sd = dict(s._mapping)
                    if sd.get("result_rows"):
                        try:
                            sd["result_rows"] = json.loads(sd["result_rows"])
                        except Exception:
                            sd["result_rows"] = []
                    inv["steps"].append(sd)

                return inv
        except Exception as exc:
            logger.error("get_investigation failed: %s", exc)
            return None

    @staticmethod
    def list_investigations(org_id: int, limit: int = 20) -> List[Dict]:
        try:
            from models import get_db
            from sqlalchemy import text as sa_text
            with get_db() as db:
                rows = db.execute(
                    sa_text(
                        "SELECT id, org_id, user_id, question, status, headline, "
                        "confidence, step_count, created_at, completed_at "
                        "FROM investigations WHERE org_id = :oid "
                        "ORDER BY created_at DESC LIMIT :lim"
                    ),
                    {"oid": org_id, "lim": limit}
                ).fetchall()
                return [dict(r._mapping) for r in rows]
        except Exception as exc:
            logger.error("list_investigations failed: %s", exc)
            return []


# ---------------------------------------------------------------------------
# Recurring investigations
# ---------------------------------------------------------------------------

_FREQ_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


def next_run_after(frequency: str, from_dt: Optional[datetime] = None) -> datetime:
    from datetime import timedelta
    return (from_dt or _now()) + timedelta(days=_FREQ_DAYS.get(frequency, 7))


def run_due_schedules() -> int:
    """Start every enabled scheduled investigation whose time has come. Returns how many started."""
    _ensure_schema()
    started = 0
    try:
        from models import get_db, Organization
        from auth import get_user_by_id
        from sqlalchemy import text as sa_text
        from dependencies import get_org_connection_string, get_cached_schema_summary
        with get_db() as db:
            due = db.execute(sa_text(
                "SELECT id, org_id, user_id, question, frequency FROM investigation_schedules "
                "WHERE enabled = 1 AND next_run <= :now"), {"now": _now()}).fetchall()
            for r in due:
                sid, org_id, user_id, question, freq = r
                # move the clock first so a failure can't make it fire every minute
                db.execute(sa_text("UPDATE investigation_schedules SET next_run = :n WHERE id = :i"),
                           {"n": next_run_after(freq), "i": sid})
                db.commit()
                try:
                    org = db.query(Organization).filter(Organization.id == org_id).first()
                    user = get_user_by_id(user_id) if user_id else None
                    conn = get_org_connection_string(org) if org else None
                    if not conn:
                        continue
                    InvestigationOrchestrator.run_in_background(
                        org_id=org_id, user_id=user_id, conn_str=conn, question=question,
                        schema_summary=get_cached_schema_summary(conn),
                        user_role=(user or {}).get("role"))
                    started += 1
                except Exception as exc:
                    logger.warning("Scheduled investigation %s failed to start: %s", sid, exc)
    except Exception as exc:
        logger.warning("run_due_schedules failed: %s", exc)
    return started
