from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.config import Settings
from app.errors import ApiError
from app.services.oracle_crypto import seal, sign_ticket, unseal, verify


def test_authority_is_explicit_and_card_signature_cannot_change_message(tmp_path: Path) -> None:
    settings = Settings(audit_key="a5" * 32, oracle_enabled=False)
    with pytest.raises(ApiError):
        sign_ticket(settings, b"not enabled")
    key = ec.generate_private_key(ec.SECP256R1())
    key_file = tmp_path / "authority.pem"
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    configured = Settings(
        audit_key="a5" * 32, oracle_enabled=True, oracle_authority_key_file=key_file
    )
    envelope = sign_ticket(configured, b"ticket-v3")
    point = (
        key.public_key()
        .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        .hex()
    )
    verify(point, envelope["signature_hex"], b"ticket-v3")
    with pytest.raises(ApiError):
        verify(point, envelope["signature_hex"], b"different-ticket")
    # A card signs the complete V3 message, not its replacement JSON/hash.
    signature = key.sign(b"RP/DECISION-QUOTA/v3\0payload", ec.ECDSA(hashes.SHA256()))
    with pytest.raises(ApiError):
        verify(point, signature.hex(), b"payload")


def test_oracle_payload_encryption_is_bound_to_record() -> None:
    settings = Settings(audit_key="a5" * 32)
    ciphertext = seal(settings, "challenge", "a", {"ticket_hex": "sensitive-ticket"})
    assert b"sensitive-ticket" not in ciphertext
    assert unseal(settings, "challenge", "a", ciphertext) == {"ticket_hex": "sensitive-ticket"}
    from cryptography.exceptions import InvalidTag

    with pytest.raises(InvalidTag):
        unseal(settings, "challenge", "b", ciphertext)
