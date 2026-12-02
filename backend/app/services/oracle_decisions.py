"""Native decision/receipt verification shared by web, bridge and runner."""

from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.card_wire import card_v3, protocol
from app.config import Settings
from app.errors import ApiError, ErrorCode
from app.models.approvals import Approval, Challenge, Decision
from app.models.cards import Card, CardKey
from app.models.inventory import Artifact
from app.models.oracle import OracleCard, OracleDecision, OracleReceipt
from app.models.quota import (
    GrantStatus,
    QuotaGrant,
    QuotaTransaction,
    TransactionStatus,
    TransactionType,
)
from app.models.release_controls import ApprovalGroup
from app.models.releases import ReleaseRequest
from app.services.cards import get_key, record_counter
from app.services.oracle_crypto import seal, sign_ticket, unseal, verify
from app.services.oracle_state import now, state
from app.services.quota import require_reconciled

wire: Any = protocol
v3: Any = card_v3


def attach(
    db: Session,
    settings: Settings,
    challenge: Challenge,
    card: Card,
    release: ReleaseRequest,
    artifact: Artifact,
    group: ApprovalGroup | None,
) -> None:
    if db.get(OracleCard, card.id) is None:
        return
    approval_id = str(uuid4())
    action = {Decision.RELEASE: 1, Decision.ROLLBACK: 2, Decision.REVOKE_APPROVAL: 3}[
        challenge.action
    ]
    key = get_key(db, card.id, card.key_version)
    fields = {
        "action": action,
        "challenge_id": challenge.id,
        "approval_id": approval_id,
        "nonce": challenge.nonce,
        "request_id": release.id,
        "release_id": release.release_id,
        "revision": release.revision,
        "project_id": release.project_id,
        "artifact_id": artifact.id,
        "package_name": artifact.package_name,
        "version_name": artifact.version_name,
        "version_code": int(artifact.version_code),
        "apk_sha256": artifact.sha256,
        "apk_size": artifact.size,
        "apk_certificate_sha256": artifact.certificate_sha256,
        "environment_id": release.environment_id,
        "target_device_id": release.device_id,
        "requester_id": release.requester_id,
        "approver_id": card.owner_id,
        "card_id": card.id,
        "key_version": card.key_version,
        "issued_at": now(),
        "expires_at": min(
            now() + settings.approval_ttl_seconds, key.expires_at, card.pin_expires_at
        ),
    }
    if action == 2:
        fields.update(
            from_deployment_id=release.base_deployment_id,
            reason_hash=sha256(release.reason.encode()).hexdigest(),
        )
    elif action == 3:
        original = db.get_one(Approval, challenge.revokes_approval_id)
        fields.update(
            approval_to_revoke_id=original.id,
            original_descriptor_hash=original.descriptor_hash,
            reason_hash=sha256((challenge.revocation_reason or "").encode()).hexdigest(),
        )
    policy = (
        group.policy_hash
        if group
        else sha256(
            f"ReleasePass/single-policy/v3:{release.project_id}:{release.environment_id}".encode()
        ).hexdigest()
    )
    comparison = challenge.descriptor.get("comparison_version")
    if not comparison:
        # Revocation binds the original signed content, not a new release comparison.
        comparison = sha256((challenge.revokes_approval_id or challenge.id).encode()).hexdigest()
    try:
        raw = v3.descriptor(
            wire.encode_descriptor(fields),
            group.id if group else challenge.id,
            bytes.fromhex(policy),
            bytes.fromhex(comparison),
            group.required_count if group else 1,
        )
    except (ValueError, OverflowError, TypeError) as exc:
        raise ApiError(
            422, ErrorCode.VALIDATION_ERROR, "Decision exceeds card capability."
        ) from exc
    challenge.descriptor_hash = sha256(raw).hexdigest()
    db.add(
        OracleDecision(
            challenge_id=challenge.id,
            approval_id=approval_id,
            payload=seal(settings, "decision", challenge.id, {"descriptor_hex": raw.hex()}),
        )
    )


def decision_data(db: Session, settings: Settings, challenge_id: str) -> dict[str, Any]:
    row = db.get(OracleDecision, challenge_id)
    if row is None:
        raise ApiError(409, ErrorCode.CARD_UPGRADE_REQUIRED, "Not a native V3 decision.")
    return unseal(settings, "decision", row.challenge_id, row.payload)


def ticket(
    db: Session,
    settings: Settings,
    challenge: Challenge,
    card: Card,
) -> dict[str, Any]:
    row = db.get_one(OracleDecision, challenge.id)
    data = unseal(settings, "decision", row.challenge_id, row.payload)
    if "receipt_hex" in data:
        return {
            "receipt_hex": data["receipt_hex"],
            "descriptor_hex": data["descriptor_hex"],
        }
    if challenge.completed_at or challenge.invalidated_at or challenge.expires_at <= now():
        raise ApiError(409, ErrorCode.INVALID_STATE, "Challenge is closed.")
    raw = bytes.fromhex(data["descriptor_hex"])
    encoded = v3.decision_ticket(raw, int(card.last_sign_counter), now(), challenge.expires_at)
    result = sign_ticket(settings, encoded)
    packet = (
        len(raw).to_bytes(2, "big")
        + raw
        + wire.envelope(encoded, bytes.fromhex(result["signature_hex"]))
    )
    row.payload = seal(
        settings,
        "decision",
        row.challenge_id,
        data | result | {"payload_sha256": sha256(packet).hexdigest()},
    )
    return {"descriptor_hex": raw.hex(), "expected_counter": card.last_sign_counter, **result}


def quota_state(db: Session, card: Card) -> dict[str, str]:
    native = state(db, card.id)
    return {
        "balance": card.quota_balance,
        "grant_sequence": native.grant_sequence,
        "sign_counter": card.last_sign_counter,
    }


def record_receipt(
    db: Session,
    settings: Settings,
    card: Card,
    raw: bytes,
) -> dict[str, str]:
    native = state(db, card.id, lock=True)
    try:
        decoded = v3.receipt(raw)
    except (ValueError, KeyError, OverflowError) as exc:
        raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Malformed V3 receipt.") from exc
    details = decoded["details"]
    if details["card_id"] != card.id:
        raise ApiError(403, ErrorCode.FORBIDDEN, "Receipt belongs to another card.")
    key = get_key(db, card.id, details["key_version"])
    verify(key.public_key_hex, decoded["signature"].hex(), decoded["signing_input"])
    counter = str(decoded["counter"])
    identity = f"{card.id}:{counter}"
    existing = db.get(OracleReceipt, (card.id, counter))
    if existing:
        saved = unseal(settings, "receipt", identity, existing.payload)
        if saved["receipt_hex"] != raw.hex():
            raise ApiError(
                409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Receipt counter conflict."
            )
        return quota_state(db, card)
    if int(counter) != int(card.last_sign_counter) + 1 or decoded["before"] != int(
        card.quota_balance
    ):
        raise ApiError(
            409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Missing quota/counter checkpoint."
        )
    require_reconciled(db)
    grant = None
    challenge = None
    release = None
    if raw[0] == 2:
        grant = db.get(QuotaGrant, details["grant_id"], with_for_update=True)
        if (
            grant is None
            or grant.card_id != card.id
            or grant.owner_id != card.owner_id
            or details["owner_id"] != card.owner_id
            or details["admin_id"] != grant.granted_by
            or grant.operation_id != details["operation_id"]
            or grant.status not in (GrantStatus.CLAIMING, GrantStatus.PENDING_RECONCILIATION)
            or int(grant.amount) != details["amount"]
            or details["grant_sequence"] != int(native.grant_sequence) + 1
        ):
            raise ApiError(
                409, ErrorCode.INVALID_STATE, "Grant receipt does not match issued grant."
            )
        # Compare the complete authority-issued ticket; a valid ECC receipt alone
        # must not be used to invent a different amount/nonce/operation.
        issued = grant.ticket or {}
        if decoded["body"].hex() not in issued.get("oracle_tickets", []):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Grant ticket differs.")
        delta = int(grant.amount)
        operation_id = details["operation_id"]
        kind = TransactionType.GRANT_RECEIVED
        native.grant_sequence = str(details["grant_sequence"])
        grant.status = GrantStatus.ACCEPTED
        grant.accepted_at = now()
        grant.version += 1
    else:
        if details["approver_id"] != card.owner_id:
            raise ApiError(403, ErrorCode.FORBIDDEN, "Wrong receipt owner.")
        challenge = db.get(Challenge, details["challenge_id"], with_for_update=True)
        if challenge is None or challenge.card_id != card.id:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Unknown decision operation.")
        data = decision_data(db, settings, challenge.id)
        if data["descriptor_hex"] != decoded["body"].hex():
            raise ApiError(409, ErrorCode.INVALID_STATE, "Signed descriptor differs.")
        operation_id = challenge.id
        delta = 0 if details["action"] == 3 else -1
        kind = TransactionType.APPROVAL_SPENT
        release = db.get_one(ReleaseRequest, challenge.request_id)
        row = db.get_one(OracleDecision, challenge.id)
        row.payload = seal(
            settings, "decision", row.challenge_id, data | {"receipt_hex": raw.hex()}
        )
    if decoded["after"] != decoded["before"] + delta:
        raise ApiError(
            409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Signed balance transition invalid."
        )
    record_counter(db, card, counter, "oracle.grant" if grant else "oracle.decision", operation_id)
    card.quota_balance = str(decoded["after"])
    card.quota_as_of = now()
    card.version += 1
    db.add(
        OracleReceipt(
            card_id=card.id,
            sign_counter=counter,
            payload=seal(settings, "receipt", identity, {"receipt_hex": raw.hex()}),
        )
    )
    # Revocation consumes a counter/receipt but not a signing credit.
    if grant is not None or delta:
        db.add(
            QuotaTransaction(
                type=kind,
                card_id=card.id,
                owner_id=card.owner_id,
                granted_by=grant.granted_by if grant else None,
                project_id=release.project_id if release else None,
                request_id=release.id if release else None,
                revision=challenge.revision if challenge else None,
                decision=challenge.action.value if challenge else None,
                delta=str(delta),
                balance_before=str(decoded["before"]),
                balance_after=str(decoded["after"]),
                grant_id=grant.id if grant else None,
                operation_id=operation_id,
                key_version=details["key_version"],
                sign_counter=counter,
                created_at=now(),
                status=TransactionStatus.RECONCILED,
                descriptor_hash=sha256(decoded["body"]).hexdigest(),
                signature_hex=decoded["signature"].hex(),
            )
        )
    db.flush()
    return quota_state(db, card)


def approval_evidence(db: Session, settings: Settings, approval: Approval) -> dict[str, str] | None:
    row = db.scalar(select(OracleDecision).where(OracleDecision.approval_id == approval.id))
    if row is None:
        return None
    data = unseal(settings, "decision", row.challenge_id, row.payload)
    if "receipt_hex" not in data:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Native receipt missing.")
    raw = bytes.fromhex(data["receipt_hex"])
    if raw[0] in (2, 3):
        decoded = v3.receipt(raw)
        message = decoded["signing_input"]
    else:
        legacy = wire.decode_receipt(raw)
        if legacy["descriptor_hex"] != data["descriptor_hex"]:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Historical receipt differs.")
        message = wire.signing_input(
            bytes.fromhex(data["descriptor_hex"]), int(legacy["sign_counter"])
        )
    key = db.get_one(CardKey, (approval.card_id, approval.key_version))
    return {
        "descriptor_hex": data["descriptor_hex"],
        "receipt_hex": data["receipt_hex"],
        "signing_input_hex": message.hex(),
        "public_key_hex": key.public_key_hex,
    }
