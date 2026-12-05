"""Add ollama_instances and ollama_pulls tables."""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ollama_instances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("base_url", sa.String(2048), nullable=False, unique=True),
        sa.Column("credential", sa.Text(), nullable=True),
        sa.Column("default_keep_alive", sa.String(32), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "ollama_pulls",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "instance_id",
            sa.String(36),
            sa.ForeignKey("ollama_instances.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("model", sa.String(240), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("detail", sa.String(240), nullable=True),
        sa.Column("total_bytes", sa.BigInteger(), nullable=True),
        sa.Column("completed_bytes", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_index(
        "ix_ollama_pulls_instance_created",
        "ollama_pulls",
        ["instance_id", "created_at"],
    )


def downgrade():
    op.drop_index("ix_ollama_pulls_instance_created", table_name="ollama_pulls")
    op.drop_table("ollama_pulls")
    op.drop_table("ollama_instances")
