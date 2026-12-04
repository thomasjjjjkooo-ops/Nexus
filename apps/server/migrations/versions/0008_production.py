"""Persist account status, OIDC login transactions and compute ownership."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "oidc_accounts",
        sa.Column("issuer", sa.String(512), primary_key=True),
        sa.Column("subject", sa.String(255), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
    )
    op.create_table(
        "oidc_transactions",
        sa.Column("state_hash", sa.String(64), primary_key=True),
        sa.Column("browser_hash", sa.String(64), nullable=False),
        sa.Column("nonce", sa.String(43), nullable=False),
        sa.Column("verifier", sa.String(43), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
    )
    op.create_index(
        "ix_oidc_transactions_expires_at", "oidc_transactions", ["expires_at"]
    )
    with op.batch_alter_table("compute_jobs") as batch:
        batch.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_compute_jobs_owner", "users", ["owner_id"], ["id"])
        batch.create_index("ix_compute_jobs_owner_id", ["owner_id"])


def downgrade():
    # Prior releases only recognize the bootstrap account. Revoke sessions before
    # removing account status and external identities.
    op.execute(sa.text("DELETE FROM login_sessions"))
    with op.batch_alter_table("compute_jobs") as batch:
        batch.drop_index("ix_compute_jobs_owner_id")
        batch.drop_constraint("fk_compute_jobs_owner", type_="foreignkey")
        batch.drop_column("owner_id")
    op.drop_table("oidc_transactions")
    op.drop_table("oidc_accounts")
    op.drop_column("users", "disabled")
