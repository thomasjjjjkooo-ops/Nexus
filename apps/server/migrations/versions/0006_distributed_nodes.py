"""Persist enrolled node identities, request nonces and one-time commands."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "remote_nodes",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("public_key", sa.String(43), unique=True, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("group_name", sa.String(80)),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("grants", sa.JSON(), nullable=False),
        sa.Column("report", sa.JSON()),
        sa.Column("registered_at", sa.BigInteger(), nullable=False),
        sa.Column("last_seen", sa.BigInteger()),
        sa.Column("revoked_at", sa.BigInteger()),
    )
    op.create_table(
        "node_invitations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("token_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("grants", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("used_at", sa.BigInteger()),
        sa.Column("revoked_at", sa.BigInteger()),
    )
    op.create_table(
        "node_nonces",
        sa.Column(
            "node_id", sa.String(64), sa.ForeignKey("remote_nodes.id"), primary_key=True
        ),
        sa.Column("nonce", sa.String(22), primary_key=True),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_node_nonces_expires_at", "node_nonces", ["expires_at"])
    op.create_table(
        "node_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "node_id", sa.String(64), sa.ForeignKey("remote_nodes.id"), nullable=False
        ),
        sa.Column("container_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("dispatched_at", sa.BigInteger()),
        sa.Column("finished_at", sa.BigInteger()),
        sa.Column("error", sa.String(32)),
        sa.Column("log_text", sa.Text()),
        sa.Column("truncated", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_node_operations_node_id", "node_operations", ["node_id"])


def downgrade() -> None:
    op.drop_index("ix_node_operations_node_id", table_name="node_operations")
    op.drop_table("node_operations")
    op.drop_index("ix_node_nonces_expires_at", table_name="node_nonces")
    op.drop_table("node_nonces")
    op.drop_table("node_invitations")
    op.drop_table("remote_nodes")
