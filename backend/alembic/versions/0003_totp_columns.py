"""two-factor sign-in columns on users

These were previously added by totp_auth.ensure_totp_columns() at runtime; the baseline missed them because the
generator ran that step before the users table existed. Adds them where absent. Touches no data.

Revision ID: 0003_totp_columns
Revises: 0002_tenant_indexes
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_totp_columns"
down_revision = "0002_tenant_indexes"
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())
    have = {c["name"] for c in insp.get_columns("users")}
    for name, col in [("totp_secret", sa.Column("totp_secret", sa.Text(), nullable=True)),
                      ("totp_enabled", sa.Column("totp_enabled", sa.Integer(), nullable=True, server_default=sa.text("0"))),
                      ("totp_pending_secret", sa.Column("totp_pending_secret", sa.Text(), nullable=True))]:
        if name not in have:
            op.add_column("users", col)


def downgrade():
    pass      # never drop customer columns
