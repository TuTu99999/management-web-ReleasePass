"""Oracle applet state; simulator-only cards keep using the original tables."""

from sqlalchemy import BigInteger, ForeignKey, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.foundation import Base


class OracleCard(Base):
    __tablename__ = "oracle_cards"

    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), primary_key=True)
    applet_version: Mapped[int] = mapped_column(default=3)
    pin_generation: Mapped[int] = mapped_column(BigInteger, default=0)
    grant_sequence: Mapped[str] = mapped_column(String(20), default="0")


class OracleOperation(Base):
    __tablename__ = "oracle_operations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    card_id: Mapped[str] = mapped_column(String(36), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    expires_at: Mapped[int] = mapped_column(BigInteger)
    consumed_at: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[bytes] = mapped_column(LargeBinary)


class OracleSession(Base):
    __tablename__ = "oracle_sessions"

    token_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    key_version: Mapped[int]
    expires_at: Mapped[int] = mapped_column(BigInteger)


class OracleDecision(Base):
    __tablename__ = "oracle_decisions"

    challenge_id: Mapped[str] = mapped_column(ForeignKey("signing_challenges.id"), primary_key=True)
    approval_id: Mapped[str] = mapped_column(String(36), unique=True)
    payload: Mapped[bytes] = mapped_column(LargeBinary)


class OracleReceipt(Base):
    __tablename__ = "oracle_receipts"

    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"), primary_key=True)
    sign_counter: Mapped[str] = mapped_column(String(20), primary_key=True)
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    archived_at: Mapped[int | None] = mapped_column(BigInteger)


class OriginalRecord(Base):
    """Lossless encrypted source evidence, including retired protocol versions."""

    __tablename__ = "original_records"
    source_table: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    row_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[bytes] = mapped_column(LargeBinary)
