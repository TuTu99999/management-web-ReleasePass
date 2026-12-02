from hashlib import sha256
from time import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError
from app.models.approvals import Approval, Decision
from app.models.cards import CardKey
from app.models.inventory import Artifact
from app.models.release_controls import ReleaseControl
from app.models.releases import ReleaseRequest, RequestStatus
from app.schemas.approvals import Descriptor
from app.schemas.verification import Check, Evidence, Verification
from app.security.card_signatures import (
    canonical_bytes,
    signed_counter_message,
    verify_card_signature,
)
from app.services.approvals import effective_reasons
from app.services.comparison import comparison_for
from app.services.deployments import artifact_hash_valid
from app.services.quota import reconciliation_required
from app.services.release_controls import active_group, group_approvals, required_count


def check(ok: bool, failure: str) -> Check:
    return Check(ok=ok, reason=None if ok else failure)


def matches_request(
    approval: Approval,
    release: ReleaseRequest,
    artifact: Artifact,
    comparison_version: str,
    base_deployment_id: str | None,
    policy_hash: str | None,
    group_id: str | None,
) -> bool:
    expected = {
        "domain": "releasepass.decision.v1",
        "action": Decision(release.action.value),
        "request_id": release.id,
        "revision": release.revision,
        "project_id": release.project_id,
        "environment_id": release.environment_id,
        "device_id": release.device_id,
        "artifact_id": artifact.id,
        "artifact_sha256": artifact.sha256,
        "package_name": artifact.package_name,
        "version_code": artifact.version_code,
        "certificate_sha256": artifact.certificate_sha256,
        "base_deployment_id": base_deployment_id,
        "approver_user_id": approval.approver_id,
        "card_id": approval.card_id,
        "key_version": approval.key_version,
        "comparison_version": comparison_version,
        "policy_hash": policy_hash,
        "approval_group_id": group_id,
    }
    return all(approval.descriptor.get(field) == value for field, value in expected.items())


def signature_valid(
    approval: Approval,
    key: CardKey,
    db: Session | None = None,
    settings: Settings | None = None,
) -> bool:
    if db is not None and settings is not None:
        from app.services.oracle_crypto import verify
        from app.services.oracle_decisions import approval_evidence

        try:
            native = approval_evidence(db, settings, approval)
            if native is not None:
                if (
                    sha256(bytes.fromhex(native["descriptor_hex"])).hexdigest()
                    != approval.descriptor_hash
                ):
                    return False
                verify(
                    key.public_key_hex,
                    approval.signature_hex,
                    bytes.fromhex(native["signing_input_hex"]),
                )
                return True
        except (ApiError, ValueError):
            return False
    digest = sha256(canonical_bytes(approval.descriptor)).digest()
    if digest.hex() != approval.descriptor_hash:
        return False
    try:
        verify_card_signature(
            key.public_key_hex,
            approval.signature_hex,
            signed_counter_message(digest, approval.sign_counter),
        )
    except ApiError:
        return False
    return True


def verify_release(
    db: Session,
    settings: Settings,
    release: ReleaseRequest,
    supplied_hash: str | None = None,
) -> Verification:
    art = db.get_one(Artifact, release.artifact_id)
    comparison = comparison_for(db, release)
    group = active_group(db, release)
    approvals = (
        group_approvals(db, group)
        if group
        else list(
            db.scalars(
                select(Approval)
                .where(Approval.request_id == release.id, Approval.revision == release.revision)
                .order_by(Approval.id)
            )
        )
    )
    evidence = []
    signature_ok = bool(approvals)
    for approval in approvals:
        key = db.get(CardKey, (approval.card_id, approval.key_version))
        if key is None:
            signature_ok = False
            continue
        signature_ok &= signature_valid(approval, key, db, settings)
        evidence.append(
            Evidence(
                descriptor=Descriptor.model_validate(approval.descriptor),
                descriptor_hash=approval.descriptor_hash,
                artifact_sha256=approval.descriptor["artifact_sha256"],
                key_version=approval.key_version,
                fingerprint=key.fingerprint,
                sign_counter=approval.sign_counter,
                signature_hex=approval.signature_hex,
            )
        )
    descriptor_ok = bool(approvals) and all(
        matches_request(
            row,
            release,
            art,
            comparison.comparison_version,
            comparison.base_deployment_id,
            group.policy_hash if group else None,
            group.id if group else None,
        )
        for row in approvals
    )
    hash_ok = (
        artifact_hash_valid(settings, art) if supplied_hash is None else supplied_hash == art.sha256
    ) and all(row.descriptor.get("artifact_sha256") == art.sha256 for row in approvals)
    expected = set(group.approver_ids) if group else {release.approver_id}
    required = required_count(db, release.project_id, release.environment_id)
    quorum = (
        len(approvals) == len({row.card_id for row in approvals}) == required
        and {row.approver_id for row in approvals} == expected
    )
    state_reasons = {reason for row in approvals for reason in effective_reasons(db, row, release)}
    card_reasons = {
        "CARD_REVOKED",
        "PIN_EXPIRED",
        "KEY_EXPIRED_OR_CHANGED",
        "APPROVER_INACTIVE_OR_ROLE_REMOVED",
    }
    card_ok = bool(approvals) and not bool(state_reasons & card_reasons)
    status_ok = (
        bool(approvals)
        and not (state_reasons - card_reasons - {"COMPARISON_STALE"})
        and release.status == RequestStatus.APPROVED
        and not release.approval_round_invalidated
    )
    control = db.get(ReleaseControl, release.project_id)
    unfrozen = control is None or not control.frozen
    policy_ok = all(warning == "PERMISSIONS_ADDED" for warning in comparison.policy_warnings)
    status_ok = status_ok and not reconciliation_required(db)
    return Verification(
        signature_valid=check(signature_ok, "No valid signature evidence."),
        descriptor_matches_request=check(
            descriptor_ok, "Signed content no longer matches request."
        ),
        artifact_hash_valid=check(hash_ok, "APK bytes do not match the recorded SHA-256."),
        quorum_met=check(quorum, "Required distinct approvals are missing."),
        card_key_pin_valid=check(card_ok, "Card, key, PIN or approver is unavailable."),
        approval_status=check(status_ok, "Approval is unavailable or already used."),
        project_frozen=check(unfrozen, "Project release activity is frozen."),
        checked_at=int(time()),
        evidence=evidence,
        can_deploy=supplied_hash is None
        and all(
            (
                signature_ok,
                descriptor_ok,
                hash_ok,
                quorum,
                card_ok,
                status_ok,
                unfrozen,
                policy_ok,
            )
        ),
    )
