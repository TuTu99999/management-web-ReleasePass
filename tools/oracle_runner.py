"""Native ADB runner: verify all V3 evidence before committing one deployment."""

import argparse
import json
import sys
from contextlib import nullcontext
from getpass import getpass
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.card_wire import card_v3, protocol  # noqa: E402


def verify_bundle(bundle, path):
    target = bundle["native_target"]
    proofs = bundle["native_evidence"]
    approvals = bundle["approvals"] or ([bundle["approval"]] if bundle["approval"] else [])
    if not target or not proofs or len(proofs) != len(approvals):
        raise ValueError("NATIVE_EVIDENCE_REQUIRED")
    if sha256(path.read_bytes()).hexdigest() != bundle["artifact_sha256"]:
        raise ValueError("ARTIFACT_HASH_MISMATCH")
    approval_map = {a["id"]: a for a in approvals}
    owners, cards, contexts = set(), set(), set()
    for proof in proofs:
        approval = approval_map[proof["approval_id"]]
        if not approval["effective"]:
            raise ValueError("APPROVAL_UNAVAILABLE")
        parsed = card_v3.receipt(bytes.fromhex(proof["receipt_hex"]))
        fields = parsed["details"]
        if (
            parsed["kind"] != "DECISION"
            or fields["action"] not in (1, 2)
            or parsed["before"] < 1
            or parsed["after"] != parsed["before"] - 1
            or parsed["body"].hex() != proof["descriptor_hex"]
            or parsed["signing_input"].hex() != proof["signing_input_hex"]
            or parsed["signature"].hex() != approval["signature_hex"]
            or str(parsed["counter"]) != approval["sign_counter"]
            or sha256(parsed["body"]).hexdigest() != approval["descriptor_hash"]
        ):
            raise ValueError("SIGNED_EVIDENCE_MISMATCH")
        protocol.verify(
            bytes.fromhex(proof["public_key_hex"]), parsed["signature"], parsed["signing_input"]
        )
        expected = {
            "approval_id": approval["id"],
            "request_id": target["request_id"],
            "revision": target["revision"],
            "project_id": target["project_id"],
            "environment_id": target["environment_id"],
            "target_device_id": target["device_id"],
            "action": 2 if target["action"] == "ROLLBACK" else 1,
            "apk_sha256": bundle["artifact_sha256"],
            "package_name": bundle["package_name"],
            "version_code": int(bundle["version_code"]),
            "apk_certificate_sha256": bundle["certificate_sha256"],
            "approver_id": approval["approver_id"],
            "card_id": approval["card_id"],
            "key_version": approval["key_version"],
        }
        if any(fields[k] != v for k, v in expected.items()):
            raise ValueError("SIGNED_TARGET_MISMATCH")
        owners.add(fields["approver_id"])
        cards.add(fields["card_id"])
        contexts.add(
            (
                fields["approval_group_id"],
                fields["policy_hash"],
                fields["comparison_hash"],
                fields["required_approvals"],
            )
        )
    if len(contexts) != 1 or len(owners) != len(cards) or len(cards) != len(proofs):
        raise ValueError("QUORUM_CONTEXT_MISMATCH")
    if next(iter(contexts))[3] != len(proofs):
        raise ValueError("QUORUM_NOT_MET")
    return target


def request(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    response.raise_for_status()
    return response.json() if response.content else None


def run(
    client,
    deployment_id,
    runner_token,
    operator_token,
    directory,
    android_factory,
    artifact_guard=nullcontext,
):
    headers = {"X-Runner-Token": runner_token}
    path = f"/runner/jobs/{deployment_id}"
    directory.mkdir(parents=True, exist_ok=True)
    journal = directory / "state.json"
    if journal.exists():
        raise RuntimeError("RUNNER_ATTEMPT_REQUIRES_RECONCILIATION; refusing to install twice")
    bundle = request(client, "GET", path + "/bundle", headers=headers)
    target = bundle["native_target"]
    if not target or target["deployment_id"] != deployment_id:
        raise ValueError("DEPLOYMENT_TARGET_MISMATCH")
    artifact = directory / "artifact.apk"
    with client.stream("GET", path + "/artifact", headers=headers) as response:
        response.raise_for_status()
        with artifact.open("xb") as output:
            size = 0
            for chunk in response.iter_bytes(1024 * 1024):
                size += len(chunk)
                if size > 100 * 1024 * 1024:
                    raise ValueError("APK_TOO_LARGE")
                output.write(chunk)
    with artifact_guard(artifact):
        return install_locked(
            client,
            path,
            bundle,
            headers,
            operator_token,
            directory,
            journal,
            artifact,
            android_factory,
        )


def install_locked(
    client,
    path,
    bundle,
    headers,
    operator_token,
    directory,
    journal,
    artifact,
    android_factory,
):
    target = bundle["native_target"]
    verify_bundle(bundle, artifact)
    android = android_factory(target["serial"], directory)

    def check_base():
        observed = android.observe(bundle["package_name"])
        expected = target["expected_current_sha256"]
        if expected is None:
            if observed is not None:
                raise ValueError("UNMANAGED_PACKAGE_PRESENT")
        elif (
            not observed
            or observed["sha256"] != expected
            or observed["version_code"] != target["expected_current_version"]
        ):
            raise ValueError("BASE_DEPLOYMENT_CHANGED")

    check_base()
    commit_key = str(uuid4())
    journal.write_text(json.dumps({"state": "COMMIT_ATTEMPTED", "key": commit_key}))
    request(
        client,
        "POST",
        path + "/commit",
        headers={
            **headers,
            "Authorization": "Bearer " + operator_token,
            "Idempotency-Key": commit_key,
        },
    )
    status, observed, message = "UNKNOWN", None, "Install requires reconciliation"
    try:
        check_base()
        if sha256(artifact.read_bytes()).hexdigest() != bundle["artifact_sha256"]:
            raise ValueError("ARTIFACT_CHANGED_AFTER_COMMIT")
        journal.write_text(json.dumps({"state": "INSTALL_ATTEMPTED", "key": commit_key}))
        android.install(artifact, target["action"] == "ROLLBACK")
        observed = android.observe(bundle["package_name"])
        if (
            observed
            and observed["sha256"] == bundle["artifact_sha256"]
            and observed["version_code"] == bundle["version_code"]
        ):
            status, message = "SUCCEEDED", "Installed and observed APK verified"
    finally:
        result = request(
            client,
            "POST",
            path + "/report",
            headers={
                **headers,
                "Idempotency-Key": str(uuid4()),
            },
            json={
                "result": status,
                "installed_sha256": observed["sha256"] if observed else None,
                "observed_version_code": observed["version_code"] if observed else None,
                "message": message,
            },
        )
        journal.write_text(json.dumps({"state": status, "key": commit_key}))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deployment_id", type=UUID)
    parser.add_argument("--card-root", type=Path, required=True)
    parser.add_argument("--backend", default="http://127.0.0.1:8001")
    parser.add_argument("--operator-user", required=True)
    parser.add_argument("--runner-token-file", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.card_root.resolve()))
    from releasepass.runner import Android, read_locked

    directory = (
        Path(__file__).resolve().parents[1] / ".runtime/oracle-runner" / str(args.deployment_id)
    )
    with httpx.Client(base_url=args.backend, timeout=180, trust_env=False) as client:
        login = request(
            client,
            "POST",
            "/auth/login",
            json={
                "username": args.operator_user,
                "password": getpass("Operator password: "),
            },
        )
        try:
            result = run(
                client,
                str(args.deployment_id),
                args.runner_token_file.read_text().strip(),
                login["token"],
                directory,
                Android,
                read_locked,
            )
            print(json.dumps(result))
        finally:
            client.post("/auth/logout", headers={"Authorization": "Bearer " + login["token"]})


if __name__ == "__main__":
    main()
