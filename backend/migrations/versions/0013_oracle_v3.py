"""Add isolated Oracle V3 protocol state without changing simulator contracts."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "oracle_cards",
        sa.Column("card_id", sa.String(36), sa.ForeignKey("cards.id"), primary_key=True),
        sa.Column("applet_version", sa.Integer(), nullable=False),
        sa.Column("pin_generation", sa.BigInteger(), nullable=False),
        sa.Column("grant_sequence", sa.String(20), nullable=False),
    )
    op.create_table(
        "oracle_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("card_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("consumed_at", sa.BigInteger()),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
    )
    for column in ("card_id", "session_id"):
        op.create_index(f"ix_oracle_operations_{column}", "oracle_operations", [column])
    op.create_table(
        "oracle_sessions",
        sa.Column("token_hash", sa.LargeBinary(), primary_key=True),
        sa.Column("card_id", sa.String(36), sa.ForeignKey("cards.id"), nullable=False),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
    )
    for column in ("card_id", "session_id"):
        op.create_index(f"ix_oracle_sessions_{column}", "oracle_sessions", [column])
    op.create_table(
        "oracle_decisions",
        sa.Column(
            "challenge_id", sa.String(36), sa.ForeignKey("signing_challenges.id"), primary_key=True
        ),
        sa.Column("approval_id", sa.String(36), nullable=False, unique=True),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "oracle_receipts",
        sa.Column("card_id", sa.String(36), sa.ForeignKey("cards.id"), primary_key=True),
        sa.Column("sign_counter", sa.String(20), primary_key=True),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("archived_at", sa.BigInteger()),
    )


def downgrade() -> None:
    for name in (
        "oracle_receipts",
        "oracle_decisions",
        "oracle_sessions",
        "oracle_operations",
        "oracle_cards",
    ):
        op.drop_table(name)
