"""Alembic environment for the admin database (the platform's own data: users, orgs, history, hub, catalog…).

The app runs migrations itself at startup through db_migrate.upgrade(), passing its live connection.
For the command line (`alembic upgrade head`, `alembic current`) the URL comes from ADMIN_DB_URL, the same
setting the app uses, so the CLI can never point at a different database than the app.
"""
import os

from alembic import context
from sqlalchemy import create_engine, pool

config = context.config
target_metadata = None      # migrations are written by hand; autogenerate is not used (many tables are not ORM models)


def _url() -> str:
    return os.getenv("ADMIN_DB_URL", "sqlite:///./admin.db")


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    conn = config.attributes.get("connection")
    if conn is not None:
        context.configure(connection=conn, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
