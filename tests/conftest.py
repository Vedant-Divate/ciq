"""Shared pytest fixtures for the CIQ test suite.

The integration fixtures bind every Unit of Work opened by an application
service to a savepoint inside one outer transaction. Services that create
their own sessions (``unit_of_work()``) therefore stay isolated: the outer
transaction is rolled back after each test.
"""

from __future__ import annotations

import os

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import ciq.persistence.uow as uow_module
from ciq.integrations.github.client import GitHubClient
from ciq.persistence.models import Base

ADMIN_DATABASE_URL = os.environ.get(
    "CIQ_TEST_ADMIN_DATABASE_URL",
    "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
)
TEST_DATABASE_URL = os.environ.get(
    "CIQ_TEST_DATABASE_URL",
    "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq_test",
)

GITHUB_APP_ID = 6009287
GITHUB_CLIENT_ID = "test-client-id"
GITHUB_CLIENT_SECRET = "test-client-secret"


def _assert_test_database_url(url: str) -> None:
    """Refuse to run destructive schema operations against a non-test database.

    The test database URL must explicitly name a test database (ciq_test or a
    database whose name contains "test"). This prevents accidentally dropping
    tables in a production or development database if CIQ_TEST_DATABASE_URL is
    misconfigured.
    """

    lower = url.lower()
    if "ciq_test" not in lower and "test" not in lower:
        raise ValueError(
            f"CIQ_TEST_DATABASE_URL ({url!r}) does not reference a test "
            "database. Set it to a ciq_test or similarly named test database "
            "before running integration tests."
        )


def _ensure_test_database() -> None:
    """Create the ciq_test database if it does not exist yet."""

    _assert_test_database_url(TEST_DATABASE_URL)
    admin_engine = create_engine(ADMIN_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        result = conn.execute(text("SELECT 1 FROM pg_database WHERE datname='ciq_test'"))
        if result.scalar() is None:
            conn.execute(text("CREATE DATABASE ciq_test"))
    admin_engine.dispose()


@pytest.fixture(scope="session")
def ciq_test_engine():
    _ensure_test_database()
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def ciq_session_factory(ciq_test_engine, monkeypatch):
    """Patch ``unit_of_work()`` onto a savepoint-isolated session factory.

    Every write performed by an application service is then rolled back
    with the outer transaction at the end of the test.
    """

    connection = ciq_test_engine.connect()
    transaction = connection.begin()
    maker = sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    monkeypatch.setattr(uow_module, "get_session_factory", lambda: maker)
    yield maker
    transaction.rollback()
    connection.close()


@pytest.fixture
def session(ciq_session_factory) -> Session:
    """A session bound to the same savepoint-isolated connection."""

    return ciq_session_factory()


@pytest.fixture(scope="session")
def github_private_key_pem() -> bytes:
    """An ephemeral RSA key used to sign fake App JWTs in tests."""

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def build_github_client(handler, private_key_pem: bytes, **kwargs) -> GitHubClient:
    """Build a GitHub client whose HTTP calls are served by ``handler``."""

    transport = httpx.MockTransport(handler)
    return GitHubClient(
        app_id=kwargs.pop("app_id", GITHUB_APP_ID),
        private_key_pem=private_key_pem,
        client_id=kwargs.pop("client_id", GITHUB_CLIENT_ID),
        client_secret=kwargs.pop("client_secret", GITHUB_CLIENT_SECRET),
        api_transport=transport,
        oauth_transport=transport,
        **kwargs,
    )


@pytest.fixture
def github_client_factory(github_private_key_pem):
    """Return a factory building a GitHub client with a mocked transport."""

    def factory(handler, **kwargs) -> GitHubClient:
        return build_github_client(handler, github_private_key_pem, **kwargs)

    return factory
