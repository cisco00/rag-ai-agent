import sys
import types

import pytest
from fastapi import HTTPException

from tests.kb_env import kbenv, run  # noqa: F401

SLOW = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 900000000) "
        "SELECT COUNT(*) FROM c")


def test_slow_query_is_stopped(kbenv):
    from database import DatabaseManager, QueryExecutionError
    db = DatabaseManager(connection_string=f"sqlite:///{kbenv.db_path}")
    import time
    t0 = time.time()
    with pytest.raises(QueryExecutionError) as e:
        db.execute_query(SLOW, validate=False, timeout_s=1)
    assert time.time() - t0 < 10
    assert "took longer than 1 seconds" in str(e.value)
    # a normal query is unaffected by the limit
    assert db.execute_query("SELECT COUNT(*) AS n FROM orders", timeout_s=5)[0]["n"] == 6


def test_goal_with_slow_metric_is_marked_cannot_check(kbenv, monkeypatch):
    monkeypatch.setenv("KB_QUERY_TIMEOUT_S", "1")
    import database
    orig = database.DatabaseManager.execute_query
    # the validator may not allow recursive CTEs: skip validation for this probe only
    monkeypatch.setattr(database.DatabaseManager, "execute_query",
                        lambda self, sql, validate=True, **kw: orig(self, sql, validate=False, **kw))
    g = types.SimpleNamespace(metric_sql=SLOW, target_value=1, direction="at_least", warn_pct=10,
                              last_status=None, last_value=None, last_error=None, last_checked=None)
    kbenv.kb.check_goal(kbenv.org, g)
    assert g.last_status == "error" and "took longer" in g.last_error


def test_investigation_steps_run_with_the_users_row_rules(monkeypatch):
    import investigation_orchestrator as io
    seen = {}

    class FakeDB: row_policies = None
    class FakeAgent:
        def __init__(self, **kw): self.db = FakeDB()
        def run_query(self, q, h):
            seen["policies"] = self.db.row_policies
            return {"text": "ok", "sql_query": "", "status": "success", "last_result_rows": None}
        def close(self): pass

    fake_main = types.ModuleType("main"); fake_main.AnalyticsAgent = FakeAgent
    monkeypatch.setitem(sys.modules, "main", fake_main)
    import row_policy
    monkeypatch.setattr(row_policy, "load_row_policies",
                        lambda org_id, role, user_id: {"orders": ["region = 'West'"]} if user_id == 5 else {})
    monkeypatch.setattr(io, "_ensure_schema", lambda: None)

    orc = io.InvestigationOrchestrator(org_id=1, user_id=5, conn_str="sqlite://", user_role="viewer")
    orc._execute_step("how are sales", [])
    assert seen["policies"] == {"orders": ["region = 'West'"]}

    seen.clear()                                    # system-started: organisation-wide
    io.InvestigationOrchestrator(org_id=1, user_id=None, conn_str="sqlite://")._execute_step("x", [])
    assert seen["policies"] is None

    def boom(*a, **k): raise RuntimeError("rules unavailable")
    monkeypatch.setattr(row_policy, "load_row_policies", boom)
    out = io.InvestigationOrchestrator(org_id=1, user_id=5, conn_str="sqlite://")._execute_step("x", [])
    assert out["status"] == "error"                 # fails closed


def test_restricted_user_cannot_open_others_investigations(kbenv, monkeypatch):
    from routers import investigations as inv
    monkeypatch.setattr(kbenv.kb, "user_has_data_rules", lambda org, user: True)
    me = {"id": 5, "role": "viewer"}
    inv._guard_owner(kbenv.org, me, 5)              # own: fine
    for owner in (9, None):
        with pytest.raises(HTTPException) as e:
            inv._guard_owner(kbenv.org, me, owner)
        assert e.value.status_code == 403
    monkeypatch.setattr(kbenv.kb, "user_has_data_rules", lambda org, user: False)
    inv._guard_owner(kbenv.org, me, 9)              # unrestricted users keep org-wide visibility
