"""Persist application deployments, their volumes and background operations."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deployments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), unique=True, nullable=False),
        sa.Column("template_id", sa.String(48), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("volume_names", sa.JSON(), nullable=False),
        sa.Column("last_operation_id", sa.String(36), nullable=False),
    )
    op.create_table(
        "deployment_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "deployment_id",
            sa.String(36),
            sa.ForeignKey("deployments.id"),
            nullable=False,
        ),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("step", sa.String(32), nullable=False),
        sa.Column("started_from", sa.String(16), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("restart_previous", sa.Boolean(), nullable=False),
        sa.Column("remove_data", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text()),
    )
    op.create_index(
        "ix_deployment_operations_deployment_id",
        "deployment_operations",
        ["deployment_id"],
    )
    op.create_index(
        "ix_deployment_operations_state", "deployment_operations", ["state"]
    )


def downgrade() -> None:
    op.drop_index("ix_deployment_operations_state", table_name="deployment_operations")
    op.drop_index(
        "ix_deployment_operations_deployment_id", table_name="deployment_operations"
    )
    op.drop_table("deployment_operations")
    op.drop_table("deployments")
