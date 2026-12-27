"""Shared pytest fixtures for the CIQ test suite.

The integration fixtures bind every Unit of Work opened by an application
service to a savepoint inside one outer transaction. Services that create
their own sessions (``unit_of_work()``) therefore stay isolated: the outer
transaction is rolled back after each test.
"""

from __future__ import annotations

import faulthandler
import ipaddress
import os
import re
from urllib.parse import urlsplit

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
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
DEFAULT_TEST_REDIS_URL = "redis://127.0.0.1:6379/15"
_TEST_DATABASE_NAME_PATTERN = re.compile(r"ciq_test(?:_[a-z0-9]+)*\Z")
_APPROVED_TEST_REDIS_HOSTS = frozenset({"localhost", "redis", "redis-test", "ciq-redis-test"})

GITHUB_APP_ID = 6009287
GITHUB_CLIENT_ID = "test-client-id"
GITHUB_CLIENT_SECRET = "test-client-secret"


@pytest.fixture(scope="session", autouse=True)
def _faulthandler_timeout():
    """Dump traceback of all threads if the test session hangs for 120s.

    This helps diagnose pytest exit hangs caused by leaked threads
    (e.g., RQ worker heartbeat/pubsub threads, scheduler subprocesses).
    """
    timer = faulthandler.dump_traceback_later(120)
    try:
        yield
    finally:
        timer.cancel()


def _assert_test_database_url(url: str | URL) -> str:
    """Validate and return a database name using the ``ciq_test[_suffix]`` convention."""
    try:
        parsed_url = make_url(url)
    except (ArgumentError, TypeError, ValueError):
        raise ValueError("CIQ_TEST_DATABASE_URL is not a valid PostgreSQL URL.") from None

    database_name = parsed_url.database
    if (
        parsed_url.get_backend_name() != "postgresql"
        or parsed_url.query
        or database_name is None
        or _TEST_DATABASE_NAME_PATTERN.fullmatch(database_name) is None
    ):
        raise ValueError(
            "CIQ_TEST_DATABASE_URL must target a PostgreSQL database named "
            "ciq_test or ciq_test_<lowercase_suffix>, without URL query parameters."
        )
    return database_name


def _ensure_test_database() -> None:
    """Create the configured test database if it does not exist yet."""

    database_name = _assert_test_database_url(TEST_DATABASE_URL)
    admin_engine = create_engine(ADMIN_DATABASE_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            result = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :database_name"),
                {"database_name": database_name},
            )
            if result.scalar() is None:
                quoted_name = admin_engine.dialect.identifier_preparer.quote(database_name)
                conn.exec_driver_sql(f"CREATE DATABASE {quoted_name}")
    finally:
        admin_engine.dispose()


def _assert_test_redis_url(url: str) -> None:
    """Validate a non-zero test DB and require a local or explicitly opted-in host."""
    try:
        parsed_url = urlsplit(url)
        hostname = parsed_url.hostname
    except (AttributeError, ValueError):
        raise ValueError("CIQ_TEST_REDIS_URL is not a valid Redis URL.") from None

    database_path = parsed_url.path
    if (
        parsed_url.scheme not in {"redis", "rediss"}
        or not hostname
        or parsed_url.query
        or parsed_url.fragment
        or re.fullmatch(r"/[0-9]+", database_path) is None
        or not any(digit != "0" for digit in database_path[1:])
    ):
        raise ValueError(
            "CIQ_TEST_REDIS_URL must use Redis, specify a numeric, non-zero database index, "
            "and omit query/fragment overrides."
        )

    normalized_host = hostname.lower()
    try:
        is_loopback = ipaddress.ip_address(normalized_host).is_loopback
    except ValueError:
        is_loopback = normalized_host in _APPROVED_TEST_REDIS_HOSTS

    if not is_loopback and os.environ.get("CIQ_ALLOW_REMOTE_TEST_REDIS") != "1":
        raise ValueError(
            "CIQ_TEST_REDIS_URL must target an approved local/test host. "
            "Set CIQ_ALLOW_REMOTE_TEST_REDIS=1 to explicitly allow a remote test Redis host."
        )


def get_test_redis_url() -> str:
    """Return and validate the shared Redis URL used by integration tests."""
    url = os.environ.get("CIQ_TEST_REDIS_URL", DEFAULT_TEST_REDIS_URL)
    _assert_test_redis_url(url)
    return url


def create_test_redis_client(url: str | None = None, **kwargs) -> Redis:
    """Create a Redis client only after validating its test database and host."""
    validated_url = get_test_redis_url() if url is None else url
    _assert_test_redis_url(validated_url)
    return Redis.from_url(validated_url, **kwargs)


@pytest.fixture(scope="session")
def ciq_test_engine():
    _ensure_test_database()
    engine = create_engine(TEST_DATABASE_URL)
    try:
        _assert_test_database_url(engine.url)
        Base.metadata.create_all(engine)
        yield engine
    finally:
        try:
            _assert_test_database_url(engine.url)
            Base.metadata.drop_all(engine)
        finally:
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
