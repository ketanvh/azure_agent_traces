import json
import time
from datetime import date, timedelta

from app.telemetry.client import ApplicationInsightsClient, QueryError


_CONVERSATION_CACHE = {}
_CONVERSATION_CACHE_TTL_SECONDS = 300


def kql_literal(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=True)


def timestamp_range_filter(start_date: str, end_date: str) -> str:
    start = date.fromisoformat(start_date).isoformat() + "T00:00:00Z"
    end = (date.fromisoformat(end_date) + timedelta(days=1)).isoformat() + "T00:00:00Z"
    return (
        f"| where timestamp >= datetime({start}) "
        f"and timestamp < datetime({end})"
    )


def agent_list_query(start_date: str, end_date: str) -> str:
    return """
dependencies
""" + timestamp_range_filter(start_date, end_date) + """
| extend agent = tostring(customDimensions["gen_ai.agent.name"]),
         conv = tostring(customDimensions["gen_ai.conversation.id"])
| where isnotempty(agent)
| summarize Conversations = dcountif(conv, isnotempty(conv)), LastSeen = max(timestamp) by agent
| order by LastSeen desc
| take 50
"""


def conversation_list_query(agent_name: str, start_date: str, end_date: str) -> str:
    return f"""
dependencies
{timestamp_range_filter(start_date, end_date)}
| extend agent = tostring(customDimensions["gen_ai.agent.name"]),
         conv = tostring(customDimensions["gen_ai.conversation.id"]),
         op = tostring(customDimensions["gen_ai.operation.name"])
| where agent == {kql_literal(agent_name)} and isnotempty(conv)
| summarize FirstSeen = min(timestamp), LastSeen = max(timestamp),
            Traces = dcount(operation_Id), Turns = countif(op == "invoke_agent"),
            FailedSpans = countif(success == false), MaxDurationMs = max(duration)
    by ConversationId = conv
| order by LastSeen desc
| take 501
"""


def load_conversation(
    client: ApplicationInsightsClient, app_id: str, conversation_id: str
) -> dict:
    if not conversation_id.strip() or len(conversation_id) > 200 or not conversation_id.isprintable():
        raise ValueError("Conversation ID must be printable and at most 200 characters.")

    cache_key = (app_id, conversation_id)
    cached = _CONVERSATION_CACHE.get(cache_key)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    # Conversation tabs use the conversation ID, not the list-page lookback.
    # A broad bounded window finds the conversation; subsequent queries use
    # a ±12-hour window around its actual trace timestamps.
    discovery_hours = 2160
    traces = client.query(app_id, f"""
dependencies
| where tostring(customDimensions["gen_ai.conversation.id"]) == {kql_literal(conversation_id)}
| where isnotempty(operation_Id)
| summarize Started = min(timestamp) by TraceId = operation_Id
| order by Started asc
| take 501
""", "", discovery_hours)
    if len(traces) > 500:
        raise QueryError("More than 500 traces found. Reduce the lookback period.")
    trace_ids = [str(row["TraceId"]) for row in traces]
    if not trace_ids:
        result = {"traces": [], "spans": [], "content": [], "truncated": False}
        _CONVERSATION_CACHE[cache_key] = (time.monotonic() + _CONVERSATION_CACHE_TTL_SECONDS, result)
        return result

    started_values = [str(row.get("Started")) for row in traces if row.get("Started")]
    if not started_values:
        result = {"traces": [], "spans": [], "content": [], "truncated": False}
        _CONVERSATION_CACHE[cache_key] = (time.monotonic() + _CONVERSATION_CACHE_TTL_SECONDS, result)
        return result

    from datetime import datetime, timedelta, timezone

    def parse_started(value: str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    started_times = [parsed for parsed in (parse_started(value) for value in started_values) if parsed]
    if not started_times:
        result = {"traces": [], "spans": [], "content": [], "truncated": False}
        _CONVERSATION_CACHE[cache_key] = (time.monotonic() + _CONVERSATION_CACHE_TTL_SECONDS, result)
        return result

    window_start = min(started_times) - timedelta(hours=12)
    window_end = max(started_times) + timedelta(hours=12)
    start_kql = kql_literal(window_start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
    end_kql = kql_literal(window_end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))

    ids = ", ".join(kql_literal(trace_id) for trace_id in trace_ids)
    spans = client.query(app_id, f"""
dependencies
| where timestamp between(datetime({start_kql}) .. datetime({end_kql}))
| where operation_Id in ({ids})
| project timestamp, operation_Id, id, operation_ParentId, name, target, type,
          duration, success, customDimensions
| order by timestamp asc
| take 5001
""", "", discovery_hours)
    content = client.query(app_id, f"""
genAIContent
| where timestamp between(datetime({start_kql}) .. datetime({end_kql}))
| where tostring(column_ifexists("TraceId", column_ifexists("operation_Id", ""))) in ({ids})
| take 5001
""", "", discovery_hours)
    result = {
        "traces": traces,
        "spans": spans[:5000],
        "content": content[:5000],
        "truncated": len(spans) > 5000 or len(content) > 5000,
    }
    _CONVERSATION_CACHE[cache_key] = (time.monotonic() + _CONVERSATION_CACHE_TTL_SECONDS, result)
    return result
