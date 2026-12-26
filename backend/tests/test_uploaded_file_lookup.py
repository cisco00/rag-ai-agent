import os
import sqlite3
import types


CODE = """
import os, sqlite3, sys, tempfile, types
d = tempfile.mkdtemp()
os.environ["VELA_DATA_DIR"] = d
import dependencies as dep

org = types.SimpleNamespace(api_key="key_abc123", db_connection_string=None)
sqlite3.connect(os.path.join(d, "file_db_key_abc123.sqlite")).close()
dep.FILE_DB_CACHE.pop(org.api_key, None)                      # what a restart does
got = dep.get_org_connection_string(org, prefer_file_db=True)
assert got == "sqlite:///" + os.path.join(d, "file_db_key_abc123.sqlite"), got

other = types.SimpleNamespace(api_key="key_zzz", db_connection_string=None)
assert dep.get_org_connection_string(other, prefer_file_db=True) is None
"""


def test_uploaded_file_is_found_again_after_a_restart_and_absent_files_stay_absent():
    import subprocess, sys
    env = dict(os.environ, PYTHONPATH=".", ADMIN_DB_URL="sqlite:///:memory:", DISABLE_RETENTION="1")
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-1200:]


def test_no_database_message_tells_people_what_to_do():
    import friendly_errors as fe
    for raw in ("No database configured.", "No database configured for this organization.", "No database or file configured for this organization."):
        out = fe.rewrite_known(raw)
        assert "Upload a file or connect a database" in out and "upload it again" in out
    assert fe.rewrite_known("Dashboard not found.") == "Dashboard not found."
