"""Add ComfyUI workflow parameter_schema and run parameters for parameterized forms and gallery."""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "comfy_workflows",
        sa.Column(
            "parameter_schema",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.add_column(
        "comfy_runs",
        sa.Column(
            "parameters",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade():
    op.drop_column("comfy_runs", "parameters")
    op.drop_column("comfy_workflows", "parameter_schema")
