from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from app.config import BACKEND_DIR, Settings


@pytest.fixture
def database() -> Iterator[tuple[Settings, Engine]]:
    configured = Settings()
    url = make_url(configured.test_database_url)
    if url.database != "releasepass_test" or url.drivername != "postgresql+psycopg":
        pytest.fail("TEST_DATABASE_URL must use psycopg and the releasepass_test database.")
    schema = f"test_{uuid4().hex}"
    admin_engine = create_engine(url, hide_parameters=True)
    test_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
    test_engine = create_engine(test_url, hide_parameters=True)
    test_engine.dialect.releasepass_field_key = bytes.fromhex("a5" * 32)
    try:
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        config = Config(str(BACKEND_DIR / "alembic.ini"))
        with test_engine.connect() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        yield (
            Settings(
                database_url=test_url.render_as_string(hide_password=False),
                app_env="test",
                audit_key="a5" * 32,
            ),
            test_engine,
        )
    finally:
        test_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin_engine.dispose()
