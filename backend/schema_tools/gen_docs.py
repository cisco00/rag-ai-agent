"""Generate docs/DATABASE.md from the real, migrated schema.  Run from backend/:

    python -m schema_tools.gen_docs            # writes ../docs/DATABASE.md
"""
import os
import sys
import tempfile

GROUPS = [
    ("Accounts and access", ("user", "org", "role", "api_key", "invit", "permission", "totp", "login", "token", "member", "license", "sso")),
    ("Data connections", ("connection", "datasource", "data_source", "cloud", "stream", "connector", "schema", "table_fresh", "semantic")),
    ("Business Hub and catalog", ("goal", "glossary", "segment", "decision", "catalog", "column_desc", "org_context", "kpi", "metric")),
    ("Questions, reports and dashboards", ("quer", "chat", "conversation", "message", "report", "dashboard", "card", "notebook", "investigation", "insight", "recommend", "snapshot", "scheduled", "saved")),
    ("Alerts and quality", ("alert", "quality", "drift", "profile", "fact")),
    ("Usage, audit and logs", ("usage", "activity", "audit", "log", "cost")),
]


def group_of(name: str) -> str:
    n = name.lower()
    for title, keys in GROUPS:
        if any(k in n for k in keys):
            return title
    return "Other"


def main() -> int:
    tmp = tempfile.mkdtemp()
    url = f"sqlite:///{tmp}/docs.db"
    os.environ["ADMIN_DB_URL"] = url
    import schema_tools.boot_schema as b
    failures = b.boot(url)
    from sqlalchemy import create_engine, inspect
    import db_migrate
    eng = create_engine(url)
    db_migrate.upgrade(eng)
    insp = inspect(eng)
    head = db_migrate.head_revision()
    tables = sorted(t for t in insp.get_table_names() if t != "alembic_version")
    groups = {}
    for t in tables:
        groups.setdefault(group_of(t), []).append(t)

    out = [
        "# Vela internal database",
        "",
        "Vela's own data (people, organisations, goals, glossary, catalog notes, history, settings) lives in one",
        "*admin database*. It is **separate from the customer's business data**, which Vela only reads.",
        "",
        f"- Engine: SQLite on the desktop app, Postgres 16 on the server (chosen by `ADMIN_DB_URL`).",
        f"- Schema version: `{head}` &nbsp;|&nbsp; Tables: **{len(tables)}**",
        "- Every table that belongs to a customer has an `org_id` column and an index that starts with it.",
        "- This file is generated: `python -m schema_tools.gen_docs`. Do not edit it by hand.",
        "",
        "## Changing the schema",
        "",
        "1. Change the model in `models.py` (or the module that creates the table).",
        "2. Add a migration: `backend/alembic/versions/000N_short_name.py` with `down_revision` set to the previous one.",
        "   Migrations must be safe to run twice and must never drop a table that holds user data.",
        "3. Run `python -m pytest tests/test_migrations.py`. A drift test fails if the code and migrations disagree.",
        "4. The migration runs by itself when the app starts. On the server, a failed migration stops the start (nothing half-applied).",
        "",
        "## Backups",
        "",
        "| Where | What happens |",
        "|---|---|",
        "| Desktop app | A copy is made once a day, the newest 7 are kept (`BACKUP_KEEP`). Sidebar > Settings > **Back up my data** saves one now or downloads a file. |",
        "| Server (Postgres) | Turn on Railway's database backups. `python -m backup create` also makes a `pg_dump` file. |",
        "",
        "Command line (from `backend/`):",
        "",
        "```",
        "python -m backup create          # make a verified backup",
        "python -m backup list            # newest first",
        "python -m backup verify FILE     # check a backup opens and has the data",
        "python -m backup restore FILE    # SQLite only; the old file is kept as *.before-restore",
        "```",
        "",
        "Restore a Postgres dump with `pg_restore --clean --if-exists -d $DATABASE_URL FILE`.",
        "",
        "## Housekeeping",
        "",
        "Old log rows are trimmed daily: `activity_logs` 365 days, `alert_history` 180, `analytics_snapshots` 365.",
        "Change with `RETENTION_<TABLE>_DAYS` (0 keeps forever); `DISABLE_RETENTION=1` turns it off. Goals, glossary, decisions, notes and audit trails are never trimmed.",
        "",
        "## Tables",
        "",
    ]
    for title in [g[0] for g in GROUPS] + ["Other"]:
        ts = groups.get(title)
        if not ts:
            continue
        out += [f"### {title}", ""]
        for t in ts:
            cols = insp.get_columns(t)
            pk = set(insp.get_pk_constraint(t).get("constrained_columns") or [])
            has_org = any(c["name"] == "org_id" for c in cols)
            out += [f"#### `{t}`" + ("  \u00b7 per organisation" if has_org else ""), "",
                    "| Column | Type | Notes |", "|---|---|---|"]
            for c in cols:
                notes = []
                if c["name"] in pk:
                    notes.append("key")
                if not c["nullable"] and c["name"] not in pk:
                    notes.append("required")
                out.append(f"| `{c['name']}` | {str(c['type']).lower()} | {', '.join(notes)} |")
            idx = [i["name"] for i in insp.get_indexes(t) if i.get("name")]
            if idx:
                out += ["", "Indexes: " + ", ".join(f"`{i}`" for i in idx)]
            out.append("")
    dest = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "docs", "DATABASE.md")
    dest = os.path.normpath(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w") as f:
        f.write("\n".join(out) + "\n")
    print(f"wrote {dest}: {len(tables)} tables, schema {head}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
