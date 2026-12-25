import os
import subprocess
import sys

import friendly_errors as fe


def test_raw_database_text_becomes_plain_language():
    out = fe.humanize("(psycopg.errors.UndefinedFunction) could not identify an equality operator for type json LINE 1: ...", 500)
    assert "JSON" in out and "psycopg" not in out and "LINE" not in out


def test_context_of_failed_to_is_kept():
    out = fe.humanize('Failed to create dashboard: (psycopg.errors.UniqueViolation) duplicate key value violates unique constraint "u"', 500)
    assert out.startswith("We couldn't create dashboard.") and "already exists" in out
    assert "psycopg" not in out and "constraint" not in out


def test_python_internals_never_reach_users():
    for e in (KeyError("secret_column"), TypeError("'NoneType' object is not subscriptable"),
              AttributeError("'NoneType' object has no attribute 'id'"), ValueError("invalid literal for int() with base 10: 'x'")):
        out = fe.humanize(e, 500, "ab12cd34")
        assert "NoneType" not in out and "KeyError" not in out and "secret_column" not in out and "literal" not in out
        assert "Ref ab12cd34" in out


def test_ai_provider_errors():
    assert "key was rejected" in fe.humanize("Error code: 401 - invalid x-api-key", 502)
    assert "usage limit" in fe.humanize("RESOURCE_EXHAUSTED: quota exceeded for metric", 502)
    assert "busy" in fe.humanize("(429) Too many requests, rate limit hit", 502)
    assert "too long" in fe.humanize("This model's maximum context length is 8192 tokens (400)", 502)


def test_files_and_network():
    assert "UTF-8" in fe.humanize("'utf-8' codec can't decode byte 0xff in position 0", 400)
    assert "valid Excel" in fe.humanize("BadZipFile: File is not a zip file", 400)
    assert "outside service" in fe.humanize("HTTPSConnectionPool: Max retries exceeded with url: /x (ReadTimeout)", 502)


def test_human_messages_are_left_alone():
    for msg in ("An account with this email already exists.", "Invalid role. Must be one of: [a, b]",
                "Dashboard not found.", "Your session has expired. Please log in again."):
        assert fe.humanize(msg, 400) == msg
    long_human = "Please choose a smaller file. " * 30
    assert fe.humanize(long_human, 413) == long_human.strip()


def test_status_prefix_from_wrapped_http_errors_is_removed():
    assert fe.strip_status_prefix("400: Invite token is invalid or has expired.") == "Invite token is invalid or has expired."
    assert fe.humanize("400: Invite token is invalid or has expired.", 400) == "Invite token is invalid or has expired."
    assert fe.strip_status_prefix("3 items failed") == "3 items failed"


def test_secrets_and_paths_are_not_echoed():
    out = fe.humanize('Traceback ... File "/app/secret.py", line 3 password=hunter2 postgresql://u:pw123@h/db', 500)
    assert "hunter2" not in out and "pw123" not in out and "/app/" not in out


def test_validation_errors_read_like_a_form():
    msg = fe.validation_message([
        {"loc": ["body", "email"], "msg": "value is not a valid email address", "type": "value_error"},
        {"loc": ["body", "password"], "msg": "String should have at least 8 characters", "type": "string_too_short"},
        {"loc": ["body", "display_name"], "msg": "Field required", "type": "missing"},
    ])
    assert msg == ("Please check these details: Email must be a valid email address; "
                   "Password must be at least 8 characters; Display name is required.")


def test_already_friendly_database_message_keeps_its_steps():
    import db_errors
    detail = db_errors.as_detail("password authentication failed for user 'x'")
    assert not fe.looks_raw(detail)


CODE = """
import asyncio, json
import api
from fastapi import HTTPException
from starlette.requests import Request

def req():
    return Request({"type": "http", "method": "POST", "path": "/x", "headers": [], "query_string": b"", "client": ("1.1.1.1", 1)})

async def main():
    r = await api.friendly_http_exception_handler(req(), HTTPException(status_code=500,
            detail="(psycopg.errors.UndefinedTable) relation \\"orders\\" does not exist LINE 1: select"))
    body = json.loads(r.body)
    assert r.status_code == 500 and "psycopg" not in body["detail"] and "table" in body["detail"].lower(), body
    assert "Ref " in body["detail"], body

    r = await api.friendly_http_exception_handler(req(), HTTPException(status_code=400, detail="400: Invite token is invalid."))
    assert json.loads(r.body)["detail"] == "Invite token is invalid."

    r = await api.friendly_http_exception_handler(req(), HTTPException(status_code=404, detail="Dashboard not found."))
    assert json.loads(r.body)["detail"] == "Dashboard not found."

    r = await api.friendly_http_exception_handler(req(), HTTPException(status_code=401, detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"}))
    assert r.headers.get("www-authenticate") == "Bearer"

    r = await api.generic_exception_handler(req(), KeyError("customer_ssn"))
    body = json.loads(r.body)
    assert r.status_code == 500 and "customer_ssn" not in body["detail"] and body["ref"]

asyncio.run(main())
"""


def test_server_handlers_rewrite_raw_errors_but_keep_headers_and_human_text():
    env = dict(os.environ, PYTHONPATH=".", ADMIN_DB_URL="sqlite:///:memory:", DISABLE_RETENTION="1")
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-1500:]
