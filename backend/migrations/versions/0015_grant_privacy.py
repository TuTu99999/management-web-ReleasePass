"""Keep original encrypted quota-grant reasons protected after migration."""

from base64 import b64encode

import sqlalchemy as sa
from alembic import op

from app.config import Settings
from app.security.crypto import encrypt

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    key = getattr(connection.dialect, "releasepass_field_key", None) or Settings().audit_key_bytes
    for column in ("reason", "cancellation_reason"):
        for identity, value in connection.execute(
            sa.text(f"SELECT id,{column} FROM quota_grants")
        ).all():
            if value is not None:
                sealed = (
                    "rpf1:"
                    + b64encode(
                        encrypt(key, value.encode(), f"quota_grants.{column}".encode())
                    ).decode()
                )
                connection.execute(
                    sa.text(f"UPDATE quota_grants SET {column}=:value WHERE id=:id"),
                    {"value": sealed, "id": identity},
                )


def downgrade():
    raise RuntimeError("Restore the verified pre-migration backup instead.")
