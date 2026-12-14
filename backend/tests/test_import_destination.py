"""Uploads go to the platform store unless the user explicitly opts in to the connected database."""
import ast
import pathlib
import types

import pytest

SRC = (pathlib.Path(__file__).resolve().parent.parent / "routers" / "data.py").read_text()


def _load_helpers():
    tree = ast.parse(SRC)
    names = {"_resolve_import_target"}
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    import os, threading
    from typing import Optional
    from fastapi import HTTPException
    ns = {"os": os, "Optional": Optional, "HTTPException": HTTPException,
          "FILE_DB_CACHE": {}, "FILE_DB_CACHE_LOCK": threading.Lock()}
    exec(compile(ast.Module(body=body, type_ignores=[]), "data_helpers", "exec"), ns)
    return ns


def _consent_ns():
    return _load_helpers()


def _org(conn="postgresql://u:p@host/db"):
    return types.SimpleNamespace(api_key="abc123", db_connection_string=conn)


def test_default_is_platform_and_never_returns_connected_db():
    ns = _load_helpers()
    org = _org()
    for dest in (None, "", "platform", "PLATFORM"):
        conn, is_platform = ns["_resolve_import_target"](org, dest)
        assert is_platform and conn.startswith("sqlite:///") and "postgresql" not in conn
    assert ns["FILE_DB_CACHE"]["abc123"] == conn


def test_connected_requires_explicit_choice_and_a_configured_db():
    ns = _load_helpers()
    with pytest.raises(Exception) as e:           # chosen but no consent -> refused
        ns["_resolve_import_target"](_org(), "connected")
    assert e.value.status_code == 403
    conn, is_platform = ns["_resolve_import_target"](_org(), "connected", True)
    assert conn == "postgresql://u:p@host/db" and not is_platform
    with pytest.raises(Exception) as e:
        ns["_resolve_import_target"](_org(conn=None), "connected", True)
    assert e.value.status_code == 400


def test_unknown_destination_rejected():
    ns = _load_helpers()
    with pytest.raises(Exception) as e:
        ns["_resolve_import_target"](_org(), "elsewhere")
    assert e.value.status_code == 400


def test_all_write_endpoints_resolve_target_and_never_write_org_db_directly():
    for fn in ("import_file_to_database", "import_multiple_files", "import_from_api", "clean_and_import_api"):
        start = SRC.index(f"async def {fn}")
        nxt = SRC.find("\n@router.", start)
        body = SRC[start:nxt]
        assert "_resolve_import_target(" in body, fn
        assert "DatabaseManager(connection_string=org.db_connection_string)" not in body, fn


def test_scheduler_refresh_stays_on_platform_unless_source_is_connected():
    src = (pathlib.Path(__file__).resolve().parent.parent / "scheduler.py").read_text()
    assert "details.get('destination') == 'platform'" in src
    assert "DatabaseManager(connection_string=target_conn)" in src
    assert "DatabaseManager(connection_string=org.db_connection_string)\n                success = db_manager.load_dataframe(df, source.table_name" not in src
