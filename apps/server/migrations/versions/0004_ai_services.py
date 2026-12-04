"""Add encrypted AI providers, gateway usage and persisted workflow runs."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def identifier():
    return sa.Column("id", sa.String(36), primary_key=True)


def name():
    return sa.Column("name", sa.String(100), nullable=False, unique=True)


def upgrade() -> None:
    op.create_table(
        "ai_providers",
        identifier(),
        name(),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("api_base", sa.String(2048)),
        sa.Column("credential", sa.Text()),
    )
    op.create_table(
        "ai_models",
        identifier(),
        name(),
        sa.Column(
            "provider_id",
            sa.String(36),
            sa.ForeignKey("ai_providers.id"),
            nullable=False,
        ),
        sa.Column("upstream_name", sa.String(160), nullable=False),
        sa.Column("remote_id", sa.String(160), nullable=False),
    )
    op.create_index("ix_ai_models_provider_id", "ai_models", ["provider_id"])
    op.create_table(
        "ai_client_keys",
        identifier(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("revoked_at", sa.BigInteger()),
    )
    op.create_table(
        "ai_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "key_id", sa.String(36), sa.ForeignKey("ai_client_keys.id"), nullable=False
        ),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("at", sa.BigInteger(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("duration_ms", sa.BigInteger()),
        sa.Column("first_token_ms", sa.BigInteger()),
        sa.Column("outcome", sa.String(16), nullable=False),
    )
    op.create_index("ix_ai_usage_at", "ai_usage", ["at"])
    op.create_index("ix_ai_usage_key_id", "ai_usage", ["key_id"])
    op.create_table(
        "comfy_instances",
        identifier(),
        name(),
        sa.Column("base_url", sa.String(2048), nullable=False, unique=True),
    )
    op.create_table(
        "comfy_workflows",
        identifier(),
        name(),
        sa.Column("graph", sa.JSON(), nullable=False),
    )
    op.create_table(
        "comfy_runs",
        identifier(),
        sa.Column(
            "instance_id",
            sa.String(36),
            sa.ForeignKey("comfy_instances.id"),
            nullable=False,
        ),
        sa.Column(
            "workflow_id",
            sa.String(36),
            sa.ForeignKey("comfy_workflows.id"),
            nullable=False,
        ),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("prompt_id", sa.String(80)),
        sa.Column("event", sa.String(32)),
        sa.Column("event_count", sa.BigInteger(), nullable=False),
        sa.Column("node", sa.String(100)),
        sa.Column("progress_value", sa.BigInteger()),
        sa.Column("progress_max", sa.BigInteger()),
        sa.Column("artifacts", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_comfy_runs_state", "comfy_runs", ["state"])


def downgrade() -> None:
    op.drop_index("ix_comfy_runs_state", table_name="comfy_runs")
    op.drop_table("comfy_runs")
    op.drop_table("comfy_workflows")
    op.drop_table("comfy_instances")
    op.drop_index("ix_ai_usage_key_id", table_name="ai_usage")
    op.drop_index("ix_ai_usage_at", table_name="ai_usage")
    op.drop_table("ai_usage")
    op.drop_table("ai_client_keys")
    op.drop_index("ix_ai_models_provider_id", table_name="ai_models")
    op.drop_table("ai_models")
    op.drop_table("ai_providers")
