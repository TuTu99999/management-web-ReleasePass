"""Import a DPAPI-protected original snapshot into a fresh database only.

The original database, native NVM and isolated staging database are never changed.
Historical authority tickets are retained as evidence, never reissued or replayed.
"""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from time import time
from uuid import NAMESPACE_URL, uuid5

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card-root", type=Path, required=True)
    parser.add_argument("--database", default="releasepass_original")
    args = parser.parse_args()
    if (
        not args.database.startswith("releasepass_original")
        or not args.database.replace("_", "").isalnum()
    ):
        raise SystemExit("Fresh original migration database required")
    sys.path.insert(0, str(args.card_root.resolve()))
    from alembic import command
    from alembic.config import Config
    from releasepass.database_crypto import load_secret
    from sqlalchemy import create_engine, func, select, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session

    from app.card_wire import card_v3 as v3
    from app.card_wire import protocol as wire
    from app.config import BACKEND_DIR, Settings
    from app.db import make_engine
    from app.models.accounts import LoginSession, Membership, Project, User
    from app.models.approvals import Approval, Challenge, Revocation
    from app.models.cards import Card, CardCounterUse, CardKey, Enrollment, Profile, Receipt
    from app.models.foundation import AuditEvent, MaintenanceState
    from app.models.inventory import ApkPolicy, Artifact, Device, Environment, Runner
    from app.models.oracle import OracleCard, OracleDecision, OracleReceipt, OriginalRecord
    from app.models.quota import QuotaControl, QuotaGrant, QuotaTransaction
    from app.models.releases import Deployment, ReleaseRequest, RequestEvent
    from app.security.crypto import encrypt
    from app.services.audit import _context
    from app.services.oracle_crypto import seal, verify

    def hook(value):
        return bytes.fromhex(value["__bytes__"]) if set(value) == {"__bytes__"} else value

    snapshot_bytes = load_secret(REPO / ".runtime/source-export.dpapi")
    source = json.loads(snapshot_bytes, object_hook=hook)
    source_encoded = json.loads(snapshot_bytes)
    settings = Settings()
    url = make_url(settings.database_url).set(database=args.database)
    admin_engine = create_engine(
        url.set(database="postgres"), isolation_level="AUTOCOMMIT", hide_parameters=True
    )
    with admin_engine.connect() as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": args.database}
        )
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{args.database}"'))
    admin_engine.dispose()
    settings = settings.model_copy(
        update={"database_url": url.render_as_string(hide_password=False)}
    )
    engine = make_engine(settings)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    with engine.connect() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    now = int(time())

    def stable(value):
        return str(uuid5(NAMESPACE_URL, "releasepass-original:" + value))

    def count(value):
        return int.from_bytes(value, "big") if isinstance(value, bytes) else int(value)

    cards = {r["id"]: r for r in source["cards"]}
    counters = {r["card_id"]: count(r["last_counter"]) for r in source["card_signing_counters"]}
    states = {r["card_id"]: json.loads(r["state"]) for r in source["card_quota_states"]}
    requests = {r["id"]: r for r in source["release_requests"]}
    challenges = {r["id"]: r for r in source["decision_challenges"]}
    approvals = {r["id"]: r for r in source["approvals"]}
    quota_receipts = {
        (r["card_id"], count(r["sign_counter"])): r["receipt"]
        for r in source["card_quota_transactions"]
    }
    archived = {(r["card_id"], count(r["sign_counter"])): r for r in source["card_receipt_archive"]}

    def descriptor(raw):
        d = wire.decode_descriptor(raw)
        return {
            **{k: (v.decode() if isinstance(v, bytes) else v) for k, v in d.items()},
            "domain": "releasepass.decision.v1",
            "action": {1: "RELEASE", 2: "ROLLBACK", 3: "REVOKE_APPROVAL"}[d["action"]],
            "artifact_sha256": d["apk_sha256"],
            "certificate_sha256": d["apk_certificate_sha256"],
            "device_id": d["target_device_id"],
            "approver_user_id": d["approver_id"],
            "version_code": str(d["version_code"]),
            "base_deployment_id": d.get("from_deployment_id"),
        }

    with Session(engine) as db, db.begin():
        if db.scalar(select(func.count()).select_from(User)):
            raise RuntimeError("Destination already has users; refusing overwrite")

        def add(model, **values):
            db.add(model(**values))

        for table, rows in source_encoded.items():
            for index, row in enumerate(rows):
                raw = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
                identity = str(index)
                add(
                    OriginalRecord,
                    source_table=table,
                    source_key=identity,
                    row_sha256=hashlib.sha256(raw).hexdigest(),
                    payload=seal(settings, "original", table + ":" + identity, row),
                )
        for r in source["users"]:
            add(User, **r | {"active": bool(r["active"]), "is_admin": bool(r["is_admin"])})
        for r in source["projects"]:
            add(Project, **r)
        db.flush()
        for r in source["memberships"]:
            add(Membership, **r)
        for r in source["users"]:
            add(
                LoginSession,
                id=stable("session:" + r["id"]),
                user_id=r["id"],
                token_hash=hashlib.sha256(("retired:" + r["id"]).encode()).digest(),
                expires_at=0,
                revoked_at=now,
            )
        for r in source["cards"]:
            state = states.get(r["id"], {})
            add(
                Card,
                id=r["id"],
                owner_id=r["user_id"],
                status=r["status"],
                key_version=r["key_version"],
                revoked_reason=r["reason"],
                revoked_at=r["revoked_at"],
                key_validity_days=r["key_validity_days"],
                pin_validity_days=r["pin_validity_days"],
                pin_changed_at=r["pin_changed_at"],
                pin_expires_at=r["pin_expires_at"],
                last_sign_counter=str(counters.get(r["id"], 0)),
                quota_balance=state.get("balance", "0"),
                quota_as_of=now if state else None,
            )
        db.flush()
        keys = {(r["card_id"], r["key_version"]): r for r in source["card_key_history"]}
        for r in source["cards"]:
            keys.setdefault(
                (r["id"], r["key_version"]),
                dict(
                    card_id=r["id"],
                    key_version=r["key_version"],
                    public_key=r["public_key"],
                    fingerprint=r["fingerprint"],
                    activated_at=r["key_activated_at"],
                    expires_at=r["key_expires_at"],
                ),
            )
        for r in keys.values():
            add(
                CardKey,
                card_id=r["card_id"],
                key_version=r["key_version"],
                public_key_hex=r["public_key"].hex(),
                fingerprint=r["fingerprint"],
                valid_from=r["activated_at"],
                expires_at=r["expires_at"],
            )
        for r in source["enrollments"]:
            add(
                Enrollment,
                id=r["id"],
                user_id=r["user_id"],
                admin_id=r["created_by"],
                card_id=r["card_id"],
                nonce=hashlib.sha256(r["ticket"]).hexdigest(),
                expires_at=min(r["expires_at"], now),
                completed_at=cards.get(r["card_id"], {}).get("issued_at"),
                key_validity_days=r["key_validity_days"],
                pin_validity_days=r["pin_validity_days"],
            )
        for card_id, state in states.items():
            add(
                OracleCard,
                card_id=card_id,
                applet_version=3,
                pin_generation=cards[card_id]["pin_generation"],
                grant_sequence=state["sequence"],
            )
        for r in source["user_profiles"]:
            profile = wire.decode_profile(r["profile"])
            add(
                Profile,
                user_id=r["user_id"],
                display_name=profile["display_name"],
                employee_code=profile["employee_code"],
                email=profile.get("email"),
                department=profile.get("department"),
                job_title=profile.get("job_title"),
                synced_at=r["updated_at"],
            )
        for r in source["apk_policies"]:
            add(ApkPolicy, **r)
        seen_environments = set()
        renamed_environments = []
        for r in source["environments"]:
            values = dict(r)
            identity = (r["project_id"], r["name"])
            if identity in seen_environments:
                values["name"] = r["name"][:110] + " [" + r["id"][:8] + "]"
                renamed_environments.append(r["id"])
            seen_environments.add(identity)
            add(Environment, **values)
        for r in source["runners"]:
            add(
                Runner,
                id=r["id"],
                name=r["name"],
                token_hash=bytes.fromhex(r["token_digest"]),
                active=bool(r["active"]),
                created_at=now,
            )
        db.flush()
        for r in source["devices"]:
            add(
                Device,
                id=r["id"],
                environment_id=r["environment_id"],
                serial=r["serial"],
                name=r["name"],
                runner_id=r["runner_id"],
            )
        for r in source["artifacts"]:
            path = args.card_root / "data/artifacts/blobs" / r["storage_key"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != r["sha256"]:
                raise RuntimeError("Original APK hash mismatch")
            settings.apk_storage_dir.mkdir(parents=True, exist_ok=True)
            destination = settings.apk_storage_dir / (r["sha256"] + ".apk")
            if (
                destination.exists()
                and hashlib.sha256(destination.read_bytes()).hexdigest() != r["sha256"]
            ):
                raise RuntimeError("Destination APK collision")
            if not destination.exists():
                shutil.copyfile(path, destination)
            add(
                Artifact,
                id=r["id"],
                project_id=r["project_id"],
                sha256=r["sha256"],
                size=r["size"],
                package_name=r["package_name"],
                version_name=r["version_name"],
                version_code=str(r["version_code"]),
                certificate_sha256=r["certificate_sha256"],
                permissions=[],
                uploaded_by=r["created_by"],
                created_at=r["created_at"],
            )
        db.flush()
        for r in requests.values():
            add(
                ReleaseRequest,
                **{
                    k: r[k]
                    for k in (
                        "id",
                        "release_id",
                        "project_id",
                        "artifact_id",
                        "environment_id",
                        "device_id",
                        "requester_id",
                        "approver_id",
                        "reason",
                        "revision",
                        "created_at",
                        "updated_at",
                    )
                },
                status=r["status"],
                action="ROLLBACK" if r["action"] == 2 else "RELEASE",
            )
            add(
                RequestEvent,
                request_id=r["id"],
                actor_id=r["requester_id"],
                revision=r["revision"],
                status=r["status"],
                reason="Imported original request history",
                created_at=r["created_at"],
            )
        db.flush()
        for r in challenges.values():
            d = descriptor(r["descriptor"])
            card = cards[r["card_id"]]
            a = approvals.get(r["approval_id"])
            add(
                Challenge,
                id=r["id"],
                request_id=r["request_id"],
                revision=r["revision"],
                action=d["action"],
                card_id=r["card_id"],
                key_version=d["key_version"],
                session_id=stable("session:" + card["user_id"]),
                nonce=d["nonce"],
                descriptor=d,
                descriptor_hash=r["descriptor_hash"],
                expires_at=r["expires_at"],
                completed_at=a["received_at"] if a else None,
                invalidated_at=now if not a else None,
                accepted_counter=str(count(a["sign_counter"])) if a else None,
            )
        db.flush()
        verified = 0
        for r in approvals.values():
            d = descriptor(r["descriptor"])
            counter = count(r["sign_counter"])
            public = keys[(r["card_id"], r["key_version"])]["public_key"].hex()
            verify(public, r["signature"].hex(), r["signing_input"])
            verified += 1
            receipt = quota_receipts.get((r["card_id"], counter))
            if receipt is None:
                receipt = (
                    b"\x01"
                    + len(r["descriptor"]).to_bytes(2, "big")
                    + r["descriptor"]
                    + counter.to_bytes(8, "big")
                    + bytes([len(r["signature"])])
                    + r["signature"]
                )
            add(
                Approval,
                id=r["id"],
                request_id=r["request_id"],
                revision=r["revision"],
                approver_id=d["approver_user_id"],
                card_id=r["card_id"],
                key_version=r["key_version"],
                descriptor=d,
                descriptor_hash=hashlib.sha256(r["descriptor"]).hexdigest(),
                sign_counter=str(counter),
                signature_hex=r["signature"].hex(),
                status="EXPIRED"
                if r["status"] == "ISSUED" and r["expires_at"] <= now
                else r["status"],
                issued_at=r["received_at"],
                expires_at=r["expires_at"],
            )
            add(
                OracleDecision,
                challenge_id=r["challenge_id"],
                approval_id=r["id"],
                payload=seal(
                    settings,
                    "decision",
                    r["challenge_id"],
                    {
                        "descriptor_hex": r["descriptor"].hex(),
                        "receipt_hex": receipt.hex(),
                        "signing_input_hex": r["signing_input"].hex(),
                        "imported": True,
                    },
                ),
            )
        db.flush()
        for r in source["revocations"]:
            d = descriptor(r["descriptor"])
            counter = count(r["sign_counter"])
            verify(
                keys[(r["card_id"], d["key_version"])]["public_key"].hex(),
                r["signature"].hex(),
                r["signing_input"],
            )
            add(
                Revocation,
                id=r["id"],
                approval_id=r["approval_id"],
                actor_id=cards[r["card_id"]]["user_id"],
                reason="Original signed revocation; full evidence in original_records",
                created_at=r["created_at"],
            )
        for r in source["deployments"]:
            status = r["status"]
            if status == "PREPARED":
                status = "CANCELLED"
            if status == "STARTED":
                status = "UNKNOWN"
            add(
                Deployment,
                id=r["id"],
                request_id=r["request_id"],
                device_id=r["device_id"],
                approval_id=r["approval_id"],
                runner_id=r["runner_id"],
                prepared_by=r["operator_id"],
                status=status,
                installed_sha256=r["observed_hash"],
                observed_version_code=str(r["observed_version"])
                if r["observed_version"] is not None
                else None,
                reason=r["detail"],
                prepared_at=r["prepared_at"],
                started_at=r["started_at"],
                finished_at=r["finished_at"],
            )
        db.flush()
        for r in source["device_state"]:
            db.get_one(Device, r["device_id"]).current_deployment_id = r["deployment_id"]
        for r in requests.values():
            if r.get("from_deployment_id"):
                db.get_one(ReleaseRequest, r["id"]).base_deployment_id = r["from_deployment_id"]
        for r in source["card_quota_grants"]:
            g = json.loads(r["details"])
            add(
                QuotaGrant,
                id=r["id"],
                card_id=r["card_id"],
                owner_id=cards[r["card_id"]]["user_id"],
                granted_by=r["admin_id"],
                amount=g["amount"],
                reason=g["reason"],
                claim_expires_at=g["claim_expires_at"],
                created_at=g["created_at"],
                accepted_at=g.get("accepted_at"),
                status=r["status"],
                operation_id=g.get("operation_id"),
            )
        db.flush()
        for r in source["card_quota_transactions"]:
            value = v3.receipt(r["receipt"])
            d = value["details"]
            counter = str(value["counter"])
            verify(
                keys[(r["card_id"], d["key_version"])]["public_key"].hex(),
                value["signature"].hex(),
                value["signing_input"],
            )
            archived_at = archived.get((r["card_id"], value["counter"]), {}).get("archived_at")
            add(
                OracleReceipt,
                card_id=r["card_id"],
                sign_counter=counter,
                archived_at=archived_at,
                payload=seal(
                    settings,
                    "receipt",
                    r["card_id"] + ":" + counter,
                    {"receipt_hex": r["receipt"].hex()},
                ),
            )
            add(
                CardCounterUse,
                card_id=r["card_id"],
                sign_counter=counter,
                action="oracle.import",
                operation_id=r["operation_id"],
            )
            if value["kind"] == "GRANT_RECEIVED" or d.get("action") != 3:
                grant = value["kind"] == "GRANT_RECEIVED"
                req = requests.get(d.get("request_id"))
                add(
                    QuotaTransaction,
                    transaction_id=stable("quota:" + r["card_id"] + ":" + counter),
                    type="GRANT_RECEIVED" if grant else "APPROVAL_SPENT",
                    card_id=r["card_id"],
                    owner_id=cards[r["card_id"]]["user_id"],
                    granted_by=d.get("admin_id"),
                    project_id=req["project_id"] if req else None,
                    request_id=d.get("request_id"),
                    revision=d.get("revision"),
                    decision=None if grant else {1: "RELEASE", 2: "ROLLBACK"}[d["action"]],
                    delta=str(value["after"] - value["before"]),
                    balance_before=str(value["before"]),
                    balance_after=str(value["after"]),
                    grant_id=d.get("grant_id"),
                    operation_id=r["operation_id"],
                    key_version=d["key_version"],
                    sign_counter=counter,
                    created_at=r["created_at"],
                    status="RECONCILED",
                    descriptor_hash=hashlib.sha256(value["body"]).hexdigest(),
                    signature_hex=value["signature"].hex(),
                )
        for r in source["card_receipt_archive"]:
            value = wire.decode_receipt(r["receipt"])
            d = value.get("descriptor") or value.get("grant")
            add(
                Receipt,
                card_id=r["card_id"],
                key_version=d["key_version"],
                descriptor_hash=hashlib.sha256(
                    bytes.fromhex(value.get("descriptor_hex", ""))
                ).hexdigest(),
                sign_counter=str(count(r["sign_counter"])),
                signature_hex=value["signature_hex"],
                archived_at=r["archived_at"],
            )
        for r in source["audit"]:
            event = AuditEvent(
                id=r["id"],
                actor=r["actor_id"] or "system",
                action=r["action"],
                entity_type="original",
                entity_id=r["entity_id"] or "system",
                correlation_id=r["correlation_id"],
                created_at=r["created_at"],
            )
            event.payload = encrypt(
                settings.audit_key_bytes, r["details"].encode(), _context(event)
            )
            db.add(event)
        db.merge(MaintenanceState(id=1, enabled=False))
        db.merge(QuotaControl(id=1, reconciliation_required=False, version=1))
        db.flush()
        for table in ("audit_events", "request_events"):
            db.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table}','id'), "
                    f"COALESCE(MAX(id),1), MAX(id) IS NOT NULL) FROM {table}"
                )
            )
        report = {
            "database": args.database,
            "source_rows": sum(map(len, source.values())),
            "source_tables": len(source),
            "users": len(source["users"]),
            "cards": len(source["cards"]),
            "requests": len(requests),
            "approvals": verified,
            "deployments": len(source["deployments"]),
            "artifacts": len(source["artifacts"]),
            "renamed_duplicate_environments": renamed_environments,
            "quota_states": states,
            "passwords_reset": False,
            "native_nvm_modified": False,
            "sessions_imported_active": 0,
        }
    (REPO / ".runtime/original-migration.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
