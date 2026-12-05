from fastapi.testclient import TestClient

from app.main import app
from app.routers import health as health_router

client = TestClient(app)


def test_health_check_returns_ok() -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "service" in payload
    assert "environment" in payload


def test_database_health_check_connected(monkeypatch) -> None:
    monkeypatch.setattr(
        health_router,
        "check_db_connection",
        lambda: (True, "Database connection succeeded."),
    )

    response = client.get("/api/v1/health/db")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "connected",
        "detail": "Database connection succeeded.",
    }


def test_database_health_check_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        health_router,
        "check_db_connection",
        lambda: (False, "Database connection failed."),
    )

    response = client.get("/api/v1/health/db")

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "database": "unavailable",
        "detail": "Database connection failed.",
    }


def test_cors_allows_configured_frontend_origin_and_blocks_unknown_origin() -> None:
    allowed_response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert allowed_response.status_code == 200
    assert (
        allowed_response.headers.get("access-control-allow-origin")
        == "http://localhost:5173"
    )

    blocked_response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://untrusted.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in blocked_response.headers
