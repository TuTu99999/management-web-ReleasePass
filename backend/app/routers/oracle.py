"""Native card bridge contract. Web keeps using the existing REST resources."""

from hashlib import sha256
from secrets import token_bytes, token_hex
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field, StringConstraints
from sqlalchemy import delete, select

from app.card_wire import card_v3, protocol
from app.errors import ApiError, ErrorCode
from app.models.accounts import Membership, Role, User
from app.models.approvals import Challenge, Decision
from app.models.cards import Card, CardKey, CardStatus, Enrollment
from app.models.oracle import OracleCard, OracleDecision, OracleOperation, OracleSession
from app.models.quota import GrantStatus, QuotaGrant
from app.models.release_controls import ReleaseControl
from app.models.releases import RequestStatus
from app.routers.accounts import me
from app.routers.inventory import Key
from app.schemas.accounts import Input
from app.schemas.approvals import CompleteInput
from app.schemas.cards import EnrollmentInput, Signature
from app.schemas.inventory import Digest
from app.security.tokens import Admin, Authenticated, Database
from app.services import oracle_decisions
from app.services.accounts import audit
from app.services.cards import card_view, get_card, get_key, require_enrollable
from app.services.oracle_crypto import sign_ticket, unseal, verify
from app.services.oracle_state import (
    access,
    complete_auth,
    complete_pin_state,
    create_operation,
    info,
    invalidate_card,
    now,
    owned,
    prepare_proof,
    state,
)
from app.services.quota import assert_grant_open, grant_view, require_operational

wire: Any = protocol
v3: Any = card_v3


def enabled(request: Request, identity: Authenticated) -> None:
    if not request.app.state.settings.oracle_enabled:
        raise ApiError(503, ErrorCode.BACKEND_UNAVAILABLE, "Oracle integration is disabled.")


router = APIRouter(prefix="/oracle", dependencies=[Depends(enabled)], tags=["Oracle V3"])


class CardProfile(Input):
    display_name: str
    employee_code: str
    email: str = ""
    department: str = ""
    job_title: str = ""


@router.put("/me/profile")
def sync_card_profile(
    db: Database,
    identity: Authenticated,
    request: Request,
    body: CardProfile,
) -> dict[str, Any]:
    from app.models.cards import Profile
    from app.routers.cards import profile_details

    try:
        v3.profile(body.model_dump())
    except ValueError as exc:
        raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Profile exceeds card capability.") from exc
    db.refresh(identity.user, with_for_update=True)
    profile = db.get(Profile, identity.user.id, with_for_update=True)
    employee_code = profile.employee_code if profile else identity.user.id
    if body.employee_code != employee_code:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Employee code is immutable.")
    if profile is None:
        profile = Profile(
            user_id=identity.user.id, employee_code=employee_code, display_name=body.display_name
        )
        db.add(profile)
    profile.display_name = body.display_name
    profile.email = body.email or None
    profile.department = body.department or None
    profile.job_title = body.job_title or None
    profile.profile_version = (profile.profile_version or 1) + 1
    profile.synced_at = now()
    db.flush()
    audit(db, request, identity.user.id, "oracle.profile.sync", "profile", identity.user.id)
    db.commit()
    return profile_details(db, identity).model_dump(mode="json")


class Proof(Input):
    signature_hex: Signature


class PersonalizationProof(Proof):
    public_key_hex: Annotated[str, StringConstraints(pattern=r"^04[a-fA-F0-9]{128}$")]
    applet_version: Annotated[int, Field(ge=3, le=3)]


class PinProof(Proof):
    generation: Annotated[int, Field(ge=0, le=0xFFFFFFFF)]


class OperationGrant(Input):
    nonce_hex: Digest
    operation: int
    payload_sha256: Digest
    key_version: Annotated[int, Field(ge=1, le=65535)]


class RotationProof(Input):
    ticket_hex: Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-fA-F]{2}){1,1024}$")]
    public_key_hex: Annotated[str, StringConstraints(pattern=r"^04[a-fA-F0-9]{128}$")]
    old_signature_hex: Signature
    new_signature_hex: Signature


class QuotaChallenge(Input):
    nonce_hex: Digest
    balance: Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,19})$")]
    grant_sequence: Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,19})$")]
    sign_counter: Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,19})$")]
    key_version: Annotated[int, Field(ge=1, le=65535)]


class RawReceipt(Input):
    receipt_hex: Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-fA-F]{2}){1,1104}$")]


class Archive(Input):
    receipts_hex: Annotated[
        list[Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-fA-F]{2}){1,1104}$")]],
        Field(min_length=1, max_length=32),
    ]


@router.get("/me")
def oracle_me(db: Database, identity: Authenticated) -> dict[str, Any]:
    return me(db, identity).model_dump(mode="json")


@router.get("/cards/{card_id}")
def oracle_card(db: Database, identity: Authenticated, card_id: str) -> dict[str, Any]:
    card = get_card(db, identity.user, card_id)
    native = state(db, card.id)
    return card_view(db, card).model_dump(mode="json") | {
        "applet_version": native.applet_version,
        "pin_change_required": card.pin_expires_at <= now(),
        "pin_generation": native.pin_generation,
    }


@router.post("/cards/enrollments")
def enroll_prepare(
    db: Database,
    admin: Admin,
    identity: Authenticated,
    request: Request,
    body: EnrollmentInput,
) -> dict[str, Any]:
    require_enrollable(db, body.user_id)
    row = Enrollment(
        **body.model_dump(), admin_id=admin.id, nonce=token_hex(32), expires_at=now() + 300
    )
    db.add(row)
    db.flush()
    ticket = wire.enroll_ticket(row.id, row.card_id, row.user_id, 1, bytes.fromhex(row.nonce))
    create_operation(
        db,
        request.app.state.settings,
        identity,
        row.card_id,
        "ENROLL",
        ticket,
        row.expires_at,
        enrollment_id=row.id,
    )
    result = {
        "id": row.id,
        "card_id": row.card_id,
        "user_id": row.user_id,
        "expires_at": row.expires_at,
        **sign_ticket(request.app.state.settings, ticket),
    }
    audit(db, request, admin.id, "oracle.enrollment.create", "enrollment", row.id)
    db.commit()
    return result


@router.post("/cards/enrollments/{enrollment_id}/complete")
def enroll_complete(
    db: Database,
    admin: Admin,
    request: Request,
    enrollment_id: str,
    body: PersonalizationProof,
) -> dict[str, Any]:
    row = db.get(Enrollment, enrollment_id, with_for_update=True)
    if row is None or row.admin_id != admin.id:
        raise ApiError(403, ErrorCode.FORBIDDEN, "Enrollment belongs to another Admin.")
    ticket = wire.enroll_ticket(row.id, row.card_id, row.user_id, 1, bytes.fromhex(row.nonce))
    verify(body.public_key_hex, body.signature_hex, wire.PROOF_DOMAIN + ticket)
    point = body.public_key_hex.lower()
    if row.completed_at is not None:
        key = get_key(db, row.card_id, 1)
        if key.public_key_hex != point:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Enrollment proof differs.")
        return card_view(db, db.get_one(Card, row.card_id)).model_dump(mode="json")
    if row.expires_at <= now():
        raise ApiError(409, ErrorCode.INVALID_STATE, "Enrollment expired.")
    require_enrollable(db, row.user_id)
    if db.scalar(select(CardKey.card_id).where(CardKey.public_key_hex == point)):
        raise ApiError(409, ErrorCode.INVALID_STATE, "Public key already registered.")
    card = Card(
        id=row.card_id,
        owner_id=row.user_id,
        status=CardStatus.ACTIVE,
        key_validity_days=row.key_validity_days,
        pin_validity_days=row.pin_validity_days,
        pin_changed_at=now(),
        pin_expires_at=now() + row.pin_validity_days * 86400,
    )
    db.add(card)
    db.flush()
    db.add(
        CardKey(
            card_id=card.id,
            key_version=1,
            public_key_hex=point,
            fingerprint=sha256(bytes.fromhex(point)).hexdigest(),
            valid_from=now(),
            expires_at=now() + row.key_validity_days * 86400,
        )
    )
    db.add(OracleCard(card_id=card.id, applet_version=3, pin_generation=0, grant_sequence="0"))
    row.completed_at = now()
    audit(db, request, admin.id, "oracle.enrollment.complete", "card", card.id)
    db.commit()
    return card_view(db, card).model_dump(mode="json")


@router.post("/cards/{card_id}/pin-state-challenges")
def pin_prepare(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
) -> dict[str, Any]:
    result = prepare_proof(
        db, request.app.state.settings, identity, owned(db, identity, card_id, usable=False), "PIN"
    )
    audit(db, request, identity.user.id, "oracle.pin.challenge", "card", card_id)
    db.commit()
    return result


@router.post("/cards/{card_id}/pin-state-challenges/{challenge_id}/complete")
def pin_complete(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
    challenge_id: str,
    body: PinProof,
) -> dict[str, Any]:
    result = complete_pin_state(
        db,
        request.app.state.settings,
        identity,
        card_id,
        challenge_id,
        body.generation,
        body.signature_hex,
    )
    audit(db, request, identity.user.id, "oracle.pin.proof", "card", card_id)
    db.commit()
    return result


@router.post("/cards/{card_id}/auth-challenges")
def auth_prepare(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
) -> dict[str, Any]:
    result = prepare_proof(
        db, request.app.state.settings, identity, owned(db, identity, card_id), "AUTH"
    )
    audit(db, request, identity.user.id, "oracle.auth.challenge", "card", card_id)
    db.commit()
    return result


@router.post("/card-auth-challenges/{challenge_id}/complete")
def auth_complete(
    db: Database,
    identity: Authenticated,
    request: Request,
    challenge_id: str,
    body: Proof,
) -> dict[str, Any]:
    result = complete_auth(
        db, request.app.state.settings, identity, challenge_id, body.signature_hex
    )
    audit(db, request, identity.user.id, "oracle.auth.complete", "card", result["card_id"])
    db.commit()
    return result


@router.get("/cards/{card_id}/access")
def card_access(
    db: Database,
    identity: Authenticated,
    card_id: str,
    card_session: Annotated[str, Header(alias="X-Card-Session")] = "",
) -> dict[str, Any]:
    return access(db, identity, card_id, card_session)


@router.post("/cards/{card_id}/sessions/end")
def end_session(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
) -> dict[str, bool]:
    get_card(db, identity.user, card_id, owner_only=True)
    db.execute(
        delete(OracleSession).where(
            OracleSession.card_id == card_id, OracleSession.session_id == identity.session.id
        )
    )
    audit(db, request, identity.user.id, "oracle.session.end", "card", card_id)
    db.commit()
    return {"ended": True}


@router.post("/cards/{card_id}/operation-grants")
def operation_grant(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
    body: OperationGrant,
) -> dict[str, str]:
    if body.operation not in v3.GUARDED_COMMANDS:
        raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Unsupported card operation.")
    card = get_card(db, identity.user, card_id)
    db.refresh(card, with_for_update=True)
    state(db, card.id)
    if card.status == CardStatus.ACTIVE and card.owner_id != identity.user.id:
        raise ApiError(403, ErrorCode.FORBIDDEN, "Only owner may operate an active card.")
    if body.key_version != card.key_version:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card key changed.")
    key = get_key(db, card.id, card.key_version)
    account = db.get(User, card.owner_id)
    member = (
        bool(account and account.active)
        and db.scalar(
            select(Membership.user_id)
            .where(Membership.user_id == card.owner_id, Membership.role == Role.APPROVER)
            .limit(1)
        )
        is not None
    )
    flags = (1 if card.status == CardStatus.ACTIVE else 0) | (2 if member else 0)
    flags |= 4 if card.pin_expires_at > now() else 0
    if body.operation != 0x40:
        flags |= 8
    else:
        # The grant must describe the exact packet for a known decision and its
        # current project state; a generic JWT cannot mint release permission.
        for native_decision, challenge in db.execute(
            select(OracleDecision, Challenge)
            .join(Challenge, OracleDecision.challenge_id == Challenge.id)
            .where(
                Challenge.card_id == card.id,
                Challenge.completed_at.is_(None),
                Challenge.invalidated_at.is_(None),
                Challenge.expires_at > now(),
            )
        ):
            data = unseal(
                request.app.state.settings,
                "decision",
                native_decision.challenge_id,
                native_decision.payload,
            )
            if data.get("payload_sha256") != body.payload_sha256.lower():
                continue
            from app.models.releases import ReleaseRequest

            release = db.get_one(ReleaseRequest, challenge.request_id)
            control = db.get(ReleaseControl, release.project_id)
            if (control is None or not control.frozen) and release.revision == challenge.revision:
                flags |= 8
            break
    ticket = wire.card_grant(
        info(card),
        bytes.fromhex(body.nonce_hex),
        body.operation,
        b"",
        now(),
        key.expires_at,
        card.pin_expires_at,
        flags=flags,
        payload_hash=bytes.fromhex(body.payload_sha256),
    )
    result: dict[str, str] = sign_ticket(request.app.state.settings, ticket)
    audit(
        db,
        request,
        identity.user.id,
        "oracle.operation.grant",
        "card",
        card_id,
        payload={"operation": body.operation},
    )
    db.commit()
    return result


@router.post("/cards/{card_id}/key-rotations")
def rotation_prepare(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
) -> dict[str, Any]:
    card = owned(db, identity, card_id, usable=False)
    key = get_key(db, card.id, card.key_version)
    pending = db.scalar(
        select(OracleOperation)
        .where(
            OracleOperation.card_id == card.id,
            OracleOperation.kind == "ROTATE",
            OracleOperation.consumed_at.is_(None),
        )
        .with_for_update()
    )
    if pending is not None:
        data = unseal(request.app.state.settings, "operation", pending.id, pending.payload)
        return {
            "id": pending.id,
            "rotation_required": True,
            **data,
            **sign_ticket(request.app.state.settings, bytes.fromhex(data["ticket_hex"])),
        }
    if key.expires_at > now():
        return {"rotation_required": False}
    if card.key_version >= 65535:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Card key-version capacity reached.")
    rotation_id = str(uuid4())
    ticket = wire.rotation_ticket(
        rotation_id,
        card.id,
        card.owner_id,
        card.key_version,
        card.key_version + 1,
        bytes.fromhex(key.public_key_hex),
        token_bytes(32),
    )
    pending = create_operation(
        db,
        request.app.state.settings,
        identity,
        card.id,
        "ROTATE",
        ticket,
        now() + 86400,
        old_version=card.key_version,
        new_version=card.key_version + 1,
    )
    result = {
        "id": pending.id,
        "rotation_required": True,
        "old_version": card.key_version,
        "new_version": card.key_version + 1,
        **sign_ticket(request.app.state.settings, ticket),
    }
    audit(db, request, identity.user.id, "oracle.rotation.prepare", "card", card.id)
    db.commit()
    return result


@router.post("/cards/{card_id}/key-rotations/{rotation_id}/complete")
def rotation_complete(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
    rotation_id: str,
    body: RotationProof,
) -> dict[str, Any]:
    card = owned(db, identity, card_id, usable=False)
    pending = db.get(OracleOperation, rotation_id, with_for_update=True)
    if pending is None or pending.card_id != card.id or pending.kind != "ROTATE":
        raise ApiError(409, ErrorCode.INVALID_STATE, "Rotation unavailable.")
    data = unseal(request.app.state.settings, "operation", pending.id, pending.payload)
    if data["ticket_hex"] != body.ticket_hex.lower():
        raise ApiError(409, ErrorCode.INVALID_STATE, "Rotation ticket mismatch.")
    old_key = get_key(db, card.id, data["old_version"])
    point = bytes.fromhex(body.public_key_hex)
    message = bytes.fromhex(body.ticket_hex) + point
    verify(old_key.public_key_hex, body.old_signature_hex, wire.ROTATE_OLD_DOMAIN + message)
    verify(body.public_key_hex, body.new_signature_hex, wire.ROTATE_NEW_DOMAIN + message)
    if pending.consumed_at is None:
        if card.key_version != data["old_version"] or db.scalar(
            select(CardKey.card_id).where(CardKey.public_key_hex == body.public_key_hex.lower())
        ):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Rotation conflicts with registered key.")
        invalidate_card(db, card.id)
        db.add(
            CardKey(
                card_id=card.id,
                key_version=data["new_version"],
                public_key_hex=body.public_key_hex.lower(),
                fingerprint=sha256(point).hexdigest(),
                valid_from=now(),
                expires_at=now() + card.key_validity_days * 86400,
            )
        )
        card.key_version = data["new_version"]
        card.version += 1
        pending.consumed_at = now()
    elif get_key(db, card.id, data["new_version"]).public_key_hex != body.public_key_hex.lower():
        raise ApiError(409, ErrorCode.INVALID_STATE, "Completed rotation proof differs.")
    audit(db, request, identity.user.id, "oracle.rotation.complete", "card", card.id)
    db.commit()
    return {"rotated": True, "card": card_view(db, card).model_dump(mode="json")}


@router.get("/cards/{card_id}/quota")
def quota(db: Database, identity: Authenticated, card_id: str) -> dict[str, str]:
    card = owned(db, identity, card_id)
    return oracle_decisions.quota_state(db, card)


@router.get("/cards/{card_id}/quota-grants")
def quota_grants(db: Database, identity: Authenticated, card_id: str) -> list[dict[str, Any]]:
    card = owned(db, identity, card_id)
    return [
        grant_view(g).model_dump(mode="json")
        for g in db.scalars(
            select(QuotaGrant).where(QuotaGrant.card_id == card.id).order_by(QuotaGrant.created_at)
        )
    ]


@router.post("/quota-grants/{grant_id}/claim-challenges")
def quota_challenge(
    db: Database,
    identity: Authenticated,
    request: Request,
    grant_id: str,
    body: QuotaChallenge,
) -> dict[str, Any]:
    grant = db.get(QuotaGrant, grant_id)
    if grant is None:
        raise ApiError(404, ErrorCode.NOT_FOUND, "Grant unavailable.")
    card = owned(db, identity, grant.card_id)
    db.refresh(grant, with_for_update=True)
    native = state(db, card.id, lock=True)
    assert_grant_open(grant)
    if (
        body.balance != card.quota_balance
        or body.grant_sequence != native.grant_sequence
        or body.sign_counter != card.last_sign_counter
        or body.key_version != card.key_version
    ):
        raise ApiError(409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Card checkpoint differs.")
    require_operational(db, card, except_grant=grant.id)
    if grant.status == GrantStatus.PENDING_ACCEPTANCE:
        grant.operation_id = str(uuid4())
        grant.status = GrantStatus.CLAIMING
        grant.version += 1
    elif not grant.ticket or "oracle_ticket_hex" not in grant.ticket:
        raise ApiError(409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Reconcile original claim.")
    expires = min(grant.claim_expires_at, now() + 300)
    if expires <= now():
        raise ApiError(409, ErrorCode.GRANT_EXPIRED, "Grant expired.")
    try:
        raw = v3.quota_ticket(
            info(card),
            grant.id,
            int(native.grant_sequence) + 1,
            int(grant.amount),
            int(card.quota_balance),
            bytes.fromhex(body.nonce_hex),
            now(),
            expires,
            admin_id=grant.granted_by,
            operation_id=grant.operation_id,
        )
        if int(card.quota_balance) + int(grant.amount) >= 2**64:
            raise ValueError("quota overflow")
    except (ValueError, OverflowError) as exc:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Grant exceeds card capacity.") from exc
    previous = (grant.ticket or {}).get("oracle_tickets", [])
    if len(previous) >= 8:
        raise ApiError(409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Reconcile pending grant.")
    envelope = sign_ticket(request.app.state.settings, raw)
    grant.ticket = {
        "oracle_ticket_hex": raw.hex(),
        "oracle_tickets": previous + [raw.hex()],
        "nonce_hex": body.nonce_hex.lower(),
        "expires_at": expires,
    }
    grant.ticket_signature_hex = envelope["signature_hex"]
    audit(db, request, identity.user.id, "oracle.quota.ticket", "quota_grant", grant.id)
    db.commit()
    return {"operation_id": grant.operation_id, **envelope}


@router.post("/cards/{card_id}/quota-receipts")
def receipt_record(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
    body: RawReceipt,
) -> dict[str, str]:
    # Historical evidence remains reconcilable after PIN/key expiry; it cannot
    # create an approval or grant deployment permission.
    card = get_card(db, identity.user, card_id, owner_only=True)
    db.refresh(card, with_for_update=True)
    result = oracle_decisions.record_receipt(
        db, request.app.state.settings, card, bytes.fromhex(body.receipt_hex)
    )
    audit(db, request, identity.user.id, "oracle.receipt.record", "card", card.id)
    db.commit()
    return result


@router.post("/cards/{card_id}/receipt-archives")
def archive(
    db: Database,
    identity: Authenticated,
    request: Request,
    card_id: str,
    body: Archive,
) -> dict[str, Any]:
    from app.models.cards import Receipt
    from app.models.oracle import OracleReceipt

    card = owned(db, identity, card_id)
    raws = [bytes.fromhex(value) for value in body.receipts_hex]
    counters = []
    for raw in raws:
        oracle_decisions.record_receipt(db, request.app.state.settings, card, raw)
        parsed = v3.receipt(raw)
        counter = str(parsed["counter"])
        counters.append(parsed["counter"])
        row = db.get_one(OracleReceipt, (card.id, counter))
        row.archived_at = now()
        old = db.scalar(
            select(Receipt).where(Receipt.card_id == card.id, Receipt.sign_counter == counter)
        )
        if old is None:
            db.add(
                Receipt(
                    card_id=card.id,
                    key_version=parsed["details"]["key_version"],
                    descriptor_hash=sha256(parsed["body"]).hexdigest(),
                    sign_counter=counter,
                    signature_hex=parsed["signature"].hex(),
                    archived_at=now(),
                )
            )
    if counters != sorted(set(counters)):
        raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Receipt batch must increase uniquely.")
    ticket_bytes = wire.archive_ticket(
        info(card), len(raws), counters[-1], wire.receipt_batch_hash(raws)
    )
    result = {
        "archived": len(raws),
        "last_counter": str(counters[-1]),
        **sign_ticket(request.app.state.settings, ticket_bytes),
    }
    audit(
        db,
        request,
        identity.user.id,
        "oracle.archive",
        "card",
        card.id,
        payload={"count": len(raws)},
    )
    db.commit()  # No signed acknowledgement leaves the server before durable commit.
    return result


def open_challenge(db: Database, identity: Any, challenge_id: str) -> tuple[Challenge, Any, Card]:
    from app.routers.approvals import find_challenge
    from app.routers.releases import get_release
    from app.services.requests import require_assigned_approver

    challenge = find_challenge(db, identity, challenge_id)
    release = get_release(db, identity.user, challenge.request_id)
    require_assigned_approver(db, release, identity.user)
    return challenge, release, owned(db, identity, challenge.card_id)


@router.get("/signing-challenges/{challenge_id}")
def challenge_get(
    db: Database,
    identity: Authenticated,
    request: Request,
    challenge_id: str,
) -> dict[str, Any]:
    challenge, _, _ = open_challenge(db, identity, challenge_id)
    data = oracle_decisions.decision_data(db, request.app.state.settings, challenge.id)
    return {
        "id": challenge.id,
        "card_id": challenge.card_id,
        "descriptor_hex": data["descriptor_hex"],
        "expires_at": challenge.expires_at,
    }


@router.post("/signing-challenges/{challenge_id}/card-ticket")
def challenge_ticket(
    db: Database,
    identity: Authenticated,
    request: Request,
    challenge_id: str,
) -> dict[str, Any]:
    challenge, release, card = open_challenge(db, identity, challenge_id)
    from app.services.comparison import require_comparison
    from app.services.release_controls import require_group_open, require_unfrozen

    if challenge.action != Decision.REVOKE_APPROVAL:
        require_unfrozen(db, release.project_id)
        if release.revision != challenge.revision or release.status not in (
            RequestStatus.PENDING_APPROVAL,
            RequestStatus.PARTIALLY_APPROVED,
        ):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Request round changed.")
        require_group_open(db, release)
        require_comparison(db, release, challenge.descriptor.get("comparison_version", ""), True)
    result = oracle_decisions.ticket(db, request.app.state.settings, challenge, card)
    audit(db, request, identity.user.id, "oracle.decision.ticket", "challenge", challenge.id)
    db.commit()
    return result


@router.post("/signing-challenges/{challenge_id}/complete")
def challenge_complete(
    db: Database,
    identity: Authenticated,
    request: Request,
    challenge_id: str,
    body: CompleteInput,
    key: Key,
) -> Response:
    from app.routers.approvals import complete_challenge

    return complete_challenge(db, identity, key, request, challenge_id, body)
