"""Store encrypted application passwords and account metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "application_passwords",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application", sa.String(100), nullable=False),
        sa.Column("username", sa.String(160), nullable=False),
        sa.Column("encrypted_password", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )


def downgrade():
    op.drop_table("application_passwords")
