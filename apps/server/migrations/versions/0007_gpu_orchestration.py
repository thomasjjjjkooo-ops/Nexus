"""Persist GPU telemetry, compute jobs and scheduler-owned models."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "gpu_devices",
        sa.Column(
            "node_id", sa.String(64), sa.ForeignKey("remote_nodes.id"), primary_key=True
        ),
        sa.Column("identity", sa.String(100), primary_key=True),
        sa.Column("sampled_at", sa.BigInteger(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
    )
    op.create_table(
        "compute_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("task_type", sa.String(24), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("spec", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        sa.Column("executor_id", sa.String(60)),
        sa.Column("device", sa.String(170)),
        sa.Column("executor_lock", sa.String(60), unique=True),
        sa.Column("device_lock", sa.String(170), unique=True),
        sa.Column("comfy_run_id", sa.String(36), sa.ForeignKey("comfy_runs.id")),
        sa.Column("message", sa.String(80)),
        sa.Column("result", sa.JSON()),
    )
    op.create_index("ix_compute_jobs_state", "compute_jobs", ["state"])
    op.create_table(
        "compute_models",
        sa.Column("executor_id", sa.String(60), primary_key=True),
        sa.Column("name", sa.String(180), primary_key=True),
        sa.Column("owned", sa.Boolean(), nullable=False),
        sa.Column("last_used_at", sa.BigInteger(), nullable=False),
        sa.Column("observed_state", sa.String(24), nullable=False),
    )


def downgrade():
    op.drop_table("compute_models")
    op.drop_index("ix_compute_jobs_state", table_name="compute_jobs")
    op.drop_table("compute_jobs")
    op.drop_table("gpu_devices")
