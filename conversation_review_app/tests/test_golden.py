from app.domain.golden import build_golden_dataset


def test_golden_dataset_includes_developer_instructions():
    data = {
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
                "gen_ai.input.messages": '[{"role":"user","content":"Show sales"}]',
                "gen_ai.output.messages": '[{"role":"assistant","content":"Sales shown"}]',
                "gen_ai.system_instructions": "Use concise answers.",
            },
        }],
        "content": [],
        "truncated": False,
    }

    result = build_golden_dataset(data)
    assert not result["issues"]
    messages = result["data"]["messages"]
    assert messages[0] == {"role": "developer", "content": "Use concise answers."}


def _agent_span(trace_id, timestamp, input_messages, output_messages):
    return {
        "operation_Id": trace_id,
        "id": f"agent-{trace_id}",
        "name": "invoke_agent",
        "timestamp": timestamp,
        "duration": 100,
        "success": True,
        "customDimensions": {
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.input.messages": input_messages,
            "gen_ai.output.messages": output_messages,
            "gen_ai.system_instructions": "Use concise answers.",
        },
    }


def test_multi_turn_keeps_single_developer_message_first():
    data = {
        "traces": [{"TraceId": "t1"}, {"TraceId": "t2"}],
        "spans": [
            _agent_span("t1", "2026-01-01T00:00:00Z",
                        '[{"role":"user","content":"Q1"}]',
                        '[{"role":"assistant","content":"A1"}]'),
            _agent_span("t2", "2026-01-01T00:01:00Z",
                        '[{"role":"user","content":"Q1"},{"role":"assistant","content":"A1"},{"role":"user","content":"Q2"}]',
                        '[{"role":"assistant","content":"A2"}]'),
        ],
        "content": [],
        "truncated": False,
    }

    result = build_golden_dataset(data)
    assert not result["issues"]
    assert result["data"]["messages"] == [
        {"role": "developer", "content": "Use concise answers."},
        {"role": "user", "content": "Q1"},
        {"role": "assistant", "content": "A1"},
        {"role": "user", "content": "Q2"},
        {"role": "assistant", "content": "A2"},
    ]


def test_recorded_instruction_keeps_recorded_position():
    data = {
        "traces": [{"TraceId": "t1"}],
        "spans": [
            _agent_span("t1", "2026-01-01T00:00:00Z",
                        '[{"role":"user","content":"Q1"},{"role":"system","content":"Use concise answers."}]',
                        '[{"role":"assistant","content":"A1"}]'),
        ],
        "content": [],
        "truncated": False,
    }

    result = build_golden_dataset(data)
    assert not result["issues"]
    messages = result["data"]["messages"]
    assert [m["role"] for m in messages] == ["user", "system", "assistant"]


def test_tool_call_is_placed_between_question_and_answer():
    tool_span = {
        "operation_Id": "t1",
        "operation_ParentId": "agent-t1",
        "id": "tool-c1",
        "name": "execute_tool get_sales",
        "timestamp": "2026-01-01T00:00:01Z",
        "duration": 500,
        "success": True,
        "customDimensions": {
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.call.id": "c1",
            "gen_ai.tool.name": "get_sales",
            "gen_ai.tool.call.arguments": '{"month":"May"}',
            "gen_ai.tool.call.result": '{"total":5}',
        },
    }
    data = {
        "traces": [{"TraceId": "t1"}],
        "spans": [
            _agent_span("t1", "2026-01-01T00:00:00Z",
                        '[{"role":"user","content":"Q1"}]',
                        '[{"role":"assistant","content":"A1"}]'),
            tool_span,
        ],
        "content": [],
        "truncated": False,
    }

    result = build_golden_dataset(data)
    assert not result["issues"]
    assert result["data"]["messages"] == [
        {"role": "developer", "content": "Use concise answers."},
        {"role": "user", "content": "Q1"},
        {"role": "assistant", "content": [
            {"type": "tool_call", "tool_call_id": "c1", "name": "get_sales", "arguments": {"month": "May"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": [
            {"type": "tool_result", "tool_result": {"total": 5}}]},
        {"role": "assistant", "content": "A1"},
    ]


def test_multiple_assistant_text_messages_block_the_dataset():
    data = {
        "traces": [{"TraceId": "t1"}],
        "spans": [
            _agent_span("t1", "2026-01-01T00:00:00Z",
                        '[{"role":"user","content":"Q1"}]',
                        '[{"role":"assistant","content":"A1"},{"role":"assistant","content":"A2"}]'),
        ],
        "content": [],
        "truncated": False,
    }

    result = build_golden_dataset(data)
    assert result["messages"] is None
    assert result["data"] is None
    assert any("Multiple assistant" in issue for issue in result["issues"])
