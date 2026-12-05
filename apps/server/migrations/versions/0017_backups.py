"""Add backup_schedules and backup_records tables for Web backup management."""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "backup_schedules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("interval_hours", sa.Integer(), nullable=False),
        sa.Column("retention_count", sa.Integer(), nullable=False),
        sa.Column("remote_kind", sa.String(24), nullable=True),
        sa.Column("remote_url", sa.String(2048), nullable=True),
        sa.Column("remote_username", sa.String(200), nullable=True),
        sa.Column("remote_secret_encrypted", sa.Text(), nullable=True),
        sa.Column("last_run_at", sa.BigInteger(), nullable=True),
        sa.Column("next_run_at", sa.BigInteger(), nullable=True),
        sa.Column("last_status", sa.String(24), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "backup_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "schedule_id",
            sa.String(36),
            sa.ForeignKey("backup_schedules.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("filename", sa.String(200), nullable=False, unique=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("db_revision", sa.String(32), nullable=False),
        sa.Column("trigger", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("verified_at", sa.BigInteger(), nullable=True),
        sa.Column("verify_status", sa.String(24), nullable=True),
        sa.Column("remote_synced_at", sa.BigInteger(), nullable=True),
        sa.Column("remote_status", sa.String(24), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_backup_records_created_at", "backup_records", ["created_at"])


def downgrade():
    op.drop_index("ix_backup_records_created_at", table_name="backup_records")
    op.drop_table("backup_records")
    op.drop_table("backup_schedules")
