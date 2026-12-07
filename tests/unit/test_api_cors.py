"""CORS behavior for the browser frontend calling the API with cookies."""

from fastapi.testclient import TestClient

from ciq.api.app import create_app

ALLOWED = "http://localhost:3000"
DISALLOWED = "http://evil.example"


def test_allowed_origin_receives_credentials_header() -> None:
    client = TestClient(create_app())

    response = client.get("/api/permissions", headers={"Origin": ALLOWED})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED
    assert response.headers["access-control-allow-credentials"] == "true"


def test_preflight_allows_patch_with_json_body() -> None:
    client = TestClient(create_app())

    response = client.options(
        "/api/workspaces/ws-1/repositories/repo-1",
        headers={
            "Origin": ALLOWED,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code in {200, 204}
    assert response.headers["access-control-allow-origin"] == ALLOWED
    assert "PATCH" in response.headers["access-control-allow-methods"]
    assert response.headers["access-control-allow-credentials"] == "true"


def test_unknown_origin_is_not_allowed() -> None:
    client = TestClient(create_app())

    response = client.get("/api/permissions", headers={"Origin": DISALLOWED})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
