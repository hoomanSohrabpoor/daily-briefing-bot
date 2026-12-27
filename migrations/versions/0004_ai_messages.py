"""Add ai_messages: the AI chat's short memory.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-27
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_messages",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", name="fk_ai_messages_user_id_users"),
                  nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ai_messages_role_check"),
    )
    op.create_index("ix_ai_messages_user_id", "ai_messages", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_ai_messages_user_id", table_name="ai_messages")
    op.drop_table("ai_messages")
