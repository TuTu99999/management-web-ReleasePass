"""Read-only comparison with an existing ReleasePass Oracle V3 checkout.

Run with the existing Python environment and -B. No database, service, card,
credential, or private-key file is accessed. Ephemeral ECC keys are test-only.
"""

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec


def normalize(path):
    return re.sub(r"\{[^}]+\}", "{}", path)


def operations(spec):
    return {
        (method.upper(), normalize(path))
        for path, item in spec["paths"].items()
        for method in item
        if method in {"get", "post", "put", "patch", "delete", "head", "options"}
    }


def properties(spec, path, *, response=False):
    op = spec["paths"][path]["post"]
    section = op["responses"]["200"] if response else op["requestBody"]
    schema = section["content"]["application/json"]["schema"]
    while "$ref" in schema:
        current = spec
        for part in schema["$ref"].split("/")[1:]:
            current = current[part]
        schema = current
    return sorted(schema.get("properties", {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(args.card_root))
    from releasepass import card_v3, protocol

    web = json.loads((repo / "contracts/backend.openapi.json").read_text(encoding="utf-8"))
    current = json.loads(
        (args.card_root / "docs/contracts/backend.openapi.json").read_text(encoding="utf-8")
    )
    web_ops = operations(web)
    parsed = {}
    declared = set()
    for folder in ("backend/app", "backend/tests", "tools", "scripts"):
        for path in (repo / folder).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
            compile(tree, str(path), "exec")
            parsed[path.relative_to(repo).as_posix()] = tree
            if "backend/app/routers" not in path.as_posix():
                continue
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for deco in node.decorator_list:
                    if (
                        isinstance(deco, ast.Call)
                        and isinstance(deco.func, ast.Attribute)
                        and deco.func.attr in {"get", "post", "put", "patch", "delete"}
                        and deco.args
                        and isinstance(deco.args[0], ast.Constant)
                    ):
                        declared.add((deco.func.attr.upper(), normalize(deco.args[0].value)))

    # Execute only these two inspected, pure helpers from the reviewed source.
    functions = [
        n
        for n in parsed["backend/app/security/card_signatures.py"].body
        if isinstance(n, ast.FunctionDef)
        and n.name in {"canonical_bytes", "signed_counter_message"}
    ]
    namespace = {"json": json, "Any": Any}
    exec(
        compile(ast.Module(body=functions, type_ignores=[]), "reviewed-pure-helpers", "exec"),
        namespace,
    )
    canonical = namespace["canonical_bytes"]
    web_message = namespace["signed_counter_message"]

    fields = {name: str(uuid4()) for name, kind, _ in protocol.DECISION_FIELDS if kind == "uuid"}
    fields.update(
        nonce="11" * 32,
        revision=1,
        package_name="com.example.contractcheck",
        version_name="1.0",
        version_code=1,
        apk_sha256="22" * 32,
        apk_size=100,
        apk_certificate_sha256="33" * 32,
        key_version=1,
        issued_at=1900000000,
        expires_at=1900000300,
    )
    raw = card_v3.descriptor(
        protocol.encode_descriptor(fields), str(uuid4()), b"p" * 32, b"c" * 32, 1
    )
    assert card_v3.decode_descriptor(raw)["schema_version"] == 2
    web_descriptor = {
        "domain": "releasepass.decision.v1",
        "action": "RELEASE",
        "challenge_id": fields["challenge_id"],
        "request_id": fields["request_id"],
        "card_id": fields["card_id"],
        "revision": 1,
    }
    rejected_json = False
    try:
        card_v3.decode_descriptor(canonical(web_descriptor))
    except ValueError:
        rejected_json = True
    assert rejected_json
    # Even translating the JSON fields cannot translate an existing signature.
    signed_by_card = protocol.signing_input(raw, 7, 2, 1)
    expected_by_web = web_message(hashlib.sha256(canonical(web_descriptor)).digest(), "7")
    key = ec.generate_private_key(ec.SECP256R1())
    signature = key.sign(signed_by_card, ec.ECDSA(hashes.SHA256()))
    key.public_key().verify(signature, signed_by_card, ec.ECDSA(hashes.SHA256()))
    rejected_signature = False
    try:
        key.public_key().verify(signature, expected_by_web, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        rejected_signature = True
    assert rejected_signature

    needed = [
        ("POST", "/cards/{card_id}/auth-challenges"),
        ("POST", "/card-auth-challenges/{challenge_id}/complete"),
        ("GET", "/cards/{card_id}/access"),
        ("POST", "/cards/{card_id}/operation-grants"),
        ("POST", "/cards/{card_id}/pin-state-challenges"),
        ("POST", "/cards/{card_id}/key-rotations"),
        ("POST", "/quota-grants/{grant_id}/claim-challenges"),
        ("POST", "/cards/{card_id}/quota-receipts"),
        ("POST", "/signing-challenges/{challenge_id}/card-ticket"),
        ("GET", "/runner/jobs/{job_id}"),
    ]
    report = {
        "scope": "Static source/OpenAPI and isolated ECC contract checks; not HTTP/DB/native E2E",
        "python_files_parsed": len(parsed),
        "router_operations_missing_from_export": sorted(f"{m} {p}" for m, p in declared - web_ops),
        "critical_current_operations_missing": [
            f"{m} {p}" for m, p in needed if (m, normalize(p)) not in web_ops
        ],
        "login_response_current": properties(current, "/auth/login", response=True),
        "login_response_reviewed": properties(web, "/auth/login", response=True),
        "enrollment_response_reviewed": properties(web, "/cards/enrollments", response=True),
        "complete_request_reviewed": properties(web, "/signing-challenges/{challenge_id}/complete"),
        "json_descriptor_rejected_by_v3_decoder": rejected_json,
        "v3_signature_rejected_for_reviewed_signing_message": rejected_signature,
        "v3_control_signature_verified": True,
        "signing_message_bytes": {"v3": len(signed_by_card), "reviewed": len(expected_by_web)},
        "photo_limit_bytes": {"card_v3": 32000, "reviewed_backend": 32 * 1024},
        "compatible_without_integration_changes": False,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
