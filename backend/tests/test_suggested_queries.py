import asyncio, os, subprocess, sys

CODE = r'''
import sys, asyncio, time
sys.path.insert(0, ".")
import routers.analytics as A

P = A._parse_suggestions
assert P('{"queries": ["What is the average price by smoker?", "Q2 long enough question here?"]}') == ["What is the average price by smoker?", "Q2 long enough question here?"]
assert P('```json\n{"queries": ["A long enough question one?"]}\n```') == ["A long enough question one?"]
assert P('Sure! ["Question number one is here?", "Question number two is here?"] hope it helps') [0].startswith("Question number one")
cut = '{"queries": ["How do smoking status and BMI category impact the average insurance price?", "What is the avera'
assert P(cut) == ["How do smoking status and BMI category impact the average insurance price?"]
assert P("1. What are the top regions by revenue?\n2. Which month sold the most units?") [0].startswith("What are the top")
assert P("garbage") == []

fb = A._fallback_suggestions("Table: insurance_data (age INT, bmi REAL)\nTable: claims (id INT)")
assert fb and all(q.endswith(("?", ".")) for q in fb) and len(fb) <= 4 and "insurance data" in fb[0]
assert A._fallback_suggestions("")[0]

# timeouts fall back instead of hanging, and good answers are cached
import types
class Slow:
    def chat_completion(self, **k): time.sleep(3); raise RuntimeError("late")
class Good:
    calls = 0
    def chat_completion(self, **k):
        Good.calls += 1
        m = types.SimpleNamespace(content='{"queries": ["Question A is long enough?", "Question B is long enough?"]}')
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=m)])
org = types.SimpleNamespace(id=1, api_key="k")
A.get_org_connection_string = lambda o: "sqlite:///x"
A.get_cached_schema_summary = lambda c: "Table: sales (a INT)"
import config, llm_client
config.get_agent_config = lambda: types.SimpleNamespace(model_provider="p", model_name="m")
A._SUGGESTION_TIMEOUT = 0.5
llm_client.get_llm_client = lambda *a, **k: Slow()
t = time.time(); r = asyncio.run(A.get_suggested_queries(org)); assert time.time() - t < 2.5 and r.queries and "sales" in r.queries[0]
llm_client.get_llm_client = lambda *a, **k: Good()
A._SUGGESTION_TIMEOUT = 5
r1 = asyncio.run(A.get_suggested_queries(org)); r2 = asyncio.run(A.get_suggested_queries(org))
assert r1.queries == r2.queries == ["Question A is long enough?", "Question B is long enough?"] and Good.calls == 1
print("OK")
'''


def test_suggested_queries(tmp_path):
    env = dict(os.environ, PYTHONPATH=".", ADMIN_DB_URL=f"sqlite:///{tmp_path}/a.db", VELA_DATA_DIR=str(tmp_path))
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=180)
    assert "OK" in p.stdout, p.stdout[-600:] + p.stderr[-1800:]
