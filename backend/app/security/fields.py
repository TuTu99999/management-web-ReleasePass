"""Transparent authenticated encryption for fields that are never searched."""

from base64 import b64decode, b64encode
from typing import Any

from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.security.crypto import decrypt, encrypt

PREFIX = "rpf1:"


class EncryptedText(TypeDecorator[str]):
    impl = Text
    cache_ok = True

    def __init__(self, context: str):
        super().__init__()
        self.context = context

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return (
            PREFIX
            + b64encode(
                encrypt(dialect.releasepass_field_key, value.encode(), self.context.encode())
            ).decode()
        )

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        if not value.startswith(PREFIX):
            raise ValueError("Unencrypted protected database field")
        return decrypt(
            dialect.releasepass_field_key,
            b64decode(value[len(PREFIX) :], validate=True),
            self.context.encode(),
        ).decode()
