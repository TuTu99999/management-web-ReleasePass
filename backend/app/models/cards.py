from enum import StrEnum
from typing import Literal

from sqlalchemy import BigInteger, Enum, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.accounts import new_id
from app.models.foundation import Base
from app.security.fields import EncryptedText


class CardStatus(StrEnum):
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"


class Card(Base):
    __tablename__ = "cards"
    __table_args__ = (
        Index(
            "uq_cards_active_owner",
            "owner_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[CardStatus] = mapped_column(Enum(CardStatus, name="card_status"))
    version: Mapped[int] = mapped_column(default=1)
    key_version: Mapped[int] = mapped_column(default=1)
    revoked_reason: Mapped[str | None] = mapped_column(EncryptedText("cards.revoked_reason"))
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)
    revocation_synced_to_card_at: Mapped[int | None] = mapped_column(BigInteger)
    key_validity_days: Mapped[int]
    pin_validity_days: Mapped[int]
    pin_changed_at: Mapped[int] = mapped_column(BigInteger)
    pin_expires_at: Mapped[int] = mapped_column(BigInteger)
    last_sign_counter: Mapped[str] = mapped_column(String(20), default="0")
    counter_floor: Mapped[str] = mapped_column(String(20), server_default="0")
    quota_balance: Mapped[str] = mapped_column(String(20), server_default="0")
    quota_as_of: Mapped[int | None] = mapped_column(BigInteger)


class CardCounterUse(Base):
    __tablename__ = "card_counter_uses"

    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), primary_key=True)
    sign_counter: Mapped[str] = mapped_column(String(20), primary_key=True)
    action: Mapped[str] = mapped_column(String(32))
    operation_id: Mapped[str] = mapped_column(String(128))


class CardKey(Base):
    __tablename__ = "card_keys"

    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), primary_key=True)
    key_version: Mapped[int] = mapped_column(primary_key=True)
    public_key_hex: Mapped[str] = mapped_column(String(130), unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    valid_from: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger)


class Enrollment(Base):
    __tablename__ = "enrollments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    admin_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    card_id: Mapped[str] = mapped_column(String(36), unique=True, default=new_id)
    nonce: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[int] = mapped_column(BigInteger)
    completed_at: Mapped[int | None] = mapped_column(BigInteger)
    key_validity_days: Mapped[int]
    pin_validity_days: Mapped[int]


class Profile(Base):
    __tablename__ = "profiles"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    display_name: Mapped[str] = mapped_column(EncryptedText("profiles.display_name"))
    employee_code: Mapped[str] = mapped_column(String(128), unique=True)
    email: Mapped[str | None] = mapped_column(EncryptedText("profiles.email"))
    department: Mapped[str | None] = mapped_column(EncryptedText("profiles.department"))
    profile_version: Mapped[int] = mapped_column(default=1)
    synced_at: Mapped[int | None] = mapped_column(BigInteger)
    job_title: Mapped[str | None] = mapped_column(EncryptedText("profiles.job_title"))
    photo: Mapped[bytes | None]
    photo_sha256: Mapped[str | None] = mapped_column(String(64))
    photo_content_type: Mapped[Literal["image/jpeg", "image/png"] | None] = mapped_column(
        String(20)
    )


class Receipt(Base):
    __tablename__ = "receipts"
    __table_args__ = (UniqueConstraint("card_id", "sign_counter"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), index=True)
    key_version: Mapped[int]
    descriptor_hash: Mapped[str] = mapped_column(String(64))
    sign_counter: Mapped[str] = mapped_column(String(20))
    signature_hex: Mapped[str] = mapped_column(String(160))
    archived_at: Mapped[int] = mapped_column(BigInteger)
