from app.domain.common import decode, duration_ms, parse_time, property_bag
from app.domain.trace_view import build_trace_view


def test_common_handles_invalid_and_structured_values():
    assert decode(float("nan")) is None
    assert decode('{"a": 1}') == {"a": 1}
    assert decode("{broken") == "{broken"
    assert property_bag("[1]") == {}
    assert parse_time("2026-01-01T01:00:00+01:00") == parse_time("2026-01-01T00:00:00Z")
    assert parse_time("invalid") is None
    assert duration_ms(float("nan")) == 0
    assert duration_ms(-1) == 0


def test_trace_tree_content_fallback_cycles_and_unmatched():
    data = {
        "traces": [{"TraceId": "t1"}, {"TraceId": "t2"}],
        "spans": [
            {"operation_Id": "t1", "id": "root", "timestamp": "2026-01-01T00:00:00Z", "duration": 100, "success": True, "name": "agent", "customDimensions": {"gen_ai.input.messages": "inline"}},
            {"operation_Id": "t1", "id": "tool", "operation_ParentId": "root", "timestamp": "2026-01-01T00:00:00.010Z", "duration": 20, "success": False, "name": "tool", "customDimensions": '{"gen_ai.tool.call.arguments":"inline arguments"}'},
            {"operation_Id": "t1", "id": "fabric", "operation_ParentId": "root", "timestamp": "2026-01-01T00:00:00.020Z", "duration": 10, "customDimensions": {"fabric.data_agent.tool.generated_query": "SELECT 1"}},
            {"operation_Id": "t1", "id": "root", "operation_ParentId": "missing", "timestamp": "invalid"},
            {"operation_Id": "t1", "id": "a", "operation_ParentId": "b"},
            {"operation_Id": "t1", "id": "b", "operation_ParentId": "a"},
            {"operation_Id": "t2", "id": "other", "timestamp": "2026-01-01T00:00:01Z"},
        ],
        "content": [
            {"TraceId": "t1", "SpanId": "root", "InputMessages": '[{"role":"user"}]'},
            {"TraceId": "t1", "SpanId": "tool", "ToolCallArguments": "recorded"},
            {"TraceId": "t1", "SpanId": "missing", "OutputMessages": "unmatched"},
            {"TraceId": "t2", "SpanId": "other", "OutputMessages": "other trace"},
        ],
    }
    traces = build_trace_view(data)
    rows = traces[0]["rows"]
    assert [row["id"] for row in rows] == ["root", "tool", "fabric", "root", "a", "b"]
    assert [row["depth"] for row in rows] == [0, 1, 1, 0, 0, 1]
    assert rows[1]["status"] == "failed"
    assert rows[1]["left"] == 10 and rows[1]["width"] == 20
    assert rows[2]["sql"] == "SELECT 1"
    assert "inline" not in str(rows[0]["fields"])
    assert "recorded" in str(rows[1]["fields"])
    assert len(traces[0]["unmatched"]) == 1
    assert "other trace" in str(traces[1]["rows"][0]["fields"])


def test_trace_inline_fallback_and_content_without_spans():
    traces = build_trace_view({
        "traces": [{"TraceId": "t1"}, {"TraceId": "t2"}],
        "spans": [{
            "operation_Id": "t1", "id": "span",
            "customDimensions": {"gen_ai.tool.call.arguments": '{"query":"hello"}'},
        }],
        "content": [{"TraceId": "t2", "SpanId": "missing", "OutputMessages": "lost"}],
    })
    assert "hello" in traces[0]["rows"][0]["fields"][0]["value"]
    assert traces[1]["rows"] == []
    assert "lost" in traces[1]["unmatched"][0]


def test_failed_span_status_is_visible():
    traces = build_trace_view({
        "traces": [{"TraceId": "t1", "Started": "2026-01-01T00:00:00Z"}],
        "spans": [{
            "operation_Id": "t1", "id": "failed-agent", "timestamp": "2026-01-01T00:00:00Z",
            "duration": 1640, "success": "False", "name": "invoke_agent", "customDimensions": {
                "error.type": "tool_user_error",
                "gen_ai.output.messages": "[]",
            },
        }],
        "content": [],
    })
    row = traces[0]["rows"][0]
    assert row["status"] == "failed"


def test_trace_view_includes_started_and_span_timestamp():
    traces = build_trace_view({
        "traces": [{"TraceId": "t1", "Started": "2026-01-01T00:00:00Z"}],
        "spans": [{"operation_Id": "t1", "id": "span", "timestamp": "2026-01-01T00:00:01Z", "duration": 10}],
        "content": [],
    })
    assert traces[0]["started"] == "2026-01-01T00:00:00Z"
    assert traces[0]["rows"][0]["timestamp"] == "2026-01-01T00:00:01Z"
