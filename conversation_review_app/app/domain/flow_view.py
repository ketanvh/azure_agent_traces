import json
import math
from datetime import timedelta

from app.domain.common import parse_time, present, property_bag


CONTENT_FIELDS = {
    "input": ("inputmessages", "gen_ai.input.messages", "User asked", "user", "start"),
    "output": ("outputmessages", "gen_ai.output.messages", "Assistant responded", "answer", "end"),
    "arguments": ("toolcallarguments", "gen_ai.tool.call.arguments", "Arguments", "", "start"),
    "result": ("toolcallresult", "gen_ai.tool.call.result", "Result", "result", "end"),
    "instructions": ("systeminstructions", "gen_ai.system_instructions", "Instructions", "", "start"),
    "definitions": ("tooldefinitions", "gen_ai.tool.definitions", "Tool definitions", "", "start"),
}

ATTRIBUTE_FIELDS = {
    "fabric.data_agent.tool.generated_query": {"label": "Generated SQL", "style": "sql", "language": "sql"},
}


def _markdown_fence(text: str, language: str) -> str:
    if not text:
        return ""
    return f"```{language}\n{text}\n```"


def _card(title: str, text: str, style: str, language: str = "") -> dict:
    markdown = _markdown_fence(text, language) if language else text
    return {"title": title, "text": text, "markdown": markdown, "style": style}


def _fold(row: dict) -> dict:
    return {str(key).lower(): value for key, value in row.items()}


def _extract_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(text for item in value if (text := _extract_text(item)))
    if isinstance(value, dict):
        kind = str(value.get("type") or "").lower()
        if kind and kind not in ("text", "input_text", "output_text"):
            return ""
        for key in ("text", "content", "parts", "value"):
            text = _extract_text(value.get(key))
            if text:
                return text
    return ""


def _role_messages(value: str, role: str) -> list[str]:
    if not value:
        return []
    try:
        decoded = json.loads(value) if value.startswith(("[", "{")) else value
    except (json.JSONDecodeError, RecursionError):
        decoded = value
    if isinstance(decoded, str):
        return [decoded] if decoded.strip() else []
    if isinstance(decoded, list):
        messages = []
        for item in decoded:
            item_value = json.dumps(item, ensure_ascii=False) if isinstance(item, (dict, list)) else str(item)
            messages.extend(_role_messages(item_value, role))
        return messages
    if not isinstance(decoded, dict):
        return []
    item_role = str(decoded.get("role") or "").lower()
    if item_role:
        if item_role != role:
            return []
        text = _extract_text(decoded.get("parts", decoded.get("content", decoded.get("text"))))
        return [text] if text else []
    for key in ("messages", "items", "input", "output"):
        if key in decoded:
            messages = _role_messages(json.dumps(decoded[key], ensure_ascii=False), role)
            if messages:
                return messages
    return []


def _content_fields(node: dict, records: list[dict]) -> dict:
    fields = {}
    for name, (record_key, prop_key, _, _, _) in CONTENT_FIELDS.items():
        values = []
        for record in records:
            value = present(_fold(record).get(record_key))
            if value and value not in values:
                values.append(value)
        inline = present(node["props"].get(prop_key))
        if inline and inline not in values:
            values.append(inline)
        fields[name] = values
    return fields


def _span_end(start, duration):
    if start is None or duration is None:
        return None
    try:
        value = float(duration)
        if not math.isfinite(value) or value < 0:
            return None
        return start + timedelta(milliseconds=value)
    except (ValueError, TypeError, OverflowError):
        return None


def _field_applies(node: dict, config: dict) -> bool:
    matches = config.get("matches", {})
    return all(present(node.get(key)) == str(value) for key, value in matches.get("span", {}).items()) and all(
        present(node["props"].get(key)) == str(value) for key, value in matches.get("attributes", {}).items()
    )


def _is_tool(node: dict) -> bool:
    operation = present(node["props"].get("gen_ai.operation.name")).lower()
    return operation == "execute_tool" or present(node.get("name")).lower().startswith("execute_tool")


def _node_name(node: dict) -> str:
    return (present(node["props"].get("gen_ai.tool.name")) or present(node.get("name"))
            or present(node["props"].get("gen_ai.operation.name")) or "Unnamed span")


def build_flow_view(data: dict) -> list[dict]:
    traces = []
    for trace in data["traces"]:
        trace_id = present(trace.get("TraceId"))
        nodes = []
        by_id = {}
        for span in data["spans"]:
            if present(span.get("operation_Id")) != trace_id:
                continue
            node = dict(span)
            node["props"] = property_bag(span.get("customDimensions"))
            node["span_id"] = present(span.get("id"))
            node["parent_id"] = present(span.get("operation_ParentId"))
            node["start"] = parse_time(span.get("timestamp"))
            node["end"] = _span_end(node["start"], span.get("duration"))
            node["content"] = []
            nodes.append(node)
            if node["span_id"] and node["span_id"] not in by_id:
                by_id[node["span_id"]] = node

        unmatched = []
        trace_content = []
        for record in data["content"]:
            fields = _fold(record)
            record_trace = present(fields.get("traceid") or fields.get("operation_id"))
            if record_trace != trace_id:
                continue
            trace_content.append(record)
            span_id = present(fields.get("spanid") or fields.get("id"))
            if span_id in by_id:
                by_id[span_id]["content"].append(record)
            else:
                unmatched.append(record)

        tool_nodes = [node for node in nodes if _is_tool(node)]
        tool_nodes.sort(key=lambda node: (node["start"] is None, node["start"] or parse_time("1970-01-01T00:00:00Z")))
        tool_numbers = {id(node): index + 1 for index, node in enumerate(tool_nodes)}

        def parent_tool(node):
            parent_id = node["parent_id"]
            seen = {node["span_id"]}
            while parent_id in by_id and parent_id not in seen:
                seen.add(parent_id)
                parent = by_id[parent_id]
                if id(parent) in tool_numbers:
                    return parent
                parent_id = parent["parent_id"]
            return None

        events = []
        for node_index, node in enumerate(nodes):
            props = node["props"]
            operation = present(props.get("gen_ai.operation.name"))
            name = _node_name(node)
            is_tool = id(node) in tool_numbers
            owner = node if is_tool else parent_tool(node)
            owner_label = f"Tool {tool_numbers[id(owner)]}: {_node_name(owner)}" if owner else ""

            def add_event(title, text, style, language, when, provenance):
                card = _card(title, text, style, language)
                card.update({
                    "span_id": node["span_id"], "parent_id": node["parent_id"],
                    "operation": operation, "timestamp": when.isoformat() if when else "",
                    "time_source": provenance if when else "Time not recorded",
                })
                events.append((when, node_index, len(events), card))

            details = []
            if target := present(node.get("target")):
                details.append(f"Target: {target}")
            status = {"true": "succeeded", "false": "failed"}.get(str(node.get("success")).lower())
            if status:
                details.append(f"Status: {status}")
            fields = _content_fields(node, node["content"])
            operation_kind = (operation or present(node.get("name"))).lower().split(" ", 1)[0]
            has_messages = any(_role_messages(value, "user") for value in fields["input"]) or any(
                _role_messages(value, "assistant") for value in fields["output"]
            )
            if is_tool or operation_kind not in ("invoke_agent", "execute_agent", "chat") or not has_messages:
                title = f"Tool {tool_numbers[id(node)]} called: {name}" if is_tool else f"Operation: {name}"
                if is_tool and (parent := parent_tool(node)):
                    title += f" (within Tool {tool_numbers[id(parent)]})"
                elif not is_tool and owner:
                    title += f" (within {owner_label})"
                add_event(title, " | ".join(details), "tool" if is_tool else "", "", node["start"], "Span start")

            for key, (_, _, label, style, phase) in CONTENT_FIELDS.items():
                for value in fields[key]:
                    if key in ("input", "output"):
                        messages = _role_messages(value, "user" if key == "input" else "assistant")
                        if not messages:
                            continue
                        value = messages[-1]
                        if key == "input":
                            parent_id = node["parent_id"]
                            seen = {node["span_id"]}
                            copied = False
                            while parent_id in by_id and parent_id not in seen:
                                seen.add(parent_id)
                                parent = by_id[parent_id]
                                parent_fields = _content_fields(parent, parent["content"])
                                parent_messages = [_role_messages(item, "user") for item in parent_fields["input"]]
                                if any(messages and value == messages[-1] for messages in parent_messages):
                                    copied = True
                                    break
                                parent_id = parent["parent_id"]
                            if copied:
                                continue
                        if key == "output":
                            parent_id = node["parent_id"]
                            seen = {node["span_id"]}
                            copied = False
                            while parent_id in by_id and parent_id not in seen:
                                seen.add(parent_id)
                                parent = by_id[parent_id]
                                parent_owner = parent if id(parent) in tool_numbers else parent_tool(parent)
                                if parent_owner is owner:
                                    parent_fields = _content_fields(parent, parent["content"])
                                    parent_messages = [_role_messages(item, "assistant") for item in parent_fields["output"]]
                                    if any(messages and value == messages[-1] for messages in parent_messages):
                                        copied = True
                                        break
                                parent_id = parent["parent_id"]
                            if copied:
                                continue
                    when = node["end"] if phase == "end" and node["end"] else node["start"]
                    provenance = "Estimated span end" if phase == "end" and node["end"] else "Approximate span start"
                    language = "json" if value.startswith(("{", "[")) else "text"
                    title = f"Arguments for {owner_label}" if owner and key == "arguments" else (
                        f"Result from {owner_label}" if owner and key == "result" else label
                    )
                    if owner and key == "output":
                        title = f"Assistant message within {owner_label}"
                    add_event(title, value, style, language, when, provenance)

            for key, config in ATTRIBUTE_FIELDS.items():
                value = present(props.get(key))
                if value and _field_applies(node, config):
                    title = f"{config['label']} ({owner_label})" if owner else config["label"]
                    add_event(title, value, config["style"], config["language"], node["start"], "Approximate span start")

        events.sort(key=lambda event: (event[0] is None, event[0] or parse_time("1970-01-01T00:00:00Z"), event[1], event[2]))
        cards = [event[3] for event in events]

        raw = {"dependencies": [dict(span) for span in data["spans"] if present(span.get("operation_Id")) == trace_id], "genAIContent": trace_content}
        traces.append({
            "id": trace_id,
            "started": present(trace.get("Started")),
            "cards": cards,
            "unmatched": unmatched,
            "raw": json.dumps(raw, ensure_ascii=False, indent=2, default=str),
        })
    return traces
