import os
import subprocess
import sys

CODE = """
import asyncio, json
import api


async def status_of(path):
    body = json.dumps({}).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", b"t"), (b"content-type", b"application/json"),
                         (b"content-length", str(len(body)).encode())],
             "client": ("1.2.3.4", 1), "server": ("t", 80)}
    sent = {}
    done = False

    async def receive():
        nonlocal done
        if not done:
            done = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)

    async def send(m):
        if m["type"] == "http.response.start":
            sent["status"] = m["status"]

    await api.app(scope, receive, send)
    return sent["status"]


one = asyncio.run(status_of("/auth/login"))
two = asyncio.run(status_of("//auth/login"))
assert one != 405, one
assert two == one, (one, two)
"""


def test_double_leading_slash_is_routed_like_single():
    env = dict(os.environ, PYTHONPATH=".", ADMIN_DB_URL="sqlite:///:memory:", DISABLE_RETENTION="1")
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-1200:]
