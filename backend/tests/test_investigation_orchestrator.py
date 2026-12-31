"""
Unit tests for InvestigationOrchestrator budget controls.

The heavy LLM + DB machinery is mocked out so these tests are fast and
deterministic. We focus on the cost-control logic that is entirely
internal to the orchestrator class.
"""
import time
import pytest
from unittest.mock import patch, MagicMock


# ---------------------------------------------------------------------------
# Import (conftest already patched models.get_db)
# ---------------------------------------------------------------------------
from investigation_orchestrator import (
    InvestigationOrchestrator,
    TOKEN_BUDGET,
    INVESTIGATION_TIMEOUT_S,
    LLM_CALL_MAX_TOKENS,
    MAX_STEPS,
    _parse_json,
    _j,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_orc(**kwargs):
    defaults = dict(
        org_id=1,
        user_id=None,
        conn_str="sqlite:///:memory:",
        schema_summary="table: sales (date, revenue)",
    )
    defaults.update(kwargs)
    orc = InvestigationOrchestrator(**defaults)
    orc._precheck = lambda: None      # no real database in unit tests
    return orc


# ---------------------------------------------------------------------------
# _charge() and _tokens_used
# ---------------------------------------------------------------------------

class TestCharge:
    def test_starts_at_zero(self):
        orc = _make_orc()
        assert orc._tokens_used == 0

    def test_charge_accumulates(self):
        orc = _make_orc()
        orc._charge(100)
        orc._charge(250)
        assert orc._tokens_used == 350

    def test_charge_zero_is_no_op(self):
        orc = _make_orc()
        orc._charge(0)
        assert orc._tokens_used == 0


# ---------------------------------------------------------------------------
# _over_budget() — token branch
# ---------------------------------------------------------------------------

class TestOverBudgetTokens:
    def _fresh(self):
        orc = _make_orc()
        orc._started_at = time.monotonic()  # reset timer
        return orc

    def test_under_budget_returns_false(self):
        orc = self._fresh()
        orc._tokens_used = TOKEN_BUDGET - 1
        assert orc._over_budget() is False

    def test_exactly_at_budget_returns_true(self):
        orc = self._fresh()
        orc._tokens_used = TOKEN_BUDGET
        assert orc._over_budget() is True

    def test_over_budget_returns_true(self):
        orc = self._fresh()
        orc._tokens_used = TOKEN_BUDGET + 5000
        assert orc._over_budget() is True

    def test_zero_tokens_not_over_budget(self):
        orc = self._fresh()
        assert orc._over_budget() is False


# ---------------------------------------------------------------------------
# _over_budget() — timeout branch
# ---------------------------------------------------------------------------

class TestOverBudgetTimeout:
    def test_within_timeout_returns_false(self):
        orc = _make_orc()
        orc._started_at = time.monotonic()  # just started
        orc._tokens_used = 0
        assert orc._over_budget() is False

    def test_exceeded_timeout_returns_true(self):
        orc = _make_orc()
        # Simulate a start time far in the past
        orc._started_at = time.monotonic() - (INVESTIGATION_TIMEOUT_S + 1)
        orc._tokens_used = 0
        assert orc._over_budget() is True

    def test_exactly_at_timeout_returns_true(self):
        orc = _make_orc()
        orc._started_at = time.monotonic() - INVESTIGATION_TIMEOUT_S
        orc._tokens_used = 0
        assert orc._over_budget() is True


# ---------------------------------------------------------------------------
# _llm() wrapper charges tokens
# ---------------------------------------------------------------------------

class TestLlmWrapper:
    def test_llm_charges_returned_tokens(self):
        orc = _make_orc()
        orc._started_at = time.monotonic()
        orc._tokens_used = 0

        with patch(
            "investigation_orchestrator._llm_call",
            return_value=("some response text", 300),
        ):
            result = orc._llm([{"role": "user", "content": "hi"}])

        assert result == "some response text"
        assert orc._tokens_used == 300

    def test_llm_accumulates_across_calls(self):
        orc = _make_orc()
        orc._started_at = time.monotonic()
        orc._tokens_used = 0

        with patch(
            "investigation_orchestrator._llm_call",
            return_value=("resp", 500),
        ):
            orc._llm([{"role": "user", "content": "first"}])
            orc._llm([{"role": "user", "content": "second"}])

        assert orc._tokens_used == 1000

    def test_llm_zero_token_response_safe(self):
        orc = _make_orc()
        orc._started_at = time.monotonic()
        orc._tokens_used = 0

        with patch(
            "investigation_orchestrator._llm_call",
            return_value=("", 0),
        ):
            orc._llm([])

        assert orc._tokens_used == 0


# ---------------------------------------------------------------------------
# Budget gate in the investigation loop
# ---------------------------------------------------------------------------

class TestBudgetGateInLoop:
    """
    Verify that when _over_budget() fires, the loop breaks and a
    budget_exceeded event is emitted — without running any further steps.
    """

    def _make_plan(self, n: int):
        return [
            {"sub_question": f"Question {i}", "reasoning": ""}
            for i in range(1, n + 1)
        ]

    def test_budget_exceeded_stops_loop(self):
        """
        If we exhaust the budget after step 1, only 1 step should complete.
        """
        events = []
        orc = _make_orc(on_progress=lambda e: events.append(e))
        orc._started_at = time.monotonic()
        orc._tokens_used = 0

        # After the first step the budget will be maxed out
        step_calls = [0]

        def fake_execute_step(sub_q, completed):
            orc._tokens_used = TOKEN_BUDGET  # exhaust after first step
            step_calls[0] += 1
            return {"text": "result", "sql_query": "", "last_result_rows": []}

        plan = self._make_plan(3)

        with patch.object(orc, "_generate_plan", return_value=plan), \
             patch.object(orc, "_get_business_context", return_value="ctx"), \
             patch.object(orc, "_execute_step", side_effect=fake_execute_step), \
             patch.object(orc, "_evaluate_step", return_value="finding"), \
             patch.object(orc, "_synthesise", return_value={
                 "headline": "done", "key_findings": [], "contributing_factors": [],
                 "business_impact": "", "recommendations": [], "confidence": "medium",
             }), \
             patch("investigation_orchestrator._create_investigation_row"), \
             patch("investigation_orchestrator._update_investigation"), \
             patch("investigation_orchestrator._insert_step", return_value=1), \
             patch("investigation_orchestrator._update_step"):
            try:
                orc._run_investigation("test-inv-id", "Why did revenue drop?")
            except Exception:
                pass  # may raise if synthesis also patched

        # Only 1 step should have executed before the gate fired
        assert step_calls[0] == 1

        # budget_exceeded event must have been emitted
        budget_events = [e for e in events if e.get("type") == "budget_exceeded"]
        assert len(budget_events) >= 1
        assert budget_events[0]["tokens_used"] >= TOKEN_BUDGET

    def test_on_progress_callback_invoked(self):
        events = []
        orc = _make_orc(on_progress=lambda e: events.append(e))
        orc._emit({"type": "test_event", "value": 42})
        assert any(e.get("type") == "test_event" for e in events)

    def test_on_progress_none_safe(self):
        orc = _make_orc(on_progress=None)
        # Should not raise
        orc._emit({"type": "test"})


# ---------------------------------------------------------------------------
# _parse_json utility
# ---------------------------------------------------------------------------

class TestParseJson:
    def test_valid_json_object(self):
        assert _parse_json('{"a": 1}') == {"a": 1}

    def test_valid_json_array(self):
        assert _parse_json('[1, 2, 3]') == [1, 2, 3]

    def test_embedded_in_text(self):
        result = _parse_json('some preamble {"key": "value"} trailing text')
        assert result == {"key": "value"}

    def test_code_fence_extraction(self):
        text = '```json\n{"result": true}\n```'
        result = _parse_json(text)
        assert result == {"result": True}

    def test_invalid_returns_fallback(self):
        assert _parse_json("not json at all", fallback=[]) == []

    def test_empty_string_returns_fallback(self):
        assert _parse_json("", fallback=None) is None


# ---------------------------------------------------------------------------
# _j serialiser
# ---------------------------------------------------------------------------

class TestJsonSerialiser:
    def test_simple_dict(self):
        import json
        assert json.loads(_j({"a": 1})) == {"a": 1}

    def test_non_serialisable_falls_back_gracefully(self):
        # datetime is not JSON-serialisable by default; _j should not raise
        from datetime import datetime
        result = _j({"ts": datetime(2024, 1, 1)})
        assert isinstance(result, str)


# ---------------------------------------------------------------------------
# Constants sanity checks
# ---------------------------------------------------------------------------

class TestConstants:
    def test_token_budget_sensible(self):
        assert TOKEN_BUDGET >= 10_000
        assert TOKEN_BUDGET <= 500_000

    def test_timeout_sensible(self):
        assert INVESTIGATION_TIMEOUT_S >= 60
        assert INVESTIGATION_TIMEOUT_S <= 3600

    def test_max_steps_sensible(self):
        assert 3 <= MAX_STEPS <= 20

    def test_max_tokens_per_call_less_than_budget(self):
        assert LLM_CALL_MAX_TOKENS < TOKEN_BUDGET


# ---------------------------------------------------------------------------
# run_in_background — returns an ID immediately
# ---------------------------------------------------------------------------

class TestRunInBackground:
    def test_returns_string_id_immediately(self):
        import uuid
        inv_id = None

        with patch("investigation_orchestrator.InvestigationOrchestrator.run", return_value={}):
            inv_id = InvestigationOrchestrator.run_in_background(
                org_id=1,
                user_id=None,
                conn_str="sqlite:///:memory:",
                question="test",
            )

        # Must return a UUID-shaped string without blocking
        assert isinstance(inv_id, str)
        assert len(inv_id) == 36  # uuid4 string length
        # Validate it's a valid UUID
        uuid.UUID(inv_id)


# ---------------------------------------------------------------------------
# Job pool: queued rows, bounded workers, restart recovery
# ---------------------------------------------------------------------------

def _status_of(inv_id):
    from models import get_db
    from sqlalchemy import text
    with get_db() as db:
        return db.execute(text("SELECT status, error_message FROM investigations WHERE id=:i"),
                          {"i": inv_id}).fetchone()


class TestJobPool:
    def test_row_is_queued_before_worker_runs(self):
        import threading
        gate, seen = threading.Event(), {}

        def fake_run(self, question, investigation_id=None, row_exists=False):
            seen["status"] = _status_of(investigation_id)[0]
            seen["row_exists"] = row_exists
            gate.set()

        with patch.object(InvestigationOrchestrator, "run", fake_run):
            inv_id = InvestigationOrchestrator.run_in_background(1, None, "sqlite://", "q?")
            assert gate.wait(5)
        assert seen["status"] == "queued"
        assert seen["row_exists"] is True

    def test_retry_reuses_existing_row(self):
        import threading
        from models import get_db
        from investigation_orchestrator import _create_investigation_row
        with get_db() as db:
            _create_investigation_row(db, "retry-1", 1, None, "q?")
        gate = threading.Event()
        with patch.object(InvestigationOrchestrator, "run",
                          lambda self, *a, **k: gate.set()):
            out = InvestigationOrchestrator.run_in_background(
                1, None, "sqlite://", "q?", investigation_id="retry-1")
            assert gate.wait(5)
        assert out == "retry-1"
        assert _status_of("retry-1")[0] == "queued"

    def test_pool_is_bounded(self):
        from investigation_orchestrator import _get_pool, INVESTIGATION_WORKERS
        assert _get_pool()._max_workers == INVESTIGATION_WORKERS

    def test_recover_interrupted_marks_orphans_failed(self):
        from models import get_db
        from investigation_orchestrator import _create_investigation_row, _update_investigation
        with get_db() as db:
            for iid, st in (("orph-q", "queued"), ("orph-r", "running"), ("done-1", "completed")):
                _create_investigation_row(db, iid, 1, None, "q?")
                _update_investigation(db, iid, status=st)
        n = InvestigationOrchestrator.recover_interrupted()
        assert n >= 2
        assert _status_of("orph-q")[0] == "failed"
        assert "restart" in _status_of("orph-r")[1].lower()
        assert _status_of("done-1")[0] == "completed"
