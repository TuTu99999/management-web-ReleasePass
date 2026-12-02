from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field, StringConstraints

from app.models.releases import DeploymentStatus
from app.schemas.accounts import Input
from app.schemas.approvals import ApprovalView, RevocationView
from app.schemas.inventory import Digest, View
from app.schemas.release_controls import ApprovalGroupView
from app.schemas.releases import ReleaseView


class PrepareInput(Input):
    approval_id: str
    runner_id: str


class PrepareGroupInput(Input):
    approval_group_id: str
    runner_id: str


class ReportResult(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class ReportInput(Input):
    result: ReportResult
    installed_sha256: Digest | None
    observed_version_code: (
        Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,19})$")] | None
    )
    message: Annotated[str, StringConstraints(max_length=4096)]


class DeploymentView(View):
    id: str
    request_id: str
    approval_id: str | None
    approval_group_id: str | None = None
    device_id: str
    runner_id: str
    prepared_by: str
    status: DeploymentStatus
    installed_sha256: str | None
    observed_version_code: str | None
    prepared_at: int
    started_at: int | None
    finished_at: int | None
    reason: str | None


class DeviceDeployments(View):
    current_deployment_id: str | None
    jobs: list[DeploymentView]


class NativeEvidence(View):
    approval_id: str
    descriptor_hex: str
    receipt_hex: str
    signing_input_hex: str
    public_key_hex: str


class NativeTarget(View):
    deployment_id: str
    request_id: str
    revision: int
    project_id: str
    environment_id: str
    device_id: str
    serial: str
    action: str
    expected_current_sha256: str | None
    expected_current_version: str | None


class Bundle(View):
    approval: ApprovalView | None
    approval_group: ApprovalGroupView | None = None
    approvals: list[ApprovalView] = Field(default_factory=list)
    artifact_sha256: Digest
    package_name: str
    version_code: str
    certificate_sha256: Digest
    native_evidence: list[NativeEvidence] = Field(default_factory=list)
    native_target: NativeTarget | None = None


class History(View):
    requests: list[ReleaseView]
    approvals: list[ApprovalView]
    deployments: list[DeploymentView]
    revocations: list[RevocationView]


class AuditView(View):
    id: str
    actor: str
    action: str
    entity_type: str
    entity_id: str
    project_id: str | None
    correlation_id: str
    created_at: int
    payload: dict[str, Any] = Field(default_factory=dict)
