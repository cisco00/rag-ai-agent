"""
Unit tests for InsightEngine.

The InsightEngine interacts with:
  1. An org's data DB (db_manager / agent) — mocked with MagicMock
  2. The admin SQLite DB (admin engine from models.engine) — in-memory via conftest

We focus on the pure-logic and storage paths — metric discovery heuristics,
threshold comparison, _store_insight(), deduplication, and suppression.
"""
import json
import uuid
import pytest
from unittest.mock import MagicMock, patch, PropertyMock


# ---------------------------------------------------------------------------
# Import engine (conftest patches models.engine before this)
# ---------------------------------------------------------------------------
from insight_engine import InsightEngine, KPI_KEYWORDS, DATE_KEYWORDS


# ---------------------------------------------------------------------------
# Helpers — fake db_manager and agent
# ---------------------------------------------------------------------------

def _make_db_manager(tables=None, schema=None, query_result=None):
    """Return a MagicMock that looks like a DatabaseManager."""
    dm = MagicMock()
    dm.list_tables.return_value = tables or ["sales"]
    dm.describe_table.return_value = schema or [
        ("revenue", "REAL"),
        ("created_at", "DATETIME"),
    ]
    dm.execute_query.return_value = query_result or [{"val": 100.0}]
    # Expose a SQLAlchemy engine-like dialect attribute
    dm.engine = MagicMock()
    dm.engine.dialect.name = "sqlite"
    return dm


def _make_agent(text="{}"):
    agent = MagicMock()
    agent.run_query.return_value = {"text": text}
    return agent


def _make_engine(db_manager=None, agent=None, **kwargs):
    defaults = dict(
        db_manager=db_manager or _make_db_manager(),
        agent=agent or _make_agent(),
        org_id=99,
        threshold_pct=10.0,
        lookback_days=7,
        conn_str="sqlite:///:memory:",
        schema_summary="",
    )
    defaults.update(kwargs)
    return InsightEngine(**defaults)


# ---------------------------------------------------------------------------
# Metric discovery
# ---------------------------------------------------------------------------

class TestDiscoverKeyMetrics:
    def test_numeric_kpi_column_discovered(self):
        dm = _make_db_manager(
            tables=["orders"],
            schema=[("revenue", "REAL"), ("id", "INTEGER")],
        )
        eng = _make_engine(db_manager=dm)
        metrics = eng._discover_key_metrics()
        columns = [m["column"] for m in metrics]
        # 'revenue' matches a KPI keyword; 'id' does not
        assert "revenue" in columns

    def test_non_kpi_column_excluded(self):
        dm = _make_db_manager(
            tables=["logs"],
            schema=[("message", "TEXT"), ("note", "TEXT")],
        )
        eng = _make_engine(db_manager=dm)
        metrics = eng._discover_key_metrics()
        assert metrics == []

    def test_date_column_propagated(self):
        dm = _make_db_manager(
            tables=["sales"],
            schema=[
                ("revenue", "FLOAT"),
                ("created_at", "DATETIME"),
            ],
        )
        eng = _make_engine(db_manager=dm)
        metrics = eng._discover_key_metrics()
        assert any(m.get("date_column") == "created_at" for m in metrics)

    def test_multiple_tables_scanned(self):
        dm = MagicMock()
        dm.list_tables.return_value = ["sales", "users"]
        dm.describe_table.side_effect = [
            [("revenue", "REAL")],
            [("signups", "INTEGER")],
        ]
        dm.engine = MagicMock()
        dm.engine.dialect.name = "sqlite"
        eng = _make_engine(db_manager=dm)
        metrics = eng._discover_key_metrics()
        tables = {m["table"] for m in metrics}
        assert "sales" in tables
        assert "users" in tables

    def test_discovery_error_returns_empty(self):
        dm = MagicMock()
        dm.list_tables.side_effect = Exception("DB offline")
        dm.engine = MagicMock()
        dm.engine.dialect.name = "sqlite"
        eng = _make_engine(db_manager=dm)
        # Should not raise
        metrics = eng._discover_key_metrics()
        assert metrics == []

    def test_max_metrics_cap(self):
        """run_watchdog caps columns at MAX_METRICS_PER_RUN (applied in watchdog, not discovery)."""
        # _discover_key_metrics returns all; the cap is applied in run_watchdog
        big_schema = [(f"revenue_{i}", "REAL") for i in range(30)]
        dm = _make_db_manager(tables=["big_table"], schema=big_schema)
        eng = _make_engine(db_manager=dm)
        # Verify the cap constant is sane
        assert InsightEngine.MAX_METRICS_PER_RUN > 0
        assert InsightEngine.MAX_METRICS_PER_RUN <= 50


# ---------------------------------------------------------------------------
# KPI and date keyword lists
# ---------------------------------------------------------------------------

class TestKeywordLists:
    def test_kpi_keywords_non_empty(self):
        assert len(KPI_KEYWORDS) > 0

    def test_date_keywords_non_empty(self):
        assert len(DATE_KEYWORDS) > 0

    @pytest.mark.parametrize("kw", ["revenue", "sales", "churn", "mrr"])
    def test_common_kpi_keywords_present(self, kw):
        assert kw in KPI_KEYWORDS

    @pytest.mark.parametrize("kw", ["date", "created_at", "timestamp"])
    def test_common_date_keywords_present(self, kw):
        assert kw in DATE_KEYWORDS


# ---------------------------------------------------------------------------
# _store_insight() — returns a UUID, record lands in the admin DB
# ---------------------------------------------------------------------------

class TestStoreInsight:
    def _store_one(self, org_id=99, change_pct=30.0):
        eng = _make_engine(org_id=org_id)
        metric = {"table": "sales", "column": "revenue"}
        explanation = {
            "headline": "Revenue spiked",
            "explanation": "Big spike",
            "likely_causes": ["promotion"],
            "severity": "high",
            "recommended_action": "Review campaign ROI",
        }
        return eng._store_insight(metric, change_pct, explanation), eng

    def test_returns_uuid_string(self):
        result, _ = self._store_one()
        # Should be a parseable UUID
        uuid.UUID(result)

    def test_record_retrievable_from_admin_db(self):
        insight_id, eng = self._store_one(org_id=1001)
        insights = eng.get_all_insights()
        ids = [i["id"] for i in insights]
        assert insight_id in ids

    def test_severity_stored(self):
        insight_id, eng = self._store_one(org_id=1002)
        insights = eng.get_all_insights()
        match = next(i for i in insights if i["id"] == insight_id)
        assert match["severity"] == "high"

    def test_change_pct_stored(self):
        insight_id, eng = self._store_one(org_id=1003, change_pct=42.5)
        insights = eng.get_all_insights()
        match = next(i for i in insights if i["id"] == insight_id)
        assert abs(match["change_pct"] - 42.5) < 0.1


# ---------------------------------------------------------------------------
# _has_recent_duplicate()
# ---------------------------------------------------------------------------

class TestHasRecentDuplicate:
    def test_no_duplicate_when_empty(self):
        eng = _make_engine(org_id=5000)
        result = eng._has_recent_duplicate("sales", "revenue")
        assert result is False

    def test_duplicate_detected_after_insert(self):
        eng = _make_engine(org_id=5001)
        metric = {"table": "sales", "column": "revenue"}
        explanation = {
            "headline": "h",
            "explanation": "e",
            "likely_causes": [],
            "severity": "low",
            "recommended_action": "",
        }
        eng._store_insight(metric, 15.0, explanation)
        assert eng._has_recent_duplicate("sales", "revenue") is True

    def test_no_cross_org_duplicate(self):
        eng_a = _make_engine(org_id=6000)
        eng_b = _make_engine(org_id=6001)
        metric = {"table": "orders", "column": "count"}
        explanation = {"headline": "h", "explanation": "e", "likely_causes": [], "severity": "low", "recommended_action": ""}
        eng_a._store_insight(metric, 20.0, explanation)
        # eng_b sees its own org — no duplicate
        assert eng_b._has_recent_duplicate("orders", "count") is False


# ---------------------------------------------------------------------------
# Suppression
# ---------------------------------------------------------------------------

class TestSuppression:
    def test_suppress_and_retrieve(self):
        eng = _make_engine(org_id=7000)
        eng.suppress_metric("sales", "revenue")
        suppressions = eng.get_suppressions()
        assert any(s["metric_table"] == "sales" and s["metric_column"] == "revenue"
                   for s in suppressions)

    def test_unsuppress_removes_entry(self):
        eng = _make_engine(org_id=7001)
        eng.suppress_metric("sales", "revenue")
        eng.unsuppress_metric("sales", "revenue")
        suppressions = eng.get_suppressions()
        assert not any(s["metric_table"] == "sales" and s["metric_column"] == "revenue"
                        for s in suppressions)

    def test_duplicate_suppress_is_idempotent(self):
        eng = _make_engine(org_id=7002)
        eng.suppress_metric("sales", "revenue")
        eng.suppress_metric("sales", "revenue")  # should not raise
        suppressions = eng.get_suppressions()
        matches = [s for s in suppressions
                   if s["metric_table"] == "sales" and s["metric_column"] == "revenue"]
        assert len(matches) == 1


# ---------------------------------------------------------------------------
# mark_seen() / get_unseen_count()
# ---------------------------------------------------------------------------

class TestMarkSeen:
    def test_unseen_count_increases_after_store(self):
        eng = _make_engine(org_id=8000)
        before = eng.get_unseen_count()
        metric = {"table": "t", "column": "revenue"}
        explanation = {"headline": "h", "explanation": "e", "likely_causes": [], "severity": "low", "recommended_action": ""}
        eng._store_insight(metric, 12.0, explanation)
        assert eng.get_unseen_count() == before + 1

    def test_mark_seen_decreases_count(self):
        eng = _make_engine(org_id=8001)
        metric = {"table": "t", "column": "revenue"}
        explanation = {"headline": "h", "explanation": "e", "likely_causes": [], "severity": "low", "recommended_action": ""}
        iid = eng._store_insight(metric, 12.0, explanation)
        before = eng.get_unseen_count()
        eng.mark_seen(iid)
        assert eng.get_unseen_count() == before - 1

    def test_mark_all_seen(self):
        eng = _make_engine(org_id=8002)
        metric = {"table": "t", "column": "revenue"}
        explanation = {"headline": "h", "explanation": "e", "likely_causes": [], "severity": "low", "recommended_action": ""}
        eng._store_insight(metric, 10.0, explanation)
        eng._store_insight(metric, 11.0, explanation)
        eng.mark_all_seen()
        assert eng.get_unseen_count() == 0


# ---------------------------------------------------------------------------
# AUTO_INVESTIGATE_PCT constant
# ---------------------------------------------------------------------------

class TestAutoInvestigatePct:
    def test_threshold_at_25(self):
        assert InsightEngine.AUTO_INVESTIGATE_PCT == 25.0

    def test_threshold_above_normal_threshold(self):
        eng = _make_engine(threshold_pct=10.0)
        assert InsightEngine.AUTO_INVESTIGATE_PCT > eng.threshold_pct


# ---------------------------------------------------------------------------
# run_watchdog() — integration path with mocked DB
# ---------------------------------------------------------------------------

class TestRunWatchdog:
    def test_no_insights_when_no_metrics(self):
        dm = _make_db_manager(tables=["logs"], schema=[("message", "TEXT")])
        eng = _make_engine(db_manager=dm, org_id=9000)
        before = eng.get_unseen_count()
        eng.run_watchdog()
        after = eng.get_unseen_count()
        assert after == before  # nothing detected

    def test_insight_stored_when_anomaly_detected(self):
        dm = _make_db_manager(
            tables=["sales"],
            schema=[("revenue", "REAL"), ("created_at", "DATE")],
        )
        # recent much higher than baseline → big anomaly
        dm.execute_query.side_effect = [
            [{"val": 200.0}],  # recent
            [{"val": 100.0}],  # baseline (100% change)
        ]
        ai_response = json.dumps({
            "headline": "Revenue doubled",
            "explanation": "Big spike",
            "likely_causes": ["promotion"],
            "severity": "medium",
            "recommended_action": "Review",
        })
        agent = _make_agent(text=ai_response)
        eng = _make_engine(db_manager=dm, agent=agent, org_id=9001, threshold_pct=10.0)

        before = eng.get_unseen_count()
        with patch.object(eng, "_trigger_auto_investigation"):  # don't fire real investigation
            eng.run_watchdog()
        after = eng.get_unseen_count()
        assert after > before

    def test_suppressed_metric_skipped(self):
        dm = _make_db_manager(
            tables=["sales"],
            schema=[("revenue", "REAL")],
        )
        dm.execute_query.return_value = [{"val": 500.0}]
        agent = _make_agent()
        eng = _make_engine(db_manager=dm, agent=agent, org_id=9002, threshold_pct=0.1)
        eng.suppress_metric("sales", "revenue")

        before = eng.get_unseen_count()
        eng.run_watchdog()
        assert eng.get_unseen_count() == before  # suppressed — no new insight

    def test_below_threshold_no_insight(self):
        dm = _make_db_manager(
            tables=["sales"],
            schema=[("revenue", "REAL")],
        )
        # 1% change — below 10% threshold
        dm.execute_query.side_effect = [
            [{"val": 101.0}],
            [{"val": 100.0}],
        ]
        eng = _make_engine(db_manager=dm, org_id=9003, threshold_pct=10.0)
        before = eng.get_unseen_count()
        eng.run_watchdog()
        assert eng.get_unseen_count() == before
