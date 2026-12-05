"""Add AI model pricing/fallback, client key quotas/budgets, and usage cost/fallback tracking."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ai_models",
        sa.Column("input_price_per_1m", sa.Float(), nullable=True),
    )
    op.add_column(
        "ai_models",
        sa.Column("output_price_per_1m", sa.Float(), nullable=True),
    )
    op.add_column(
        "ai_models",
        sa.Column(
            "fallback_models",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )

    op.add_column(
        "ai_client_keys",
        sa.Column("daily_token_limit", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "ai_client_keys",
        sa.Column("monthly_token_limit", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "ai_client_keys",
        sa.Column("daily_budget_usd", sa.Float(), nullable=True),
    )
    op.add_column(
        "ai_client_keys",
        sa.Column("monthly_budget_usd", sa.Float(), nullable=True),
    )

    op.add_column(
        "ai_usage",
        sa.Column("served_model", sa.String(100), nullable=True),
    )
    op.add_column(
        "ai_usage",
        sa.Column(
            "fallback_used",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "ai_usage",
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
    )


def downgrade():
    with op.batch_alter_table("ai_usage") as batch:
        batch.drop_column("estimated_cost_usd")
        batch.drop_column("fallback_used")
        batch.drop_column("served_model")

    with op.batch_alter_table("ai_client_keys") as batch:
        batch.drop_column("monthly_budget_usd")
        batch.drop_column("daily_budget_usd")
        batch.drop_column("monthly_token_limit")
        batch.drop_column("daily_token_limit")

    with op.batch_alter_table("ai_models") as batch:
        batch.drop_column("fallback_models")
        batch.drop_column("output_price_per_1m")
        batch.drop_column("input_price_per_1m")
