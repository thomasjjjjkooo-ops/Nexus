"""Add multi-node local model inventory table."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_assets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("node_id", sa.String(length=64), nullable=False),
        sa.Column("node_name", sa.String(length=100), nullable=False),
        sa.Column("root_label", sa.String(length=100), nullable=False),
        sa.Column("rel_path", sa.String(length=500), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("extension", sa.String(length=24), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_at", sa.BigInteger(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("scanned_at", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "node_id", "root_label", "rel_path", name="uq_model_assets_location"
        ),
    )
    op.create_index(
        "ix_model_assets_fingerprint", "model_assets", ["fingerprint"], unique=False
    )
    op.create_index(
        "ix_model_assets_node_id", "model_assets", ["node_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_model_assets_node_id", table_name="model_assets")
    op.drop_index("ix_model_assets_fingerprint", table_name="model_assets")
    op.drop_table("model_assets")
