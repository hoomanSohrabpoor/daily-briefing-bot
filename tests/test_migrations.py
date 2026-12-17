import sqlite3

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app import db, users
from tests.conftest import OWNER


def test_migrations_match_the_table_definitions():
    """If someone changes db.py but forgets a migration, this fails."""
    with db.engine().connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), db.metadata) == []


def test_migrate_is_safe_to_run_again():
    db.migrate()
    assert "bot_state" in inspect(db.engine()).get_table_names()


def test_old_database_without_migrations_is_upgraded(tmp_path):
    """A database made before Alembic (Step 4) keeps its data and gets the new tables."""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE tasks (id INTEGER PRIMARY KEY, name TEXT NOT NULL, schedule TEXT NOT NULL,
                            active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE completions (task_id INTEGER NOT NULL REFERENCES tasks(id), day TEXT NOT NULL,
                                  status TEXT NOT NULL CHECK (status IN ('done', 'skipped')), at TEXT NOT NULL,
                                  PRIMARY KEY (task_id, day));
        INSERT INTO tasks (name, schedule, created_at) VALUES ('Gym', 'daily', '2026-12-16T09:00:00+03:30');
        INSERT INTO completions (task_id, day, status, at) VALUES (1, '2026-12-16', 'done', 'x');
    """)
    old.close()

    db.engine().dispose()
    db.configure(f"sqlite:///{path.as_posix()}")
    db.migrate()

    with db.connect() as conn:
        task = conn.execute(db.tasks.select()).first()
        assert (task.name, task.user_id) == ("Gym", OWNER)        # old tasks now belong to the owner
        assert conn.execute(db.completions.select()).first().status == "done"   # history kept
        assert users.get(conn, OWNER) is not None                 # the owner is a user
    assert {"bot_state", "users"} <= set(inspect(db.engine()).get_table_names())
