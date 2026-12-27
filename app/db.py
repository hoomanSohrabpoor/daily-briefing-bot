"""Database tables and connections (SQLAlchemy Core).

The same code works with SQLite (local) and Postgres (server). The table
definitions here are also what Alembic compares against for migrations.
"""
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import (
    BigInteger, CheckConstraint, Column, Connection, Engine, ForeignKey, Integer, MetaData, Table, Text, create_engine,
    event, inspect, select,
)
from sqlalchemy.dialects import postgresql, sqlite

from app import config

metadata = MetaData()

# People who may use the bot: the owner, plus friends who joined with the invite code.
# Telegram IDs can be larger than a 32-bit INTEGER (for example 7297812912), so they are BIGINT.
users = Table(
    "users",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=False),  # Telegram user ID
    Column("chat_id", BigInteger, nullable=False),  # where to send scheduled messages
    Column("name", Text, nullable=False, server_default=""),
    Column("active", Integer, nullable=False, server_default="1"),  # 0 after /kick or if they block the bot
    Column("joined_at", Text, nullable=False),
)

# Task definitions and daily results are kept apart: one row per task, plus
# one row per task per day. That makes streaks and stats simple queries.
tasks = Table(
    "tasks",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", BigInteger, ForeignKey("users.id", name="fk_tasks_user_id_users"), nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("schedule", Text, nullable=False),  # 'daily', 'mon,wed,fri' or 'once:2026-12-16'
    Column("active", Integer, nullable=False, server_default="1"),  # 0 after /remove; history is kept
    Column("created_at", Text, nullable=False),
)

completions = Table(
    "completions",
    metadata,
    Column("task_id", Integer, ForeignKey("tasks.id"), primary_key=True),
    Column("day", Text, primary_key=True),  # '2026-12-16'
    Column("status", Text, nullable=False),
    Column("at", Text, nullable=False),
    CheckConstraint("status IN ('done', 'skipped')", name="completions_status_check"),
)

# The AI chat's memory: earlier questions and answers, so follow-up questions make sense.
ai_messages = Table(
    "ai_messages",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", BigInteger, ForeignKey("users.id", name="fk_ai_messages_user_id_users"), nullable=False,
           index=True),
    Column("role", Text, nullable=False),  # 'user' or 'assistant'
    Column("content", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    CheckConstraint("role IN ('user', 'assistant')", name="ai_messages_role_check"),
)

# Small key/value store, for example which day the morning briefing was last sent.
bot_state = Table(
    "bot_state",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),
)

_engine: Engine | None = None


def configure(url: str) -> Engine:
    """Create the engine for `url`. Tests call this with a temporary database."""
    global _engine
    # pre_ping: Neon closes idle connections, so test each one before using it.
    _engine = create_engine(url, pool_pre_ping=True)
    if _engine.dialect.name == "sqlite":
        @event.listens_for(_engine, "connect")
        def _foreign_keys_on(dbapi_connection, _record):
            dbapi_connection.execute("PRAGMA foreign_keys = ON")
    return _engine


def engine() -> Engine:
    return _engine or configure(config.DATABASE_URL)


def migrate() -> None:
    """Bring the database up to the newest version (alembic upgrade head). Safe to run on every start."""
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent
    alembic_config = Config(str(root / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(root / "migrations"))
    alembic_config.attributes["configure_logger"] = False  # keep the app's own logging settings
    logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)  # very chatty at INFO
    tables = inspect(engine()).get_table_names()
    if "tasks" in tables and "alembic_version" not in tables:
        # This database was made before migrations existed. Its tables match version 0001.
        command.stamp(alembic_config, "0001")
    command.upgrade(alembic_config, "head")


@contextmanager
def connect() -> Iterator[Connection]:
    """One transaction: commit if the block succeeds, roll back if it raises."""
    with engine().begin() as conn:
        yield conn


def insert_for(conn: Connection, table: Table):
    """An INSERT that supports ON CONFLICT. SQLite and Postgres each have their own version."""
    if conn.dialect.name == "postgresql":
        return postgresql.insert(table)
    return sqlite.insert(table)


def get_state(conn: Connection, key: str) -> str | None:
    return conn.execute(select(bot_state.c.value).where(bot_state.c.key == key)).scalar_one_or_none()


def set_state(conn: Connection, key: str, value: str) -> None:
    statement = insert_for(conn, bot_state).values(key=key, value=value)
    conn.execute(statement.on_conflict_do_update(index_elements=[bot_state.c.key], set_={"value": value}))
