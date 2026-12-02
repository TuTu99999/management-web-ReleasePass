from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, Boolean, Enum, ForeignKey, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.accounts import new_id
from app.models.foundation import Base
from app.security.fields import EncryptedText


class GrantStatus(StrEnum):
    PENDING_ACCEPTANCE = "PENDING_ACCEPTANCE"
    CLAIMING = "CLAIMING"
    PENDING_RECONCILIATION = "PENDING_RECONCILIATION"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class TransactionType(StrEnum):
    GRANT_RECEIVED = "GRANT_RECEIVED"
    APPROVAL_SPENT = "APPROVAL_SPENT"


class TransactionStatus(StrEnum):
    RECONCILED = "RECONCILED"
    PENDING_RECONCILIATION = "PENDING_RECONCILIATION"


class QuotaGrant(Base):
    __tablename__ = "quota_grants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), index=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    granted_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    amount: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(EncryptedText("quota_grants.reason"))
    claim_expires_at: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger)
    accepted_at: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[GrantStatus] = mapped_column(Enum(GrantStatus, name="quota_grant_status"))
    version: Mapped[int] = mapped_column(default=1)
    operation_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    ticket: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    ticket_signature_hex: Mapped[str | None] = mapped_column(String(160))
    cancellation_reason: Mapped[str | None] = mapped_column(
        EncryptedText("quota_grants.cancellation_reason")
    )


class QuotaTransaction(Base):
    __tablename__ = "quota_transactions"

    transaction_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    type: Mapped[TransactionType] = mapped_column(Enum(TransactionType, name="quota_tx_type"))
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), index=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    granted_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), index=True)
    request_id: Mapped[str | None] = mapped_column(ForeignKey("release_requests.id"))
    revision: Mapped[int | None]
    decision: Mapped[str | None] = mapped_column(String(8))
    delta: Mapped[str] = mapped_column(String(21))
    balance_before: Mapped[str] = mapped_column(String(20))
    balance_after: Mapped[str] = mapped_column(String(20))
    grant_id: Mapped[str | None] = mapped_column(ForeignKey("quota_grants.id"))
    operation_id: Mapped[str] = mapped_column(String(36), unique=True)
    key_version: Mapped[int]
    sign_counter: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[TransactionStatus] = mapped_column(
        Enum(TransactionStatus, name="quota_tx_status")
    )
    descriptor_hash: Mapped[str] = mapped_column(String(64))
    signature_hex: Mapped[str] = mapped_column(String(160))


class QuotaControl(Base):
    __tablename__ = "quota_control"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    reconciliation_required: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    version: Mapped[int] = mapped_column(server_default=text("1"))
