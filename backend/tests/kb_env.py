"""Shared helper: isolated knowledge tables + a small 'customer' database."""
import sqlite3
import types

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def kbenv(tmp_path, monkeypatch):
    import knowledge as kb
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(kb, "admin_engine", eng)
    monkeypatch.setattr(kb, "SessionLocal", sessionmaker(bind=eng, autoflush=False))
    monkeypatch.setattr(kb, "_ready", False)

    data = tmp_path / "customer.db"
    con = sqlite3.connect(data)
    con.execute("create table orders(id integer primary key, region text, status text, amount real, created text)")
    con.executemany("insert into orders(region,status,amount,created) values (?,?,?,?)", [
        ("West", "paid", 100, "2026-12-01"), ("West", "refunded", 40, "2026-12-02"),
        ("East", "paid", 250, "2026-12-03"), ("East", "paid", 150, "2026-12-04"),
        ("North", "paid", None, "2026-12-04"), ("North", "paid", 90, "2026-11-01")])
    con.commit(); con.close()

    from database import DatabaseManager
    monkeypatch.setattr(kb, "_manager", lambda org: DatabaseManager(connection_string=f"sqlite:///{data}"))
    org = types.SimpleNamespace(id=1, api_key="k1", db_connection_string=f"sqlite:///{data}")
    other = types.SimpleNamespace(id=2, api_key="k2", db_connection_string=f"sqlite:///{data}")
    admin = {"id": 1, "email": "boss@acme.test", "role": "owner"}
    return types.SimpleNamespace(kb=kb, org=org, other=other, user=admin, db_path=str(data))


def run(coro):
    import asyncio
    return asyncio.run(coro)
