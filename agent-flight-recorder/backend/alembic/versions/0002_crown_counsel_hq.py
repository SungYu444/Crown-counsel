"""Crown Counsel HQ: agent registry, chat, orchestration columns

Revision ID: 0002
Revises: 0001
Create Date: 2026-04-11
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("parent_agent_id", sa.String(length=200), nullable=True))
    op.add_column("runs", sa.Column("parent_run_id", sa.String(length=200), nullable=True))
    op.add_column("runs", sa.Column("orchestration_id", sa.String(length=200), nullable=True))
    op.add_column("runs", sa.Column("role", sa.String(length=32), nullable=True))
    op.create_index(
        "ix_runs_orchestration", "runs", ["orchestration_id"],
        postgresql_where=sa.text("orchestration_id IS NOT NULL"),
    )
    op.create_index(
        "ix_runs_parent_run", "runs", ["parent_run_id"],
        postgresql_where=sa.text("parent_run_id IS NOT NULL"),
    )

    op.create_table(
        "registered_agents",
        sa.Column("agent_id", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("runtime", sa.String(length=32), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("parent_agent_id", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("connector_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("avatar_hue", sa.Integer(), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.PrimaryKeyConstraint("agent_id"),
    )
    op.create_index(
        "ix_registered_agents_parent", "registered_agents", ["parent_agent_id"],
        postgresql_where=sa.text("parent_agent_id IS NOT NULL"),
    )
    op.create_index("ix_registered_agents_runtime", "registered_agents", ["runtime"])

    op.create_table(
        "chat_threads",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_threads_agent", "chat_threads", ["agent_id", "updated_at"])

    op.create_table(
        "chat_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("thread_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", sa.String(length=200), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("message_type", sa.String(length=32), nullable=False),
        sa.Column("delivery_status", sa.String(length=32), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_messages_thread_id", "chat_messages", ["thread_id"])
    op.create_index("ix_chat_messages_thread_time", "chat_messages", ["thread_id", "created_at"])
    op.create_index(
        "ix_chat_messages_agent_pending", "chat_messages", ["agent_id", "delivery_status"],
        postgresql_where=sa.text("delivery_status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("ix_chat_messages_agent_pending", table_name="chat_messages")
    op.drop_index("ix_chat_messages_thread_time", table_name="chat_messages")
    op.drop_index("ix_chat_messages_thread_id", table_name="chat_messages")
    op.drop_table("chat_messages")
    op.drop_index("ix_chat_threads_agent", table_name="chat_threads")
    op.drop_table("chat_threads")
    op.drop_index("ix_registered_agents_runtime", table_name="registered_agents")
    op.drop_index("ix_registered_agents_parent", table_name="registered_agents")
    op.drop_table("registered_agents")
    op.drop_index("ix_runs_parent_run", table_name="runs")
    op.drop_index("ix_runs_orchestration", table_name="runs")
    op.drop_column("runs", "role")
    op.drop_column("runs", "orchestration_id")
    op.drop_column("runs", "parent_run_id")
    op.drop_column("runs", "parent_agent_id")
