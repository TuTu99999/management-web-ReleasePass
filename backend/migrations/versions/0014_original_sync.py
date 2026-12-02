"""Keep original evidence and encrypt previously clear sensitive fields."""

from base64 import b64encode

import sqlalchemy as sa
from alembic import op

from app.config import Settings
from app.security.crypto import encrypt

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

FIELDS = {
    "profiles": ("display_name", "email", "department", "job_title"),
    "cards": ("revoked_reason",),
    "release_requests": ("reason",),
    "request_events": ("reason",),
    "deployments": ("reason",),
}


def upgrade():
    op.create_table(
        "original_records",
        sa.Column("source_table", sa.String(64), primary_key=True),
        sa.Column("source_key", sa.String(128), primary_key=True),
        sa.Column("row_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
    )
    connection = op.get_bind()
    key = getattr(connection.dialect, "releasepass_field_key", None) or Settings().audit_key_bytes
    for table, columns in FIELDS.items():
        pk = "user_id" if table == "profiles" else "id"
        for column in columns:
            op.alter_column(table, column, type_=sa.Text())
            rows = connection.execute(sa.text(f"SELECT {pk}, {column} FROM {table}")).all()
            for identity, value in rows:
                if value is not None:
                    encrypted = (
                        "rpf1:"
                        + b64encode(
                            encrypt(key, value.encode(), f"{table}.{column}".encode())
                        ).decode()
                    )
                    connection.execute(
                        sa.text(f"UPDATE {table} SET {column}=:value WHERE {pk}=:id"),
                        {"value": encrypted, "id": identity},
                    )


def downgrade():
    raise RuntimeError("Use the verified pre-migration backup to restore encrypted fields.")
