from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_conversations_export_preview_uses_monaco(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent-Fabric-IQ", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes.ApplicationInsightsClient, "query", lambda self, app_id, kql, tenant_id="", timespan_hours=24: [])
    routes.clear_conversation_list_cache()
    response = client.get("/conversations")
    assert response.status_code == 200
    assert 'data-code-view data-code-source="#conversation-export-json-source"' in response.text
    assert 'id="conversation-export-json-source"' in response.text


def test_conversation_dataset_template_has_hidden_edited_json() -> None:
    template = open("app/web/templates/dataset.html", encoding="utf-8").read()
    assert "Original from App Insights" in template
    assert "Eval JSON" in template
    assert 'id="edited-json-section" hidden' in template
    assert "data-save-golden" not in template
    assert "data-reset-golden" not in template
    assert "data-editable-code-view" not in template
    assert 'Generated from App Insights' in template

def test_conversations_table_is_resizable_and_sortable(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent-Fabric-IQ", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes.ApplicationInsightsClient, "query", lambda self, app_id, kql, tenant_id="", timespan_hours=24: [
        {"ConversationId": "conv-1", "FirstSeen": "2026-12-19T17:31:45Z", "LastSeen": "2026-12-19T18:31:45Z", "Traces": 2, "Turns": 3, "FailedSpans": 0}
    ])
    routes.clear_conversation_list_cache()

    response = client.get("/conversations")
    assert response.status_code == 200
    assert 'table data-sortable' in response.text
    assert 'data-time="2026-12-19T17:31:45Z"' in response.text


def test_conversation_notes_preview_and_tooltip(monkeypatch, tmp_path) -> None:
    from app.db import connect
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    db = tmp_path / "notes.db"

    def open_test_database():
        connection = connect(db)
        routes.run_migrations(connection)
        return connection

    monkeypatch.setattr(routes, "open_database", open_test_database)
    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent-Fabric-IQ", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))

    connection = open_test_database()
    connection.execute(
        "INSERT INTO conversation_notes (app_id, agent_name, conversation_id, notes, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
        ("app", "Agent-Fabric-IQ", "conv-1", "Full note text with additional context for hover."),
    )
    connection.commit()
    connection.close()

    monkeypatch.setattr(routes.ApplicationInsightsClient, "query", lambda self, app_id, kql, tenant_id="", timespan_hours=24: [
        {"ConversationId": "conv-1", "FirstSeen": "2026-12-19T17:31:45Z", "LastSeen": "2026-12-19T18:31:45Z", "Traces": 2, "Turns": 3, "FailedSpans": 0}
    ])
    routes.clear_conversation_list_cache()

    response = client.get("/conversations")
    assert response.status_code == 200
    assert 'class="note-preview"' in response.text
    assert 'class="note-tooltip"' in response.text
    assert "Full note text with additional context for hover." in response.text
