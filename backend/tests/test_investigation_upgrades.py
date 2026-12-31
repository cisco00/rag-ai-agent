import pytest
from unittest.mock import patch
import investigation_helpers as h
from investigation_orchestrator import InvestigationOrchestrator, _clean_steps


def _orc():
    o = InvestigationOrchestrator(org_id=1, user_id=None, conn_str="sqlite:///:memory:", schema_summary="t(a)")
    o._precheck = lambda: None
    return o


def test_stat_note_flags_outlier_and_shift():
    rows = [{"month": f"2026-0{i}", "revenue": v} for i, v in enumerate([100, 102, 98, 101, 99, 60], 1)]
    note = h.stat_note(rows)
    assert "revenue" in note and "beyond normal variation" in note
    assert h.stat_note(rows[:3]) == ""


def test_unsupported_numbers_and_confidence_cap():
    steps = [{"result_summary": "revenue 100 then 60", "rows": [{"revenue": 100}, {"revenue": 60}]}]
    bad = h.unsupported_numbers(["Revenue fell from 100 to 60", "Churn hit 345%"], steps)
    assert bad == ["Churn hit 345%"]
    assert h.evidence_confidence("high", 5, 5, 0)[0] == "high"
    assert h.evidence_confidence("high", 5, 5, 1)[0] == "medium"
    assert h.evidence_confidence("high", 4, 1, 0)[0] == "low"


def test_step_cache_roundtrip():
    h.cache_put("c", "u", "How many  orders?", {"text": "5"})
    assert h.cache_get("c", "u", "how many orders?")["text"] == "5"
    assert h.cache_get("c", "other", "how many orders?") is None


def test_retry_feeds_error_back_and_succeeds():
    o = _orc()
    import time; o._started_at = time.monotonic()
    calls = []

    def fake(q, done):
        calls.append(q)
        if len(calls) == 1:
            return {"text": "Unable to retrieve data: no such column", "status": "error", "sql_query": ""}
        return {"text": "ok 42", "status": "success", "sql_query": "select 1"}

    with patch.object(o, "_execute_step", side_effect=fake):
        r = o._execute_step_with_retry("unique question for retry test", [])
    assert r["text"] == "ok 42" and len(calls) == 2 and "no such column" in calls[1]


def test_partial_failure_marks_step_failed_and_caps_confidence():
    o = _orc()
    plan = [{"sub_question": "good one", "reasoning": ""}, {"sub_question": "bad one", "reasoning": ""}]
    seen = {}
    def run(q, done):
        return ({"text": "revenue 100", "status": "success", "sql_query": "s", "last_result_rows": [{"revenue": 100}]}
                if q == "good one" else {"text": "boom", "status": "error", "sql_query": ""})
    def upd(db, inv_id, **kw): seen.update(kw)
    with patch.object(o, "_generate_plan", return_value=plan), \
         patch.object(o, "_get_business_context", return_value=""), \
         patch.object(o, "_execute_step_with_retry", side_effect=run), \
         patch.object(o, "_evaluate_step", return_value="f"), \
         patch.object(o, "_decide_next", return_value={"action": "continue"}), \
         patch.object(o, "_synthesise", return_value={"headline": "H", "summary": "S", "key_findings": ["Revenue 100"],
                                                      "recommendations": [], "confidence": "high"}), \
         patch("investigation_helpers.data_profile", return_value=""), \
         patch("investigation_orchestrator._update_investigation", side_effect=upd), \
         patch("investigation_orchestrator._insert_step", return_value=1), \
         patch("investigation_orchestrator._update_step") as us, \
         patch.object(InvestigationOrchestrator, "get_investigation", return_value={}):
        o._run_investigation("id", "q")
    assert seen["confidence"] == "medium"
    assert '"partial": true' in seen["evidence"]
    assert any(c.kwargs.get("status") == "failed" for c in us.call_args_list)


def test_clean_steps_independent_flag():
    st = _clean_steps([{"sub_question": "a", "independent": True}, "b"])
    assert st[0]["independent"] is True and st[1]["independent"] is False


def test_exports():
    inv = {"question": "q", "headline": "H", "summary": "S", "key_findings": ["a"],
           "recommendations": [{"action": "do", "rationale": "why", "priority": "high", "evidence_step": 2}],
           "steps": [{"step_number": 1, "sub_question": "x", "finding": "f"}]}
    assert "evidence: step 2" in h.to_markdown(inv)
    assert h.to_pdf(inv)[:4] == b"%PDF"
    assert "<h1>H</h1>" in h.to_html(inv)
