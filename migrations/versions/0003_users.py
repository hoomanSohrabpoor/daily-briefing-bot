"""Add users, and give every task an owner (user_id).

Existing tasks belong to the bot's owner (OWNER_ID), so no data is lost.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17
"""
from datetime import datetime

from alembic import op
import sqlalchemy as sa

from app import config

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    users = op.create_table(
        "users",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("chat_id", sa.BigInteger, nullable=False),
        sa.Column("name", sa.Text, nullable=False, server_default=""),
        sa.Column("active", sa.Integer, nullable=False, server_default="1"),
        sa.Column("joined_at", sa.Text, nullable=False),
    )
    # In a private chat, the chat ID is the same as the user ID.
    now = datetime.now(config.TIMEZONE).isoformat(timespec="seconds")
    op.bulk_insert(users, [{"id": config.OWNER_ID, "chat_id": config.OWNER_ID, "name": "owner",
                            "active": 1, "joined_at": now}])

    # Add the column, fill it for existing tasks, then make it required.
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("user_id", sa.BigInteger, nullable=True))
    op.execute(sa.text("UPDATE tasks SET user_id = :owner").bindparams(owner=config.OWNER_ID))
    with op.batch_alter_table("tasks") as batch:
        batch.alter_column("user_id", existing_type=sa.BigInteger, nullable=False)
        batch.create_foreign_key("fk_tasks_user_id_users", "users", ["user_id"], ["id"])
    op.create_index("ix_tasks_user_id", "tasks", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_tasks_user_id", table_name="tasks")
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint("fk_tasks_user_id_users", type_="foreignkey")
        batch.drop_column("user_id")
    op.drop_table("users")
