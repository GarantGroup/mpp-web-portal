"""
Global pytest fixtures configuring test database and client for all test modules.
"""

import os
import pytest

# Isolate the whole app (including the startup `init_db` hook, which uses the module-level engine)
# on a throwaway SQLite database. Must run before backend.app modules are imported so a `.env` with
# MSSQL_HOST / a production DATABASE_URL can never be reached by the test suite.
APP_ENGINE_DB_FILE = "./test_app_engine.db"
os.environ["MSSQL_HOST"] = ""
os.environ["DATABASE_URL"] = f"sqlite:///{APP_ENGINE_DB_FILE}"

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.core.config import settings
from backend.app.db.init_db import init_db
from backend.app.db.session import Base, get_db
from backend.app.main import app

TEST_DB_FILE = "./test_mpp.db"
TEST_DATABASE_URL = f"sqlite:///{TEST_DB_FILE}"

test_engine = create_engine(TEST_DATABASE_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="session", autouse=True)
def setup_global_test_db():
    # Safety guard: tests must never run against a non-SQLite (e.g. production MSSQL/PostgreSQL) engine
    from backend.app.db.session import engine as app_engine

    assert app_engine.dialect.name == "sqlite", (
        f"Refusing to run tests against '{app_engine.dialect.name}' database; "
        "tests must use the throwaway SQLite engine configured in tests/conftest.py"
    )

    # Default to AUTH_ENABLED=False for legacy test modules; dedicated auth tests override this with monkeypatch
    settings.AUTH_ENABLED = False

    # Remove existing test db file if present
    if os.path.exists(TEST_DB_FILE):
        try:
            os.remove(TEST_DB_FILE)
        except Exception:
            pass

    # Create tables and seed
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()
    init_db(db)
    db.close()

    yield

    # Teardown
    Base.metadata.drop_all(bind=test_engine)
    if os.path.exists(TEST_DB_FILE):
        try:
            os.remove(TEST_DB_FILE)
        except Exception:
            pass

    from backend.app.db.session import engine as app_engine

    app_engine.dispose()
    if os.path.exists(APP_ENGINE_DB_FILE):
        try:
            os.remove(APP_ENGINE_DB_FILE)
        except Exception:
            pass


@pytest.fixture
def db_session():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def client(db_session):
    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
