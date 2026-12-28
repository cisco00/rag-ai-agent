import os, subprocess, sys

CODE = """
import asyncio, json
import api


async def status_of(xff, peer="10.9.9.9"):
    body = json.dumps({"email": "nobody@example.com", "password": "x"}).encode()
    headers = [(b"host", b"t"), (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    if xff:
        headers.append((b"x-forwarded-for", xff.encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/auth/login", "raw_path": b"/auth/login", "query_string": b"", "root_path": "",
             "headers": headers, "client": (peer, 1), "server": ("t", 80)}
    sent, done = {}, False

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


async def main():
    # one visitor (real address 1.1.1.1, with a forged left-hand entry) hits the limit...
    a = [await status_of(f"{i}.6.6.6, 1.1.1.1") for i in range(7)]
    assert a[-1] == 429, a
    # ...a different visitor behind the same proxy is unaffected
    assert await status_of("2.2.2.2") != 429
    # and forging the left-hand entry doesn't reset the first visitor's limit
    assert await status_of("9.9.9.9, 1.1.1.1") == 429

asyncio.run(main())
"""


def test_rate_limits_are_per_visitor_behind_a_proxy():
    env = dict(os.environ, PYTHONPATH=".", ADMIN_DB_URL="sqlite:///:memory:", DISABLE_RETENTION="1")
    env.pop("ENVIRONMENT", None)
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-1500:]
