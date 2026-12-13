"""Bind write API keys to a single registered agent.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("api_keys", sa.Column("agent_id", sa.String(length=200), nullable=True))
    op.create_foreign_key(
        "fk_api_keys_agent_id",
        "api_keys",
        "registered_agents",
        ["agent_id"],
        ["agent_id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_api_keys_agent_id", "api_keys", type_="foreignkey")
    op.drop_column("api_keys", "agent_id")
