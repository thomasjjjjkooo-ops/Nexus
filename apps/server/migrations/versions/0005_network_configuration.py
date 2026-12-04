"""Persist the last effective network policy and the apply journal."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    table = op.create_table(
        "network_configurations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("policy", sa.JSON(), nullable=False),
        sa.Column("pending", sa.Boolean(), nullable=False),
        sa.Column("result", sa.String(32), nullable=False),
    )
    op.bulk_insert(
        table,
        [{"id": 1, "revision": 0, "policy": {}, "pending": False, "result": "ready"}],
    )


def downgrade() -> None:
    op.drop_table("network_configurations")
