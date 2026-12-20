import pytest
from sqlalchemy import create_engine, text

from admin_sql import AdminConn, _named, try_ddl


def test_placeholders_and_quotes():
    sql, bind = _named("SELECT '?' AS q, a FROM t WHERE x = ? AND y = ?", [1, "z"])
    assert sql == "SELECT '?' AS q, a FROM t WHERE x = :p0 AND y = :p1" and bind == {"p0": 1, "p1": "z"}
    with pytest.raises(ValueError):
        _named("SELECT ?", [])


def test_adapter_roundtrip_and_rollback(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/a.db")
    with AdminConn(eng) as c:
        c.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, k TEXT UNIQUE, v TEXT);")
        c.execute("INSERT INTO t (k, v) VALUES (?, ?)", ["a", "1"])
        c.execute("INSERT INTO t (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", ["a", "2"])
    with AdminConn(eng) as c:
        assert c.execute("SELECT v FROM t WHERE k = ?", ["a"]).fetchone() == {"v": "2"}
        assert c.execute("SELECT * FROM t WHERE k = ?", ["nope"]).fetchone() is None
    with pytest.raises(RuntimeError):
        with AdminConn(eng) as c:
            c.execute("INSERT INTO t (k, v) VALUES (?, ?)", ["b", "x"])
            raise RuntimeError("boom")
    with AdminConn(eng) as c:
        assert c.execute("SELECT COUNT(*) AS n FROM t").fetchone()["n"] == 1      # rolled back


def test_try_ddl_failure_does_not_poison_the_transaction(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/b.db")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE t (a INTEGER)"))
        assert try_ddl(conn, "ALTER TABLE t ADD COLUMN b TEXT") is True
        assert try_ddl(conn, "ALTER TABLE t ADD COLUMN b TEXT") is False          # already exists
        conn.execute(text("INSERT INTO t (a, b) VALUES (1, 'ok')"))               # transaction still usable
    with eng.connect() as conn:
        assert conn.execute(text("SELECT b FROM t")).scalar() == "ok"


def test_database_password_is_never_logged():
    import subprocess, sys, os
    code = (
        "import models\n"
        "o = models._safe_url('postgresql+psycopg://user:s3cr3t-pass@host.example/db?sslmode=require')\n"
        "assert 's3cr3t-pass' not in o and '***' in o and 'host.example' in o, o\n"
        "assert models._safe_url('sqlite:///./admin.db') == 'sqlite:///./admin.db'\n"
        "assert 's3cr3t' not in models._safe_url('not a url s3cr3t')\n"
    )
    env = dict(os.environ, PYTHONPATH=".", ADMIN_DB_URL="sqlite:///:memory:")
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-800:]
