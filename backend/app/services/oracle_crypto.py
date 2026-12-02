"""Pinned authority and encrypted storage for the Oracle V3 adapter.

The authority key is supplied explicitly. It is never a card private key and is
never generated implicitly from the DB encryption key.
"""

import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.config import Settings
from app.errors import ApiError, ErrorCode
from app.security.crypto import decrypt, encrypt


def authority(settings: Settings) -> ec.EllipticCurvePrivateKey:
    if not settings.oracle_enabled or settings.oracle_authority_key_file is None:
        raise ApiError(503, ErrorCode.BACKEND_UNAVAILABLE, "Oracle integration is not configured.")
    try:
        key = serialization.load_pem_private_key(
            settings.oracle_authority_key_file.read_bytes(), password=None
        )
    except (OSError, ValueError, TypeError) as exc:
        raise ApiError(503, ErrorCode.BACKEND_UNAVAILABLE, "Oracle authority unavailable.") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ApiError(503, ErrorCode.BACKEND_UNAVAILABLE, "Oracle authority must use P-256.")
    return key


def sign_ticket(settings: Settings, ticket: bytes) -> dict[str, str]:
    signature = authority(settings).sign(ticket, ec.ECDSA(hashes.SHA256()))
    return {"ticket_hex": ticket.hex(), "signature_hex": signature.hex()}


def verify(public_key_hex: str, signature_hex: str, message: bytes) -> None:
    try:
        key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), bytes.fromhex(public_key_hex)
        )
        key.verify(bytes.fromhex(signature_hex), message, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError) as exc:
        raise ApiError(409, ErrorCode.INVALID_STATE, "Oracle card proof is invalid.") from exc


def seal(settings: Settings, kind: str, identity: str, value: dict[str, Any]) -> bytes:
    return encrypt(
        settings.audit_key_bytes,
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
        f"releasepass.oracle.v3:{kind}:{identity}".encode(),
    )


def unseal(settings: Settings, kind: str, identity: str, value: bytes) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        decrypt(
            settings.audit_key_bytes,
            value,
            f"releasepass.oracle.v3:{kind}:{identity}".encode(),
        )
    )
    return data
