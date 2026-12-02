from typing import Annotated

from pydantic import Field, StringConstraints, field_validator

from app.models.approvals import ApprovalStatus, Decision
from app.schemas.accounts import Input
from app.schemas.cards import Signature
from app.schemas.inventory import Digest, View
from app.schemas.quota import BalanceReceipt
from app.schemas.releases import Reason, Revision


class Descriptor(View):
    domain: str
    action: Decision
    challenge_id: str
    nonce: str
    request_id: str
    revision: int
    project_id: str
    environment_id: str
    device_id: str
    artifact_id: str
    artifact_sha256: Digest
    package_name: str
    version_code: str
    certificate_sha256: Digest
    base_deployment_id: str | None
    approver_user_id: str
    card_id: str
    key_version: int
    policy_hash: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    approval_group_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    comparison_version: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    expires_at: int


class ChallengeView(View):
    id: str
    request_id: str
    revision: int
    action: Decision
    card_id: str
    key_version: int
    descriptor: Descriptor
    descriptor_hash: Digest
    expires_at: int
    completed_at: int | None


class ChallengeInput(Revision):
    card_id: str
    comparison_version: Digest
    comparison_ack: bool


class ReasonInput(Input):
    reason: Reason


class RevokeInput(ReasonInput):
    card_id: str


class CompleteInput(Input):
    quota_receipt: BalanceReceipt | None = None
    receipt_hex: Annotated[
        str, StringConstraints(pattern=r"^(?:[a-fA-F0-9]{2}){1,1104}$")
    ] | None = None
    sign_counter: Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,19})$")]
    signature_hex: Signature

    @field_validator("sign_counter")
    @classmethod
    def uint64(cls, value: str) -> str:
        if int(value) >= 2**64:
            raise ValueError("Counter exceeds uint64")
        return value


class ApprovalView(View):
    id: str
    request_id: str
    revision: int
    approver_id: str
    card_id: str
    key_version: int
    descriptor_hash: Digest
    sign_counter: str
    signature_hex: str
    status: ApprovalStatus
    issued_at: int
    expires_at: int
    revoked_reason: str | None
    revoked_by: str | None
    effective: bool = False
    effective_reasons: list[str] = Field(default_factory=list)


class RevocationView(View):
    id: str
    approval_id: str
    actor_id: str
    reason: str
    created_at: int
