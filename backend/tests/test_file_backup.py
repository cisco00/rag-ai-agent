import os, subprocess, sys

CODE = r'''
import os, sys, sqlite3
sys.path.insert(0, ".")
from cryptography.fernet import Fernet

class FakeS3:
    def __init__(s): s.objs = {}
    def put_object(s, Bucket, Key, Body): s.objs[(Bucket, Key)] = Body
    def get_object(s, Bucket, Key):
        import io
        if (Bucket, Key) not in s.objs:
            e = Exception("nope"); e.response = {"Error": {"Code": "NoSuchKey"}}; raise e
        return {"Body": io.BytesIO(s.objs[(Bucket, Key)])}

# 1. not configured -> off, and never crashes
for k in ("BACKUP_S3_BUCKET", "BACKUP_S3_KEY_ID", "BACKUP_S3_SECRET"): os.environ.pop(k, None)
import file_backup as fb
assert fb.enabled() is False and fb.backup_all() == {"enabled": False}

# 2. configured but no ENCRYPTION_KEY -> refuses (backups would be unreadable later)
os.environ.update(BACKUP_S3_BUCKET="b", BACKUP_S3_KEY_ID="k", BACKUP_S3_SECRET="s")
os.environ.pop("ENCRYPTION_KEY", None)
assert fb.enabled() is False

# 3. full cycle
os.environ["ENCRYPTION_KEY"] = Fernet.generate_key().decode()
assert fb.enabled() is True
data = os.environ["VELA_DATA_DIR"]
key = "orgKEY_abc123"
path = fb._local_path(key)
con = sqlite3.connect(path); con.execute("create table sales(region text, amt int)"); con.execute("insert into sales values ('SECRETREGION', 42)"); con.commit(); con.close()
fake = FakeS3()
assert fb.backup_path(path, fake) is True
(bk, objkey), blob = next(iter(fake.objs.items()))
assert "orgKEY" not in objkey and "abc123" not in objkey          # name is hashed
assert b"SECRETREGION" not in blob and b"SQLite" not in blob       # encrypted + compressed
os.unlink(path)
assert not os.path.exists(path)
assert fb.restore_if_missing(key, fake) == path
con = sqlite3.connect(path); assert con.execute("select amt from sales").fetchone() == (42,); con.close()
# nothing to restore for an unknown org
assert fb.restore_if_missing("other_org", fake) is None
# existing file is left alone
assert fb.restore_if_missing(key, fake) == path

# 4. too large is skipped
os.environ["BACKUP_MAX_MB"] = "0.000001"
fake2 = FakeS3(); assert fb.backup_path(path, fake2) is False and not fake2.objs
os.environ["BACKUP_MAX_MB"] = "100"

# 4b. a failing bucket is reported, not raised
class Boom(FakeS3):
    def put_object(s, **k): raise RuntimeError("down")
assert fb.backup_path(path, Boom()) is False and "RuntimeError" in fb.status()["last_error"]

# 5. the lookup used by queries restores a wiped file
os.unlink(path)
import dependencies as d
class Org: api_key = key; db_connection_string = None
fb._client = lambda: fake
d.FILE_DB_CACHE.clear()
conn = d.get_org_connection_string(Org(), prefer_file_db=True)
assert conn == f"sqlite:///{path}" and os.path.exists(path)
print("OK")
'''


def test_file_backup_cycle(tmp_path):
    env = dict(os.environ, VELA_DATA_DIR=str(tmp_path), PYTHONPATH=".", ADMIN_DB_URL=f"sqlite:///{tmp_path}/a.db")
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=180)
    assert "OK" in p.stdout, p.stdout[-600:] + p.stderr[-1500:]


HEADER_CODE = r'''
import os, sys, threading, http.server
sys.path.insert(0, ".")
seen = []
class H(http.server.BaseHTTPRequestHandler):
    def do_PUT(s):
        seen.append({k.lower(): v for k, v in s.headers.items()})
        s.rfile.read(int(s.headers.get("content-length", 0) or 0))
        s.send_response(200); s.send_header("ETag", '"x"'); s.send_header("content-length", "0"); s.end_headers()
    def do_GET(s):
        s.send_response(200); s.send_header("content-length", "2"); s.end_headers(); s.wfile.write(b"ok")
    def do_DELETE(s):
        s.send_response(204); s.send_header("content-length", "0"); s.end_headers()
    def log_message(*a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(BACKUP_S3_BUCKET="b", BACKUP_S3_KEY_ID="k", BACKUP_S3_SECRET="s", ENCRYPTION_KEY="x" * 43 + "=",
                  BACKUP_S3_ENDPOINT=f"http://127.0.0.1:{srv.server_port}", BACKUP_S3_REGION="us-west-004")
import file_backup as fb
r = fb.diagnose()
assert r["ok"], r
h = seen[0]
# Backblaze B2 rejects these headers, which newer boto3 sends by default
assert not any("checksum" in k for k in h), h
# unreachable endpoint and missing settings are explained in plain words
os.environ["BACKUP_S3_ENDPOINT"] = "http://127.0.0.1:1"
r = fb.diagnose(); assert not r["ok"] and "endpoint" in r["problem"].lower(), r
for k in ("BACKUP_S3_KEY_ID",): os.environ.pop(k)
r = fb.diagnose(); assert "BACKUP_S3_KEY_ID" in r["problem"], r
print("OK")
'''


def test_no_checksum_headers_and_plain_diagnosis(tmp_path):
    env = dict(os.environ, PYTHONPATH=".", VELA_DATA_DIR=str(tmp_path), ADMIN_DB_URL=f"sqlite:///{tmp_path}/a.db")
    p = subprocess.run([sys.executable, "-c", HEADER_CODE], env=env, capture_output=True, text=True, timeout=180)
    assert "OK" in p.stdout, p.stdout[-600:] + p.stderr[-1800:]
