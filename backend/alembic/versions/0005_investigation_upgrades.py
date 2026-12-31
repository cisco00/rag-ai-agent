"""investigation evidence, follow-ups, share links and schedules

Adds three nullable columns to investigations and the investigation_schedules table. Touches no data.

Revision ID: 0005_investigation_upgrades
Revises: 0004_email_verification
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_investigation_upgrades"
down_revision = "0004_email_verification"
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())
    tables = insp.get_table_names()
    if "investigations" in tables:
        have = {c["name"] for c in insp.get_columns("investigations")}
        for name in ("evidence", "follow_ups", "share_token"):
            if name not in have:
                op.add_column("investigations", sa.Column(name, sa.Text(), nullable=True))
    if "investigation_schedules" not in tables:
        op.create_table(
            "investigation_schedules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("org_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("frequency", sa.Text(), nullable=False),
            sa.Column("next_run", sa.DateTime(), nullable=False),
            sa.Column("enabled", sa.Integer(), server_default=sa.text("1")),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_investigation_schedules_org_id", "investigation_schedules", ["org_id"])


def downgrade():
    pass      # never drop customer data
