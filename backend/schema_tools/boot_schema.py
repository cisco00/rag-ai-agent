"""Creates the complete admin schema on a fresh database by running every table-creating function in the app.

Used by tools/gen_baseline.py (to write the baseline migration) and by the drift test (to prove the
migrations cover everything the app can create). Import side effects: sets ADMIN_DB_URL, so call it first.
"""
import importlib
import logging
import os
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

# (module, function, takes_engine)
ENSURERS = [
    ("models", "init_admin_db", False),
    ("google_sheets", "ensure_sheets_tables", False),
    ("org_context_manager", "ensure_context_tables", False),
    ("sso", "ensure_sso_tables", False),
    ("auth", "ensure_auth_tables", False),
    ("totp_auth", "ensure_totp_columns", False),     # after auth: it alters users
    ("routers.data_quality", "_ensure_table", True),
    ("routers.data_access", "_ensure_table", True),
    ("routers.business_profile", "_ensure_table", True),
    ("routers.stream_sources", "_ensure_table", False),
    ("routers.notebooks", "_ensure_table", True),
    ("routers.notifications", "_ensure_table", False),
    ("card_comments", "ensure_comment_tables", False),
    ("cloud_storage", "ensure_cloud_storage_tables", False),
    ("dashboards", "ensure_dashboard_tables", False),
    ("audit_log", "ensure_audit_tables", False),
    ("query_templates", "ensure_template_tables", False),
    ("data_permissions", "ensure_permission_tables", False),
    ("connector_manager", "ensure_connector_tables", False),
    ("knowledge", "ensure_tables", False),
    ("investigation_orchestrator", "_ensure_schema", False),
    ("recommendations_engine", "_ensure_schema", False),
    ("usage_tracker", "ensure_usage_tables", False),
    ("insight_engine", "ensure_insight_tables", False),
    ("user_profile_manager", "_ensure_schema", False),
    ("alerts", "ensure_alert_tables", False),
]


def boot(url: str) -> list:
    """Run every ensurer against `url` (a fresh database). Returns a list of (module.function, error) for any that failed."""
    os.environ["ADMIN_DB_URL"] = url
    os.environ.setdefault("ENCRYPTION_KEY", "x" * 43 + "=")
    logging.disable(logging.CRITICAL)
    failures = []
    models = importlib.import_module("models")
    for mod, fn, takes_engine in ENSURERS:
        try:
            m = importlib.import_module(mod)
            f = getattr(m, fn)
            f(models.engine) if takes_engine else f()
        except Exception as exc:                      # report, keep going: one bad module must not hide the rest
            failures.append((f"{mod}.{fn}", f"{type(exc).__name__}: {exc}"))
    logging.disable(logging.NOTSET)
    return failures


def json_report(failures: list, url: str) -> str:
    """One JSON line: the ensurer failures and the resulting {table: [columns]} (used by the drift test)."""
    import json
    from sqlalchemy import create_engine, inspect
    eng = create_engine(url)
    insp = inspect(eng)
    schema = {t: [c["name"] for c in insp.get_columns(t)] for t in insp.get_table_names() if t != "alembic_version"}
    return json.dumps({"failures": failures, "schema": schema})
