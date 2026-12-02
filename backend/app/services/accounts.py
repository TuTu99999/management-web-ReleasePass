import hashlib
import hmac
import re
from secrets import token_urlsafe
from time import time

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ApiError, ErrorCode
from app.models.accounts import LoginAttempt, LoginSession, User
from app.schemas.accounts import Credentials, LoginResult
from app.security.tokens import auth_invalid, token_hash
from app.services.audit import record_audit

passwords = PasswordHasher()
dummy_hash = passwords.hash(token_urlsafe(32))
LOGIN_WINDOW = 900
LOGIN_LIMIT = 5


def verify_password(encoded: str, password: str) -> bool:
    if re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{64}", encoded):
        salt, expected = encoded.split(":")
        actual = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=32
        )
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    try:
        return bool(passwords.verify(encoded, password))
    except VerificationError:
        return False


def audit(
    db: Session,
    request: Request,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str,
    project_id: str | None = None,
    payload: dict[str, object] | None = None,
) -> None:
    settings: Settings = request.app.state.settings
    record_audit(
        db,
        settings.audit_key_bytes,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        project_id=project_id,
        correlation_id=request.state.correlation_id,
        payload=payload or {},
    )


def login(db: Session, request: Request, body: Credentials) -> LoginResult:
    now = int(time())
    ip = request.client.host if request.client else "unknown"
    key = (body.username, ip)
    db.execute(
        insert(LoginAttempt)
        .values(username=body.username, ip_address=ip, failures=0, window_started_at=now)
        .on_conflict_do_nothing()
    )
    attempt = db.get_one(LoginAttempt, key, with_for_update=True)
    now = int(time())
    if now >= attempt.window_started_at + LOGIN_WINDOW:
        attempt.window_started_at = now
        attempt.failures = 0
    if attempt.failures >= LOGIN_LIMIT:
        raise ApiError(
            429,
            ErrorCode.LOGIN_RATE_LIMITED,
            "Too many login attempts.",
            headers={"Retry-After": str(attempt.window_started_at + LOGIN_WINDOW - now)},
        )
    user = db.scalar(select(User).where(User.username == body.username).with_for_update())
    valid = verify_password(
        user.password_hash if user else dummy_hash, body.password.get_secret_value()
    )
    if user is None or not user.active or not valid:
        attempt.failures += 1
        audit(db, request, "anonymous", "auth.login_failed", "user", user.id if user else "unknown")
        db.commit()
        raise auth_invalid()
    db.delete(attempt)
    if not user.password_hash.startswith("$argon2"):
        user.password_hash = passwords.hash(body.password.get_secret_value())
    settings: Settings = request.app.state.settings
    token = token_urlsafe(32)
    session = LoginSession(
        user_id=user.id,
        token_hash=token_hash(token),
        expires_at=now + settings.token_ttl_seconds,
    )
    db.add(session)
    db.flush()
    audit(db, request, user.id, "auth.login", "session", session.id)
    db.commit()
    return LoginResult(token=token, expires_at=session.expires_at)
