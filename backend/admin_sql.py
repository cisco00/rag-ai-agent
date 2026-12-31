"""A tiny DB-API-style adapter over the admin database (whatever ADMIN_DB_URL points at: SQLite or PostgreSQL).

Some older modules were written against raw sqlite3 with `?` placeholders and a hard-coded admin.db path, so on
PostgreSQL (Railway) or in the desktop data folder they quietly read and wrote a stray local file. They now use
this adapter, which keeps their code shape (`with admin_conn() as c: c.execute(sql, [..]).fetchall()`) but runs on
the real admin engine. Rows are plain dicts.
"""
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text


def _named(sql: str, params: Optional[Sequence[Any]]):
    """Turn `?` placeholders into :p0, :p1 … (ignoring any `?` inside quotes)."""
    out, bind, i, quote = [], {}, 0, None
    for ch in sql:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        elif ch == "?":
            out.append(f":p{i}")
            i += 1
        else:
            out.append(ch)
    vals = list(params or [])
    if len(vals) != i:
        raise ValueError(f"SQL expects {i} parameter(s) but {len(vals)} were given")
    for n, v in enumerate(vals):
        bind[f"p{n}"] = v
    return "".join(out), bind


class _Result:
    def __init__(self, res):
        self._res = res
        self.rowcount = getattr(res, "rowcount", -1)

    def fetchall(self) -> List[Dict[str, Any]]:
        return [dict(r._mapping) for r in self._res.fetchall()] if self._res.returns_rows else []

    def fetchone(self) -> Optional[Dict[str, Any]]:
        if not self._res.returns_rows:
            return None
        r = self._res.fetchone()
        return dict(r._mapping) if r is not None else None


class AdminConn:
    """Context manager: one transaction, committed on success and rolled back on error."""

    def __init__(self, engine=None):
        if engine is None:
            import models
            engine = models.engine
        self._engine = engine
        self._ctx = None
        self._conn = None

    def __enter__(self) -> "AdminConn":
        self._ctx = self._engine.begin()
        self._conn = self._ctx.__enter__()
        return self

    def __exit__(self, *exc):
        return self._ctx.__exit__(*exc)

    def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> _Result:
        stmt, bind = _named(sql, params)
        return _Result(self._conn.execute(text(stmt), bind))

    def executescript(self, script: str) -> None:
        for stmt in [s.strip() for s in script.split(";")]:
            if stmt:
                self._conn.execute(text(stmt))

    def commit(self) -> None:      # kept for old call sites; the transaction commits when the block exits
        pass


def admin_conn() -> AdminConn:
    return AdminConn()


def try_ddl(conn, sql: str) -> bool:
    """Run one DDL statement that may legitimately fail (e.g. the column already exists).

    On PostgreSQL a failed statement aborts the whole surrounding transaction, so every later statement fails too.
    A savepoint confines the failure to this one statement. Works on SQLite as well. Returns True if it ran.
    """
    sp = conn.begin_nested()
    try:
        conn.execute(text(sql))
        sp.commit()
        return True
    except Exception:
        sp.rollback()
        return False


def serial_pk(engine=None) -> str:
    """`id` column definition: SERIAL on PostgreSQL, INTEGER PRIMARY KEY AUTOINCREMENT on SQLite."""
    if engine is None:
        import models
        engine = models.engine
    return "SERIAL PRIMARY KEY" if engine.dialect.name == "postgresql" else "INTEGER PRIMARY KEY AUTOINCREMENT"


def portable_ddl(sql: str, engine=None) -> str:
    """Rewrite SQLite-flavoured CREATE TABLE text so Postgres accepts it (no-op on SQLite)."""
    import re
    if engine is None:
        import models
        engine = models.engine
    if engine.dialect.name != "postgresql":
        return sql
    sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "SERIAL PRIMARY KEY", sql, flags=re.I)
    sql = re.sub(r"\bDATETIME\b", "TIMESTAMP", sql, flags=re.I)
    return sql


def last_insert_id(conn, result) -> Optional[int]:
    """Id of the row just inserted with *conn*. Call it inside the same transaction, before commit.

    `result.lastrowid` only exists on SQLite; on PostgreSQL (psycopg) it raises AttributeError, which made
    every insert that relied on it fail on Railway/Neon.
    """
    try:
        v = result.lastrowid
        if v:
            return int(v)
    except Exception:
        pass
    return conn.execute(text("SELECT lastval()")).scalar()
