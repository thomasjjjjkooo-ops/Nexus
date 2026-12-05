"""Add ui_appearance table for custom CSS styling."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    table = op.create_table(
        "ui_appearance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("custom_css", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.String(64), nullable=True),
    )
    op.bulk_insert(
        table,
        [
            {
                "id": 1,
                "enabled": False,
                "custom_css": "",
                "updated_at": None,
                "updated_by": None,
            }
        ],
    )


def downgrade():
    op.drop_table("ui_appearance")
