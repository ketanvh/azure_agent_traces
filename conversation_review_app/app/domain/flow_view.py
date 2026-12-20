import json
from datetime import timedelta

from app.domain.common import duration_ms, parse_time, present, property_bag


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
    fields = {"input": [], "output": [], "arguments": [], "result": [], "instructions": [], "definitions": []}
    key_map = {
        "input": ("inputmessages", "gen_ai.input.messages"),
        "output": ("outputmessages", "gen_ai.output.messages"),
        "arguments": ("toolcallarguments", "gen_ai.tool.call.arguments"),
        "result": ("toolcallresult", "gen_ai.tool.call.result"),
        "instructions": ("systeminstructions", "gen_ai.system_instructions"),
        "definitions": ("tooldefinitions", "gen_ai.tool.definitions"),
    }
    for name, (record_key, prop_key) in key_map.items():
        values = []
        for record in records:
            value = present(record.get(record_key))
            if value and value not in values:
                values.append(value)
        inline = present(node["props"].get(prop_key))
        if inline and inline not in values:
            values.append(inline)
        fields[name] = values
    return fields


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
            node["duration"] = duration_ms(span.get("duration"))
            node["end"] = (
                node["start"] + timedelta(milliseconds=node["duration"])
                if node["start"] is not None
                else None
            )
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

        tools = []
        for node in nodes:
            operation = str(node["props"].get("gen_ai.operation.name") or "").lower()
            name = str(node.get("name") or "").lower()
            if operation == "execute_tool" or name.startswith("execute_tool"):
                tools.append(node)
        fallback_time = parse_time("1970-01-01T00:00:00Z")
        tools.sort(key=lambda node: node["start"] or fallback_time)
        tool_numbers = {id(node): index + 1 for index, node in enumerate(tools)}

        def parent_tool(node):
            seen = set()
            parent_id = node["parent_id"]
            while parent_id in by_id and parent_id not in seen:
                seen.add(parent_id)
                parent = by_id[parent_id]
                if id(parent) in tool_numbers:
                    return tool_numbers[id(parent)], False
                parent_id = parent["parent_id"]
            return None, False

        inputs = []
        outputs = []
        for node in nodes:
            fields = _content_fields(node, node["content"])
            operation = str(node["props"].get("gen_ai.operation.name") or "").lower()
            name = str(node.get("name") or "").lower()
            agent = operation in ("invoke_agent", "execute_agent") or name.startswith(("invoke_agent", "execute_agent"))
            rank = (0 if agent else 1, 0)
            for value in fields["input"]:
                messages = _role_messages(value, "user")
                if messages:
                    inputs.append((rank, node["start"] or fallback_time, messages[-1]))
            for value in fields["output"]:
                messages = _role_messages(value, "assistant")
                if messages:
                    outputs.append((rank, node["start"] or fallback_time, messages[-1]))

        user_text = min(inputs, key=lambda item: (item[0], item[1]))[2] if inputs else ""
        answer_text = ""
        answer_title = "6. Agent returned"
        if outputs:
            best_rank = min(item[0] for item in outputs)
            candidates = [item for item in outputs if item[0] == best_rank]
            answer_text = max(candidates, key=lambda item: item[1])[2]
            if best_rank != (0, 0):
                answer_title = "6. Recorded agent response (final not confirmed)"

        cards = [_card("1. User asked", user_text or "Not recorded in the available telemetry.", "user")]
        events = []
        for node in tools:
            number = tool_numbers[id(node)]
            parent, inferred = parent_tool(node)
            props = node["props"]
            name = present(props.get("gen_ai.tool.name")) or present(node.get("name")) or "Unnamed tool"
            target = present(node.get("target"))
            label = f"Tool {number}: {name}"
            if target:
                label += f" | {target}"
            if parent:
                label += f" | {'likely called by' if inferred else 'called by'} Tool {parent}" + (" (timing)" if inferred else "")
            success = str(node.get("success")).lower()
            status = {"true": "succeeded", "false": "failed"}.get(success, "unknown")
            fields = _content_fields(node, node["content"])
            arguments = fields["arguments"]
            results = fields["result"]
            sql = present(props.get("fabric.data_agent.tool.generated_query"))
            start = node["start"] or fallback_time
            events.append((start, 0, number, _card("2. Tool called", label + f" | {status}", "tool")))
            argument_text = "\n\n".join(arguments) or "Not recorded in the available telemetry."
            events.append((start, 0, number, _card("3. Passed to tool", argument_text, "", "json" if argument_text.startswith(("{", "[")) else "text")))
            if sql:
                events.append((start, 1, number, _card(f"4. Tool {number} generated SQL", sql, "sql", "sql")))
            result_text = "\n\n".join(results) or "Not recorded in the available telemetry."
            end = node["end"] or start
            events.append((end, 2, number, _card(f"5. Tool {number} returned", result_text, "result", "json" if result_text.startswith(("{", "[")) else "text")))

        for node in nodes:
            sql = present(node["props"].get("fabric.data_agent.tool.generated_query"))
            if not sql:
                continue
            owner = tool_numbers.get(id(node)) or parent_tool(node)[0]
            if not any(event[3]["text"] == sql for event in events):
                label = f"4. Tool {owner} generated SQL" if owner else "4. Generated SQL (tool span not identified)"
                events.append((node["start"] or fallback_time, 1, owner or 0, _card(label, sql, "sql", "sql")))

        events.sort(key=lambda event: (event[0], event[1], event[2]))
        if events:
            cards.extend(event[3] for event in events)
        else:
            cards.append(_card("2. Tool called", "No tool call found in the available dependency spans.", "tool"))
        if not any(card["style"] == "sql" for card in cards):
            cards.append(_card("4. Generated SQL", "No generated SQL recorded in the available dependency spans.", "sql"))
        cards.append(_card(answer_title, answer_text or "Not recorded in the available telemetry.", "answer"))

        raw = {"dependencies": [dict(span) for span in data["spans"] if present(span.get("operation_Id")) == trace_id], "genAIContent": trace_content}
        traces.append({
            "id": trace_id,
            "started": present(trace.get("Started")),
            "cards": cards,
            "unmatched": unmatched,
            "raw": json.dumps(raw, ensure_ascii=False, indent=2, default=str),
        })
    return traces
