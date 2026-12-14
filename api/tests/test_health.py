from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "saqr-api"}



def test_production_mode_blocks_data_routes_until_authorization_exists(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    with TestClient(app) as client:
        protected = [
            client.get("/api/v1/clients"),
            client.post(
                "/api/v1/batches",
                json={"client_id": "00000000-0000-0000-0000-000000000001"},
            ),
            client.get("/api/v1/batches/00000000-0000-0000-0000-000000000001"),
            client.post("/api/v1/batches/00000000-0000-0000-0000-000000000001/demo"),
            client.get("/api/v1/invoices/00000000-0000-0000-0000-000000000001"),
            client.post("/api/v1/invoices/00000000-0000-0000-0000-000000000001/retry"),
            client.post("/api/v1/invoices/00000000-0000-0000-0000-000000000001/check-records"),
            client.get("/api/v1/invoices/00000000-0000-0000-0000-000000000001/pages/0"),
            client.get("/api/v1/invoices/00000000-0000-0000-0000-000000000001/trace"),
            client.post("/api/v1/findings/00000000-0000-0000-0000-000000000001/accept"),
            client.get("/api/v1/batches/00000000-0000-0000-0000-000000000001/export.csv"),
            client.get("/api/v1/batches/00000000-0000-0000-0000-000000000001/report"),
            client.post("/api/v1/batches/00000000-0000-0000-0000-000000000001/report/generate"),
            client.post("/api/v1/reports/00000000-0000-0000-0000-000000000001/events"),
            client.post("/api/v1/scan-preview"),
        ]
        health = client.get("/api/v1/health")
        llm_health = client.get("/api/v1/health/llm")

    assert all(response.status_code == 503 for response in protected)
    for denied in protected:
        assert denied.json()["error"]["code"] == "AUTHORIZATION_NOT_CONFIGURED"
        assert denied.json()["error"]["request_id"]
        assert denied.headers["x-request-id"] == denied.json()["error"]["request_id"]
    assert health.status_code == 200
    assert llm_health.status_code == 200

 
def test_production_cors_preflight_is_handled_before_authorization_guard(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    with TestClient(app) as client:
        response = client.options(
            "/api/v1/clients",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "GET" in response.headers["access-control-allow-methods"]


def test_production_authorization_guard_503_keeps_cors_headers(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/clients",
            headers={"Origin": "http://localhost:3000"},
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AUTHORIZATION_NOT_CONFIGURED"
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["x-request-id"] == response.json()["error"]["request_id"]
