"""After uploading a file, asking a question must use it (no 'no data to query yet')."""
import os, subprocess, sys

CODE = r'''
import os, sys
sys.path.insert(0, ".")
os.environ["DISABLE_RETENTION"] = "1"
from fastapi.testclient import TestClient
import api, dependencies as d

class Org:  # minimal stand-in
    def __init__(self, key, conn=None): self.api_key, self.db_connection_string = key, conn

with TestClient(api.app, raise_server_exceptions=False) as c:
    pw = "Str0ng!Passw0rd#1"
    key = c.post("/auth/register", json={"name": "UpCo", "email": "u@x.com"}).json()["api_key"]
    r = c.post("/auth/register-first-user", json={"email": "u@x.com", "password": pw}, headers={"X-API-Key": key})
    H = {"Authorization": "Bearer " + r.json()["access_token"], "X-API-Key": key}
    assert c.post("/import", files={"file": ("sales.csv", "a,b\n1,2\n", "text/csv")}, headers=H).status_code == 200
    up = d.get_org_connection_string(Org(key), prefer_file_db=True)
    assert up and "file_db_" in up
    # default: uploaded file is used when no database is connected
    assert d.resolve_query_connection(Org(key)) == up
    # a connected database wins by default, but either can be forced
    assert d.resolve_query_connection(Org(key, "postgresql://h/db")) == "postgresql://h/db"
    assert d.resolve_query_connection(Org(key, "postgresql://h/db"), use_file=True) == up
    assert d.resolve_query_connection(Org(key, "postgresql://h/db"), use_file=False) == "postgresql://h/db"
    # and a restart (empty in-memory note) still finds it
    d.FILE_DB_CACHE.clear()
    assert d.resolve_query_connection(Org(key)) == up
    # the real route no longer says there is no data
    for path in ("/query",):
        r = c.post(path, json={"query": "how many rows in sales"}, headers=H)
        assert "no data to query yet" not in r.text and "No database configured" not in r.text, r.text[:300]
print("OK")
'''


def test_query_uses_uploaded_file(tmp_path):
    env = dict(os.environ, ADMIN_DB_URL=f"sqlite:///{tmp_path}/a.db", VELA_DATA_DIR=str(tmp_path), PYTHONPATH=".")
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=240)
    assert "OK" in p.stdout, p.stdout[-600:] + p.stderr[-1500:]
