"""Run in a subprocess by test_postgres_registration.py (needs a fresh process: models binds the DB at import)."""
import os, sys, json
sys.path.insert(0, ".")
os.environ["DISABLE_RETENTION"] = "1"
os.environ.setdefault("ENCRYPTION_KEY", "x" * 43 + "=")
from fastapi.testclient import TestClient
import api
out = {}
with TestClient(api.app, raise_server_exceptions=False) as c:
    def rec(n, r): out[n] = [r.status_code, "" if r.status_code < 400 else r.text[:300]]
    pw = "Str0ng!Passw0rd#1"
    rec("register_individual", c.post("/workspaces/register-individual", json={"email": "solo@example.com", "password": pw, "display_name": "Solo"}))
    rec("login_individual", c.post("/auth/login", json={"email": "solo@example.com", "password": pw}))
    r = c.post("/auth/register", json={"name": "Acme Co", "email": "boss@acme.com"}); rec("register_org", r)
    key = (r.json() or {}).get("api_key", "")
    rec("register_first_user", c.post("/auth/register-first-user", json={"email": "boss@acme.com", "password": pw, "display_name": "Boss"}, headers={"X-API-Key": key}))
    rec("login_org_user", c.post("/auth/login", json={"email": "boss@acme.com", "password": pw}))
import investigation_orchestrator as io, recommendations_engine as re_
io._schema_initialized = False; io._ensure_schema()
re_._schema_initialized = False; re_._ensure_schema()
out["investigation_schema"] = io._schema_initialized
out["recommendations_schema"] = re_._schema_initialized
print("RESULT=" + json.dumps(out))
