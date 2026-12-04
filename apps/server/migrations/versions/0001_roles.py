"""Create the built-in role catalog."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    roles = op.create_table("roles", sa.Column("name", sa.String(32), primary_key=True))
    op.bulk_insert(
        roles,
        [
            {"name": "administrator"},
            {"name": "operator"},
            {"name": "developer"},
            {"name": "viewer"},
        ],
    )


def downgrade() -> None:
    op.drop_table("roles")
