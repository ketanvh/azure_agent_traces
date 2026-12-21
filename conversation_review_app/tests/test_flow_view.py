import json

from app.domain import flow_view
from app.domain.flow_view import build_flow_view


def test_flow_view_reads_matched_content_with_mixed_case_keys():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [{"operation_Id": "t1", "id": "agent", "name": "invoke_agent"}],
        "content": [{"TraceId": "t1", "SpanId": "agent", "InputMessages": '[{"role":"user","content":"Hello"}]'}],
    })
    assert any(card["title"] == "User asked" and card["text"] == "Hello" for card in traces[0]["cards"])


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
    assert any(card["text"] == "Show sales" for card in cards)
    assert any(card["title"] == "Tool 1 called: sales" for card in cards)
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
    assert [card["text"] for card in traces[0]["cards"] if card["title"] == "User asked"] == [
        "can you share the monthly sale of that first top product?"
    ]


def test_flow_view_orders_nested_tool_and_outer_result_chronologically():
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
        "User asked",
        "Tool 1 called: data_agent", "Arguments for Tool 1: data_agent",
        "Tool 2 called: lakehouse (within Tool 1)", "Arguments for Tool 2: lakehouse",
        "Generated SQL (Tool 2: lakehouse)", "Result from Tool 2: lakehouse", "Result from Tool 1: data_agent",
    ]
    results = [card for card in traces[0]["cards"] if card["title"].startswith("Result from ")]
    assert [card["span_id"] for card in results] == ["tool2", "tool1"]
    assert results[0]["parent_id"] == "tool1"
    assert results[0]["time_source"] == "Estimated span end"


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
    assert traces[0]["cards"] == []
    assert len(traces[0]["unmatched"]) == 1


def test_flow_view_tool_free_conversation_reads_as_a_story():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [{
            "operation_Id": "t1", "id": "agent", "name": "invoke_agent",
            "timestamp": "2026-01-01T00:00:00Z", "duration": 100,
            "customDimensions": {
                "gen_ai.input.messages": '[{"role":"user","content":"Hello"}]',
                "gen_ai.output.messages": '[{"role":"assistant","content":"Hi"}]',
            },
        }],
        "content": [],
    })
    assert [(card["title"], card["text"]) for card in traces[0]["cards"]] == [
        ("User asked", "Hello"), ("Assistant responded", "Hi"),
    ]


def test_flow_view_does_not_repeat_question_copied_into_child_history():
    question = '[{"role":"user","content":"Show sales"}]'
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "agent", "name": "invoke_agent",
             "timestamp": "2026-01-01T00:00:00Z", "duration": 300,
             "customDimensions": {"gen_ai.input.messages": question}},
            {"operation_Id": "t1", "id": "tool", "operation_ParentId": "agent", "name": "execute_tool",
             "timestamp": "2026-01-01T00:00:00.010Z", "duration": 100},
            {"operation_Id": "t1", "id": "chat", "operation_ParentId": "agent", "name": "chat",
             "timestamp": "2026-01-01T00:00:00.200Z", "duration": 10,
             "customDimensions": {"gen_ai.input.messages": question,
                                  "gen_ai.output.messages": '[{"role":"assistant","content":"Done"}]'}},
        ],
        "content": [],
    })
    cards = traces[0]["cards"]
    assert [card["text"] for card in cards if card["title"] == "User asked"] == ["Show sales"]
    assert cards[0]["title"] == "User asked"
    assert cards[-1]["title"] == "Assistant responded"


def test_flow_view_keeps_repeated_questions_on_unrelated_spans():
    question = '[{"role":"user","content":"Hello"}]'
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "first", "name": "invoke_agent",
             "customDimensions": {"gen_ai.input.messages": question}},
            {"operation_Id": "t1", "id": "second", "name": "invoke_agent",
             "customDimensions": {"gen_ai.input.messages": question}},
        ],
        "content": [],
    })
    assert [card["span_id"] for card in traces[0]["cards"] if card["title"] == "User asked"] == ["first", "second"]


def test_flow_view_deduplicates_same_assistant_response_on_related_spans():
    response = '[{"role":"assistant","content":"The total is 42"}]'
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "agent", "name": "invoke_agent",
             "timestamp": "2026-01-01T00:00:00Z", "duration": 300,
             "customDimensions": {"gen_ai.output.messages": response}},
            {"operation_Id": "t1", "id": "chat", "operation_ParentId": "agent", "name": "chat",
             "timestamp": "2026-01-01T00:00:00.200Z", "duration": 10,
             "customDimensions": {"gen_ai.output.messages": response}},
        ],
        "content": [],
    })
    responses = [card for card in traces[0]["cards"] if card["title"] == "Assistant responded"]
    assert [(card["span_id"], card["text"]) for card in responses] == [("agent", "The total is 42")]
    assert '"id": "chat"' in traces[0]["raw"]


def test_flow_view_preserves_distinct_or_unrelated_assistant_responses():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "agent", "name": "invoke_agent",
             "customDimensions": {"gen_ai.output.messages": '[{"role":"assistant","content":"Final"}]'}},
            {"operation_Id": "t1", "id": "chat", "operation_ParentId": "agent", "name": "chat",
             "customDimensions": {"gen_ai.output.messages": '[{"role":"assistant","content":"Draft"}]'}},
            {"operation_Id": "t1", "id": "unrelated", "name": "chat",
             "customDimensions": {"gen_ai.output.messages": '[{"role":"assistant","content":"Final"}]'}},
            {"operation_Id": "t1", "id": "tool", "operation_ParentId": "agent", "name": "execute_tool",
             "customDimensions": {"gen_ai.tool.name": "search", "gen_ai.output.messages": '[{"role":"assistant","content":"Final"}]'}},
        ],
        "content": [],
    })
    responses = [card for card in traces[0]["cards"] if card["style"] == "answer"]
    assert [(card["span_id"], card["text"]) for card in responses] == [
        ("agent", "Final"), ("chat", "Draft"), ("unrelated", "Final"), ("tool", "Final"),
    ]


def test_flow_view_distinguishes_tool_calls_and_uses_recorded_ancestry():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "first", "name": "execute_tool", "timestamp": "2026-01-01T00:00:00Z",
             "customDimensions": {"gen_ai.tool.name": "search", "gen_ai.tool.call.result": "first result"}},
            {"operation_Id": "t1", "id": "second", "name": "execute_tool", "timestamp": "2026-01-01T00:00:01Z",
             "customDimensions": {"gen_ai.tool.name": "search", "gen_ai.tool.call.result": "second result"}},
            {"operation_Id": "t1", "id": "child", "operation_ParentId": "second", "name": "query",
             "timestamp": "2026-01-01T00:00:02Z",
             "customDimensions": {"fabric.data_agent.tool.generated_query": "SELECT 1"}},
            {"operation_Id": "t1", "id": "unrelated", "name": "query", "timestamp": "2026-01-01T00:00:03Z",
             "customDimensions": {"fabric.data_agent.tool.generated_query": "SELECT 2"}},
        ],
        "content": [],
    })
    titles = [card["title"] for card in traces[0]["cards"]]
    assert "Tool 1 called: search" in titles
    assert "Result from Tool 1: search" in titles
    assert "Tool 2 called: search" in titles
    assert "Result from Tool 2: search" in titles
    assert "Generated SQL (Tool 2: search)" in titles
    assert "Generated SQL" in titles


def test_flow_view_keeps_operation_with_no_displayable_messages():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [{"operation_Id": "t1", "id": "agent", "name": "invoke_agent",
                   "customDimensions": {"gen_ai.input.messages": "[]"}}],
        "content": [],
    })
    assert [card["title"] for card in traces[0]["cards"]] == ["Operation: invoke_agent"]


def test_flow_view_sorts_all_events_and_preserves_untimed_spans():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "later", "name": "external_call", "timestamp": "2026-01-01T00:00:02Z"},
            {"operation_Id": "t1", "id": "unknown", "name": "custom_operation", "timestamp": "invalid"},
            {"operation_Id": "t1", "id": "earlier", "name": "chat", "timestamp": "2026-01-01T00:00:01Z",
             "customDimensions": {"gen_ai.output.messages": '[{"role":"assistant","content":"Done"}]'}},
        ],
        "content": [],
    })
    cards = traces[0]["cards"]
    assert [card["title"] for card in cards] == [
        "Assistant responded", "Operation: external_call", "Operation: custom_operation",
    ]
    assert cards[0]["time_source"] == "Approximate span start"
    assert cards[-1]["time_source"] == "Time not recorded"
    assert cards[-1]["timestamp"] == ""
    assert not any("SQL" in card["title"] or card["title"].startswith("Tool ") for card in cards)


def test_flow_view_keeps_identical_values_from_different_spans():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "first", "timestamp": "2026-01-01T00:00:00Z",
             "customDimensions": {"fabric.data_agent.tool.generated_query": "SELECT 1"}},
            {"operation_Id": "t1", "id": "second", "timestamp": "2026-01-01T00:00:01Z",
             "customDimensions": {"fabric.data_agent.tool.generated_query": "SELECT 1"}},
        ],
        "content": [],
    })
    sql_cards = [card for card in traces[0]["cards"] if card["title"] == "Generated SQL"]
    assert [card["span_id"] for card in sql_cards] == ["first", "second"]


def test_flow_view_merges_and_deduplicates_content_on_one_span():
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [{"operation_Id": "t1", "id": "tool", "name": "execute_tool",
                   "customDimensions": {"gen_ai.tool.call.arguments": '{"query":"one"}'}}],
        "content": [
            {"TraceId": "t1", "SpanId": "tool", "ToolCallArguments": '{"query":"one"}'},
            {"TraceId": "t1", "SpanId": "tool", "toolcallarguments": '{"query":"two"}'},
        ],
    })
    arguments = [card["text"] for card in traces[0]["cards"] if card["title"] == "Arguments for Tool 1: execute_tool"]
    assert arguments == ['{\n  "query": "one"\n}', '{\n  "query": "two"\n}']


def test_flow_view_supports_configurable_attribute_conditions(monkeypatch):
    monkeypatch.setitem(flow_view.ATTRIBUTE_FIELDS, "example.detail", {
        "label": "Example detail", "style": "", "language": "text",
        "matches": {"span": {"type": "Example"}, "attributes": {"provider.kind": "custom"}},
    })
    traces = build_flow_view({
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "matched", "type": "Example",
             "customDimensions": {"provider.kind": "custom", "example.detail": "visible"}},
            {"operation_Id": "t1", "id": "unmatched", "type": "Other",
             "customDimensions": {"provider.kind": "custom", "example.detail": "raw only"}},
        ],
        "content": [],
    })
    details = [card for card in traces[0]["cards"] if card["title"] == "Example detail"]
    assert [(card["span_id"], card["text"]) for card in details] == [("matched", "visible")]
    assert "raw only" in traces[0]["raw"]


def test_flow_view_equal_and_missing_times_are_stable():
    data = {
        "traces": [{"TraceId": "t1"}],
        "spans": [
            {"operation_Id": "t1", "id": "first", "timestamp": "2026-01-01T00:00:00Z", "duration": -1,
             "customDimensions": {"gen_ai.tool.call.result": "done"}},
            {"operation_Id": "t1", "id": "second", "timestamp": "2026-01-01T00:00:00Z"},
            {"operation_Id": "t1", "id": "untimed"},
        ],
        "content": [],
    }
    cards = build_flow_view(data)[0]["cards"]
    assert cards == build_flow_view(data)[0]["cards"]
    assert [card["span_id"] for card in cards] == ["first", "first", "second", "untimed"]
    assert cards[1]["time_source"] == "Approximate span start"
