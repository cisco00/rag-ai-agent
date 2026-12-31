"""Regression tests for investigations that 'completed' with 'no investigation steps provided'."""
import asyncio
import pytest
from unittest.mock import patch, MagicMock

from investigation_orchestrator import InvestigationOrchestrator


def _orc():
    return InvestigationOrchestrator(org_id=1, user_id=None, conn_str="sqlite:///:memory:",
                                     schema_summary="t(a)")


def test_plan_accepts_strings_and_alt_keys():
    orc = _orc()
    raw = '{"steps": ["How many orders?", {"question": "By region?"}, {"nothing": 1}]}'
    with patch.object(orc, "_llm", return_value=raw):
        plan = orc._generate_plan("q", "", "")
    assert [p["sub_question"] for p in plan] == ["How many orders?", "By region?"]


def test_plan_falls_back_to_single_step():
    orc = _orc()
    with patch.object(orc, "_llm", return_value="not json"):
        plan = orc._generate_plan("why?", "", "")
    assert plan[0]["sub_question"] == "why?"


def test_step_prompt_keeps_core_system_prompt():
    """The enriched prompt replaces the agent's own prompt, so it must start from it."""
    orc = _orc()
    seen = {}

    async def fake_assemble(**kw):
        seen.update(kw)
        return kw["base_prompt"] + "\nCTX"

    agent = MagicMock()
    agent.run_query.return_value = {"text": "ok", "sql_query": "select 1", "status": "success"}
    import sys, types, context_assembler
    fake_main = types.ModuleType("main")
    fake_main.AnalyticsAgent = MagicMock(return_value=agent)
    A = fake_main.AnalyticsAgent
    with patch.object(context_assembler, "assemble_context", fake_assemble), \
         patch.dict(sys.modules, {"main": fake_main}):
        orc._execute_step("sub q", [])
    from config import get_agent_config
    assert seen["base_prompt"] == get_agent_config().system_prompt and seen["base_prompt"]
    assert A.call_args.kwargs["system_prompt_override"].endswith("CTX")


def test_investigation_fails_when_no_step_returns_data():
    orc = _orc()
    orc._precheck = lambda: None
    bad = {"text": "Unable to retrieve data for this step: boom", "sql_query": "", "status": "error",
           "last_result_rows": None}
    with patch.object(orc, "_get_business_context", return_value=""), \
         patch.object(orc, "_generate_plan", return_value=[{"sub_question": "a", "reasoning": ""}]), \
         patch.object(orc, "_execute_step", return_value=bad), \
         patch.object(orc, "_evaluate_step", return_value="x"), \
         patch.object(orc, "_synthesise") as syn, \
         patch("investigation_orchestrator._update_investigation"), \
         patch("investigation_orchestrator._insert_step", return_value=1), \
         patch("investigation_orchestrator._update_step"), \
         patch("models.get_db"):
        with pytest.raises(RuntimeError, match="could not get any data"):
            orc._run_investigation("inv", "q")
    syn.assert_not_called()


def test_completion_response_carries_usage():
    from llm_client import CompletionResponse, _usage
    r = CompletionResponse(choices=[], usage=_usage(10, 5))
    assert r.usage.total_tokens == 15
    assert CompletionResponse(choices=[]).usage is None


def test_last_insert_id_works_without_lastrowid():
    """PostgreSQL cursors have no lastrowid; the helper must fall back to lastval()."""
    from admin_sql import last_insert_id

    class NoRowId:
        @property
        def lastrowid(self):
            raise AttributeError("'Cursor' object has no attribute 'lastrowid'")

    class Conn:
        def execute(self, stmt):
            assert "lastval" in str(stmt)
            return MagicMock(scalar=lambda: 42)

    assert last_insert_id(Conn(), NoRowId()) == 42
    assert last_insert_id(Conn(), MagicMock(lastrowid=7)) == 7
