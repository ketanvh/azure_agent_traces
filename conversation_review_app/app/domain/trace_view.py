from collections import defaultdict
from datetime import timedelta

from app.domain.common import duration_ms, parse_time, present, property_bag


CONTENT_FIELDS = {
    "InputMessages": "gen_ai.input.messages",
    "OutputMessages": "gen_ai.output.messages",
    "SystemInstructions": "gen_ai.system_instructions",
    "ToolCallArguments": "gen_ai.tool.call.arguments",
    "ToolCallResult": "gen_ai.tool.call.result",
    "ToolDefinitions": "gen_ai.tool.definitions",
}


def _fold(row: dict) -> dict:
    return {str(key).lower(): value for key, value in row.items()}


def _content_fields(records: list[dict], props: dict) -> list[dict]:
    result = []
    for label, inline_key in CONTENT_FIELDS.items():
        values = [present(_fold(record).get(label.lower())) for record in records]
        values = [value for value in values if value]
        if not values:
            inline = present(props.get(inline_key))
            values = [inline] if inline else []
        result.extend({"label": label, "value": value} for value in values)
    return result


def build_trace_view(data: dict) -> list[dict]:
    spans_by_trace = defaultdict(list)
    content_by_trace = defaultdict(list)
    for span in data["spans"]:
        spans_by_trace[present(span.get("operation_Id"))].append(span)
    for record in data["content"]:
        fields = _fold(record)
        trace_id = present(fields.get("traceid") or fields.get("operation_id"))
        content_by_trace[trace_id].append(record)

    traces = []
    for trace in data["traces"]:
        trace_id = present(trace.get("TraceId"))
        rows = spans_by_trace[trace_id]
        content = content_by_trace[trace_id]
        records_by_span = defaultdict(list)
        for item in content:
            fields = _fold(item)
            records_by_span[present(fields.get("spanid") or fields.get("id"))].append(item)

        by_id = {}
        starts = []
        for index, row in enumerate(rows):
            sid = present(row.get("id"))
            if sid:
                by_id.setdefault(sid, index)
            start = parse_time(row.get("timestamp"))
            if start is not None:
                starts.append((start, duration_ms(row.get("duration"))))
        origin = min((start for start, _ in starts), default=None)
        end = max((start + timedelta(milliseconds=duration) for start, duration in starts), default=None)
        total_ms = max((end - origin).total_seconds() * 1000, 1) if origin and end else 1

        children = defaultdict(list)
        roots = []
        for index, row in enumerate(rows):
            parent = by_id.get(present(row.get("operation_ParentId")))
            if parent is not None and parent != index:
                children[parent].append(index)
            else:
                roots.append(index)

        ordered = []
        visited = set()
        for root in roots + list(range(len(rows))):
            pending = [(root, 0)]
            while pending:
                index, depth = pending.pop()
                if index in visited:
                    continue
                visited.add(index)
                ordered.append((index, depth))
                pending.extend((child, depth + 1) for child in reversed(children[index]))

        result_rows = []
        for index, depth in ordered:
            row = rows[index]
            sid = present(row.get("id"))
            props = property_bag(row.get("customDimensions"))
            start = parse_time(row.get("timestamp"))
            duration = duration_ms(row.get("duration"))
            left = max(0.0, min(100.0, (start - origin).total_seconds() * 1000 / total_ms * 100)) if start and origin else 0.0
            width = max(0.0, min(100 - left, max(0.5, duration / total_ms * 100)))
            success = row.get("success")
            status = "ok" if success is True or str(success).lower() == "true" else (
                "failed" if success is False or str(success).lower() == "false" else "unknown"
            )
            result_rows.append({
                "id": sid, "name": present(row.get("name")) or "(unnamed)",
                "timestamp": present(row.get("timestamp")),
                "target": present(row.get("target")), "depth": min(depth, 30),
                "duration": duration, "status": status, "left": left, "width": width,
                "sql": present(props.get("fabric.data_agent.tool.generated_query")),
                "fields": _content_fields(records_by_span.get(sid, []) if sid else [], props),
            })
        unmatched = [item for sid, items in records_by_span.items() if not sid or sid not in by_id for item in items]
        traces.append({
            "id": trace_id,
            "started": present(trace.get("Started")),
            "rows": result_rows,
            "unmatched": [present(item) for item in unmatched],
        })
    return traces
