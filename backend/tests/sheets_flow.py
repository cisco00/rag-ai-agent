"""Run in a subprocess by test_google_sheets.py (models binds the DB at import)."""
import os, sys, json, sqlite3, tempfile
sys.path.insert(0, ".")
os.environ["DISABLE_RETENTION"] = "1"
os.environ.setdefault("ENCRYPTION_KEY", "x" * 43 + "=")
from unittest import mock
from sqlalchemy import text
from fastapi.testclient import TestClient
import api, google_sheets as g
out = {}
with TestClient(api.app, raise_server_exceptions=False) as c:
    pw = "Str0ng!Passw0rd#1"
    r = c.post("/auth/register", json={"name": "ShCo", "email": "sh@x.com"}); key = r.json()["api_key"]
    r = c.post("/auth/register-first-user", json={"email": "sh@x.com", "password": pw}, headers={"X-API-Key": key})
    H = {"Authorization": "Bearer " + r.json()["access_token"], "X-API-Key": key}
    d = tempfile.mkdtemp(); p = d + "/d.db"
    k = sqlite3.connect(p); k.execute("create table t(a int,b text,c real)")
    k.executemany("insert into t values (?,?,?)", [(i, None if i == 2 else "x", i + .5) for i in range(1, 6)]); k.commit(); k.close()
    from models import SessionLocal, Organization
    db = SessionLocal(); o = db.query(Organization).filter(Organization.api_key == key).first()
    o.db_connection_string = f"sqlite:///{p}"; db.commit(); db.close()

    base = {"name": "n", "spreadsheet_id": "SID", "access_token": "tok-A", "refresh_token": "tok-R"}
    out["drop_rejected"] = c.post("/sheets/syncs", json={**base, "query_text": "drop table t"}, headers=H).status_code
    out["multi_rejected"] = c.post("/sheets/syncs", json={**base, "query_text": "select 1; delete from t"}, headers=H).status_code
    out["bad_cron"] = c.post("/sheets/syncs", json={**base, "query_text": "select * from t", "cron_schedule": "nonsense"}, headers=H).status_code
    r = c.post("/sheets/syncs", json={**base, "query_text": "select * from t", "cron_schedule": "0 8 * * *"}, headers=H)
    out["create"] = r.status_code; sync = r.json()["sync"]; sid = sync["id"]
    out["create_hides_tokens"] = "access_token" not in sync
    with g.admin_engine.connect() as cn:
        raw = cn.execute(text("select access_token, refresh_token from sheet_syncs where id=:i"), {"i": sid}).fetchone()
    out["tokens_encrypted_at_rest"] = raw[0].startswith("gAAAAA") and raw[1].startswith("gAAAAA") and "tok-A" not in raw[0]
    out["tokens_roundtrip"] = g.get_sync(sid, sync["org_id"])["access_token"] == "tok-A"
    from scheduler import scheduler
    out["job_scheduled"] = scheduler.get_job(f"sheet_sync_{sid}") is not None

    cap = {}
    class WS:
        def clear(s): pass
        def update(s, rows, cell, value_input_option=None): cap["rows"] = rows
        def format(s, *a, **k): pass
    class SS:
        def worksheet(s, n): return WS()
    class Cl:
        def __init__(s, **k): pass
        def open_by_key(s, i): return SS()
    with mock.patch("gspread.Client", Cl), mock.patch("google_sheets._build_credentials", lambda a, b: object()), \
         mock.patch("google.auth.transport.requests.AuthorizedSession", lambda cr: object()):
        r = c.post(f"/sheets/syncs/{sid}/run", headers=H)
        out["run"] = r.status_code
        out["rows"] = cap.get("rows")
        g.MAX_SYNC_ROWS = 3
        r = c.post(f"/sheets/syncs/{sid}/run", headers=H)
        out["capped_rows"] = len(cap["rows"]) - 1
        out["capped_flag"] = r.json().get("truncated")
        g.MAX_SYNC_ROWS = 50000
    out["status_saved"] = g.get_sync(sid, sync["org_id"])["last_run_status"].startswith("success")

    # sign-in state
    ar = c.get("/sheets/auth-url", headers=H)
    out["auth_url_no_google"] = ar.status_code   # 503 when Google isn't configured on the server
    st = g.make_state(sync["org_id"])
    out["state_ok"] = g.check_state(st, sync["org_id"])
    out["state_other_org"] = g.check_state(st, sync["org_id"] + 1)
    out["state_tampered"] = g.check_state(st[:-4] + "AAAA", sync["org_id"])
    out["exchange_bad_state"] = c.post("/sheets/exchange-code", json={"code": "x", "state": "nope"}, headers=H).status_code

    out["delete"] = c.delete(f"/sheets/syncs/{sid}", headers=H).status_code
    out["job_removed"] = scheduler.get_job(f"sheet_sync_{sid}") is None
print("RESULT=" + json.dumps(out))
