"""usage_tracker and org_context_manager used a hard-coded admin.db file. They must use the configured admin database."""
import os

import pytest
from sqlalchemy import create_engine, inspect

import admin_sql
import db_migrate


@pytest.fixture
def adm(tmp_path, monkeypatch):
    pg = os.getenv("TEST_PG_URL")
    url = pg or f"sqlite:///{tmp_path}/adm.db"
    eng = create_engine(url)
    if pg:
        from sqlalchemy import text
        with eng.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
    db_migrate.upgrade(eng)
    import models
    monkeypatch.setattr(models, "engine", eng)           # AdminConn() picks models.engine up lazily
    monkeypatch.chdir(tmp_path)                          # a stray ./admin.db would show up here
    return eng


def test_usage_tracker_writes_to_the_admin_database(adm, tmp_path):
    import usage_tracker as ut
    ut.ensure_usage_tables()
    ut.record_usage(7, "gpt-4o-mini", "openai", 100, 50)
    s = ut.get_usage_summary(7, days=7)
    assert s["totals"]["total_queries"] == 1
    assert ut.get_top_models(7)[0]["model"] == "gpt-4o-mini"
    assert ut.get_top_models(8) == []                                            # another organisation sees nothing
    assert not (tmp_path / "admin.db").exists()                                  # no stray file


def test_org_context_uses_the_admin_database(adm, tmp_path):
    from org_context_manager import OrgContextManager
    m = OrgContextManager(1)
    m.add_context("active customer", "bought in the last 90 days")
    m.add_context("active customer", "bought in the last 60 days")             # upsert
    entries = m.get_all_context()
    assert len(entries) == 1 and "60" in entries[0]["definition"]
    assert OrgContextManager(2).get_all_context() == []                          # tenant isolation
    assert not (tmp_path / "admin.db").exists()
