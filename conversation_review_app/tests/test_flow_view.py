import json

from app.domain.flow_view import build_flow_view


def test_flow_view_builds_cards_and_raw_telemetry():
    data = {
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "agent", "name": "invoke_agent", "timestamp": "2026-01-01T00:00:00Z", "duration": 100, "success": True,
             "customDimensions": {"gen_ai.operation.name": "invoke_agent", "gen_ai.input.messages": '[{"role":"user","content":"Show sales"}]'}},
            {"operation_Id": "t1", "id": "tool", "operation_ParentId": "agent", "name": "execute_tool", "timestamp": "2026-01-01T00:00:01Z", "duration": 50, "success": True,
             "customDimensions": {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "sales", "gen_ai.tool.call.arguments": '{"query":"sales"}', "fabric.data_agent.tool.generated_query": "SELECT 1", "gen_ai.tool.call.result": '[{"total": 42}]'}},
            {"operation_Id": "t1", "id": "answer", "operation_ParentId": "agent", "name": "chat", "timestamp": "2026-01-01T00:00:02Z", "duration": 20,
             "customDimensions": {"gen_ai.output.messages": '[{"role":"assistant","content":"The total is 42"}]'}},
        ],
        "content": [],
        "truncated": False,
    }
    traces = build_flow_view(data)
    assert traces[0]["id"] == "t1"
    cards = traces[0]["cards"]
    assert cards[0]["text"] == "Show sales"
    assert "Tool 1: sales" in str(cards)
    assert '"query": "sales"' in str(cards)
    assert "```json" in str(cards)
    assert "SELECT 1" in str(cards)
    assert "```sql" in str(cards)
    assert "The total is 42" in str(cards)
    assert "Raw telemetry" not in str(cards)
    assert "SELECT 1" in traces[0]["raw"]


def test_flow_view_uses_latest_user_message_in_history():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [{
            "operation_Id": "t1",
            "id": "agent",
            "name": "invoke_agent",
            "timestamp": "2026-01-01T00:00:00Z",
            "duration": 100,
            "success": True,
            "customDimensions": {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.input.messages": json.dumps([
                    {"role": "user", "content": "what are top 10 products by sale?"},
                    {"role": "assistant", "content": "Top 10 products..."},
                    {"role": "user", "content": "can you share the monthly sale of that first top product?"},
                ]),
            },
        }],
        "content": [],
        "truncated": False,
    })
    assert traces[0]["cards"][0]["text"] == "can you share the monthly sale of that first top product?"


def test_flow_view_orders_nested_tool_and_outer_result_like_notebook():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "agent", "name": "invoke_agent", "timestamp": "2026-01-01T00:00:00Z", "duration": 200,
             "customDimensions": {"gen_ai.operation.name": "invoke_agent", "gen_ai.input.messages": '[{"role":"user","content":"Show sales"}]'}},
            {"operation_Id": "t1", "id": "tool1", "operation_ParentId": "agent", "name": "execute_tool", "timestamp": "2026-01-01T00:00:00Z", "duration": 200,
             "customDimensions": {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "data_agent", "gen_ai.tool.call.arguments": '{"query":"top products"}', "gen_ai.tool.call.result": '{"response":"top product result"}'}},
            {"operation_Id": "t1", "id": "tool2", "operation_ParentId": "tool1", "name": "execute_tool", "timestamp": "2026-01-01T00:00:00.050Z", "duration": 100,
             "customDimensions": {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "lakehouse", "gen_ai.tool.call.arguments": '{"query":"monthly sales"}', "fabric.data_agent.tool.generated_query": "SELECT 1", "gen_ai.tool.call.result": '{"text":"monthly result"}'}},
        ],
        "content": [],
        "truncated": False,
    })
    titles = [card["title"] for card in traces[0]["cards"]]
    assert titles == [
        "1. User asked",
        "2. Tool called", "3. Passed to tool",
        "2. Tool called", "3. Passed to tool",
        "4. Tool 2 generated SQL", "5. Tool 2 returned",
        "5. Tool 1 returned", "6. Agent returned",
    ]


def test_flow_view_includes_trace_started_time():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1", "Started": "2026-01-01T00:00:00Z"}],
        "spans": [],
        "content": [],
        "truncated": False,
    })
    assert traces[0]["started"] == "2026-01-01T00:00:00Z"


def test_flow_view_empty_and_unmatched():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [],
        "content": [{"TraceId": "t1", "SpanId": "missing", "OutputMessages": "<script>bad</script>"}],
        "truncated": True,
    })
    assert traces[0]["cards"][0]["style"] == "user"
    assert "No tool call" in str(traces[0]["cards"])
    assert "No generated SQL" in str(traces[0]["cards"])
    assert len(traces[0]["unmatched"]) == 1
