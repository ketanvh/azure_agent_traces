from app.db import connect
from app.settings import Settings, load_app_insights_config, load_settings, save_settings, validate_settings


def test_settings_page_exposes_agent_detection_controls():
    from fastapi.testclient import TestClient
    from app.main import app

    response = TestClient(app).get("/settings")
    assert response.status_code == 200
    assert 'id="detect"' in response.text
    assert 'id="detected_agents"' in response.text
    assert 'id="detect_status"' in response.text


def test_validate_settings() -> None:
    errors = validate_settings("", 91)
    assert set(errors) == {"agent_name", "lookback_days"}


def test_settings_persist(tmp_path) -> None:
    connection = connect(tmp_path / "settings.db")
    connection.execute(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )

    save_settings(connection, Settings("Agent", 30))
    loaded = load_settings(connection)

    assert loaded.agent_name == "Agent"
    assert loaded.lookback_days == 30
    app_insights = load_app_insights_config()
    assert app_insights.app_id == "08d130dd-42a1-4a42-87cf-47cd8dd36744"
    connection.close()
