"""tenant indexes: every table that has an org_id gets an index on it; log-like tables also get (org_id, created_at)

Every query in the product is scoped by organisation, and the history, audit and snapshot tables grow without
limit. Without these indexes each query scans the whole table. Only adds indexes that are missing; touches no data.

Revision ID: 0002_tenant_indexes
Revises: 0001_baseline
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_tenant_indexes"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

# tables whose rows pile up over time and are read "newest first" per organisation
LOG_LIKE = [
    "query_history", "query_audit_log", "activity_logs", "alert_history", "connector_queries",
    "connector_audit_logs", "dashboard_snapshots", "analytics_snapshots", "usage_events",
    "kb_answer_verifications", "org_insights", "recommendations", "cloud_export_log",
]


def _has_leading(insp, table, cols):
    for i in insp.get_indexes(table):
        if i["column_names"][: len(cols)] == cols:
            return True
    for u in insp.get_unique_constraints(table):
        if u["column_names"][: len(cols)] == cols:
            return True
    pk = insp.get_pk_constraint(table).get("constrained_columns") or []
    return pk[: len(cols)] == cols


def upgrade():
    insp = sa.inspect(op.get_bind())
    for table in sorted(insp.get_table_names()):
        cols = [c["name"] for c in insp.get_columns(table)]
        if "org_id" in cols and not _has_leading(insp, table, ["org_id"]):
            op.create_index(f"ix_{table}_org_id", table, ["org_id"])
        if table in LOG_LIKE and "org_id" in cols and "created_at" in cols and not _has_leading(insp, table, ["org_id", "created_at"]):
            op.create_index(f"ix_{table}_org_created", table, ["org_id", "created_at"])


def downgrade():
    insp = sa.inspect(op.get_bind())
    for table in insp.get_table_names():
        for i in insp.get_indexes(table):
            if i["name"] in (f"ix_{table}_org_id", f"ix_{table}_org_created"):
                op.drop_index(i["name"], table_name=table)
