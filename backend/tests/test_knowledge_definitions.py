import json
import pytest
from fastapi import HTTPException

from tests.kb_env import kbenv, run  # noqa: F401
from routers import knowledge as r


def test_condition_validation_blocks_injection():
    from knowledge import safe_condition, safe_identifier
    assert safe_condition("status = 'paid' AND amount > 10")
    for bad in ["1=1; DROP TABLE orders", "x=1 -- hi", "a IN (SELECT 1)", "1=1) UNION SELECT 1 --",
                "(a=1", "a='x", "", "a=1 /* c */"]:
        with pytest.raises(ValueError):
            safe_condition(bad)
    with pytest.raises(ValueError):
        safe_identifier("orders; drop table x")
    assert safe_identifier("main.orders")


def test_glossary_crud_is_org_scoped_and_blocks_duplicates(kbenv):
    t = run(r.create_term(r.TermIn(term="Revenue", definition="Paid orders minus refunds",
                                   sql_expression="SUM(amount) WHERE status='paid'", synonyms=["sales"]),
                          org=kbenv.org, user=kbenv.user))
    assert t["term"] == "Revenue" and t["synonyms"] == ["sales"]
    with pytest.raises(HTTPException) as e:
        run(r.create_term(r.TermIn(term="revenue", definition="x"), org=kbenv.org, user=kbenv.user))
    assert e.value.status_code == 409
    assert len(run(r.list_terms(org=kbenv.org, user=kbenv.user))) == 1
    assert run(r.list_terms(org=kbenv.other, user=kbenv.user)) == []           # other org sees nothing
    with pytest.raises(HTTPException):
        run(r.delete_term(t["id"], org=kbenv.other, user=kbenv.user))          # cannot delete across orgs
    run(r.delete_term(t["id"], org=kbenv.org, user=kbenv.user))
    assert run(r.list_terms(org=kbenv.org, user=kbenv.user)) == []


def test_definitions_block_reaches_the_prompt(kbenv):
    run(r.create_term(r.TermIn(term="Active customer", definition="Bought in the last 90 days",
                               synonyms=["live customer"]), org=kbenv.org, user=kbenv.user))
    run(r.create_segment(r.SegmentIn(name="West paid", table_name="orders",
                                     where_clause="region='West' AND status='paid'"), org=kbenv.org, user=kbenv.user))
    block = kbenv.kb.definitions_block(1)
    assert "Active customer" in block and "live customer" in block and "Bought in the last 90 days" in block
    assert 'Segment "West paid"' in block and "region='West'" in block
    assert kbenv.kb.definitions_block(2) == ""


def test_context_assembler_injects_definitions(kbenv):
    import asyncio, context_assembler
    run(r.create_term(r.TermIn(term="Churn", definition="No order in 60 days"), org=kbenv.org, user=kbenv.user))
    out = asyncio.run(context_assembler.assemble_context("BASE", 1, 1, "sqlite://"))
    assert out.startswith("BASE") and "Churn" in out and "No order in 60 days" in out


def test_segment_preview_and_save(kbenv):
    body = r.SegmentIn(name="East", table_name="orders", where_clause="region = 'East'")
    p = run(r.preview_segment(body, org=kbenv.org, user=kbenv.user))
    assert p["matching"] == 2 and p["total"] == 6 and p["share_pct"] == 33.3 and len(p["sample"]) == 2
    s = run(r.create_segment(body, org=kbenv.org, user=kbenv.user))
    assert s["table_name"] == "orders"
    assert [x["name"] for x in run(r.list_segments(org=kbenv.org, user=kbenv.user))] == ["East"]


def test_segment_rejects_bad_input(kbenv):
    for body in (r.SegmentIn(name="x", table_name="orders", where_clause="1=1; DROP TABLE orders"),
                 r.SegmentIn(name="x", table_name="orders; --", where_clause="1=1"),
                 r.SegmentIn(name="x", table_name="no_such_table", where_clause="a=1"),
                 r.SegmentIn(name="x", table_name="orders", where_clause="nope = 1")):
        with pytest.raises(HTTPException) as e:
            run(r.create_segment(body, org=kbenv.org, user=kbenv.user))
        assert e.value.status_code == 400
    assert run(r.list_segments(org=kbenv.org, user=kbenv.user)) == []
