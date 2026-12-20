import json
import sqlite3


ALLOWED_MESSAGE_ROLES = {"system", "developer", "user", "assistant", "tool"}
ALLOWED_CONTENT_TYPES = {"text", "input_text", "output_text", "tool_call", "tool_result"}
ALLOWED_TOP_LEVEL_COLUMNS = {"messages", "tool_definitions", "ground_truth", "context"}


def validate_evaluation_row(payload) -> list[str]:
    if not isinstance(payload, dict):
        return ["The payload must be a JSON object."]

    issues = []
    unsupported_columns = sorted(set(payload) - ALLOWED_TOP_LEVEL_COLUMNS)
    if unsupported_columns:
        issues.append("Unsupported top-level columns: " + ", ".join(unsupported_columns) + ".")

    if "ground_truth" in payload and not isinstance(payload["ground_truth"], str):
        issues.append("ground_truth must be a string.")

    messages = payload.get("messages")
    if not isinstance(messages, list):
        return ["The payload must contain a messages array."]

    if not messages:
        issues.append("messages must contain at least one message.")
    elif not isinstance(messages[-1], dict) or messages[-1].get("role") != "assistant":
        issues.append("A stored interaction must end with an assistant message.")

    tool_calls = set()
    tool_results = set()
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            issues.append(f"Message {index + 1} must be an object.")
            continue
        role = message.get("role")
        if role not in ALLOWED_MESSAGE_ROLES:
            issues.append(f"Message {index + 1} has an unsupported role.")
        if "content" not in message:
            issues.append(f"Message {index + 1} is missing content.")
        if role == "tool":
            if not isinstance(message.get("tool_call_id"), str) or not message["tool_call_id"]:
                issues.append(f"Tool message {index + 1} is missing tool_call_id.")

        content = message.get("content")
        if isinstance(content, str):
            pass
        elif isinstance(content, list):
            for item_index, item in enumerate(content):
                if not isinstance(item, dict):
                    issues.append(f"Message {index + 1} content item {item_index + 1} must be an object.")
                    continue
                item_type = item.get("type")
                if item_type not in ALLOWED_CONTENT_TYPES:
                    issues.append(f"Message {index + 1} has unsupported content type {item_type!r}.")
                    continue
                if item_type in {"text", "input_text", "output_text"}:
                    if not isinstance(item.get("text"), str):
                        issues.append(f"Message {index + 1} text content must include a string text field.")
                elif item_type == "tool_call":
                    call_id = item.get("tool_call_id")
                    name = item.get("name")
                    arguments = item.get("arguments")
                    if not isinstance(call_id, str) or not call_id:
                        issues.append(f"Message {index + 1} tool call is missing tool_call_id.")
                    else:
                        tool_calls.add(call_id)
                    if not isinstance(name, str) or not name:
                        issues.append(f"Message {index + 1} tool call is missing name.")
                    if not isinstance(arguments, dict):
                        issues.append(f"Message {index + 1} tool call arguments must be an object.")
                elif item_type == "tool_result":
                    call_id = item.get("tool_call_id") or message.get("tool_call_id")
                    if not isinstance(call_id, str) or not call_id:
                        issues.append(f"Message {index + 1} tool result is missing tool_call_id.")
                    else:
                        tool_results.add(call_id)
                    if "tool_result" not in item:
                        issues.append(f"Message {index + 1} tool result is missing tool_result.")
        else:
            issues.append(f"Message {index + 1} content must be a string or an array.")

    unmatched_results = sorted(tool_results - tool_calls)
    if unmatched_results:
        issues.append("Tool results have no matching tool_call_id: " + ", ".join(unmatched_results) + ".")

    tool_definitions = payload.get("tool_definitions")
    if tool_definitions is not None:
        if not isinstance(tool_definitions, list):
            issues.append("tool_definitions must be an array.")
        else:
            for index, definition in enumerate(tool_definitions):
                if not isinstance(definition, dict):
                    issues.append(f"Tool definition {index + 1} must be an object.")
                    continue
                if not isinstance(definition.get("name"), str) or not definition["name"]:
                    issues.append(f"Tool definition {index + 1} is missing name.")
                if not isinstance(definition.get("description"), str) or not definition["description"]:
                    issues.append(f"Tool definition {index + 1} is missing description.")
                parameters = definition.get("parameters")
                if not isinstance(parameters, dict) or parameters.get("type") != "object":
                    issues.append(f"Tool definition {index + 1} parameters must have type object.")

    return issues


def parse_evaluation_row(text: str) -> tuple[dict | None, list[str]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        return None, [f"Invalid JSON: {error.msg} at line {error.lineno}, column {error.colno}."]
    issues = validate_evaluation_row(payload)
    return (payload if not issues else None), issues


def load_override(connection: sqlite3.Connection, app_id: str, agent_name: str, conversation_id: str) -> dict | None:
    row = connection.execute(
        "SELECT payload_json, source_updated_at, updated_at "
        "FROM conversation_dataset_overrides "
        "WHERE app_id = ? AND agent_name = ? AND conversation_id = ?",
        (app_id, agent_name, conversation_id),
    ).fetchone()
    if not row:
        return None
    payload, issues = parse_evaluation_row(row["payload_json"])
    return {
        "payload": payload,
        "payload_text": row["payload_json"],
        "source_updated_at": row["source_updated_at"],
        "updated_at": row["updated_at"],
        "issues": issues,
    }


def load_override_ids(connection: sqlite3.Connection, app_id: str, agent_name: str, conversation_ids: list[str]) -> set[str]:
    if not conversation_ids:
        return set()
    placeholders = ",".join("?" for _ in conversation_ids)
    rows = connection.execute(
        f"SELECT conversation_id FROM conversation_dataset_overrides "
        f"WHERE app_id = ? AND agent_name = ? AND conversation_id IN ({placeholders})",
        [app_id, agent_name, *conversation_ids],
    ).fetchall()
    return {row["conversation_id"] for row in rows}


def save_override(connection: sqlite3.Connection, app_id: str, agent_name: str, conversation_id: str, payload_text: str) -> dict:
    payload, issues = parse_evaluation_row(payload_text)
    if issues:
        return {"payload": None, "issues": issues, "updated_at": None}

    connection.execute(
        "INSERT INTO conversation_dataset_overrides "
        "(app_id, agent_name, conversation_id, payload_json, source_updated_at, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, NULL, datetime('now'), datetime('now')) "
        "ON CONFLICT(app_id, conversation_id) DO UPDATE SET "
        "agent_name = excluded.agent_name, payload_json = excluded.payload_json, updated_at = datetime('now')",
        (app_id, agent_name, conversation_id, payload_text),
    )
    connection.commit()
    row = connection.execute(
        "SELECT updated_at FROM conversation_dataset_overrides WHERE app_id = ? AND conversation_id = ?",
        (app_id, conversation_id),
    ).fetchone()
    return {"payload": payload, "issues": [], "updated_at": row["updated_at"]}


def reset_override(connection: sqlite3.Connection, app_id: str, conversation_id: str) -> None:
    connection.execute(
        "DELETE FROM conversation_dataset_overrides WHERE app_id = ? AND conversation_id = ?",
        (app_id, conversation_id),
    )
    connection.commit()
