"""Alembic setup: run migrations against the app's database."""
from logging.config import fileConfig

from alembic import context

from app import config as app_config
from app import db

alembic_config = context.config
# Set up logging only when run from the command line, not when the app runs migrations on startup.
if alembic_config.config_file_name and alembic_config.attributes.get("configure_logger", True):
    fileConfig(alembic_config.config_file_name, disable_existing_loggers=False)

# Used by "alembic revision --autogenerate" to compare the tables in db.py with the real database.
target_metadata = db.metadata


def run_migrations_offline() -> None:
    """Print the SQL instead of running it (alembic upgrade head --sql)."""
    context.configure(url=app_config.DATABASE_URL, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with db.engine().connect() as connection:
        sqlite = connection.dialect.name == "sqlite"
        if sqlite:
            # SQLite rebuilds a table to change a column; foreign key checks would block that copy.
            # commit(): the PRAGMA only works outside a transaction, and Alembic needs to start its own.
            connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
            connection.commit()
        # render_as_batch: SQLite can't change columns in place, so Alembic copies the table instead.
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
        if sqlite:
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
