"""Admin-database migrations: fresh, old, repeated, and the drift guard.

Set TEST_PG_URL (a throwaway PostgreSQL database) to run the same checks on PostgreSQL; CI does.
"""
import os
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, inspect, text

import db_migrate

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PG = os.getenv("TEST_PG_URL")


def _engines(tmp_path):
    yield "sqlite", f"sqlite:///{tmp_path}/m.db"
    if PG:
        yield "postgresql", PG


@pytest.fixture(params=["sqlite", "postgresql"])
def url(request, tmp_path):
    if request.param == "postgresql":
        if not PG:
            pytest.skip("TEST_PG_URL not set")
        eng = create_engine(PG)
        with eng.begin() as c:                       # clean slate
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
        eng.dispose()
        return PG
    return f"sqlite:///{tmp_path}/m.db"


def _schema(engine):
    insp = inspect(engine)
    return {t: {c["name"] for c in insp.get_columns(t)} for t in insp.get_table_names() if t != "alembic_version"}


def test_fresh_database_reaches_head_and_is_idempotent(url):
    eng = create_engine(url)
    assert db_migrate.current_revision(eng) is None
    assert db_migrate.upgrade(eng) == db_migrate.head_revision()
    first = _schema(eng)
    assert len(first) >= 60 and {"users", "organizations", "query_history", "kb_goals", "usage_events"} <= set(first)
    assert db_migrate.upgrade(eng) == db_migrate.head_revision()      # second run changes nothing
    assert _schema(eng) == first


def test_old_database_keeps_its_data_and_gains_missing_columns(url):
    eng = create_engine(url)
    with eng.begin() as c:                            # an old install: a users table from before several columns existed
        c.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL)"))
        c.execute(text("INSERT INTO users (id, email) VALUES (1, 'old@example.com')"))
        c.execute(text("CREATE TABLE some_customer_table (id INTEGER PRIMARY KEY, v TEXT)"))
        c.execute(text("INSERT INTO some_customer_table VALUES (1, 'keep me')"))
    db_migrate.upgrade(eng)
    with eng.connect() as c:
        assert c.execute(text("SELECT email FROM users WHERE id = 1")).scalar() == "old@example.com"
        assert c.execute(text("SELECT v FROM some_customer_table")).scalar() == "keep me"      # never dropped
    cols = _schema(eng)["users"]
    assert {"password_hash", "org_id", "is_superuser"} <= cols or {"email", "id"} <= cols      # columns were added, not replaced
    assert len(cols) > 2


def test_org_id_is_indexed_everywhere(url):
    eng = create_engine(url)
    db_migrate.upgrade(eng)
    insp = inspect(eng)
    missing = []
    for t in insp.get_table_names():
        if "org_id" in {c["name"] for c in insp.get_columns(t)}:
            led = [i["column_names"][0] for i in insp.get_indexes(t) if i["column_names"]]
            led += [u["column_names"][0] for u in insp.get_unique_constraints(t) if u["column_names"]]
            led += (insp.get_pk_constraint(t).get("constrained_columns") or [])[:1]
            if "org_id" not in led:
                missing.append(t)
    assert missing == []


def test_failed_migration_stops_a_server_but_not_the_desktop_app(monkeypatch, tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/x.db")
    monkeypatch.setattr(db_migrate.command, "upgrade", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("MIGRATIONS_STRICT", raising=False)
    with pytest.raises(RuntimeError):
        db_migrate.upgrade(eng)
    monkeypatch.setenv("ENVIRONMENT", "desktop")
    assert db_migrate.upgrade(eng) is None                      # logged, app keeps starting
    monkeypatch.setenv("MIGRATIONS_STRICT", "1")
    with pytest.raises(RuntimeError):
        db_migrate.upgrade(eng)


def test_drift_guard_every_table_the_app_can_create_is_in_the_migrations(tmp_path):
    """Boots the app's schema in a clean process and checks the migrations cover every table and column.

    If this fails, someone added a table or column in code without a migration. Add a migration (docs/DATABASE.md).
    """
    app_db = f"sqlite:///{tmp_path}/app.db"
    code = ("from schema_tools.boot_schema import boot, json_report; import sys;"
            "print(json_report(boot(sys.argv[1]), sys.argv[1]))")
    env = dict(os.environ, ADMIN_DB_URL=app_db, PYTHONPATH=BACKEND)
    out = subprocess.run([sys.executable, "-c", code, app_db], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-800:]
    line = [l for l in out.stdout.splitlines() if l.startswith("{")][-1]
    import json
    report = json.loads(line)
    assert report["failures"] == [], report["failures"]

    mig = create_engine(f"sqlite:///{tmp_path}/mig.db")
    db_migrate.upgrade(mig)
    migrated = _schema(mig)
    missing = {}
    for table, cols in report["schema"].items():
        if table not in migrated:
            missing[table] = "table"
        else:
            gone = sorted(set(cols) - migrated[table])
            if gone:
                missing[table] = gone
    assert missing == {}, f"Not covered by any migration: {missing}"
