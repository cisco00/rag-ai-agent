"""email verification tokens

Adds the table behind "confirm your email address" links. Existing accounts are marked as already
verified so nobody is locked out when verification is switched on; only accounts created after this
migration need to confirm. Touches no other data.

Revision ID: 0004_email_verification
Revises: 0003_totp_columns
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_email_verification"
down_revision = "0003_totp_columns"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "email_verification_tokens" not in insp.get_table_names():
        op.create_table(
            "email_verification_tokens",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("token_hash", sa.Text(), nullable=False, unique=True),
            sa.Column("expires_at", sa.Text(), nullable=False),
            sa.Column("used", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("created_at", sa.Text(), nullable=False),
        )
    if "users" in insp.get_table_names() and "email_verified" in {c["name"] for c in insp.get_columns("users")}:
        # Accounts that exist today were created before verification existed: treat them as verified.
        bind.execute(sa.text("UPDATE users SET email_verified = 1 WHERE email_verified IS NULL OR email_verified = 0"))


def downgrade():
    pass      # never drop customer data
