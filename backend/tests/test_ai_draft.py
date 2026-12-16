import json
import pytest
from tests.kb_env import kbenv  # noqa: F401


def fake(sql, expl="ok"):
    return lambda messages: json.dumps({"sql": sql, "explanation": expl})


def test_schema_lists_tables(kbenv):
    t = {x["name"]: x for x in kbenv.kb.list_schema(kbenv.org)}
    assert "orders" in t and any(c["name"] == "amount" for c in t["orders"]["columns"])


def test_segment_draft_validated_and_tested(kbenv):
    r = kbenv.kb.draft_sql(kbenv.org, "segment", "paid orders in the west", "orders",
                           llm=fake("region = 'West' AND status = 'paid'"))
    assert r["sql"].startswith("region") and r["table"] == "orders"


def test_goal_draft_runs_scalar(kbenv):
    r = kbenv.kb.draft_sql(kbenv.org, "goal", "total paid revenue", "orders",
                           llm=fake("SELECT SUM(amount) FROM orders WHERE status='paid'"))
    assert "SUM" in r["sql"]


def test_retry_after_bad_sql(kbenv):
    calls = []
    def llm(messages):
        calls.append(1)
        return json.dumps({"sql": "nope_col = 1" if len(calls) == 1 else "region = 'East'", "explanation": "x"})
    r = kbenv.kb.draft_sql(kbenv.org, "segment", "east", "orders", llm=llm)
    assert len(calls) == 2 and r["sql"] == "region = 'East'"


def test_unsafe_output_rejected(kbenv):
    with pytest.raises(ValueError):
        kbenv.kb.draft_sql(kbenv.org, "segment", "x", "orders", llm=fake("1=1; DROP TABLE orders"))
    with pytest.raises(ValueError):
        kbenv.kb.draft_sql(kbenv.org, "goal", "x", "orders", llm=fake("DELETE FROM orders"))


def test_unknown_table(kbenv):
    with pytest.raises(ValueError):
        kbenv.kb.draft_sql(kbenv.org, "goal", "x", "secrets", llm=fake("SELECT 1"))


def test_question_is_not_a_segment(kbenv):
    from knowledge import NotAGroup
    with pytest.raises(NotAGroup):
        kbenv.kb.draft_sql(kbenv.org, "segment", "How did the customer perform in each city", "orders",
                           llm=fake("region IS NOT NULL"))
    # model-detected question
    with pytest.raises(NotAGroup):
        kbenv.kb.draft_sql(kbenv.org, "segment", "revenue by region", "orders",
                           llm=lambda m: '{"not_a_group": true}')
    # a genuine group description still works, including ones starting with "which"
    r = kbenv.kb.draft_sql(kbenv.org, "segment", "which orders were refunded", "orders",
                           llm=fake("status = 'refunded'"))
    assert r["sql"] == "status = 'refunded'"


def test_goal_period_instruction_and_validation(kbenv):
    seen = {}
    def llm(messages):
        seen["sys"] = messages[0]["content"]
        return json.dumps({"sql": "SELECT SUM(amount) FROM orders WHERE created >= '2026-12-01'", "explanation": "x"})
    kbenv.kb.draft_sql(kbenv.org, "goal", "revenue", "orders", llm=llm, period="this_month", date_column="created")
    assert "current calendar month" in seen["sys"] and "created" in seen["sys"]
    with pytest.raises(ValueError):       # needs a date column
        kbenv.kb.draft_sql(kbenv.org, "goal", "revenue", "orders", llm=llm, period="this_month")
    with pytest.raises(ValueError):       # unknown column
        kbenv.kb.draft_sql(kbenv.org, "goal", "revenue", "orders", llm=llm, period="this_month", date_column="nope")
