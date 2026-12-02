import hashlib

import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.main import create_app
from app.models.accounts import User
from app.models.cards import Profile
from app.services.accounts import verify_password


def test_original_password_login_upgrades_without_reset(database):
    settings, engine = database
    salt = bytes(range(16))
    derived = hashlib.scrypt(b"original-password", salt=salt, n=16384, r=8, p=1, dklen=32)
    encoded = salt.hex() + ":" + derived.hex()
    assert verify_password(encoded, "original-password")
    assert not verify_password(encoded, "incorrect")
    with Session(engine) as db, db.begin():
        user = User(username="original", password_hash=encoded, is_admin=True)
        db.add(user)
        db.flush()
        identity = user.id
    with TestClient(create_app(settings)) as client:
        wrong = client.post("/auth/login", json={"username": "original", "password": "incorrect"})
        assert wrong.status_code == 401
        result = client.post(
            "/auth/login", json={"username": "original", "password": "original-password"}
        )
        assert result.status_code == 200
    with Session(engine) as db:
        user = db.get_one(User, identity)
        assert user.password_hash.startswith("$argon2")
        assert verify_password(user.password_hash, "original-password")


def test_profile_encrypted_in_database_and_tampering_rejected(database):
    _, engine = database
    with Session(engine) as db, db.begin():
        user = User(username="private", password_hash="unused")
        db.add(user)
        db.flush()
        identity = user.id
        db.add(
            Profile(
                user_id=identity,
                employee_code="CT070159",
                display_name="Pham Khac Tu",
                email="private@example.test",
                department="Release",
                job_title="Approver",
            )
        )
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT display_name,email FROM profiles WHERE user_id=:id"), {"id": identity}
        ).one()
        assert row.display_name.startswith("rpf1:")
        assert "Pham" not in row.display_name and "private@example.test" not in row.email
    with Session(engine) as db:
        assert db.get_one(Profile, identity).display_name == "Pham Khac Tu"
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE profiles SET display_name=email WHERE user_id=:id"), {"id": identity}
        )
    with Session(engine) as db, pytest.raises(InvalidTag):
        db.get_one(Profile, identity)
