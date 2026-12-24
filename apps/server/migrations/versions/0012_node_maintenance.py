"""Add maintenance mode fields to remote_nodes."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "remote_nodes",
        sa.Column("maintenance_at", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "remote_nodes",
        sa.Column("maintenance_reason", sa.String(200), nullable=True),
    )


def downgrade():
    op.drop_column("remote_nodes", "maintenance_reason")
    op.drop_column("remote_nodes", "maintenance_at")
