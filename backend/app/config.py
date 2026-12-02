from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
LOCAL_DB = "postgresql+psycopg://releasepass:releasepass_local@127.0.0.1:5432"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_ignore_empty=True)

    database_url: str = f"{LOCAL_DB}/releasepass"
    test_database_url: str = f"{LOCAL_DB}/releasepass_test"
    app_env: Literal["dev", "lab", "test", "prod"] = "dev"
    audit_key: SecretStr | None = None
    audit_key_file: Path | None = None
    token_ttl_seconds: int = Field(default=28800, gt=0)
    approval_ttl_seconds: int = Field(default=86400, gt=0)
    apk_storage_dir: Path = Path("storage/apk")
    dev_seed_password: SecretStr | None = None
    deployment_timeout_seconds: int = Field(default=900, gt=0)
    max_apk_bytes: int = Field(default=104857600, gt=0)
    oracle_enabled: bool = False
    oracle_authority_key_file: Path | None = None

    @field_validator("apk_storage_dir")
    @classmethod
    def absolute_storage_dir(cls, path: Path) -> Path:
        return BACKEND_DIR / path

    @field_validator("audit_key")
    @classmethod
    def validate_audit_key(cls, key: SecretStr | None) -> SecretStr | None:
        if key is not None:
            value = key.get_secret_value()
            if len(value) != 64 or any(c not in "0123456789abcdefABCDEF" for c in value):
                raise ValueError("AUDIT_KEY must be a 32-byte hex key")
        return key

    @cached_property
    def audit_key_bytes(self) -> bytes:
        if self.audit_key_file is not None and self.audit_key is None:
            from app.security.local_secrets import load_local_secret

            key = load_local_secret(self.audit_key_file)
            if len(key) != 32:
                raise RuntimeError("Invalid protected database key")
            return key
        if self.audit_key is None:
            raise RuntimeError("AUDIT_KEY is required for encrypted persistence")
        return bytes.fromhex(self.audit_key.get_secret_value())
