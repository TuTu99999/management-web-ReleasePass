from hashlib import sha256
from secrets import token_hex
from time import time
from uuid import uuid4

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app.config import Settings
from app.errors import ApiError, ErrorCode
from app.models.accounts import User
from app.models.approvals import Approval, ApprovalStatus, Challenge, Decision
from app.models.inventory import Artifact
from app.models.oracle import OracleDecision
from app.models.release_controls import ApprovalGroup, GroupStatus
from app.models.releases import ReleaseRequest, RequestStatus
from app.routers.accounts import project_or_404
from app.routers.inventory import Key, body_hash, check_version, json_response
from app.routers.releases import get_release
from app.schemas.approvals import (
    ApprovalView,
    ChallengeInput,
    ChallengeView,
    CompleteInput,
    Descriptor,
    ReasonInput,
    RevocationView,
    RevokeInput,
)
from app.security.card_signatures import (
    canonical_bytes,
    signed_counter_message,
    verify_card_signature,
)
from app.security.permissions import hidden_resource
from app.security.tokens import Admin, Authenticated, Database
from app.services import oracle_decisions
from app.services.accounts import audit
from app.services.approvals import approval_view, revoke
from app.services.cards import (
    get_card,
    record_counter,
    require_active_card,
    require_next_counter,
    require_receipt_space,
)
from app.services.comparison import require_comparison
from app.services.quota import apply_spend, require_quota
from app.services.release_controls import group_approvals, require_group_open, require_unfrozen
from app.services.requests import record_event, require_assigned_approver, require_status

router = APIRouter()


def find_approval(db: Database, user: User, approval_id: str) -> tuple[Approval, ReleaseRequest]:
    row = db.get(Approval, approval_id)
    if row is None:
        raise hidden_resource(user, "Approval not found.")
    return row, get_release(db, user, row.request_id)


def find_challenge(db: Database, identity: Authenticated, challenge_id: str) -> Challenge:
    row = db.get(Challenge, challenge_id)
    if row is None:
        raise ApiError(404, ErrorCode.NOT_FOUND, "Signing challenge not found.")
    if row.session_id != identity.session.id:
        raise ApiError(
            403, ErrorCode.CHALLENGE_SESSION_MISMATCH, "Challenge uses a different session."
        )
    return row


def challenge_for(
    db: Database,
    identity: Authenticated,
    request: Request,
    release: ReleaseRequest,
    card_id: str,
    decision: Decision,
    approval: Approval | None = None,
    reason: str | None = None,
    group: ApprovalGroup | None = None,
    comparison_version: str | None = None,
) -> ChallengeView:
    user = identity.user
    db.refresh(user, with_for_update=True)
    require_assigned_approver(db, release, user)
    card = get_card(db, user, card_id, owner_only=True)
    db.refresh(card, with_for_update=True)
    card_key = require_active_card(db, card)
    require_receipt_space(db, card)
    if decision != Decision.REVOKE_APPROVAL:
        require_quota(db, card)
    if approval is not None and (approval.card_id != card.id or approval.approver_id != user.id):
        raise ApiError(403, ErrorCode.APPROVER_MISMATCH, "Use the card that issued the approval.")
    art = db.get_one(Artifact, release.artifact_id)
    descriptor = Descriptor(
        domain="releasepass.decision.v1",
        action=decision,
        challenge_id=str(uuid4()),
        nonce=token_hex(32),
        request_id=release.id,
        revision=release.revision,
        project_id=release.project_id,
        environment_id=release.environment_id,
        device_id=release.device_id,
        artifact_id=art.id,
        artifact_sha256=art.sha256,
        package_name=art.package_name,
        version_code=art.version_code,
        certificate_sha256=art.certificate_sha256,
        base_deployment_id=release.base_deployment_id,
        approver_user_id=user.id,
        card_id=card.id,
        key_version=card_key.key_version,
        expires_at=int(time()) + 300,
        policy_hash=group.policy_hash if group else None,
        approval_group_id=group.id if group else None,
        comparison_version=comparison_version,
    )
    data = descriptor.model_dump(mode="json")
    row = Challenge(
        id=descriptor.challenge_id,
        request_id=release.id,
        revision=release.revision,
        action=decision,
        card_id=card.id,
        key_version=card_key.key_version,
        session_id=identity.session.id,
        counter_at_creation=card.last_sign_counter,
        nonce=descriptor.nonce,
        descriptor=data,
        descriptor_hash=sha256(canonical_bytes(data)).hexdigest(),
        expires_at=descriptor.expires_at,
        revokes_approval_id=approval.id if approval else None,
        revocation_reason=reason,
    )
    db.add(row)
    oracle_decisions.attach(db, request.app.state.settings, row, card, release, art, group)
    audit(
        db,
        request,
        user.id,
        "challenge.create",
        "challenge",
        row.id,
        release.project_id,
        {"action": decision},
    )
    return ChallengeView.model_validate(row)


@router.post("/release-requests/{request_id}/signing-challenges", response_model=ChallengeView)
def create_challenge(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    request_id: str,
    body: ChallengeInput,
) -> Response:
    return create_signing_challenge(db, identity, key, request, request_id, body, v2=False)


@router.post("/v2/release-requests/{request_id}/signing-challenges", response_model=ChallengeView)
def create_challenge_v2(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    request_id: str,
    body: ChallengeInput,
) -> Response:
    return create_signing_challenge(db, identity, key, request, request_id, body, v2=True)


def create_signing_challenge(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    request_id: str,
    body: ChallengeInput,
    *,
    v2: bool,
) -> Response:
    user = identity.user
    release = get_release(db, user, request_id)
    require_assigned_approver(db, release, user)
    get_card(db, user, body.card_id, owner_only=True)

    def operation() -> Response:
        project_or_404(db, release.project_id, lock=True)
        db.refresh(release, with_for_update=True)
        require_unfrozen(db, release.project_id)
        check_version(release.revision, body.revision)
        require_status(release, RequestStatus.PENDING_APPROVAL, RequestStatus.PARTIALLY_APPROVED)
        comparison = require_comparison(db, release, body.comparison_version, body.comparison_ack)
        if release.action.value == "RELEASE":
            release.base_deployment_id = comparison.base_deployment_id
        group = require_group_open(db, release)
        if bool(group) != v2:
            raise ApiError(409, ErrorCode.QUORUM_NOT_MET, "Use the signing API for this round.")
        if group and any(row.approver_id == user.id for row in group_approvals(db, group)):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Approver has already signed this round.")
        return json_response(
            challenge_for(
                db,
                identity,
                request,
                release,
                body.card_id,
                Decision(release.action.value),
                group=group,
                comparison_version=comparison.comparison_version,
            )
        )

    return key.execute(f"user:{user.id}:session:{identity.session.id}", body_hash(body), operation)


@router.get("/signing-challenges/{challenge_id}")
def challenge_detail(
    db: Database,
    identity: Authenticated,
    challenge_id: str,
) -> ChallengeView:
    return ChallengeView.model_validate(find_challenge(db, identity, challenge_id))


@router.post("/approvals/{approval_id}/revocation-challenges", response_model=ChallengeView)
def revoke_challenge(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    approval_id: str,
    body: RevokeInput,
) -> Response:
    user = identity.user
    approval, release = find_approval(db, user, approval_id)
    require_assigned_approver(db, release, user)
    get_card(db, user, body.card_id, owner_only=True)

    def operation() -> Response:
        project_or_404(db, release.project_id, lock=True)
        db.refresh(release, with_for_update=True)
        db.refresh(approval, with_for_update=True)
        if approval.status == ApprovalStatus.CONSUMED:
            raise ApiError(409, ErrorCode.APPROVAL_CONSUMED, "Approval is already consumed.")
        if (
            approval.status not in (ApprovalStatus.ISSUED, ApprovalStatus.INVALIDATED)
            or approval.revision != release.revision
        ):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Approval cannot be revoked.")
        return json_response(
            challenge_for(
                db,
                identity,
                request,
                release,
                body.card_id,
                Decision.REVOKE_APPROVAL,
                approval,
                body.reason,
            )
        )

    return key.execute(f"user:{user.id}:session:{identity.session.id}", body_hash(body), operation)


@router.post(
    "/signing-challenges/{challenge_id}/complete", response_model=ApprovalView | RevocationView
)
def complete_challenge(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    challenge_id: str,
    body: CompleteInput,
) -> Response:
    user = identity.user
    challenge = find_challenge(db, identity, challenge_id)
    release = get_release(db, user, challenge.request_id)
    require_assigned_approver(db, release, user)
    card = get_card(db, user, challenge.card_id, owner_only=True)

    def operation() -> Response:
        project_or_404(db, release.project_id, lock=True)
        db.refresh(release, with_for_update=True)
        db.refresh(challenge, with_for_update=True)
        db.refresh(user, with_for_update=True)
        require_assigned_approver(db, release, user)
        now = int(time())
        if challenge.action != Decision.REVOKE_APPROVAL:
            require_unfrozen(db, release.project_id)
        if (
            challenge.completed_at is not None
            or challenge.invalidated_at is not None
            or challenge.expires_at <= now
        ):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Challenge is no longer open.")
        check_version(release.revision, challenge.revision)
        approval = None
        group = None
        if challenge.revokes_approval_id is not None:
            approval = db.get_one(Approval, challenge.revokes_approval_id, with_for_update=True)
        else:
            require_status(
                release, RequestStatus.PENDING_APPROVAL, RequestStatus.PARTIALLY_APPROVED
            )
            group = require_group_open(db, release)
            version = challenge.descriptor.get("comparison_version", "")
            require_comparison(db, release, version, True)
            if group:
                if (
                    challenge.descriptor.get("approval_group_id") != group.id
                    or challenge.descriptor.get("policy_hash") != group.policy_hash
                ):
                    raise ApiError(
                        409, ErrorCode.APPROVAL_GROUP_INVALID, "Challenge round changed."
                    )
                if any(
                    row.approver_id == user.id or row.card_id == challenge.card_id
                    for row in group_approvals(db, group)
                ):
                    raise ApiError(
                        409, ErrorCode.INVALID_STATE, "Approval must use a distinct card."
                    )
        db.refresh(card, with_for_update=True)
        signing_key = require_active_card(db, card)
        check_version(signing_key.key_version, challenge.key_version)
        native = db.get(OracleDecision, challenge.id)
        if native is None:
            require_receipt_space(db, card)
            if approval is None:
                require_quota(db, card)
        if native is not None:
            if body.receipt_hex is None or body.quota_receipt is not None:
                raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Raw V3 receipt required.")
            raw = bytes.fromhex(body.receipt_hex)
            try:
                parsed = oracle_decisions.v3.receipt(raw)
            except (ValueError, KeyError) as exc:
                raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Malformed V3 receipt.") from exc
            if (
                raw[0] != 3
                or parsed["details"]["challenge_id"] != challenge.id
                or str(parsed["counter"]) != body.sign_counter
                or parsed["signature"].hex() != body.signature_hex.lower()
            ):
                raise ApiError(409, ErrorCode.INVALID_STATE, "Receipt/proof mismatch.")
            oracle_decisions.record_receipt(db, request.app.state.settings, card, raw)
        else:
            if body.receipt_hex is not None:
                raise ApiError(422, ErrorCode.VALIDATION_ERROR, "Not an Oracle decision.")
            require_next_counter(card, body.sign_counter)
            digest = sha256(canonical_bytes(challenge.descriptor)).digest()
            if digest.hex() != challenge.descriptor_hash:
                raise ApiError(
                    409, ErrorCode.INVALID_STATE, "Challenge descriptor integrity failed."
                )
            verify_card_signature(
                signing_key.public_key_hex,
                body.signature_hex,
                signed_counter_message(digest, body.sign_counter),
            )
        if approval is None and native is None:
            receipt = body.quota_receipt
            if receipt is None or receipt.sign_counter != body.sign_counter:
                raise ApiError(
                    409, ErrorCode.QUOTA_RECONCILIATION_REQUIRED, "Quota receipt required."
                )
            transaction = apply_spend(db, card, challenge, release, receipt)
            audit(
                db,
                request,
                user.id,
                "quota.spend",
                "quota_transaction",
                transaction.transaction_id,
                release.project_id,
            )
        elif approval is not None and body.quota_receipt is not None:
            raise ApiError(
                422, ErrorCode.VALIDATION_ERROR, "Revocation does not use a quota receipt."
            )
        if approval is not None and native is None:
            record_counter(db, card, body.sign_counter, "approval.revoke", challenge.id)
        card.version += 1
        challenge.completed_at = now
        challenge.accepted_counter = body.sign_counter
        if approval is not None:
            revocation = revoke(db, approval, user.id, challenge.revocation_reason or "")
            audit(
                db, request, user.id, "approval.revoke", "approval", approval.id, release.project_id
            )
            return json_response(RevocationView.model_validate(revocation))
        settings: Settings = request.app.state.settings
        approval = Approval(
            **({"id": native.approval_id} if native is not None else {}),
            request_id=release.id,
            group_id=group.id if group else None,
            revision=release.revision,
            approver_id=user.id,
            card_id=card.id,
            key_version=signing_key.key_version,
            descriptor=challenge.descriptor,
            descriptor_hash=challenge.descriptor_hash,
            sign_counter=body.sign_counter,
            signature_hex=body.signature_hex.lower(),
            status=ApprovalStatus.ISSUED,
            issued_at=now,
            expires_at=(
                oracle_decisions.v3.decode_descriptor(
                    bytes.fromhex(
                        oracle_decisions.decision_data(db, settings, challenge.id)["descriptor_hex"]
                    )
                )["expires_at"]
                if native is not None
                else now + settings.approval_ttl_seconds
            ),
        )
        db.add(approval)
        db.flush()
        status = RequestStatus.APPROVED
        if group is not None:
            if len(group_approvals(db, group)) != group.required_count:
                status = RequestStatus.PARTIALLY_APPROVED
                group.status = GroupStatus.PARTIALLY_APPROVED
            else:
                group.status = GroupStatus.APPROVED
        record_event(db, request, release, user, "approve", status)
        return json_response(approval_view(db, approval, release))

    return key.execute(f"user:{user.id}:session:{identity.session.id}", body_hash(body), operation)


@router.get("/approvals/{approval_id}")
def approval_detail(db: Database, identity: Authenticated, approval_id: str) -> ApprovalView:
    approval, release = find_approval(db, identity.user, approval_id)
    return approval_view(db, approval, release)


@router.get("/release-requests/{request_id}/approvals")
def release_approvals(
    db: Database,
    identity: Authenticated,
    request_id: str,
) -> list[ApprovalView]:
    release = get_release(db, identity.user, request_id)
    rows = db.scalars(
        select(Approval)
        .where(Approval.request_id == release.id)
        .order_by(
            Approval.issued_at,
            Approval.id,
        )
    )
    return [approval_view(db, row, release) for row in rows]


@router.post("/approvals/{approval_id}/emergency-revoke")
def emergency_revoke(
    db: Database,
    admin: Admin,
    request: Request,
    approval_id: str,
    body: ReasonInput,
) -> ApprovalView:
    approval, release = find_approval(db, admin, approval_id)
    project_or_404(db, release.project_id, lock=True)
    db.refresh(release, with_for_update=True)
    db.refresh(approval, with_for_update=True)
    revoke(db, approval, admin.id, body.reason)
    audit(
        db,
        request,
        admin.id,
        "approval.emergency_revoke",
        "approval",
        approval.id,
        release.project_id,
        {"reason": body.reason},
    )
    db.commit()
    return approval_view(db, approval, release)
