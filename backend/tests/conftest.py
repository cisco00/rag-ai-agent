"""
Shared pytest fixtures for backend tests.

Provides an in-memory SQLAlchemy engine and patches `models.get_db`
so the engine classes can be tested without a live database.
"""
import sys
import os
import types
import pytest
from contextlib import contextmanager

# ---------------------------------------------------------------------------
# Bootstrap: make the backend root importable
# ---------------------------------------------------------------------------
BACKEND_DIR = os.path.dirname(os.path.dirname(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


# ---------------------------------------------------------------------------
# Minimal stub modules that some engines import at module level
# ---------------------------------------------------------------------------

def _stub_module(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules.setdefault(name, mod)
    return mod


_stub_module("logging_config", get_logger=lambda n: __import__("logging").getLogger(n))


# ---------------------------------------------------------------------------
# In-memory SQLAlchemy engine + get_db patcher
# ---------------------------------------------------------------------------

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

@pytest.fixture(scope="session")
def sa_engine():
    """One shared in-memory SQLite engine for the whole test session."""
    from sqlalchemy.pool import StaticPool  # one shared connection so worker threads see the same DB
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    return engine


@pytest.fixture(autouse=True)
def patch_models_get_db(sa_engine, monkeypatch):
    """
    Replace models.get_db with a context manager backed by the in-memory engine.
    Also exposes `models.engine` as the same engine (InsightEngine uses it).
    """
    @contextmanager
    def _get_db():
        with Session(sa_engine) as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    # Build / update a minimal `models` module in sys.modules
    models_mod = sys.modules.get("models") or types.ModuleType("models")
    models_mod.get_db = _get_db
    models_mod.engine = sa_engine
    sys.modules["models"] = models_mod

    # Reset schema-init flags so each test module re-creates tables cleanly
    import importlib, importlib.util
    for mod_name in list(sys.modules.keys()):
        mod = sys.modules[mod_name]
        if hasattr(mod, "_schema_initialized"):
            mod._schema_initialized = False
