"""Tests for the BI Overview KPI + top-anomaly helpers (real SQLite, no mocks)."""
import sqlite3
from datetime import datetime, timedelta

import pytest

from bi_kpis import compute_kpis, pick_top_anomaly
from database import DatabaseManager
from insight_engine import InsightEngine


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "kpi.db"
    con = sqlite3.connect(path)
    con.execute("create table sales(id integer primary key, order_date date, revenue real, churn_rate real, note text)")
    con.execute("create table nodates(id integer primary key, revenue real)")
    today = datetime.utcnow().date()
    # 21 days: previous 7 days earn 100/day, latest 7 days earn 150/day
    for i in range(21):
        day = today - timedelta(days=20 - i)
        rev = 100.0 if i < 14 else 150.0
        con.execute("insert into sales(order_date, revenue, churn_rate) values (?,?,?)",
                    (day.isoformat(), rev, 0.10 if i < 14 else 0.05))
    con.commit(); con.close()
    manager = DatabaseManager(connection_string=f"sqlite:///{path}")
    yield manager
    manager.close()


def _metrics(db):
    return InsightEngine(db, None, 1)._discover_key_metrics()


def test_revenue_kpi_totals_and_trend(db):
    kpis = {k["label"]: k for k in compute_kpis(db, _metrics(db))}
    rev = kpis["Revenue"]
    assert rev["aggregation"] == "total"
    assert rev["value"] == 150.0 * 7
    assert rev["previous"] == 100.0 * 7
    assert rev["change_pct"] == 50.0
    assert rev["higher_is_better"] is True
    assert len(rev["spark"]) == 14 and rev["spark"][-1] == 150.0
    assert rev["period_days"] == 7


def test_rate_columns_are_averaged_and_lower_is_better(db):
    churn = next(k for k in compute_kpis(db, _metrics(db)) if k["label"] == "Churn Rate")
    assert churn["aggregation"] == "average"
    assert churn["value"] == pytest.approx(0.05)
    assert churn["change_pct"] == -50.0
    assert churn["higher_is_better"] is False


def test_tables_without_a_date_column_are_ignored(db):
    assert all(k["table"] == "sales" for k in compute_kpis(db, _metrics(db)))


def test_headline_metrics_come_first_and_cap_applies(db):
    kpis = compute_kpis(db, _metrics(db), max_kpis=1)
    assert [k["label"] for k in kpis] == ["Revenue"]


def test_failing_metric_is_skipped_not_fatal(db):
    bad = {"table": "missing", "column": "revenue", "date_column": "order_date"}
    kpis = compute_kpis(db, [bad] + _metrics(db))
    assert any(k["table"] == "sales" for k in kpis)


def test_no_metrics_gives_empty_list(db):
    assert compute_kpis(db, []) == []


# ── top anomaly ──────────────────────────────────────────────────────────────

def _ins(id, severity, pct, seen=0, days_ago=1):
    ts = (datetime.utcnow() - timedelta(days=days_ago)).isoformat()
    return {"id": id, "headline": f"h-{id}", "severity": severity,
            "change_pct": pct, "seen": seen, "created_at": ts}


def test_top_anomaly_prefers_unseen_then_severity_then_swing():
    picked = pick_top_anomaly([
        _ins("seen-high", "high", 90, seen=1),
        _ins("unseen-low", "low", 99),
        _ins("unseen-med-big", "medium", -60),
        _ins("unseen-med-small", "medium", 10),
    ])
    assert picked["id"] == "unseen-med-big"


def test_top_anomaly_ignores_old_insights():
    assert pick_top_anomaly([_ins("old", "high", 80, days_ago=40)]) is None


def test_top_anomaly_none_when_empty():
    assert pick_top_anomaly([]) is None
