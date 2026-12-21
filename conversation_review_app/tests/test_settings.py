from app.db import connect
from datetime import date, datetime, timedelta, timezone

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
    today = datetime.now(timezone.utc).date()
    valid_start = (today - timedelta(days=60)).isoformat()
    valid_end = (today - timedelta(days=30)).isoformat()
    assert validate_settings("Agent", valid_start, valid_end) == {}
    assert "end_date" in validate_settings("Agent", valid_end, valid_start)
    too_old = (today - timedelta(days=100)).isoformat()
    assert "start_date" in validate_settings("Agent", too_old, today.isoformat())


def test_settings_persist(tmp_path) -> None:
    connection = connect(tmp_path / "settings.db")
    connection.execute(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )

    save_settings(connection, Settings("Agent", "2026-12-01", "2026-12-20"))
    loaded = load_settings(connection)

    assert loaded.agent_name == "Agent"
    assert loaded.start_date == "2026-12-01"
    assert loaded.end_date == "2026-12-20"
    app_insights = load_app_insights_config()
    assert app_insights.app_id == "08d130dd-42a1-4a42-87cf-47cd8dd36744"
    connection.close()


def test_legacy_lookback_settings_convert_to_date_range(tmp_path) -> None:
    connection = connect(tmp_path / "legacy-settings.db")
    connection.execute(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES ('lookback_days', '30', 'now')"
    )

    loaded = load_settings(connection)

    today = datetime.now(timezone.utc).date()
    assert loaded.start_date == (today - timedelta(days=29)).isoformat()
    assert loaded.end_date == today.isoformat()
    connection.close()
