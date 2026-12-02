from enum import StrEnum

from sqlalchemy import BigInteger, Enum, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.accounts import new_id
from app.models.foundation import Base
from app.security.fields import EncryptedText


class ReleaseAction(StrEnum):
    RELEASE = "RELEASE"
    ROLLBACK = "ROLLBACK"


class RequestStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    PARTIALLY_APPROVED = "PARTIALLY_APPROVED"


class DeploymentStatus(StrEnum):
    PREPARED = "PREPARED"
    STARTED = "STARTED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    CANCELLED = "CANCELLED"


class ReleaseRequest(Base):
    __tablename__ = "release_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    release_id: Mapped[str] = mapped_column(String(36), unique=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id"))
    environment_id: Mapped[str] = mapped_column(ForeignKey("environments.id"))
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    approver_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    approver_ids: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    approval_round_invalidated: Mapped[bool] = mapped_column(server_default=text("false"))
    requester_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str] = mapped_column(EncryptedText("release_requests.reason"))
    action: Mapped[ReleaseAction] = mapped_column(Enum(ReleaseAction, name="release_action"))
    status: Mapped[RequestStatus] = mapped_column(Enum(RequestStatus, name="request_status"))
    revision: Mapped[int]
    target_deployment_id: Mapped[str | None] = mapped_column(
        ForeignKey("deployments.id", use_alter=True, name="fk_release_target_deployment")
    )
    base_deployment_id: Mapped[str | None] = mapped_column(
        ForeignKey("deployments.id", use_alter=True, name="fk_release_base_deployment")
    )
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class RequestEvent(Base):
    __tablename__ = "request_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("release_requests.id"), index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    revision: Mapped[int]
    previous_status: Mapped[RequestStatus | None] = mapped_column(
        Enum(RequestStatus, name="request_status")
    )
    status: Mapped[RequestStatus] = mapped_column(Enum(RequestStatus, name="request_status"))
    reason: Mapped[str | None] = mapped_column(EncryptedText("request_events.reason"))
    created_at: Mapped[int] = mapped_column(BigInteger)


class Deployment(Base):
    __tablename__ = "deployments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    request_id: Mapped[str] = mapped_column(ForeignKey("release_requests.id"), index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"), index=True)
    approval_id: Mapped[str | None] = mapped_column(
        ForeignKey("approvals.id", name="fk_deployments_approval"), index=True
    )
    approval_group_id: Mapped[str | None] = mapped_column(
        ForeignKey("approval_groups.id", name="fk_deployment_group")
    )
    runner_id: Mapped[str] = mapped_column(ForeignKey("runners.id"))
    prepared_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    status: Mapped[DeploymentStatus] = mapped_column(
        Enum(DeploymentStatus, name="deployment_status")
    )
    installed_sha256: Mapped[str | None] = mapped_column(String(64))
    observed_version_code: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(EncryptedText("deployments.reason"))
    prepared_at: Mapped[int] = mapped_column(BigInteger)
    started_at: Mapped[int | None] = mapped_column(BigInteger)
    finished_at: Mapped[int | None] = mapped_column(BigInteger)
