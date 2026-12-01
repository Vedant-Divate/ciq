"""Health and readiness endpoint behavior (Phase 0)."""

from fastapi.testclient import TestClient

from ciq.api.app import create_app


def test_health_is_liveness_only() -> None:
    client = TestClient(create_app())

    response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "app", "version"}
    assert body["status"] == "ok"


def test_ready_reports_component_states() -> None:
    client = TestClient(create_app(database_check=lambda: True, queue_check=lambda: True))

    response = client.get("/api/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok", "queue": "ok"}


def test_ready_returns_503_without_leaking_driver_details() -> None:
    def broken() -> bool:
        raise RuntimeError("password=super-secret host=db.internal")

    client = TestClient(create_app(database_check=broken, queue_check=lambda: False))

    response = client.get("/api/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "database": "unavailable",
        "queue": "unavailable",
    }
    assert "super-secret" not in response.text
