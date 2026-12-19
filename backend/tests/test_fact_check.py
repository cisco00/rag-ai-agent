import json

import fact_check as fc
from tests.kb_env import kbenv, run  # noqa: F401

ROWS = [
    {"category": "cool_stuff", "revenue": 40981.48, "units": 71, "avg_price": 577.20, "rating": 4.54},
    {"category": "pcs", "revenue": 4792.00, "units": 8, "avg_price": 599.00, "rating": 4.25},
    {"category": "perfumaria", "revenue": 4026.51, "units": 15, "avg_price": 268.43, "rating": 3.67},
    {"category": "moveis_decoracao", "revenue": 2502.01, "units": 43, "avg_price": 58.19, "rating": 2.90},
]


# ── layer 1 ──
def test_correct_numbers_pass_including_derived_ones():
    t = ("cool_stuff made $40,981.48 at an average of $577.20 and a 4.54/5.00 rating. "
         "That is 8.5x the revenue of pcs ($4,792.00). pcs has the highest average price at $599.00.")
    n = fc.check_numbers(t, ROWS)
    assert n["ran"] and n["unverified"] == [] and n["mismatches"] == [] and n["rankings"] == []
    assert n["verified"] >= 5


def test_share_of_total_is_recognised():
    total = sum(r["revenue"] for r in ROWS)
    share = round(100 * 40981.48 / total, 1)
    assert fc.check_numbers(f"cool_stuff is {share}% of sales.", ROWS)["unverified"] == []


def test_invented_figure_is_unverified_and_estimates_are_not():
    n = fc.check_numbers("This unlocks $15,000 of new spend. It could add an estimated $9,150 (assumption: linear).", ROWS)
    assert [u["figure"] for u in n["unverified"]] == ["$15,000"]


def test_right_number_on_the_wrong_category():
    n = fc.check_numbers("pcs generated $40,981.48 in revenue.", ROWS)
    assert n["mismatches"] and "cool_stuff" in n["mismatches"][0]["message"]


def test_wrong_ranking_claim():
    n = fc.check_numbers("perfumaria has the highest customer satisfaction.", ROWS)
    assert n["rankings"]
    assert not fc.check_numbers("cool_stuff has the highest customer satisfaction.", ROWS)["rankings"]
    assert fc.check_numbers("moveis_decoracao has the lowest rating.", ROWS)["rankings"] == []


def test_data_notes_block_and_no_rows_are_ignored():
    t = "DATA QUALITY NOTES\nOnly 232 of $99,999 items.\n\n1. DIRECT ANSWER\ncool_stuff made $40,981.48."
    assert fc.check_numbers(t, ROWS)["unverified"] == []
    assert fc.check_numbers("It made $1,234,567.", None)["ran"] is False
    assert fc.quick_check("It made $1,234,567.", []) is None


# ── layer 2 ──
def test_sql_rules():
    assert fc.sql_rule_issues("revenue by region", "SELECT a.x FROM a JOIN b")                       # no join condition
    assert not fc.sql_rule_issues("revenue by region", "SELECT a.x FROM a JOIN b ON a.id=b.id")
    assert fc.sql_rule_issues("how many customers bought last month", "SELECT COUNT(*) FROM c JOIN o ON c.id=o.cid")
    assert not fc.sql_rule_issues("how many unique customers", "SELECT COUNT(DISTINCT c.id) FROM c JOIN o ON c.id=o.cid")
    assert any("time period" in i for i in fc.sql_rule_issues("revenue last month", "SELECT SUM(amount) FROM orders"))
    assert not fc.sql_rule_issues("revenue last month", "SELECT SUM(amount) FROM orders WHERE created >= '2026-11-01'")
    assert any("top" in i for i in fc.sql_rule_issues("top 5 products", "SELECT product, SUM(x) FROM s GROUP BY product"))
    assert not fc.sql_rule_issues("top 5 products", "SELECT product FROM s GROUP BY product ORDER BY 1 LIMIT 5")


def test_sql_model_review_adds_concerns_and_survives_failure():
    ok = lambda m: json.dumps({"verdict": "concern", "issues": ["Counts orders, not customers."]})
    r = fc.check_sql("customers per city", "SELECT city, COUNT(*) FROM o GROUP BY city", llm=ok)
    assert r["reviewed"] and "Counts orders, not customers." in r["issues"]

    def boom(m): raise RuntimeError("provider down")
    assert fc.check_sql("x", "SELECT 1", llm=boom)["reviewed"] is False
    assert fc.check_sql("x", "SELECT 1", llm=lambda m: json.dumps({"verdict": "ok", "issues": []}))["issues"] == []


# ── layer 3 ──
def test_only_causal_sentences_become_claims():
    t = ("cool_stuff made $40,981.48. moveis_decoracao has a 2.90 rating, indicating heavy shipping damage. "
         "perfumaria may suffer from scent friction, a hypothesis. Sales rose.")
    assert fc.extract_claims(t) == ["moveis_decoracao has a 2.90 rating, indicating heavy shipping damage."]


def test_claim_check_flags_unsupported_and_sends_rows():
    seen = {}

    def llm(msgs):
        seen["user"] = msgs[1]["content"]
        return json.dumps({"results": [{"i": 0, "verdict": "not_supported", "reason": "No damage data in the rows."}]})
    r = fc.check_claims("moveis_decoracao has a 2.90 rating, indicating heavy shipping damage.", ROWS, llm)
    assert r["checked"] == 1 and r["flagged"][0]["verdict"] == "not_supported"
    assert "moveis_decoracao" in seen["user"]
    assert fc.check_claims("Sales rose in November and fell in December.", ROWS, llm)["ran"] is False


def test_summary_status_levels():
    clean = fc.summarize(fc.check_numbers("cool_stuff made $40,981.48.", ROWS))
    assert clean["status"] == "ok" and clean["verified_figures"] == 1
    warn = fc.summarize(fc.check_numbers("It unlocks $15,000 of spend.", ROWS))
    assert warn["status"] == "warn"
    bad = fc.summarize(fc.check_numbers("pcs generated $40,981.48.", ROWS))
    assert bad["status"] == "issues" and bad["flags"][0]["kind"] == "number"


# ── endpoint ──
def test_endpoint_runs_all_layers_and_hides_rows_from_restricted_users(kbenv, monkeypatch):
    from routers import fact_check as ep
    monkeypatch.setattr(ep.kb, "user_has_data_rules", lambda o, u: False)
    sent = []
    monkeypatch.setattr("llm_client.simple_completion", lambda m, **k: (sent.append(m), json.dumps({"verdict": "ok", "issues": [], "results": []}))[1])
    body = ep.FactCheckIn(question="revenue by region", response="West made $100.00. East made $400.00, indicating strong demand.",
                          sql_query="SELECT region, SUM(amount) AS revenue FROM orders GROUP BY region")
    out = ep._work(kbenv.org, kbenv.user, body)
    assert out["numbers_checked"] and out["sql_checked"] and out["sql_reviewed"] and out["claims_checked"] == 1
    assert len(sent) == 2                                                      # SQL review + claim check

    sent.clear()
    monkeypatch.setattr(ep.kb, "user_has_data_rules", lambda o, u: True)
    out = ep._work(kbenv.org, kbenv.user, body)
    assert out["claims_checked"] == 0 and not out["numbers_checked"]
    assert len(sent) == 1 and "Sample rows" not in sent[0][1]["content"]       # no row data goes to the model
