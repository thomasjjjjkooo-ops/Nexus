"""Store LM Studio instances, default load presets, and model download tasks."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "lmstudio_instances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("base_url", sa.String(2048), nullable=False, unique=True),
        sa.Column("credential", sa.Text(), nullable=True),
        sa.Column("default_load_config", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "lmstudio_downloads",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "instance_id",
            sa.String(36),
            sa.ForeignKey("lmstudio_instances.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("job_id", sa.String(128), nullable=False),
        sa.Column("model", sa.String(240), nullable=False),
        sa.Column("quantization", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("total_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("downloaded_bytes", sa.BigInteger(), nullable=True),
        sa.Column("bytes_per_second", sa.Float(), nullable=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_index(
        "ix_lmstudio_downloads_instance_created",
        "lmstudio_downloads",
        ["instance_id", "created_at"],
    )


def downgrade():
    op.drop_index(
        "ix_lmstudio_downloads_instance_created", table_name="lmstudio_downloads"
    )
    op.drop_table("lmstudio_downloads")
    op.drop_table("lmstudio_instances")
