import pytest

from app.telemetry.client import QueryError
from app.telemetry.queries import (
    _CONVERSATION_CACHE,
    agent_list_query,
    conversation_list_query,
    load_conversation,
)


class FakeClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def query(self, app_id, query, tenant_id, hours):
        self.calls.append((app_id, query, hours))
        return next(self.responses)


def test_list_queries_filter_inclusive_date_range():
    agent_query = agent_list_query("2026-12-19", "2026-12-20")
    conversation_query = conversation_list_query("Agent", "2026-12-19", "2026-12-20")

    for query in (agent_query, conversation_query):
        assert "timestamp >= datetime(2026-12-19T00:00:00Z)" in query
        assert "timestamp < datetime(2026-12-21T00:00:00Z)" in query


def test_load_conversation_batches_queries_and_escapes_values():
    client = FakeClient([[{"TraceId": f"trace-{i}", "Started": f"2026-12-{10 + i:02d}T12:00:00Z"} for i in range(5)], [], []])
    result = load_conversation(client, "app", 'conv"\\value')
    assert len(client.calls) == 3
    assert 'conv\\"\\\\value' in client.calls[0][1]
    assert '"trace-0"' in client.calls[1][1] and '"trace-4"' in client.calls[2][1]
    assert all(call[2] == 2160 for call in client.calls)
    assert "timestamp between(datetime(" in client.calls[1][1]
    assert "timestamp between(datetime(" in client.calls[2][1]
    assert len(result["traces"]) == 5


def test_load_conversation_reuses_cached_result():
    _CONVERSATION_CACHE.clear()
    client = FakeClient([[{"TraceId": "t", "Started": "2026-12-20T12:00:00Z"}], [{"id": "s"}], [{"SpanId": "s"}]])
    first = load_conversation(client, "app", "cached-conv")
    second = load_conversation(client, "app", "cached-conv")
    assert first is second
    assert len(client.calls) == 3


def test_load_conversation_limits_and_empty():
    _CONVERSATION_CACHE.clear()
    empty = FakeClient([[]])
    assert load_conversation(empty, "app", "conv")["traces"] == []
    assert len(empty.calls) == 1
    _CONVERSATION_CACHE.clear()
    with pytest.raises(QueryError, match="More than 500"):
        load_conversation(FakeClient([[{"TraceId": str(i)} for i in range(501)]]), "app", "conv")
    _CONVERSATION_CACHE.clear()
    client = FakeClient([[{"TraceId": "t", "Started": "2026-12-20T12:00:00Z"}], [{}] * 5001, [{}] * 5001])
    result = load_conversation(client, "app", "conv")
    assert result["truncated"]
    assert len(result["spans"]) == len(result["content"]) == 5000
    for invalid in ("", "x" * 201, "bad\nid"):
        with pytest.raises(ValueError):
            load_conversation(FakeClient([]), "app", invalid)
