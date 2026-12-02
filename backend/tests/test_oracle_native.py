"""Backend + unchanged APDU bridge + native Oracle VM + real PostgreSQL.

Explicitly opt in with RELEASEPASS_CARD_ROOT. The user's demo NVM is never used.
"""

import os
import socket
import sys
from pathlib import Path
from time import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_approvals import approval_setup, auth, signing_body  # noqa: F401

from app.models.cards import Card, CardKey

CARD_ROOT = os.environ.get("RELEASEPASS_CARD_ROOT")
pytestmark = pytest.mark.skipif(not CARD_ROOT, reason="Set RELEASEPASS_CARD_ROOT for native Oracle")


@pytest.fixture
def native_card(approval_setup, tmp_path):  # noqa: F811
    backend, engine, _, old_card_id, request_id = approval_setup
    root = Path(CARD_ROOT)
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from releasepass.bridge import create_bridge
    from releasepass.oracle_runtime import OracleRuntime
    from tools.oracle_bridge import NativeBackendClient, NativeSocketTransport

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    runtime = OracleRuntime(
        tmp_path / "native-card",
        port,
        cap_path=root / "build/card-v3/releasepass/card/javacard/card.cap",
    )
    runtime.start(create=True)
    with Session(engine) as db, db.begin():
        original = db.get_one(Card, old_card_id)
        owner_id = original.owner_id
        db.delete(db.get_one(CardKey, (old_card_id, 1)))
        db.flush()
        db.delete(original)
    backend.app.state.settings.oracle_enabled = True
    backend.app.state.settings.oracle_authority_key_file = root / "data/backend-key.pem"
    admin = auth(backend, "admin", "native-admin")
    owner = auth(backend, "approver", "native-owner")
    transport = NativeSocketTransport(runtime)
    directory = tmp_path / "bridge"
    app = create_bridge(
        data_dir=directory, transport=transport, backend_client=NativeBackendClient(backend)
    )
    pairing = (directory / "bridge-token.txt").read_text().strip()
    admin_bridge = admin | {"X-Bridge-Token": pairing}
    owner_bridge = owner | {"X-Bridge-Token": pairing}
    try:
        with TestClient(app) as bridge:

            def call(method, path, headers=owner_bridge, **kwargs):
                response = bridge.request(method, path, headers=headers, **kwargs)
                assert response.status_code == 200, (path, response.text)
                return response.json()

            call("POST", "/connect", headers=admin_bridge, json={"reader": transport.reader_name})
            enrollment = call(
                "POST", "/enrollments/prepare", headers=admin_bridge, json={"user_id": owner_id}
            )
            enrolled = call(
                "POST",
                "/enrollments/personalize",
                headers=admin_bridge,
                json={
                    "enrollment_id": enrollment["id"],
                    "pin": "123456",
                    "profile": {
                        "display_name": "Pham Khac Tu",
                        "employee_code": owner_id,
                        "email": "tu@example.test",
                        "department": "Release",
                        "job_title": "Approver",
                    },
                },
            )
            card_id = enrolled["id"]
            call("POST", "/connect", json={"reader": transport.reader_name})
            assert call("POST", "/verify-pin", json={"pin": "123456"})["verified"]
            yield {
                "backend": backend,
                "bridge": bridge,
                "engine": engine,
                "call": call,
                "admin": admin,
                "owner": owner,
                "owner_bridge": owner_bridge,
                "card_id": card_id,
                "request_id": request_id,
                "runtime": runtime,
                "transport": transport,
            }
    finally:
        transport.disconnect()
        runtime.stop()


def grant(native, amount="2"):
    response = native["backend"].post(
        f"/cards/{native['card_id']}/quota-grants",
        headers=native["admin"] | {"Idempotency-Key": str(uuid4())},
        json={
            "amount": amount,
            "reason": "Native test grant",
            "claim_expires_at": int(time()) + 3600,
        },
    )
    assert response.status_code == 200, response.text
    return native["call"](
        "POST", "/quota/claim", json={"grant_id": response.json()["id"], "pin": "123456"}
    )


def sign(native):
    backend = native["backend"]
    release = backend.get(
        f"/release-requests/{native['request_id']}", headers=native["owner"]
    ).json()
    prefix = "/v2" if release.get("approver_ids") else ""
    response = backend.post(
        f"{prefix}/release-requests/{native['request_id']}/signing-challenges",
        headers=native["owner"] | {"Idempotency-Key": str(uuid4())},
        json=signing_body(backend, native["owner"], native["request_id"], native["card_id"]),
    )
    assert response.status_code == 200, response.text
    return native["call"](
        "POST",
        "/decisions/sign",
        headers=native["owner_bridge"] | {"Idempotency-Key": str(uuid4())},
        json={"challenge_id": response.json()["id"], "pin": "123456"},
    )


def test_native_signed_bundle_and_runner_api(native_card, tmp_path):
    import copy

    from tools.oracle_runner import run, verify_bundle

    from app.models.inventory import Artifact, Device
    from app.models.releases import ReleaseRequest

    native = native_card
    backend = native["backend"]
    with Session(native["engine"]) as db, db.begin():
        release = db.get_one(ReleaseRequest, native["request_id"])
        db.get_one(Artifact, release.artifact_id).size = len(b"test apk")
        runner_id = db.get_one(Device, release.device_id).runner_id
    grant(native, "1")
    approval = sign(native)["approval"]
    operator = auth(backend, "operator", "native-operator")
    prepared = backend.post(
        "/deployments/prepare",
        headers=operator,
        json={"approval_id": approval["id"], "runner_id": runner_id},
    )
    assert prepared.status_code == 200, prepared.text
    job_id = prepared.json()["id"]
    bundle = backend.get(
        f"/runner/jobs/{job_id}/bundle", headers={"X-Runner-Token": "test-runner"}
    ).json()
    artifact = tmp_path / "copy.apk"
    artifact.write_bytes(b"test apk")
    assert verify_bundle(bundle, artifact)["deployment_id"] == job_id
    changed = copy.deepcopy(bundle)
    changed["native_target"]["device_id"] = str(uuid4())
    with pytest.raises(ValueError):
        verify_bundle(changed, artifact)
    changed = copy.deepcopy(bundle)
    changed["native_evidence"][0]["signing_input_hex"] = "00"
    with pytest.raises(ValueError):
        verify_bundle(changed, artifact)

    class AndroidStub:
        def __init__(self, serial, work):
            self.installed = False

        def observe(self, package):
            if self.installed:
                return {"sha256": bundle["artifact_sha256"], "version_code": bundle["version_code"]}
            return None

        def install(self, path, rollback):
            self.installed = True

    token = operator["Authorization"].removeprefix("Bearer ")
    result = run(backend, job_id, "test-runner", token, tmp_path / "runner", AndroidStub)
    assert result["status"] == "SUCCEEDED"
    with pytest.raises(RuntimeError, match="RECONCILIATION"):
        run(backend, job_id, "test-runner", token, tmp_path / "runner", AndroidStub)


def test_native_enroll_auth_grant_sign_archive_and_restart(native_card):
    native = native_card
    call = native["call"]
    assert call("GET", "/capabilities")["applet_version"] == 3
    assert grant(native)["balance"] == "2"
    result = sign(native)
    assert result["backend_accepted"]
    assert call("GET", "/quota")["balance"] == "1"
    receipt_hex = result["receipt"]["receipt_hex"]
    response = native["backend"].post(
        f"/oracle/cards/{native['card_id']}/quota-receipts",
        headers=native["owner"],
        json={"receipt_hex": receipt_hex},
    )
    assert response.status_code == 200 and response.json()["balance"] == "1"
    assert call("POST", "/receipts/archive")["archived"] == 2
    assert call("GET", "/storage")["receipt_count"] == 0
    before = call("GET", "/quota")
    call("POST", "/disconnect")
    native["runtime"].stop()
    native["runtime"].start()
    call("POST", "/connect", json={"reader": native["transport"].reader_name})
    assert call("POST", "/verify-pin", json={"pin": "123456"})["verified"]
    assert call("GET", "/quota") == before
    assert call("GET", "/profile")["profile"]["display_name"] == "Pham Khac Tu"


def test_native_last_credit_completes_and_key_rotation_keeps_balance(native_card):
    native = native_card
    assert grant(native_card, "1")["balance"] == "1"
    result = sign(native)
    assert result["backend_accepted"]
    assert native["call"]("GET", "/quota")["balance"] == "0"
    with Session(native["engine"]) as db, db.begin():
        key = db.get_one(CardKey, (native["card_id"], 1))
        key.expires_at = int(time()) - 1
    verified = native["call"]("POST", "/verify-pin", json={"pin": "123456"})
    assert verified["verified"] and verified["key_rotated"] and verified["key_version"] == 2
    assert native["call"]("GET", "/quota")["balance"] == "0"


def test_native_pin_photo_replay_and_expired_pin_recovery(native_card):
    import base64
    import struct
    import zlib

    native = native_card
    call = native["call"]
    received = grant(native, "3")
    raw = bytes.fromhex(received["receipt"]["receipt_hex"])
    tampered = raw[:-1] + bytes([raw[-1] ^ 1])
    response = native["backend"].post(
        f"/oracle/cards/{native['card_id']}/quota-receipts",
        headers=native["owner"],
        json={"receipt_hex": tampered.hex()},
    )
    assert response.status_code == 409
    assert call("GET", "/quota")["balance"] == "3"

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    photo = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    photo += chunk(b"IDAT", zlib.compress(b"\0\xff\0\0"))
    photo += chunk(b"tEXt", b"x\0" + b"a" * (32000 - len(photo) - 26)) + chunk(b"IEND", b"")
    assert len(photo) == 32000
    call(
        "POST",
        "/profile/photo",
        json={"mime_type": "image/png", "image_base64": base64.b64encode(photo).decode()},
    )
    assert base64.b64decode(call("GET", "/profile/photo")["image_base64"]) == photo
    assert call("POST", "/profile/sync")["synced"]
    with Session(native["engine"]) as db, db.begin():
        db.get_one(Card, native["card_id"]).pin_expires_at = int(time()) - 1
    assert call("POST", "/verify-pin", json={"pin": "123456"})["pin_change_required"]
    call("POST", "/change-pin", json={"old_pin": "123456", "new_pin": "654321"})
    call("POST", "/connect", json={"reader": native["transport"].reader_name})
    call("POST", "/verify-pin", json={"pin": "654321"})
    assert call("GET", "/quota")["balance"] == "3"
    assert base64.b64decode(call("GET", "/profile/photo")["image_base64"]) == photo
    reused = native["bridge"].post(
        "/change-pin",
        headers=native["owner_bridge"],
        json={"old_pin": "654321", "new_pin": "123456"},
    )
    assert reused.status_code == 400
    call("POST", "/connect", json={"reader": native["transport"].reader_name})
    call("POST", "/disconnect")
    native["runtime"].stop()
    native["runtime"].start()
    call("POST", "/connect", json={"reader": native["transport"].reader_name})
    call("POST", "/verify-pin", json={"pin": "654321"})
    assert base64.b64decode(call("GET", "/profile/photo")["image_base64"]) == photo
    assert call("GET", "/quota")["sign_counter"] == "1"


def test_native_auth_is_session_bound_and_revocation_latches(native_card):
    from app.card_wire import protocol

    native = native_card
    backend, card_id = native["backend"], native["card_id"]
    challenge = backend.post(
        f"/oracle/cards/{card_id}/auth-challenges", headers=native["owner"]
    ).json()
    transport = native["transport"]
    assert transport.transmit(protocol.command(0x20, b"123456"))[-2:] == b"\x90\0"
    proof = transport.transmit(
        protocol.command(
            0x23,
            protocol.envelope(
                bytes.fromhex(challenge["ticket_hex"]), bytes.fromhex(challenge["signature_hex"])
            ),
        )
    )
    assert proof[-2:] == b"\x90\0"
    second = auth(backend, "approver", "new-session")
    path = f"/oracle/card-auth-challenges/{challenge['id']}/complete"
    assert (
        backend.post(path, headers=second, json={"signature_hex": proof[:-2].hex()}).status_code
        == 403
    )
    accepted = backend.post(path, headers=native["owner"], json={"signature_hex": proof[:-2].hex()})
    assert accepted.status_code == 200
    assert (
        backend.post(
            path, headers=native["owner"], json={"signature_hex": proof[:-2].hex()}
        ).status_code
        == 409
    )
    assert (
        backend.post(
            f"/cards/{card_id}/revoke",
            headers=native["admin"],
            json={"reason": "Native revoke test"},
        ).status_code
        == 200
    )
    native["call"]("POST", "/disconnect")
    admin_bridge = native["admin"] | {"X-Bridge-Token": native["owner_bridge"]["X-Bridge-Token"]}
    native["call"]("POST", "/connect", headers=admin_bridge, json={"reader": transport.reader_name})
    assert native["call"]("POST", "/control/sync", headers=admin_bridge)["persisted_on_card"]
    # The bridge closes its session when the card confirms durable revocation.
    assert native["bridge"].app.state.bridge["login"] is None
    native["runtime"].stop()
    native["runtime"].start()
    native["call"]("POST", "/connect", headers=admin_bridge, json={"reader": transport.reader_name})
    assert native["call"]("POST", "/control/sync", headers=admin_bridge)["persisted_on_card"]
