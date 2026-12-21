from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_root_redirects_to_settings_when_unconfigured(monkeypatch) -> None:
    from app.settings import Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings())
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/settings"


def test_conversation_list_cache_and_manual_refresh(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    routes.clear_conversation_list_cache()

    calls = []
    def query(self, app_id, kql, tenant_id="", timespan_hours=24):
        calls.append(kql)
        return [{"ConversationId": "conv-1", "FirstSeen": "2026-12-19T17:31:45Z", "LastSeen": "2026-12-19T18:31:45Z", "Traces": 1, "Turns": 1, "FailedSpans": 0}]

    monkeypatch.setattr(routes.ApplicationInsightsClient, "query", query)
    first = client.get("/conversations")
    second = client.get("/conversations")
    refreshed = client.get("/conversations?refresh=1")

    assert first.status_code == second.status_code == refreshed.status_code == 200
    assert len(calls) == 2
    assert "Refresh" in first.text


def test_settings_page_renders() -> None:
    response = client.get("/settings")
    assert response.status_code == 200
    assert "Agent name" in response.text
    assert "Lookback days" in response.text
    assert "Application Insights App ID" not in response.text


def test_trace_renders_sql_content_and_unmatched_safely(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [{"TraceId": "t", "Started": "2026-01-01T00:00:00Z"}],
        "spans": [{"operation_Id": "t", "id": "s", "name": "<script>alert(1)</script>",
                   "timestamp": "2026-01-01T00:00:00Z", "duration": 4,
                   "customDimensions": {"fabric.data_agent.tool.generated_query": "SELECT 1"}}],
        "content": [{"TraceId": "t", "SpanId": "s", "InputMessages": "<script>bad</script>"},
                    {"TraceId": "t", "SpanId": "missing", "OutputMessages": "orphan"}],
        "truncated": True,
    })
    response = client.get("/conversations/conv/trace")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert 'class="span-details" open' not in response.text
    assert 'data-time="2026-01-01T00:00:00Z"' in response.text
    assert "Notes" in response.text and "Conversation notes" in response.text
    assert "Fabric-generated SQL" in response.text and "SELECT 1" in response.text
    assert "Telemetry was truncated" in response.text and "Unmatched content (1)" in response.text
    assert "&lt;script&gt;bad&lt;/script&gt;" in response.text
    assert "<script>bad</script>" not in response.text
    assert "Expand all" in response.text and "Collapse all" in response.text
    assert "Refresh" not in response.text
    assert "Raw App Insights telemetry JSON" in response.text
    assert 'id="raw-telemetry-source"' in response.text


def test_trace_error_and_empty_states(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    from app.telemetry.client import QueryError
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [], "spans": [], "content": [], "truncated": False
    })
    assert "No traces found" in client.get("/conversations/conv/trace").text

    def fail(*args):
        raise QueryError("Try again later.")

    monkeypatch.setattr(routes, "load_conversation", fail)
    response = client.get("/conversations/conv/trace")
    assert response.status_code == 502
    assert "Try again later." in response.text


def test_flow_renders_cards_sql_raw_and_unmatched_safely(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [{"TraceId": "t", "Started": "2026-01-01T00:00:00Z"}],
        "spans": [{"operation_Id": "t", "id": "tool", "name": "execute_tool", "timestamp": "2026-01-01T00:00:00Z", "duration": 4,
                   "success": True, "customDimensions": {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "sales",
                   "fabric.data_agent.tool.generated_query": "SELECT '<safe>'"}}],
        "content": [{"TraceId": "t", "SpanId": "missing", "OutputMessages": "<script>bad</script>"}],
        "truncated": True,
    })
    response = client.get("/conversations/conv/flow")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Conversation flow" in response.text
    assert "Tool 1 called: sales" in response.text
    assert "Generated SQL" in response.text
    assert "Approximate span start" in response.text
    assert "Span: tool" in response.text
    assert "No generated SQL" not in response.text
    assert "SELECT" in response.text
    assert "&lt;safe&gt;" in response.text
    assert 'data-time="2026-01-01T00:00:00Z"' in response.text
    assert "Notes" in response.text and "Conversation notes" in response.text
    assert "View raw telemetry" in response.text
    assert "Unmatched content (1)" in response.text
    assert "&lt;script&gt;bad&lt;/script&gt;" in response.text
    assert "<script>bad</script>" not in response.text
    assert "Refresh" not in response.text


def test_flow_renders_untimed_and_empty_events(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [{"TraceId": "timed"}, {"TraceId": "empty"}],
        "spans": [{"operation_Id": "timed", "id": "span", "name": "custom", "operation_ParentId": "parent"}],
        "content": [], "truncated": False,
    })
    response = client.get("/conversations/conv/flow")
    assert response.status_code == 200
    assert "Events without timestamps" in response.text
    assert "Time not recorded" in response.text
    assert "Parent: parent" in response.text
    assert "No flow events found in the available telemetry." in response.text
    assert "No tool call" not in response.text and "No generated SQL" not in response.text


def test_dataset_page_and_jsonl_download(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [{"TraceId": "t", "Started": "2026-01-01T00:00:00Z"}],
        "spans": [{
            "operation_Id": "t", "id": "agent", "name": "invoke_agent",
            "timestamp": "2026-01-01T00:00:00Z", "duration": 100,
            "customDimensions": {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.input.messages": '[{"role":"user","content":"Show sales"}]',
                "gen_ai.output.messages": '[{"role":"assistant","content":"Sales shown"}]',
            },
        }],
        "content": [],
        "truncated": False,
    })

    page = client.get("/conversations/conv/dataset")
    assert page.status_code == 200
    assert "Eval JSON" in page.text
    assert "Save Edited JSON" not in page.text
    assert "Reset to original" not in page.text

    download = client.get("/conversations/conv/dataset.jsonl")
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.text.endswith("\n")
    assert download.text.count("\n") == 1


def test_conversation_notes_save_load_and_validation(monkeypatch, tmp_path) -> None:
    from app.db import connect
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    db = tmp_path / "notes.db"

    def open_test_database():
        connection = connect(db)
        routes.run_migrations(connection)
        return connection

    monkeypatch.setattr(routes, "open_database", open_test_database)
    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))

    saved = client.put("/conversations/conv-1/notes", json={"notes": "Follow up with the finance team."})
    assert saved.status_code == 200
    assert saved.json()["notes"] == "Follow up with the finance team."

    connection = connect(db)
    routes.run_migrations(connection)
    assert routes.load_conversation_note(connection, "app", "conv-1")["notes"] == "Follow up with the finance team."
    connection.close()

    invalid = client.put("/conversations/conv-1/notes", json={"notes": 42})
    assert invalid.status_code == 400
    assert "string" in invalid.json()["detail"]


def test_notes_route_redirects_to_conversations() -> None:
    response = client.get("/notes", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/conversations"


def test_evaluation_export_preview_and_jsonl(monkeypatch, tmp_path) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(
        routes,
        "load_conversation",
        lambda client, app_id, conversation_id, lookback_days: {"conversation": conversation_id},
    )
    monkeypatch.setattr(
        routes,
        "build_golden_dataset",
        lambda data: {
            "data": {"messages": [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}]},
            "issues": [],
        },
    )

    preview = client.get("/conversations/export-preview?conversation_ids=conv-1&conversation_ids=conv-2")
    assert preview.status_code == 200
    assert preview.json() == [{"messages": [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}]}, {"messages": [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}]}]

    download = client.get("/conversations/export.jsonl?conversation_ids=conv-1&conversation_ids=conv-2")
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.text.count("\n") == 2


def test_dataset_override_save_reset_and_export_precedence(monkeypatch, tmp_path) -> None:
    from app.db import connect
    from app.dataset_overrides import load_override
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    db = tmp_path / "override.db"

    def open_test_database():
        connection = connect(db)
        routes.run_migrations(connection)
        return connection

    monkeypatch.setattr(routes, "open_database", open_test_database)
    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))

    golden = '{"messages":[{"role":"user","content":"customer question"},{"role":"assistant","content":"approved answer"}]}'
    saved = client.put("/conversations/conv-1/dataset-override", json={"payload": golden})
    assert saved.status_code == 200

    connection = open_test_database()
    override = load_override(connection, "app", "Agent", "conv-1")
    connection.close()
    assert override is not None
    assert override["payload"]["messages"][1]["content"] == "approved answer"

    calls = []
    monkeypatch.setattr(routes, "load_conversation", lambda *args, **kwargs: calls.append(args) or {})
    preview = client.get("/conversations/export-preview?conversation_ids=conv-1")
    assert preview.status_code == 200
    assert preview.json()[0]["messages"][1]["content"] == "approved answer"
    assert calls == []

    reset = client.delete("/conversations/conv-1/dataset-override")
    assert reset.status_code == 200
    assert reset.json() == {"has_override": False}
    connection = open_test_database()
    assert load_override(connection, "app", "Agent", "conv-1") is None
    connection.close()


def test_dataset_override_rejects_invalid_foundry_format(monkeypatch, tmp_path) -> None:
    from app.db import connect
    from app.dataset_overrides import load_override
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    db = tmp_path / "invalid-override.db"

    def open_test_database():
        connection = connect(db)
        routes.run_migrations(connection)
        return connection

    monkeypatch.setattr(routes, "open_database", open_test_database)
    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))

    valid = '{"messages":[{"role":"user","content":"customer question"},{"role":"assistant","content":"approved answer"}]}'
    valid_response = client.put("/conversations/conv-invalid/dataset-override", json={"payload": valid})
    assert valid_response.status_code == 200

    invalid = '{"messages":[{"role":"user","content":"missing final assistant"}],"wrong_column":true}'
    response = client.put("/conversations/conv-invalid/dataset-override", json={"payload": invalid})
    assert response.status_code == 422
    assert "Unsupported top-level columns" in response.json()["detail"]
    assert "end with an assistant message" in response.json()["detail"]

    connection = open_test_database()
    preserved = load_override(connection, "app", "Agent", "conv-invalid")
    connection.close()
    assert preserved is not None
    assert preserved["payload"]["messages"][1]["content"] == "approved answer"


def test_raw_telemetry_download(monkeypatch, tmp_path) -> None:
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [{"TraceId": "trace-1", "Started": "2026-12-20T12:00:00Z"}],
        "spans": [{"operation_Id": "trace-1", "success": "False", "customDimensions": "{\"error.type\":\"tool_user_error\"}"}],
        "content": [{"TraceId": "trace-1", "SpanId": "span-1", "OutputMessages": "[]"}],
    })

    response = client.get("/conversations/conv/raw.json")
    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment;")
    assert set(response.json()) == {"traces", "spans", "content"}
    assert response.json()["spans"][0]["success"] == "False"


def test_empty_conversation_notes_delete(monkeypatch, tmp_path) -> None:
    from app.db import connect
    from app.settings import AppInsightsConfig, Settings
    import app.web.routes as routes

    db = tmp_path / "delete-notes.db"

    def open_test_database():
        connection = connect(db)
        routes.run_migrations(connection)
        return connection

    monkeypatch.setattr(routes, "open_database", open_test_database)
    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))

    assert client.put("/conversations/conv-delete/notes", json={"notes": "Temporary"}).status_code == 200
    cleared = client.put("/conversations/conv-delete/notes", json={"notes": ""})
    assert cleared.status_code == 200
    assert cleared.json()["updated_at"] is None

    connection = open_test_database()
    count = connection.execute(
        "SELECT COUNT(*) FROM conversation_notes WHERE app_id = ? AND conversation_id = ?",
        ("app", "conv-delete"),
    ).fetchone()[0]
    connection.close()
    assert count == 0


def test_flow_error_and_empty_states(monkeypatch) -> None:
    from app.settings import AppInsightsConfig, Settings
    from app.telemetry.client import QueryError
    import app.web.routes as routes

    monkeypatch.setattr(routes, "load_settings", lambda connection: Settings("Agent", 30))
    monkeypatch.setattr(routes, "load_app_insights_config", lambda: AppInsightsConfig("app"))
    monkeypatch.setattr(routes, "load_conversation", lambda *args: {
        "traces": [], "spans": [], "content": [], "truncated": False
    })
    assert "No traces found" in client.get("/conversations/conv/flow").text

    monkeypatch.setattr(routes, "load_conversation", lambda *args: (_ for _ in ()) .throw(QueryError("Try again later.")))
    response = client.get("/conversations/conv/flow")
    assert response.status_code == 502
    assert "Try again later." in response.text
