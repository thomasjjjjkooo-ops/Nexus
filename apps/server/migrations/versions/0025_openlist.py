"""Add backup_schedules.remote_prune and openlist_instances table."""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("backup_schedules") as batch_op:
        batch_op.add_column(
            sa.Column(
                "remote_prune",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
    op.create_table(
        "openlist_instances",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("base_url", sa.String(length=2048), nullable=False),
        sa.Column("webdav_url", sa.String(length=2048), nullable=True),
        sa.Column("auth_mode", sa.String(length=16), nullable=False),
        sa.Column("username", sa.String(length=160), nullable=True),
        sa.Column("token_encrypted", sa.Text(), nullable=True),
        sa.Column("poll_enabled", sa.Boolean(), nullable=False),
        sa.Column("last_checked_at", sa.BigInteger(), nullable=True),
        sa.Column("last_status", sa.String(length=24), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("storage_total", sa.Integer(), nullable=False),
        sa.Column("storage_healthy", sa.Integer(), nullable=False),
        sa.Column("storage_unhealthy", sa.Integer(), nullable=False),
        sa.Column("unhealthy_mounts", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )


def downgrade() -> None:
    op.drop_table("openlist_instances")
    with op.batch_alter_table("backup_schedules") as batch_op:
        batch_op.drop_column("remote_prune")
