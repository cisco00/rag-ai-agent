"""Sign-up and the lazily-created tables must work on Postgres (SQLite-only SQL used to break them)."""
import json, os, subprocess, sys
import pytest
from sqlalchemy import create_engine, text

PG = os.getenv("TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG, reason="TEST_PG_URL not set")


def test_registration_and_lazy_schemas_on_postgres():
    eng = create_engine(PG, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text("DROP SCHEMA public CASCADE")); c.execute(text("CREATE SCHEMA public"))
    env = dict(os.environ, ADMIN_DB_URL=PG, PYTHONPATH=".")
    p = subprocess.run([sys.executable, "tests/pg_register_flow.py"], env=env, capture_output=True, text=True, timeout=240)
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT=")), None)
    assert line, p.stdout[-800:] + p.stderr[-1500:]
    res = json.loads(line[7:])
    for k in ("register_individual", "login_individual", "register_org", "register_first_user", "login_org_user"):
        assert res[k][0] < 400, f"{k}: {res[k]}"
    assert res["investigation_schema"] is True and res["recommendations_schema"] is True
