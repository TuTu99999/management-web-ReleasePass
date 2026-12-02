"""Session-bound card proofs and durable state for the native Oracle applet."""

from secrets import token_bytes, token_urlsafe
from time import time
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.card_wire import protocol
from app.config import Settings
from app.errors import ApiError, ErrorCode
from app.models.accounts import Membership, Role
from app.models.approvals import Approval, ApprovalStatus, Challenge
from app.models.cards import Card, CardStatus
from app.models.oracle import OracleCard, OracleOperation, OracleSession
from app.models.release_controls import ApprovalGroup, GroupStatus
from app.security.tokens import Identity, token_hash
from app.services.cards import get_card, get_key, require_active_card
from app.services.oracle_crypto import seal, sign_ticket, unseal, verify

wire: Any = protocol


def now() -> int:
    return int(time())


def state(db: Session, card_id: str, *, lock: bool = False) -> OracleCard:
    row = db.get(OracleCard, card_id, with_for_update=lock)
    if row is None:
        raise ApiError(409, ErrorCode.CARD_UPGRADE_REQUIRED, "Native Oracle V3 card required.")
    return row


def owned(db: Session, identity: Identity, card_id: str, *, usable: bool = True) -> Card:
    card = get_card(db, identity.user, card_id, owner_only=True)
    db.refresh(card, with_for_update=True)
    state(db, card.id)
    if card.status != CardStatus.ACTIVE:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card is revoked.")
    if (
        db.scalar(
            select(Membership.user_id)
            .where(Membership.user_id == identity.user.id, Membership.role == Role.APPROVER)
            .limit(1)
        )
        is None
    ):
        raise ApiError(403, ErrorCode.FORBIDDEN, "Active Approver membership required.")
    if usable:
        require_active_card(db, card)
    return card


def info(card: Card) -> dict[str, Any]:
    return {"card_id": card.id, "user_id": card.owner_id, "key_version": card.key_version}


def create_operation(
    db: Session,
    settings: Settings,
    identity: Identity,
    card_id: str,
    kind: str,
    ticket: bytes,
    expires: int,
    **extra: Any,
) -> OracleOperation:
    operation = OracleOperation(
        id=str(uuid4()),
        card_id=card_id,
        session_id=identity.session.id,
        kind=kind,
        expires_at=expires,
        payload=b"",
    )
    operation.payload = seal(
        settings, "operation", operation.id, {"ticket_hex": ticket.hex(), **extra}
    )
    db.add(operation)
    return operation


def operation(
    db: Session,
    settings: Settings,
    identity: Identity,
    operation_id: str,
    kind: str,
    *,
    allow_completed: bool = False,
) -> tuple[OracleOperation, dict[str, Any]]:
    row = db.get(OracleOperation, operation_id, with_for_update=True)
    if row is None or row.kind != kind:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Oracle operation unavailable.")
    if row.session_id != identity.session.id:
        raise ApiError(403, ErrorCode.CHALLENGE_SESSION_MISMATCH, "Different login session.")
    if not allow_completed and (row.consumed_at is not None or row.expires_at <= now()):
        raise ApiError(409, ErrorCode.INVALID_STATE, "Oracle operation is closed.")
    return row, unseal(settings, "operation", row.id, row.payload)


def invalidate_card(db: Session, card_id: str) -> None:
    db.execute(delete(OracleSession).where(OracleSession.card_id == card_id))
    approvals = db.scalars(
        select(Approval)
        .where(Approval.card_id == card_id, Approval.status == ApprovalStatus.ISSUED)
        .with_for_update()
    ).all()
    for approval in approvals:
        approval.status = ApprovalStatus.INVALIDATED
        if approval.group_id:
            group = db.get(ApprovalGroup, approval.group_id, with_for_update=True)
            if group and group.status != GroupStatus.CONSUMED:
                group.status = GroupStatus.INVALIDATED
    for challenge in db.scalars(
        select(Challenge).where(Challenge.card_id == card_id, Challenge.completed_at.is_(None))
    ):
        challenge.invalidated_at = now()


def prepare_proof(
    db: Session,
    settings: Settings,
    identity: Identity,
    card: Card,
    kind: str,
) -> dict[str, Any]:
    key = get_key(db, card.id, card.key_version)
    if key.expires_at <= now():
        raise ApiError(409, ErrorCode.INVALID_STATE, "Rotate card key before authentication.")
    expires = min(now() + 60, key.expires_at, identity.session.expires_at)
    if kind == "AUTH":
        require_active_card(db, card)
        expires = min(expires, card.pin_expires_at)
    challenge_id = str(uuid4())
    encode = wire.auth_ticket if kind == "AUTH" else wire.pin_state_ticket
    ticket = encode(
        challenge_id, card.id, card.owner_id, expires, token_bytes(32), identity.session.token_hash
    )
    row = create_operation(
        db, settings, identity, card.id, kind, ticket, expires, key_version=card.key_version
    )
    return {"id": row.id, "expires_at": expires, **sign_ticket(settings, ticket)}


def complete_auth(
    db: Session,
    settings: Settings,
    identity: Identity,
    operation_id: str,
    signature: str,
) -> dict[str, Any]:
    row, data = operation(db, settings, identity, operation_id, "AUTH")
    card = owned(db, identity, row.card_id)
    if data["key_version"] != card.key_version:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card key changed.")
    key = get_key(db, card.id, card.key_version)
    verify(
        key.public_key_hex, signature, wire.AUTH_PROOF_DOMAIN + bytes.fromhex(data["ticket_hex"])
    )
    row.consumed_at = now()
    token = token_urlsafe(32)
    expires = min(now() + 300, identity.session.expires_at, key.expires_at, card.pin_expires_at)
    db.add(
        OracleSession(
            token_hash=token_hash(token),
            card_id=card.id,
            session_id=identity.session.id,
            key_version=card.key_version,
            expires_at=expires,
        )
    )
    return {"card_session_token": token, "card_id": card.id, "expires_at": expires}


def complete_pin_state(
    db: Session,
    settings: Settings,
    identity: Identity,
    card_id: str,
    operation_id: str,
    generation: int,
    signature: str,
) -> dict[str, Any]:
    card = owned(db, identity, card_id, usable=False)
    row, data = operation(db, settings, identity, operation_id, "PIN", allow_completed=True)
    if row.card_id != card.id or data["key_version"] != card.key_version:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card/key mismatch.")
    key = get_key(db, card.id, card.key_version)
    if key.expires_at <= now():
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card key expired.")
    verify(
        key.public_key_hex,
        signature,
        wire.PIN_STATE_PROOF_DOMAIN
        + bytes.fromhex(data["ticket_hex"])
        + generation.to_bytes(4, "big"),
    )
    native = state(db, card.id, lock=True)
    if row.consumed_at is not None:
        if data.get("generation") != generation or data.get("proof") != signature.lower():
            raise ApiError(409, ErrorCode.INVALID_STATE, "PIN proof replay differs.")
    else:
        if row.expires_at <= now() or generation < native.pin_generation:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Expired or rolled-back PIN proof.")
        if generation > native.pin_generation:
            invalidate_card(db, card.id)
            native.pin_generation = generation
            card.pin_changed_at = now()
            card.pin_expires_at = now() + card.pin_validity_days * 86400
            card.version += 1
        row.consumed_at = now()
        row.payload = seal(
            settings,
            "operation",
            row.id,
            data | {"generation": generation, "proof": signature.lower()},
        )
    return {
        "pin_change_required": card.pin_expires_at <= now(),
        "pin_expires_at": card.pin_expires_at,
        "pin_generation": native.pin_generation,
    }


def access(db: Session, identity: Identity, card_id: str, token: str) -> dict[str, Any]:
    card = owned(db, identity, card_id)
    row = db.get(OracleSession, token_hash(token))
    if (
        row is None
        or row.card_id != card.id
        or row.session_id != identity.session.id
        or row.key_version != card.key_version
        or row.expires_at <= now()
    ):
        raise ApiError(401, ErrorCode.AUTH_INVALID, "Authenticate the native card first.")
    return {"allowed": True, "card_id": card.id, "expires_at": row.expires_at}
