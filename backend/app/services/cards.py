from time import time

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.errors import ApiError, ErrorCode
from app.models.accounts import Membership, Role, User
from app.models.approvals import Challenge
from app.models.cards import Card, CardCounterUse, CardKey, CardStatus, Receipt
from app.models.oracle import OracleCard, OracleReceipt
from app.schemas.cards import CardView, ExpiryStatus
from app.security.permissions import hidden_resource

DAY = 86400


def get_card(db: Session, user: User, card_id: str, *, owner_only: bool = False) -> Card:
    card = db.get(Card, card_id)
    if card is None:
        raise hidden_resource(user, "Card not found.")
    if user.id != card.owner_id and (owner_only or not user.is_admin):
        raise ApiError(403, ErrorCode.FORBIDDEN, "Card access required.")
    return card


def get_key(db: Session, card_id: str, version: int) -> CardKey:
    key = db.get(CardKey, (card_id, version))
    if key is None:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card key version is not registered.")
    return key


def expiry_status(expires_at: int, warning_days: int, now: int) -> ExpiryStatus:
    if expires_at <= now:
        return "EXPIRED"
    if expires_at <= now + warning_days * DAY:
        return "EXPIRING"
    return "VALID"


def card_view(db: Session, card: Card) -> CardView:
    key = get_key(db, card.id, card.key_version)
    now = int(time())
    return CardView(
        id=card.id,
        owner_id=card.owner_id,
        status=card.status,
        version=card.version,
        revoked_at=card.revoked_at,
        revoked_reason=card.revoked_reason,
        revocation_synced_to_card_at=card.revocation_synced_to_card_at,
        key_version=card.key_version,
        fingerprint=key.fingerprint,
        key_validity_days=card.key_validity_days,
        pin_validity_days=card.pin_validity_days,
        key_status=expiry_status(key.expires_at, 30, now),
        pin_status=expiry_status(card.pin_expires_at, 14, now),
        key_expires_at=key.expires_at,
        pin_expires_at=card.pin_expires_at,
        pin_changed_at=card.pin_changed_at,
        last_sign_counter=card.last_sign_counter,
    )


def require_enrollable(db: Session, user_id: str) -> None:
    owner = db.get(User, user_id, with_for_update=True)
    if (
        owner is None
        or not owner.active
        or db.scalar(
            select(Membership.user_id)
            .where(Membership.user_id == user_id, Membership.role == Role.APPROVER)
            .limit(1)
        )
        is None
    ):
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card owner must be an active approver.")
    if db.scalar(select(Card.id).where(Card.owner_id == user_id, Card.status == CardStatus.ACTIVE)):
        raise ApiError(409, ErrorCode.INVALID_STATE, "User already has an active card.")


def require_active_card(db: Session, card: Card) -> CardKey:
    key = get_key(db, card.id, card.key_version)
    now = int(time())
    if card.status != CardStatus.ACTIVE or min(key.expires_at, card.pin_expires_at) <= now:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card, key or PIN is unavailable.")
    return key


def require_next_counter(card: Card, proposed: str) -> None:
    if int(proposed) <= int(card.last_sign_counter):
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card signature counter must increase.")


def require_receipt_space(db: Session, card: Card) -> None:
    if db.get(OracleCard, card.id) is not None:
        count = db.scalar(select(func.count()).select_from(OracleReceipt).where(
            OracleReceipt.card_id == card.id, OracleReceipt.archived_at.is_(None)
        )) or 0
        if count >= 32:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Archive the native receipt batch first.")
        return
    archived = exists().where(
        Receipt.card_id == Challenge.card_id,
        Receipt.sign_counter == Challenge.accepted_counter,
        Receipt.descriptor_hash == Challenge.descriptor_hash,
    )
    unarchived = db.scalar(
        select(func.count())
        .select_from(Challenge)
        .where(
            Challenge.card_id == card.id,
            Challenge.accepted_counter.is_not(None),
            ~archived,
        )
    )
    if unarchived is not None and unarchived >= 32:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Archive card receipts before signing again.")


def record_counter(
    db: Session,
    card: Card,
    counter: str,
    action: str,
    operation_id: str,
    *,
    allow_older: bool = False,
) -> None:
    if not allow_older:
        require_next_counter(card, counter)
    if (
        int(counter) <= int(card.counter_floor)
        or db.get(
            CardCounterUse,
            (card.id, counter),
        )
        is not None
    ):
        raise ApiError(
            409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Card counter was already used."
        )
    db.add(
        CardCounterUse(
            card_id=card.id,
            sign_counter=counter,
            action=action,
            operation_id=operation_id,
        )
    )
    card.last_sign_counter = str(max(int(card.last_sign_counter), int(counter)))
