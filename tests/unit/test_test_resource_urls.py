from __future__ import annotations

import pytest

import conftest
from conftest import _assert_test_database_url, _assert_test_redis_url


@pytest.mark.parametrize(
    ("url", "expected_name"),
    [
        ("postgresql+psycopg://ciq:secret@localhost:55432/ciq_test", "ciq_test"),
        (
            "postgresql+psycopg://ciq:secret@localhost:55432/ciq_test_phase3_smoke",
            "ciq_test_phase3_smoke",
        ),
    ],
)
def test_accepts_supported_test_database_names(url: str, expected_name: str) -> None:
    assert _assert_test_database_url(url) == expected_name


def test_ensure_test_database_creates_the_validated_custom_name(monkeypatch) -> None:
    statements: list[str] = []
    parameters: list[dict[str, str]] = []

    class FakeResult:
        def scalar(self) -> None:
            return None

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def execute(self, _statement, bound_parameters: dict[str, str]) -> FakeResult:
            parameters.append(bound_parameters)
            return FakeResult()

        def exec_driver_sql(self, statement: str) -> None:
            statements.append(statement)

    class FakeIdentifierPreparer:
        @staticmethod
        def quote(name: str) -> str:
            return f'"{name}"'

    class FakeDialect:
        identifier_preparer = FakeIdentifierPreparer()

    class FakeEngine:
        dialect = FakeDialect()

        def connect(self) -> FakeConnection:
            return FakeConnection()

        def dispose(self) -> None:
            return None

    monkeypatch.setattr(
        conftest,
        "TEST_DATABASE_URL",
        "postgresql+psycopg://ciq:secret@localhost:55432/ciq_test_custom",
    )
    monkeypatch.setattr(conftest, "create_engine", lambda *_args, **_kwargs: FakeEngine())

    conftest._ensure_test_database()

    assert parameters == [{"database_name": "ciq_test_custom"}]
    assert statements == ['CREATE DATABASE "ciq_test_custom"']


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://test_user:secret@localhost:55432/ciq",
        "postgresql+psycopg://ciq:secret@test.production.example:55432/ciq",
        "postgresql+psycopg://ciq:test-secret@localhost:55432/ciq",
    ],
)
def test_rejects_production_database_even_when_other_url_fields_contain_test(
    url: str,
) -> None:
    with pytest.raises(ValueError) as error:
        _assert_test_database_url(url)

    assert "secret" not in str(error.value)
    assert url not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://ciq:secret@localhost:55432/ciq",
        "postgresql+psycopg://ciq:secret@localhost:55432/",
        "postgresql+psycopg://ciq:secret@localhost:55432",
        "postgresql+psycopg://ciq:secret@localhost:55432/CIQ_TEST",
        "postgresql+psycopg://ciq:secret@localhost:55432/ciq_phase3_prod",
        "postgresql+psycopg://ciq:secret@localhost:55432/ciq_test?dbname=ciq",
    ],
)
def test_rejects_invalid_or_missing_database_name(url: str) -> None:
    with pytest.raises(ValueError) as error:
        _assert_test_database_url(url)

    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "redis://localhost:6379/abc",
        "redis://localhost:6379/-1",
        "redis://localhost:6379/1.5",
        "redis://localhost:6379/",
        "redis://localhost:6379/15?db=0",
    ],
)
def test_rejects_non_numeric_or_missing_redis_database_index(url: str) -> None:
    with pytest.raises(ValueError, match="numeric, non-zero"):
        _assert_test_redis_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "redis://localhost:6379/0",
        "redis://localhost:6379/000",
    ],
)
def test_rejects_redis_database_zero(url: str) -> None:
    with pytest.raises(ValueError, match="numeric, non-zero"):
        _assert_test_redis_url(url)


@pytest.mark.parametrize(
    "host",
    ["localhost", "127.0.0.1", "[::1]", "redis", "redis-test", "ciq-redis-test"],
)
def test_accepts_approved_local_and_test_redis_hosts(host: str, monkeypatch) -> None:
    monkeypatch.delenv("CIQ_ALLOW_REMOTE_TEST_REDIS", raising=False)

    _assert_test_redis_url(f"redis://{host}:6379/15")


def test_rejects_unapproved_remote_redis_host_without_opt_in(monkeypatch) -> None:
    monkeypatch.delenv("CIQ_ALLOW_REMOTE_TEST_REDIS", raising=False)

    with pytest.raises(ValueError, match="approved local/test host"):
        _assert_test_redis_url("redis://redis.example.com:6379/15")


def test_allows_remote_test_redis_only_with_explicit_opt_in(monkeypatch) -> None:
    monkeypatch.setenv("CIQ_ALLOW_REMOTE_TEST_REDIS", "1")

    _assert_test_redis_url("rediss://redis.example.com:6379/15")
