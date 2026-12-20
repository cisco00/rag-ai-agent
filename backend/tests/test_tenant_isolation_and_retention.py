"""Organisation A must never see organisation B's notes, and housekeeping must only trim logs."""
import os
import types
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from tests.test_catalog import cat  # noqa: F401  (fixture)
from tests.kb_env import kbenv, run  # noqa: F401


def test_catalog_notes_and_column_descriptions_do_not_cross_organisations(cat):
    org2 = types.SimpleNamespace(id=2, name="Other Co")
    run(cat.c.save_table_meta("orders", cat.c.TableMetaIn(description="ORG1 SECRET", owner="a", tags=["x"]),
                              cat.env.org, cat.env.user))
    with cat.gdb() as s:
        s.add(cat.models.ColumnDescription(org_id=1, table_name="orders", column_name="region",
                                           description="ORG1 COLUMN SECRET", generated_by="manual"))
    # org 2 sees none of it, through the helpers the endpoints use
    assert cat.c._meta_map(2) == {}
    assert cat.c._desc_rows(2) == []
    assert cat.c._desc_rows(2, "orders") == []
    # and org 1 still does
    assert cat.c._meta_map(1)["orders"]["description"] == "ORG1 SECRET"
    assert len(cat.c._desc_rows(1, "orders")) == 1


def _db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path/'r.db'}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE activity_logs (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, action TEXT)"))
        c.execute(text("CREATE TABLE alert_history (id INTEGER PRIMARY KEY, triggered_at TEXT NOT NULL)"))
        c.execute(text("CREATE TABLE analytics_snapshots (id INTEGER PRIMARY KEY, created_at DATETIME NOT NULL)"))
        c.execute(text("CREATE TABLE business_goals (id INTEGER PRIMARY KEY, created_at TEXT)"))
    return eng


def test_retention_deletes_only_old_log_rows(tmp_path, monkeypatch):
    import retention
    eng = _db(tmp_path)
    now = datetime(2026, 12, 20, 12, 0, 0)
    old, new = now - timedelta(days=500), now - timedelta(days=5)
    with eng.begin() as c:
        for t, col in (("activity_logs", "created_at"), ("alert_history", "triggered_at")):
            c.execute(text(f"INSERT INTO {t}({col}) VALUES (:o), (:n)"),
                      {"o": old.strftime("%Y-%m-%d %H:%M:%S"), "n": new.strftime("%Y-%m-%d %H:%M:%S")})
        c.execute(text("INSERT INTO analytics_snapshots(created_at) VALUES (:o), (:n)"), {"o": old, "n": new})
        c.execute(text("INSERT INTO business_goals(created_at) VALUES (:o)"), {"o": old.isoformat()})
    out = retention.run(eng, now=now)
    assert out == {"activity_logs": 1, "alert_history": 1, "analytics_snapshots": 1}
    with eng.connect() as c:
        for t in ("activity_logs", "alert_history", "analytics_snapshots"):
            assert c.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() == 1
        assert c.execute(text("SELECT COUNT(*) FROM business_goals")).scalar() == 1  # user data untouched


def test_retention_env_override_and_zero_keeps_forever(tmp_path, monkeypatch):
    import retention
    eng = _db(tmp_path)
    now = datetime(2026, 12, 20)
    with eng.begin() as c:
        c.execute(text("INSERT INTO activity_logs(created_at) VALUES ('2026-12-01 00:00:00')"))
    monkeypatch.setenv("RETENTION_ACTIVITY_LOGS_DAYS", "0")
    assert "activity_logs" not in retention.run(eng, now=now)
    monkeypatch.setenv("RETENTION_ACTIVITY_LOGS_DAYS", "10")
    assert retention.run(eng, now=now)["activity_logs"] == 1


def test_retention_skips_missing_tables(tmp_path):
    import retention
    eng = create_engine(f"sqlite:///{tmp_path/'e.db'}")
    assert retention.run(eng) == {}
