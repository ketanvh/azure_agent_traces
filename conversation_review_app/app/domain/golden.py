"""Eval JSON builder.

Port of foundry_golden_dataset.ipynb (make_candidates, combine_conversation,
validate_row). Message order, roles, de-duplication and validation follow the
notebook because the output feeds evaluation. Any incomplete trace stops the
build with issues instead of producing a partial dataset.
"""

import json
import math
from datetime import timedelta

from app.domain.common import duration_ms, parse_time

# Matches the notebook output, which records instructions as "developer".
INSTRUCTION_ROLE = "developer"
INSTRUCTION_ROLES = ("system", "developer")
MESSAGE_ROLES = ("system", "developer", "user", "assistant", "tool")
AGENT_OPERATIONS = ("invoke_agent", "execute_agent")
TOOL_OPERATION = "execute_tool"


def _decode(value):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _text(value) -> str:
    value = _decode(value)
    return "" if value is None else str(value)


def _props(value) -> dict:
    value = _decode(value)
    return value if isinstance(value, dict) else {}


def _same(left, right) -> bool:
    return json.dumps(left, sort_keys=True, ensure_ascii=False, default=str) == json.dumps(right, sort_keys=True, ensure_ascii=False, default=str)


def _result_object(value):
    return value if isinstance(value, dict) else {"value": value}


def _normalize_messages(value, issues: list[str]) -> list[dict]:
    value = _decode(value)
    if value is None:
        return []
    if not isinstance(value, list):
        issues.append("Messages are not an array; review the source trace.")
        return []
    result = []
    for item in value:
        if not isinstance(item, dict):
            issues.append("Unsupported message structure; review the source trace.")
            continue
        role = str(item.get("role") or "").lower()
        if item.get("tool_calls"):
            issues.append("An OpenAI-style tool_calls field requires manual review and normalization.")
        if role not in MESSAGE_ROLES:
            issues.append(f"Unsupported message role: {role or '(missing)'}.")
            continue
        parts = item.get("parts", item.get("content"))
        if isinstance(parts, str):
            if role == "tool":
                call_id = _text(item.get("tool_call_id"))
                if call_id:
                    result.append({"role": "tool", "tool_call_id": call_id,
                                   "content": [{"type": "tool_result", "tool_result": _result_object(_decode(parts))}]})
                else:
                    issues.append("A tool message lacks its tool_call_id.")
            else:
                result.append({"role": role, "content": parts})
            continue
        if not isinstance(parts, list):
            issues.append(f"Unsupported {role} content; review the source trace.")
            continue
        items = []
        for part in parts:
            if not isinstance(part, dict):
                issues.append("Unsupported message part; review the source trace.")
                continue
            kind = part.get("type")
            if kind in ("text", "input_text", "output_text"):
                text = part.get("text", part.get("content"))
                if isinstance(text, str):
                    items.append({"type": "text", "text": text})
                else:
                    issues.append("Text message has no text; review the source trace.")
            elif kind in ("tool_call", "function_call"):
                call_id = _text(part.get("tool_call_id") or part.get("id") or item.get("tool_call_id"))
                name = _text(part.get("name"))
                arguments = _decode(part.get("arguments"))
                if call_id and name and isinstance(arguments, dict):
                    items.append({"type": "tool_call", "tool_call_id": call_id, "name": name, "arguments": arguments})
                else:
                    issues.append("A recorded tool call lacks its ID, name or object arguments.")
            elif kind in ("tool_call_response", "tool_result"):
                call_id = _text(part.get("tool_call_id") or part.get("id") or item.get("tool_call_id"))
                payload = _decode(part.get("tool_result", part.get("result", part.get("response"))))
                if role != "tool" or not call_id or payload is None:
                    issues.append("A recorded tool result lacks a role, ID or result.")
                else:
                    result.append({"role": "tool", "tool_call_id": call_id,
                                   "content": [{"type": "tool_result", "tool_result": _result_object(payload)}]})
            else:
                issues.append(f"Unsupported message content type: {kind!r}.")
        if items:
            if role == "tool":
                issues.append("Tool message content cannot be mapped safely; review the source trace.")
            else:
                result.append({"role": role, "content": items})
    return result


def _field(node: dict, content_name: str, property_name: str, issues: list[str]):
    """Port of field(): content records first, then the inline property. Conflicts are reported."""
    values = []
    for record in node["content"]:
        value = _decode(record.get(content_name.lower()))
        if value is not None and not any(_same(value, existing) for existing in values):
            values.append(value)
    inline = _decode(node["props"].get(property_name))
    if inline is not None and not any(_same(inline, existing) for existing in values):
        values.append(inline)
    if len(values) > 1:
        issues.append(f"Conflicting values for {content_name}; review this field in the source trace.")
    return values[0] if values else None


def _normalized_definitions(value):
    value = _decode(value)
    if not isinstance(value, list) or not value:
        return None
    definitions = []
    for item in value:
        if not isinstance(item, dict):
            return None
        source = item.get("function") if isinstance(item.get("function"), dict) else item
        name = source.get("name")
        description = source.get("description")
        parameters = source.get("parameters")
        if not isinstance(name, str) or not name:
            return None
        if not isinstance(description, str) or not description:
            return None
        if not isinstance(parameters, dict) or parameters.get("type") != "object":
            return None
        definitions.append({"name": name, "description": description, "parameters": parameters})
    return definitions


def _trace_turns(trace_id: str, spans: list[dict], content: list[dict]) -> list[dict]:
    """Port of make_candidates: one candidate turn per top-level agent span in a trace."""

    def failed(message: str) -> list[dict]:
        return [{"trace_id": trace_id, "row": None, "issues": [message], "notes": []}]

    nodes = []
    by_id = {}
    for span in spans:
        node_id = _text(span.get("id"))
        if not node_id or node_id in by_id:
            return failed(f"Trace {trace_id} has a missing or duplicate span ID; cannot safely correlate it.")
        start = parse_time(span.get("timestamp"))
        if start is None:
            return failed(f"Trace {trace_id} span {node_id} has no valid timestamp.")
        props = _props(span.get("customDimensions"))
        duration = duration_ms(span.get("duration"))
        node = {
            "id": node_id,
            "parent": _text(span.get("operation_ParentId")),
            "props": props,
            "op": str(props.get("gen_ai.operation.name") or "").lower(),
            "start": start,
            "end": start + timedelta(milliseconds=duration) if duration > 0 else start,
            "content": [],
        }
        by_id[node_id] = node
        nodes.append(node)
    for record in content:
        folded = {str(key).lower(): value for key, value in record.items()}
        span_id = _text(folded.get("spanid")) or _text(folded.get("id"))
        if span_id in by_id:
            by_id[span_id]["content"].append(folded)

    def nearest_agent(node):
        seen = set()
        parent = node["parent"]
        while parent in by_id and parent not in seen:
            seen.add(parent)
            current = by_id[parent]
            if current["op"] in AGENT_OPERATIONS:
                return current
            parent = current["parent"]
        return None

    roots = [node for node in nodes if node["op"] in AGENT_OPERATIONS and nearest_agent(node) is None]
    if not roots:
        return failed(f"Trace {trace_id} has no identifiable top-level Foundry agent span.")

    turns = []
    for root in sorted(roots, key=lambda node: node["start"]):
        issues, notes = [], []
        input_value = _field(root, "InputMessages", "gen_ai.input.messages", issues)
        output_value = _field(root, "OutputMessages", "gen_ai.output.messages", issues)
        inputs = _normalize_messages(input_value, issues)
        outputs = _normalize_messages(output_value, issues)

        instructions = _field(root, "SystemInstructions", "gen_ai.system_instructions", issues)
        if instructions is not None and not any(m["role"] in INSTRUCTION_ROLES for m in inputs):
            if isinstance(instructions, str):
                inputs.insert(0, {"role": INSTRUCTION_ROLE, "content": instructions})
            elif isinstance(instructions, list) and instructions and all(
                isinstance(p, dict) and p.get("type") == "text"
                and isinstance(p.get("content", p.get("text")), str) for p in instructions
            ):
                inputs.insert(0, {"role": INSTRUCTION_ROLE, "content": [
                    {"type": "text", "text": p.get("text", p.get("content"))} for p in instructions
                ]})
            else:
                issues.append("System instructions could not be normalized; review the source trace.")

        if not any(m["role"] == "user" for m in inputs):
            issues.append("No user message was recorded on the top-level agent span.")

        answers = []
        for message in outputs:
            if message["role"] != "assistant":
                continue
            body = message.get("content")
            if isinstance(body, str):
                answers.append(message)
            elif isinstance(body, list):
                text_parts = [p for p in body if p.get("type") == "text"]
                if text_parts:
                    if len(text_parts) != len(body):
                        issues.append("Assistant output mixes text and tool calls; review their ordering.")
                    answers.append({"role": "assistant", "content": text_parts})
        if not answers:
            issues.append("No final assistant text was recorded on the top-level agent span.")
        elif len(answers) > 1:
            issues.append("Multiple assistant text messages were recorded; review their placement.")

        tools = [node for node in nodes if node["op"] == TOOL_OPERATION and nearest_agent(node) is root]
        events = []
        for tool in tools:
            call_id = _text(tool["props"].get("gen_ai.tool.call.id"))
            name = _text(tool["props"].get("gen_ai.tool.name"))
            arguments = _field(tool, "ToolCallArguments", "gen_ai.tool.call.arguments", issues)
            result = _field(tool, "ToolCallResult", "gen_ai.tool.call.result", issues)
            if not call_id or not name or not isinstance(arguments, dict):
                issues.append("A Foundry tool span is missing call ID, name or object arguments.")
                continue
            events.append((tool["start"], 0, {"role": "assistant", "content": [
                {"type": "tool_call", "tool_call_id": call_id, "name": name, "arguments": arguments}]}))
            if result is None:
                issues.append(f"Tool {name!r} has no recorded result.")
            else:
                events.append((tool["end"], 1, {"role": "tool", "tool_call_id": call_id,
                               "content": [{"type": "tool_result", "tool_result": _result_object(result)}]}))
        events.sort(key=lambda event: (event[0], event[1]))

        span_tool_ids = {_text(t["props"].get("gen_ai.tool.call.id")) for t in tools}
        referenced_ids = {m["tool_call_id"] for m in outputs if m["role"] == "tool"}
        referenced_ids |= {
            p["tool_call_id"] for m in outputs if m["role"] == "assistant" and isinstance(m["content"], list)
            for p in m["content"] if p.get("type") == "tool_call"
        }
        if referenced_ids - span_tool_ids:
            issues.append("Agent output references a tool call or result that has no Foundry tool span.")

        messages = inputs + [event[2] for event in events] + answers
        row = {"messages": messages}
        definitions = _normalized_definitions(_field(root, "ToolDefinitions", "gen_ai.tool.definitions", issues))
        if definitions:
            row["tool_definitions"] = definitions
        else:
            notes.append("Complete tool definitions were not recorded. Supply them for evaluators that require them.")
        turns.append({"trace_id": trace_id, "row": row, "issues": issues, "notes": notes})

    if len(roots) > 1:
        for turn in turns:
            turn["issues"].append(
                f"Trace {trace_id} has {len(roots)} top-level agent spans; the notebook requires exactly one per trace."
            )
    return turns


def _validate_row(row: dict) -> None:
    """Port of validate_row. Raises ValueError when the row would not be accepted."""
    if set(row) - {"messages", "ground_truth", "tool_definitions", "expected_actions"}:
        raise ValueError("Dataset row contains unsupported keys.")
    messages = row.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a nonempty array.")
    if not any(isinstance(m, dict) and m.get("role") == "user" for m in messages):
        raise ValueError("A user message is required.")
    if not isinstance(messages[-1], dict) or messages[-1].get("role") != "assistant":
        raise ValueError("A recorded interaction must end with an assistant message.")
    calls = set()
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in MESSAGE_ROLES:
            raise ValueError("Each message needs a supported role.")
        role, content = message["role"], message.get("content")
        if isinstance(content, str) and role != "tool":
            continue
        if not isinstance(content, list) or not content:
            raise ValueError("Message content must be text or a nonempty content array.")
        for part in content:
            if not isinstance(part, dict):
                raise ValueError("Each content item must be an object.")
            kind = part.get("type")
            if kind in ("text", "input_text", "output_text") and isinstance(part.get("text"), str) and role != "tool":
                continue
            if kind == "tool_call" and role == "assistant" and isinstance(part.get("arguments"), dict):
                call_id, name = part.get("tool_call_id"), part.get("name")
                if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name or call_id in calls:
                    raise ValueError("Tool calls require a unique ID and name.")
                calls.add(call_id)
                continue
            if kind == "tool_result" and role == "tool":
                call_id = message.get("tool_call_id")
                if call_id not in calls or not isinstance(part.get("tool_result"), dict):
                    raise ValueError("Tool results must reference a preceding tool call and include its result.")
                calls.remove(call_id)
                continue
            raise ValueError("Unsupported role or content item in messages.")
    if calls:
        raise ValueError("Each tool call must have a matching result.")
    if "tool_definitions" in row and not _normalized_definitions(row["tool_definitions"]):
        raise ValueError("tool_definitions must contain complete names, descriptions and parameter schemas.")
    if "expected_actions" in row and (not isinstance(row["expected_actions"], list)
                                       or not all(isinstance(x, str) and x for x in row["expected_actions"])):
        raise ValueError("expected_actions must be a list of expected action names.")
    json.dumps(row, ensure_ascii=False, allow_nan=False)


def _combine_conversation(turns: list[dict]) -> dict:
    """Port of combine_conversation. Each later trace adds only the messages after its last user message."""
    messages = []
    definitions = []
    for turn in turns:
        current = turn["row"]["messages"]
        user_positions = [i for i, message in enumerate(current) if message["role"] == "user"]
        if not user_positions:
            raise ValueError(f"Trace {turn['trace_id']} has no user message.")
        last_user = user_positions[-1]
        history = current[:last_user]
        if messages:
            if history and not _same(messages[-len(history):], history):
                # Some traces repeat instructions but include only a window of earlier messages.
                index = 0
                while (index < len(history) and index < len(messages)
                       and history[index]["role"] in INSTRUCTION_ROLES
                       and _same(history[index], messages[index])):
                    index += 1
                history = history[index:]
                if history and not _same(messages[-len(history):], history):
                    raise ValueError(
                        f"Trace {turn['trace_id']} earlier messages don't match the conversation assembled so far; "
                        "check the lookback and source traces."
                    )
            messages.extend(current[last_user:])
        else:
            messages.extend(current)
        definitions.append(turn["row"].get("tool_definitions"))
    if not messages:
        raise ValueError("No conversation messages were found.")
    conversation = {"messages": messages}
    if definitions and all(item and _same(item, definitions[0]) for item in definitions):
        conversation["tool_definitions"] = definitions[0]
    return conversation


def build_golden_dataset(data: dict) -> dict:
    """Build the Eval JSON for one conversation. Any issue returns no Eval JSON."""
    spans_by_trace: dict[str, list[dict]] = {}
    for span in data.get("spans", []):
        spans_by_trace.setdefault(_text(span.get("operation_Id")), []).append(span)
    content = data.get("content", [])

    turns = []
    for trace in data.get("traces", []):
        trace_id = _text(trace.get("TraceId"))
        turns.extend(_trace_turns(trace_id, spans_by_trace.get(trace_id, []), content))

    issues = [issue for turn in turns for issue in turn["issues"]]
    notes = sorted({note for turn in turns for note in turn["notes"]})
    if not turns:
        issues.append("No recorded turns were found.")
    conversation = None
    if not issues:
        try:
            conversation = _combine_conversation(turns)
            _validate_row(conversation)
        except ValueError as error:
            issues.append(str(error))
    if issues or conversation is None:
        return {"messages": None, "data": None, "issues": sorted(set(issues)), "notes": notes, "turns": len(turns)}
    return {"messages": conversation["messages"], "data": conversation, "issues": [], "notes": notes, "turns": len(turns)}
