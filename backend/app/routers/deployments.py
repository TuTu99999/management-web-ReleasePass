import csv
from hashlib import sha256
from io import StringIO
from time import time

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import select
from starlette.responses import FileResponse

from app.config import Settings
from app.errors import ApiError, ErrorCode
from app.models.accounts import Role, User
from app.models.approvals import Approval, ApprovalStatus, Revocation
from app.models.cards import Card
from app.models.foundation import AuditEvent
from app.models.inventory import Artifact, Device, Environment, Runner
from app.models.release_controls import ApprovalGroup, GroupStatus
from app.models.releases import Deployment, DeploymentStatus, ReleaseRequest
from app.routers.accounts import project_or_404
from app.routers.approvals import find_approval
from app.routers.inventory import Key, body_hash, json_response, row_or_404
from app.routers.releases import get_release
from app.schemas.approvals import ReasonInput, RevocationView
from app.schemas.deployments import (
    AuditView,
    Bundle,
    DeploymentView,
    DeviceDeployments,
    History,
    NativeEvidence,
    NativeTarget,
    PrepareGroupInput,
    PrepareInput,
    ReportInput,
    ReportResult,
)
from app.security.permissions import require_project_read, require_project_role
from app.security.runner_tokens import RunnerIdentity
from app.security.tokens import Admin, Authenticated, Database, auth_invalid
from app.services.accounts import audit
from app.services.approvals import approval_view
from app.services.audit import read_audit_payload
from app.services.deployment_state import current_deployment
from app.services.deployments import (
    deployment_view,
    require_available,
    require_deployable,
    require_runner_binding,
    validate_runner,
)
from app.services.quota import require_reconciled
from app.services.release_controls import (
    group_approvals,
    group_view,
    release_view,
    require_unfrozen,
)
from app.services.verification import verify_release

router = APIRouter()


def settings_for(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_job(db: Database, deployment_id: str) -> Deployment:
    job = db.get(Deployment, deployment_id)
    if job is None:
        raise ApiError(404, ErrorCode.NOT_FOUND, "Deployment not found.")
    return job


def runner_job(db: Database, runner: Runner, deployment_id: str) -> tuple[Deployment, Device]:
    job = get_job(db, deployment_id)
    device = db.get_one(Device, job.device_id)
    if job.runner_id != runner.id:
        raise ApiError(403, ErrorCode.FORBIDDEN, "Deployment belongs to another runner.")
    require_runner_binding(device, runner.id)
    return job, device


def check_preparer(db: Database, user: User, job: Deployment, project_id: str) -> None:
    require_project_role(db, user, project_id, Role.OPERATOR)
    if job.prepared_by != user.id:
        raise ApiError(403, ErrorCode.FORBIDDEN, "Operator did not prepare this deployment.")


@router.post("/deployments/prepare", response_model=DeploymentView)
def prepare_deployment(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    body: PrepareInput,
) -> Response:
    approval, release = find_approval(db, identity.user, body.approval_id)
    return prepare_job(db, identity.user, key, request, release, body, approval=approval)


@router.post("/v2/deployments/prepare", response_model=DeploymentView)
def prepare_group(
    db: Database,
    identity: Authenticated,
    key: Key,
    request: Request,
    body: PrepareGroupInput,
) -> Response:
    group = db.get(ApprovalGroup, body.approval_group_id)
    if group is None:
        raise ApiError(409, ErrorCode.APPROVAL_GROUP_INVALID, "Approval group not found.")
    release = get_release(db, identity.user, group.request_id)
    return prepare_job(db, identity.user, key, request, release, body, group=group)


def require_group_deployable(db: Database, group: ApprovalGroup, release: ReleaseRequest) -> None:
    view = group_view(db, group, release)
    if view.status in (GroupStatus.INVALIDATED, GroupStatus.CONSUMED):
        raise ApiError(409, ErrorCode.APPROVAL_GROUP_INVALID, "Approval group is ineffective.")
    if not view.effective:
        raise ApiError(409, ErrorCode.QUORUM_NOT_MET, "Approval group has not met quorum.")


def prepare_job(
    db: Database,
    user: User,
    key: Key,
    request: Request,
    release: ReleaseRequest,
    body: PrepareInput | PrepareGroupInput,
    *,
    approval: Approval | None = None,
    group: ApprovalGroup | None = None,
) -> Response:
    require_project_role(db, user, release.project_id, Role.OPERATOR)

    def operation() -> Response:
        project_or_404(db, release.project_id, lock=True)
        db.refresh(release, with_for_update=True)
        require_unfrozen(db, release.project_id)
        require_reconciled(db)
        require_project_role(db, user, release.project_id, Role.OPERATOR)
        device = row_or_404(db, Device, release.device_id, lock=True)
        if group is not None:
            db.refresh(group, with_for_update=True)
            require_group_deployable(db, group, release)
            for member in group_approvals(db, group, lock=True):
                require_deployable(db, member, release)
        elif approval is not None:
            db.refresh(approval, with_for_update=True)
            if approval.group_id is not None or release.approver_ids is not None:
                raise ApiError(409, ErrorCode.APPROVAL_GROUP_INVALID, "Prepare the approval group.")
            require_deployable(db, approval, release)
        require_runner_binding(device, body.runner_id)
        runner = row_or_404(db, Runner, body.runner_id, lock=True)
        if not runner.active:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Runner is disabled.")
        require_available(db, device.id)
        job = Deployment(
            approval_id=approval.id if approval else None,
            approval_group_id=group.id if group else None,
            request_id=release.id,
            device_id=device.id,
            runner_id=runner.id,
            prepared_by=user.id,
            status=DeploymentStatus.PREPARED,
            prepared_at=int(time()),
        )
        db.add(job)
        db.flush()
        audit(db, request, user.id, "deployment.prepare", "deployment", job.id, release.project_id)
        return json_response(deployment_view(job, settings_for(request)))

    return key.execute(f"user:{user.id}", body_hash(body), operation)


@router.get("/deployments/{deployment_id}")
def deployment_detail(
    db: Database,
    identity: Authenticated,
    request: Request,
    deployment_id: str,
) -> DeploymentView:
    job = get_job(db, deployment_id)
    get_release(db, identity.user, job.request_id)
    return deployment_view(job, settings_for(request))


@router.get("/devices/{device_id}/deployments")
def device_jobs(
    db: Database,
    identity: Authenticated,
    request: Request,
    device_id: str,
) -> DeviceDeployments:
    device = row_or_404(db, Device, device_id)
    env = row_or_404(db, Environment, device.environment_id)
    require_project_read(db, identity.user, env.project_id)
    current = current_deployment(db, device.id)
    jobs = db.scalars(
        select(Deployment)
        .where(Deployment.device_id == device.id)
        .order_by(
            Deployment.prepared_at.desc(),
            Deployment.id,
        )
    )
    return DeviceDeployments(
        current_deployment_id=current.id if current else None,
        jobs=[deployment_view(row, settings_for(request)) for row in jobs],
    )


@router.post("/deployments/{deployment_id}/mark-unknown")
def mark_unknown(
    db: Database,
    admin: Admin,
    request: Request,
    deployment_id: str,
    body: ReasonInput,
) -> DeploymentView:
    job = get_job(db, deployment_id)
    release = get_release(db, admin, job.request_id)
    project_or_404(db, release.project_id, lock=True)
    row_or_404(db, Device, job.device_id, lock=True)
    db.refresh(job, with_for_update=True)
    if job.status not in (DeploymentStatus.STARTED, DeploymentStatus.UNKNOWN):
        raise ApiError(409, ErrorCode.INVALID_STATE, "Only running jobs can become unknown.")
    job.status = DeploymentStatus.UNKNOWN
    job.reason = body.reason
    audit(
        db,
        request,
        admin.id,
        "deployment.mark_unknown",
        "deployment",
        job.id,
        release.project_id,
        {"reason": body.reason},
    )
    db.commit()
    return deployment_view(job, settings_for(request))


@router.get("/runner/jobs/{deployment_id}/bundle")
def runner_bundle(
    db: Database,
    runner: RunnerIdentity,
    request: Request,
    deployment_id: str,
) -> Bundle:
    from app.services.oracle_decisions import approval_evidence

    job, device = runner_job(db, runner, deployment_id)
    if job.status != DeploymentStatus.PREPARED:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Deployment cannot issue a bundle.")
    release = db.get_one(ReleaseRequest, job.request_id)
    artifact = db.get_one(Artifact, release.artifact_id)
    group = db.get(ApprovalGroup, job.approval_group_id) if job.approval_group_id else None
    approval = db.get(Approval, job.approval_id) if job.approval_id else None
    members = group_approvals(db, group) if group else []
    proofs = []
    for member in members if group else ([approval] if approval else []):
        evidence = approval_evidence(db, settings_for(request), member)
        if evidence:
            proofs.append(NativeEvidence(approval_id=member.id, **evidence))
    current = current_deployment(db, device.id)
    previous = None
    if current:
        previous_release = db.get_one(ReleaseRequest, current.request_id)
        previous = db.get_one(Artifact, previous_release.artifact_id)
    return Bundle(
        approval=approval_view(db, approval, release) if approval else None,
        approval_group=group_view(db, group, release) if group else None,
        approvals=[approval_view(db, row, release) for row in members],
        artifact_sha256=artifact.sha256,
        package_name=artifact.package_name,
        version_code=artifact.version_code,
        certificate_sha256=artifact.certificate_sha256,
        native_evidence=proofs,
        native_target=NativeTarget(
            deployment_id=job.id,
            request_id=release.id,
            revision=release.revision,
            project_id=release.project_id,
            environment_id=release.environment_id,
            device_id=device.id,
            serial=device.serial,
            action=release.action.value,
            expected_current_sha256=previous.sha256 if previous else None,
            expected_current_version=previous.version_code if previous else None,
        )
        if proofs
        else None,
    )


@router.get("/runner/jobs/{deployment_id}/artifact", response_class=FileResponse)
def runner_artifact(
    db: Database,
    runner: RunnerIdentity,
    request: Request,
    deployment_id: str,
) -> FileResponse:
    job, _ = runner_job(db, runner, deployment_id)
    if job.status != DeploymentStatus.PREPARED:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Deployment cannot download an APK.")
    release = db.get_one(ReleaseRequest, job.request_id)
    artifact = db.get_one(Artifact, release.artifact_id)
    filename = f"{artifact.sha256}.apk"
    path = settings_for(request).apk_storage_dir / filename
    if not path.is_file():
        raise ApiError(404, ErrorCode.NOT_FOUND, "APK file not found.")
    return FileResponse(path, media_type="application/octet-stream", filename=filename)


@router.post("/runner/jobs/{deployment_id}/commit", response_model=DeploymentView)
def runner_commit(
    db: Database,
    identity: Authenticated,
    runner: RunnerIdentity,
    key: Key,
    request: Request,
    deployment_id: str,
) -> Response:
    job, device = runner_job(db, runner, deployment_id)
    user = identity.user
    release = get_release(db, user, job.request_id)
    check_preparer(db, user, job, release.project_id)

    def operation() -> Response:
        project_or_404(db, release.project_id, lock=True)
        db.refresh(release, with_for_update=True)
        db.refresh(device, with_for_update=True)
        db.refresh(job, with_for_update=True)
        require_runner_binding(device, runner.id)
        validate_runner(db, runner)
        require_unfrozen(db, release.project_id)
        require_reconciled(db)
        if job.status != DeploymentStatus.PREPARED:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Deployment cannot commit.")
        group = (
            db.get(ApprovalGroup, job.approval_group_id, with_for_update=True)
            if job.approval_group_id
            else None
        )
        if group is not None:
            approvals = group_approvals(db, group, lock=True)
        elif job.approval_id is not None:
            approvals = [db.get_one(Approval, job.approval_id, with_for_update=True)]
        else:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Deployment approval is missing.")
        user_ids = {user.id, *(row.approver_id for row in approvals)}
        locked_users = db.scalars(
            select(User)
            .where(User.id.in_(user_ids))
            .order_by(User.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        if not next(actor for actor in locked_users if actor.id == user.id).active:
            raise auth_invalid()
        check_preparer(db, user, job, release.project_id)
        db.scalars(
            select(Card)
            .where(Card.id.in_({row.card_id for row in approvals}))
            .order_by(Card.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        if group is not None:
            require_group_deployable(db, group, release)
        for approval in approvals:
            require_deployable(db, approval, release)
        require_available(db, device.id, exclude_id=job.id)
        settings = settings_for(request)
        if not verify_release(db, settings, release).can_deploy:
            raise ApiError(409, ErrorCode.INVALID_STATE, "Signed deployment verification failed.")
        now = int(time())
        job.status = DeploymentStatus.STARTED
        job.started_at = now
        runner.last_seen_at = now
        for approval in approvals:
            approval.status = ApprovalStatus.CONSUMED
        if group is not None:
            group.status = GroupStatus.CONSUMED
        audit(
            db,
            request,
            user.id,
            "deployment.commit",
            "deployment",
            job.id,
            release.project_id,
            {"runner_id": runner.id, "approval_ids": [row.id for row in approvals]},
        )
        return json_response(deployment_view(job, settings))

    return key.execute(f"runner:{runner.id}:user:{user.id}", sha256(b"").digest(), operation)


@router.post("/runner/jobs/{deployment_id}/report", response_model=DeploymentView)
def runner_report(
    db: Database,
    runner: RunnerIdentity,
    key: Key,
    request: Request,
    deployment_id: str,
    body: ReportInput,
) -> Response:
    job, device = runner_job(db, runner, deployment_id)
    release = db.get_one(ReleaseRequest, job.request_id)

    def operation() -> Response:
        project_or_404(db, release.project_id, lock=True)
        db.refresh(device, with_for_update=True)
        db.refresh(job, with_for_update=True)
        require_runner_binding(device, runner.id)
        validate_runner(db, runner)
        if job.status not in (DeploymentStatus.STARTED, DeploymentStatus.UNKNOWN):
            raise ApiError(409, ErrorCode.INVALID_STATE, "Deployment cannot accept a report.")
        digest = body.installed_sha256.lower() if body.installed_sha256 else None
        if body.result == ReportResult.SUCCEEDED:
            artifact = db.get_one(Artifact, release.artifact_id)
            if digest != artifact.sha256 or body.observed_version_code != artifact.version_code:
                raise ApiError(
                    409, ErrorCode.INVALID_STATE, "Installed APK does not match approval."
                )
        job.status = DeploymentStatus(body.result.value)
        if job.status == DeploymentStatus.SUCCEEDED:
            device.current_deployment_id = job.id
        job.installed_sha256 = digest
        job.observed_version_code = body.observed_version_code
        job.reason = body.message or None
        job.finished_at = None if job.status == DeploymentStatus.UNKNOWN else int(time())
        runner.last_seen_at = int(time())
        audit(
            db,
            request,
            f"runner:{runner.id}",
            "deployment.report",
            "deployment",
            job.id,
            release.project_id,
            {"status": job.status, "installed_sha256": digest},
        )
        return json_response(deployment_view(job, settings_for(request)))

    return key.execute(f"runner:{runner.id}", body_hash(body), operation)


@router.get("/projects/{project_id}/history")
def project_history(
    db: Database,
    identity: Authenticated,
    request: Request,
    project_id: str,
) -> History:
    require_project_read(db, identity.user, project_id)
    project_or_404(db, project_id)
    release_by_id = {
        row.id: row
        for row in db.scalars(
            select(ReleaseRequest)
            .where(ReleaseRequest.project_id == project_id)
            .order_by(
                ReleaseRequest.created_at.desc(),
                ReleaseRequest.id,
            )
        )
    }
    approvals = db.scalars(
        select(Approval).where(Approval.request_id.in_(release_by_id)).order_by(Approval.issued_at)
    ).all()
    jobs = db.scalars(
        select(Deployment)
        .where(Deployment.request_id.in_(release_by_id))
        .order_by(
            Deployment.prepared_at.desc(),
        )
    )
    revocations = db.scalars(
        select(Revocation)
        .where(
            Revocation.approval_id.in_([approval.id for approval in approvals]),
        )
        .order_by(Revocation.created_at)
    )
    return History(
        requests=[release_view(db, row) for row in release_by_id.values()],
        approvals=[approval_view(db, row, release_by_id[row.request_id]) for row in approvals],
        deployments=[deployment_view(row, settings_for(request)) for row in jobs],
        revocations=[RevocationView.model_validate(row) for row in revocations],
    )


@router.get("/projects/{project_id}/history.csv")
def project_history_csv(
    db: Database,
    identity: Authenticated,
    request: Request,
    project_id: str,
) -> Response:
    require_project_read(db, identity.user, project_id)
    project_or_404(db, project_id)
    rows = db.scalars(
        select(Deployment)
        .join(ReleaseRequest, ReleaseRequest.id == Deployment.request_id)
        .where(ReleaseRequest.project_id == project_id)
        .order_by(Deployment.prepared_at.desc())
    )
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        ("deployment_id", "request_id", "status", "installed_sha256", "observed_version_code")
    )
    for row in rows:
        writer.writerow(
            (
                row.id,
                row.request_id,
                deployment_view(row, settings_for(request)).status,
                row.installed_sha256,
                row.observed_version_code,
            )
        )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="releasepass-history.csv"'},
    )


@router.get("/audit-events")
def audit_history(
    db: Database,
    admin: Admin,
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AuditView]:
    rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit))
    return [
        AuditView(
            id=str(row.id),
            actor=row.actor,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            project_id=row.project_id,
            correlation_id=row.correlation_id,
            created_at=row.created_at,
            payload=read_audit_payload(row, settings_for(request).audit_key_bytes),
        )
        for row in rows
    ]
