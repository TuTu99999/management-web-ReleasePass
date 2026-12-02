from time import time
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session
from test_approvals import approval_setup, auth, completion_body, signing_body  # noqa: F401

from app.models.accounts import Membership, Role, User
from app.models.inventory import Runner
from app.models.releases import ReleaseRequest
from app.services.accounts import passwords


def test_admin_is_not_developer_approver_or_operator_and_auditor_is_read_only(approval_setup):  # noqa: F811
    client, engine, key, card_id, request_id = approval_setup
    with Session(engine) as db, db.begin():
        release = db.get_one(ReleaseRequest, request_id)
        project_id = release.project_id
        draft = {
            field: getattr(release, field)
            for field in (
                "project_id",
                "artifact_id",
                "environment_id",
                "device_id",
                "approver_id",
                "reason",
            )
        }
        runner_id = db.scalar(select(Runner.id).where(Runner.name == "runner"))
        auditor = User(username="auditor", password_hash=passwords.hash("test"))
        db.add(auditor)
        db.flush()
        db.add(Membership(project_id=project_id, user_id=auditor.id, role=Role.AUDITOR))
    headers = {
        name: auth(client, name, "role-" + str(uuid4()))
        for name in ("admin", "developer", "approver", "operator", "auditor")
    }
    for name in ("admin", "approver", "operator", "auditor"):
        response = client.post("/release-requests", headers=headers[name], json=draft)
        assert response.status_code == 403, (name, response.text)
        upload = client.post(
            "/artifacts",
            params={"project_id": project_id},
            headers=headers[name] | {"Content-Type": "application/octet-stream"},
            content=b"test apk",
        )
        assert upload.status_code == 403, (name, upload.text)
    assert (
        client.post("/release-requests", headers=headers["developer"], json=draft).status_code
        == 200
    )
    assert (
        client.get("/projects/" + project_id + "/history", headers=headers["auditor"]).status_code
        == 200
    )
    for name in ("developer", "approver", "operator", "auditor"):
        assert client.get("/users", headers=headers[name]).status_code == 403
        grant = client.post(
            "/cards/" + card_id + "/quota-grants",
            headers=headers[name],
            json={
                "amount": "10",
                "reason": "not administrator",
                "claim_expires_at": int(time()) + 3600,
            },
        )
        assert grant.status_code == 403
    for name in ("admin", "developer", "operator", "auditor"):
        body = signing_body(client, headers[name], request_id, card_id)
        result = client.post(
            "/release-requests/" + request_id + "/signing-challenges",
            headers=headers[name],
            json=body,
        )
        assert result.status_code == 403, (name, result.text)
    owner = headers["approver"]
    challenge = client.post(
        "/release-requests/" + request_id + "/signing-challenges",
        headers=owner,
        json=signing_body(client, owner, request_id, card_id),
    )
    assert challenge.status_code == 200
    completed = client.post(
        "/signing-challenges/" + challenge.json()["id"] + "/complete",
        headers=owner,
        json=completion_body(challenge.json(), key),
    )
    assert completed.status_code == 200, completed.text
    approval_id = completed.json()["id"]
    for name in ("admin", "developer", "approver", "auditor"):
        result = client.post(
            "/deployments/prepare",
            headers=headers[name],
            json={"approval_id": approval_id, "runner_id": runner_id},
        )
        assert result.status_code == 403, (name, result.text)
    result = client.post(
        "/deployments/prepare",
        headers=headers["operator"],
        json={"approval_id": approval_id, "runner_id": runner_id},
    )
    assert result.status_code == 200, result.text
    admin_id = client.get("/me", headers=headers["admin"]).json()["id"]
    member_path = f"/projects/{project_id}/members"
    added = client.post(
        member_path, headers=headers["admin"], json={"user_id": admin_id, "role": "DEVELOPER"}
    )
    assert added.status_code == 200, added.text
    assert (
        client.post(
            "/release-requests",
            headers=headers["admin"] | {"Idempotency-Key": str(uuid4())},
            json=draft,
        ).status_code
        == 200
    )
    removed = client.delete(member_path + "/" + admin_id + "/DEVELOPER", headers=headers["admin"])
    assert removed.status_code == 204
    assert (
        client.post(
            "/release-requests",
            headers=headers["admin"] | {"Idempotency-Key": str(uuid4())},
            json=draft,
        ).status_code
        == 403
    )
