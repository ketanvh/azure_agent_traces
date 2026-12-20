from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_health_has_security_headers():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"


def test_foreign_origin_is_rejected():
    response = client.put(
        "/conversations/conv/dataset-override",
        headers={"Origin": "https://example.com", "Content-Type": "application/json", "Host": "127.0.0.1"},
        json={"payload": '{"messages":[{"role":"user","content":"Q"},{"role":"assistant","content":"A"}]}'},
    )
    assert response.status_code == 403


def test_json_mutation_requires_json_content_type():
    response = client.put(
        "/conversations/conv/dataset-override",
        headers={"Origin": "http://testserver", "Content-Type": "text/plain", "Host": "testserver"},
        content='{"messages":[]}',
    )
    assert response.status_code == 415


def test_telemetry_page_is_not_stored():
    response = client.get("/conversations")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
