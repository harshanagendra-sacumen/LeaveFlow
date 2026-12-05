"""agent conversations, actions, and audit tables

Revision ID: 0003_agent_tables
Revises: 0002_active_overlap
Create Date: 2026-12-05 21:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003_agent_tables"
down_revision: Union[str, Sequence[str], None] = "0002_active_overlap"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create agent_conversations, agent_actions, and agent_audit_events tables."""
    op.create_table(
        "agent_conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("owner_role_snapshot", sa.Text(), nullable=False),
        sa.Column("workspace", sa.Text(), nullable=False),
        sa.Column(
            "context_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "owner_role_snapshot IN ('employee', 'manager', 'hr')",
            name="ck_agent_conversations_owner_role_snapshot",
        ),
        sa.CheckConstraint(
            "workspace IN ('employee', 'manager', 'hr')",
            name="ck_agent_conversations_workspace",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["employees.id"],
            name="fk_agent_conversations_owner_id",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_conversations"),
    )
    op.create_index(
        "ix_agent_conversations_owner_id",
        "agent_conversations",
        ["owner_id"],
        unique=False,
    )

    op.create_table(
        "agent_actions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("turn_id", sa.Text(), nullable=False),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("target_resource_type", sa.Text(), nullable=False),
        sa.Column("target_resource_id", sa.Text(), nullable=False),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "observed_snapshot_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("preview_digest", sa.LargeBinary(), nullable=False),
        sa.Column("summary_text", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'awaiting_confirmation'"),
            nullable=False,
        ),
        sa.Column("downstream_idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column(
            "receipt_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('awaiting_confirmation', 'executing', 'succeeded', "
            "'failed', 'expired', 'dismissed', 'outcome_unknown')",
            name="ck_agent_actions_status",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["agent_conversations.id"],
            name="fk_agent_actions_conversation_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["employees.id"],
            name="fk_agent_actions_owner_id",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_actions"),
    )
    op.create_index(
        "ix_agent_actions_conversation_id",
        "agent_actions",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_agent_actions_owner_status",
        "agent_actions",
        ["owner_id", "status"],
        unique=False,
    )

    op.create_table(
        "agent_audit_events",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=False),
            nullable=False,
        ),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("action_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("effective_role", sa.Text(), nullable=False),
        sa.Column("workspace", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("target_ref", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column(
            "detail_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["employees.id"],
            name="fk_agent_audit_events_actor_id",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_audit_events"),
    )
    op.create_index(
        "ix_agent_audit_events_action_id",
        "agent_audit_events",
        ["action_id"],
        unique=False,
    )
    op.create_index(
        "ix_agent_audit_events_actor_created",
        "agent_audit_events",
        ["actor_id", sa.literal_column("created_at DESC")],
        unique=False,
    )


def downgrade() -> None:
    """Drop agent audit, action, and conversation tables."""
    op.drop_index("ix_agent_audit_events_actor_created", table_name="agent_audit_events")
    op.drop_index("ix_agent_audit_events_action_id", table_name="agent_audit_events")
    op.drop_table("agent_audit_events")
    op.drop_index("ix_agent_actions_owner_status", table_name="agent_actions")
    op.drop_index("ix_agent_actions_conversation_id", table_name="agent_actions")
    op.drop_table("agent_actions")
    op.drop_index("ix_agent_conversations_owner_id", table_name="agent_conversations")
    op.drop_table("agent_conversations")
