"""Store application health check heartbeats and response latency history."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "service_heartbeats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "application_id",
            sa.String(36),
            sa.ForeignKey("applications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("checked_at", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("health", sa.String(16), nullable=False),
        sa.Column("latency_ms", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "ix_service_heartbeats_checked_at",
        "service_heartbeats",
        ["checked_at"],
    )
    op.create_index(
        "ix_service_heartbeats_app_checked",
        "service_heartbeats",
        ["application_id", "checked_at"],
    )


def downgrade():
    op.drop_index("ix_service_heartbeats_app_checked", table_name="service_heartbeats")
    op.drop_index("ix_service_heartbeats_checked_at", table_name="service_heartbeats")
    op.drop_table("service_heartbeats")
