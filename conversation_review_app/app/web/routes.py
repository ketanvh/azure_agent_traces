import html
import json
import time

import markdown
from fastapi import APIRouter, Form, Request
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, PlainTextResponse
from urllib.parse import quote

from app.db import connect, run_migrations
from app.dataset_overrides import load_override, load_override_ids, reset_override, save_override
from app.domain.flow_view import build_flow_view
from app.domain.golden import build_golden_dataset
from app.domain.trace_view import build_trace_view
from app.settings import (
    Settings,
    MAX_LOOKBACK_DAYS,
    load_app_insights_config,
    load_settings,
    save_settings,
    validate_settings,
)
from app.telemetry.client import ApplicationInsightsClient, TelemetryError
from app.telemetry.queries import agent_list_query, conversation_list_query, load_conversation


router = APIRouter()
templates = Jinja2Templates(directory="app/web/templates")

def render_markdown(value: str) -> str:
    escaped = html.escape(str(value), quote=False)
    return markdown.markdown(escaped, extensions=["fenced_code", "tables", "sane_lists"])

templates.env.filters["markdown"] = render_markdown

_CONVERSATION_LIST_CACHE = {}
_CONVERSATION_LIST_CACHE_TTL_SECONDS = 300
_CONVERSATION_LIST_CACHE_MAX_ENTRIES = 50


def clear_conversation_list_cache():
    _CONVERSATION_LIST_CACHE.clear()


def get_cached_conversation_list(app_id: str, agent_name: str, start_date: str, end_date: str, refresh: bool = False):
    cache_key = (app_id, agent_name, start_date, end_date)
    cached = _CONVERSATION_LIST_CACHE.get(cache_key)
    if refresh:
        _CONVERSATION_LIST_CACHE.pop(cache_key, None)
    elif cached and cached[0] > time.monotonic():
        return cached[1], cache_key

    if len(_CONVERSATION_LIST_CACHE) >= _CONVERSATION_LIST_CACHE_MAX_ENTRIES:
        oldest_key = min(_CONVERSATION_LIST_CACHE, key=lambda key: _CONVERSATION_LIST_CACHE[key][0])
        _CONVERSATION_LIST_CACHE.pop(oldest_key, None)
    return None, cache_key


def open_database():
    connection = connect()
    run_migrations(connection)
    return connection


def load_conversation_note(connection, app_id: str, conversation_id: str) -> dict:
    row = connection.execute(
        "SELECT notes, updated_at FROM conversation_notes "
        "WHERE app_id = ? AND conversation_id = ?",
        (app_id, conversation_id),
    ).fetchone()
    if not row:
        return {"notes": "", "updated_at": None}
    return {"notes": row["notes"], "updated_at": row["updated_at"]}


def load_conversation_notes(connection, app_id: str, conversation_ids: list[str]) -> dict:
    if not conversation_ids:
        return {}
    placeholders = ",".join("?" for _ in conversation_ids)
    rows = connection.execute(
        f"SELECT conversation_id, notes, updated_at FROM conversation_notes "
        f"WHERE app_id = ? AND conversation_id IN ({placeholders})",
        [app_id, *conversation_ids],
    ).fetchall()
    return {row["conversation_id"]: {"notes": row["notes"], "updated_at": row["updated_at"]} for row in rows}


@router.get("/", include_in_schema=False)
def root():
    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    if not settings.agent_name:
        return RedirectResponse("/settings", status_code=302)
    return RedirectResponse("/conversations", status_code=302)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    return templates.TemplateResponse(request, "settings.html", {
        "title": "Settings",
        "settings": settings,
        "errors": {},
        "saved": False,
    })


@router.post("/settings", response_class=HTMLResponse)
def save_settings_page(
    request: Request,
    agent_name: str = Form(""),
    start_date: str = Form(""),
    end_date: str = Form(""),
):
    agent_name = agent_name.strip()
    errors = validate_settings(agent_name, start_date, end_date)

    if errors:
        settings = Settings(agent_name, start_date, end_date)
        return templates.TemplateResponse(request, "settings.html", {
            "title": "Settings",
            "settings": settings,
            "errors": errors,
            "saved": False,
        })

    connection = open_database()
    save_settings(connection, Settings(agent_name, start_date, end_date))
    clear_conversation_list_cache()
    connection.close()
    settings = Settings(agent_name, start_date, end_date)
    return templates.TemplateResponse(request, "settings.html", {
        "title": "Settings",
        "settings": settings,
        "errors": {},
        "saved": True,
    })


@router.get("/settings/agents")
def settings_agents():
    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    app_insights = load_app_insights_config()
    if not app_insights.app_id:
        return JSONResponse({"detail": "APPLICATION_INSIGHTS_APP_ID is missing from .env."}, status_code=400)

    try:
        rows = ApplicationInsightsClient().query(
            app_insights.app_id,
            agent_list_query(settings.start_date, settings.end_date),
            "",
            MAX_LOOKBACK_DAYS * 24,
        )
    except TelemetryError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)
    return rows


@router.get("/conversations", response_class=HTMLResponse)
def conversations(request: Request, refresh: bool = False):
    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    if not settings.agent_name:
        return RedirectResponse("/settings", status_code=302)

    app_insights = load_app_insights_config()
    if not app_insights.app_id:
        return RedirectResponse("/settings", status_code=302)

    cached_result, cache_key = get_cached_conversation_list(
        app_insights.app_id,
        settings.agent_name,
        settings.start_date,
        settings.end_date,
        refresh,
    )
    if cached_result is not None:
        rows = cached_result
    else:
        try:
            rows = ApplicationInsightsClient().query(
                app_insights.app_id,
                conversation_list_query(settings.agent_name, settings.start_date, settings.end_date),
                "",
                MAX_LOOKBACK_DAYS * 24,
            )
            _CONVERSATION_LIST_CACHE[cache_key] = (
                time.monotonic() + _CONVERSATION_LIST_CACHE_TTL_SECONDS,
                rows,
            )
        except TelemetryError as exc:
            return templates.TemplateResponse(request, "conversations.html", {
                "title": "Conversations",
                "agent_name": settings.agent_name,
                "conversations": [],
                "truncated": False,
                "error": str(exc),
            })

    connection = open_database()
    conversation_ids = [str(row["ConversationId"]) for row in rows[:500]]
    notes_by_id = load_conversation_notes(connection, app_insights.app_id, conversation_ids)
    override_ids = load_override_ids(connection, app_insights.app_id, settings.agent_name, conversation_ids)
    connection.close()
    conversations_with_notes = []
    for row in rows[:500]:
        item = dict(row)
        note = notes_by_id.get(str(row["ConversationId"]))
        item["NotePreview"] = note["notes"][:160] if note and note["notes"] else ""
        item["NoteFull"] = note["notes"] if note and note["notes"] else ""
        item["NoteUpdated"] = note["updated_at"] if note else None
        item["Edited"] = str(row["ConversationId"]) in override_ids
        conversations_with_notes.append(item)

    return templates.TemplateResponse(request, "conversations.html", {
        "title": "Conversations",
        "agent_name": settings.agent_name,
        "conversations": conversations_with_notes,
        "truncated": len(rows) > 500,
        "error": None,
    })


@router.get("/notes", include_in_schema=False)
def notes_redirect():
    return RedirectResponse("/conversations", status_code=302)


def build_evaluation_export(request: Request):
    conversation_ids = request.query_params.getlist("conversation_ids")
    if not conversation_ids:
        return None, ["Select at least one conversation."]
    if len(conversation_ids) > 100:
        return None, ["Select no more than 100 conversations."]

    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    app_insights = load_app_insights_config()
    if not settings.agent_name or not app_insights.app_id:
        return None, ["Configure an agent and Application Insights App ID first."]

    rows = []
    issues = []
    try:
        for conversation_id in dict.fromkeys(conversation_ids):
            connection = open_database()
            override = load_override(connection, app_insights.app_id, settings.agent_name, conversation_id)
            connection.close()
            if override:
                if override["issues"]:
                    issues.append(f"{conversation_id}: saved override is invalid: {'; '.join(override['issues'])}")
                else:
                    rows.append(override["payload"])
                continue

            data = load_conversation(
                ApplicationInsightsClient(),
                app_insights.app_id,
                conversation_id,
            )
            result = build_golden_dataset(data)
            if result["issues"]:
                issues.append(f"{conversation_id}: {'; '.join(result['issues'])}")
            elif result["data"] is not None:
                rows.append(result["data"])
    except ValueError as exc:
        issues.append(str(exc))
    except TelemetryError as exc:
        issues.append(str(exc))
    return rows, issues


@router.get("/conversations/export-preview")
def conversation_export_preview(request: Request):
    rows, issues = build_evaluation_export(request)
    if issues:
        return JSONResponse({"detail": "; ".join(issues), "rows": rows or []}, status_code=422)
    return rows


@router.get("/conversations/export.jsonl")
def conversation_export_jsonl(request: Request):
    rows, issues = build_evaluation_export(request)
    if issues:
        return JSONResponse({"detail": "; ".join(issues)}, status_code=422)
    if not rows:
        return JSONResponse({"detail": "No valid evaluation rows were generated."}, status_code=422)

    text = "".join(
        json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
        for row in rows
    )
    response = PlainTextResponse(text, media_type="application/x-ndjson")
    response.headers["Content-Disposition"] = "attachment; filename*=UTF-8''evaluation-dataset.jsonl"
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/conversations/{conversation_id}", include_in_schema=False)
def conversation_redirect(conversation_id: str):
    return RedirectResponse(f"/conversations/{quote(conversation_id, safe='')}/trace", status_code=302)


@router.get("/conversations/{conversation_id}/trace", response_class=HTMLResponse)
def conversation_trace(request: Request, conversation_id: str):
    connection = open_database()
    settings = load_settings(connection)
    app_insights = load_app_insights_config()
    note = load_conversation_note(connection, app_insights.app_id, conversation_id)
    connection.close()
    if not settings.agent_name or not app_insights.app_id:
        return RedirectResponse("/settings", status_code=302)

    context = {
        "title": "Trace",
        "conversation_id": conversation_id,
        "agent_name": settings.agent_name,
        "note": note,
        "traces": [],
        "truncated": False,
        "error": None,
        "raw_telemetry_text": None,
    }
    status_code = 200
    try:
        data = load_conversation(
            ApplicationInsightsClient(), app_insights.app_id, conversation_id
        )
        context["traces"] = build_trace_view(data)
        raw_telemetry = {
            "traces": data.get("traces", []),
            "spans": data.get("spans", []),
            "content": data.get("content", []),
        }
        context["raw_telemetry_text"] = json.dumps(raw_telemetry, ensure_ascii=False, indent=2, allow_nan=False)
        context["truncated"] = data["truncated"]
    except ValueError as exc:
        context["error"] = str(exc)
        status_code = 400
    except TelemetryError as exc:
        context["error"] = str(exc)
        status_code = 502

    response = templates.TemplateResponse(request, "trace.html", context, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/conversations/{conversation_id}/flow", response_class=HTMLResponse)
def conversation_flow(request: Request, conversation_id: str):
    connection = open_database()
    settings = load_settings(connection)
    app_insights = load_app_insights_config()
    note = load_conversation_note(connection, app_insights.app_id, conversation_id)
    connection.close()
    if not settings.agent_name or not app_insights.app_id:
        return RedirectResponse("/settings", status_code=302)

    context = {
        "title": "Flow",
        "conversation_id": conversation_id,
        "agent_name": settings.agent_name,
        "note": note,
        "traces": [],
        "truncated": False,
        "error": None,
    }
    status_code = 200
    try:
        data = load_conversation(
            ApplicationInsightsClient(), app_insights.app_id, conversation_id
        )
        context["traces"] = build_flow_view(data)
        context["truncated"] = data["truncated"]
    except ValueError as exc:
        context["error"] = str(exc)
        status_code = 400
    except TelemetryError as exc:
        context["error"] = str(exc)
        status_code = 502

    response = templates.TemplateResponse(request, "flow.html", context, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/conversations/{conversation_id}/dataset", response_class=HTMLResponse)
def conversation_dataset(request: Request, conversation_id: str):
    connection = open_database()
    settings = load_settings(connection)
    app_insights = load_app_insights_config()
    note = load_conversation_note(connection, app_insights.app_id, conversation_id)
    override = load_override(connection, app_insights.app_id, settings.agent_name, conversation_id)
    connection.close()
    if not settings.agent_name or not app_insights.app_id:
        return RedirectResponse("/settings", status_code=302)

    context = {
        "title": "Eval JSON",
        "conversation_id": conversation_id,
        "agent_name": settings.agent_name,
        "note": note,
        "dataset": None,
        "dataset_text": None,
        "override_text": None,
        "override_updated_at": None,
        "has_override": False,
        "instruction_status": None,
        "issues": [],
        "warnings": [],
        "tool_calls": 0,
        "error": None,
    }
    status_code = 200
    try:
        data = load_conversation(
            ApplicationInsightsClient(), app_insights.app_id, conversation_id
        )
        result = build_golden_dataset(data)
        context["issues"] = result["issues"]
        context["warnings"] = result["notes"]
        context["turns"] = result["turns"]
        if not result["issues"]:
            dataset = result["data"]
            context["dataset"] = dataset
            context["dataset_text"] = json.dumps(dataset, ensure_ascii=False, indent=2, allow_nan=False)
            instruction_messages = [
                message for message in dataset["messages"]
                if isinstance(message, dict) and message.get("role") in ("system", "developer")
            ]
            context["instruction_status"] = (
                "Instruction message recorded in App Insights."
                if instruction_messages
                else "No developer or system instruction is recorded in App Insights for this conversation."
            )
            if override and not override["issues"]:
                context["override_text"] = override["payload_text"]
                context["override_updated_at"] = override["updated_at"]
                context["has_override"] = True
            else:
                context["override_text"] = context["dataset_text"]
            context["tool_calls"] = sum(
                1
                for message in dataset["messages"]
                if isinstance(message, dict)
                for part in (message.get("content") if isinstance(message.get("content"), list) else [])
                if isinstance(part, dict) and part.get("type") == "tool_call"
            )
        else:
            status_code = 422
    except ValueError as exc:
        context["error"] = str(exc)
        status_code = 400
    except TelemetryError as exc:
        context["error"] = str(exc)
        status_code = 502

    response = templates.TemplateResponse(request, "dataset.html", context, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/conversations/{conversation_id}/dataset.jsonl")
def conversation_dataset_jsonl(conversation_id: str):
    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    app_insights = load_app_insights_config()
    if not settings.agent_name or not app_insights.app_id:
        return RedirectResponse("/settings", status_code=302)

    try:
        data = load_conversation(
            ApplicationInsightsClient(), app_insights.app_id, conversation_id
        )
        connection = open_database()
        override = load_override(connection, app_insights.app_id, settings.agent_name, conversation_id)
        connection.close()
        if override:
            if override["issues"]:
                return JSONResponse({"detail": f"Saved override is invalid: {'; '.join(override['issues'])}"}, status_code=422)
            text = json.dumps(override["payload"], ensure_ascii=False, allow_nan=False) + "\n"
        else:
            result = build_golden_dataset(data)
            if result["issues"]:
                return JSONResponse({"detail": "; ".join(result["issues"])}, status_code=422)
            text = json.dumps(result["data"], ensure_ascii=False, allow_nan=False) + "\n"
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    except TelemetryError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)

    filename = f"{conversation_id}.jsonl"
    response = PlainTextResponse(text, media_type="application/x-ndjson")
    response.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
    return response


@router.put("/conversations/{conversation_id}/dataset-override")
def save_conversation_dataset_override(conversation_id: str, payload: dict):
    payload_text = payload.get("payload")
    if not isinstance(payload_text, str):
        return JSONResponse({"detail": "Payload must be a string."}, status_code=400)
    if len(conversation_id) > 200 or not conversation_id.isprintable():
        return JSONResponse({"detail": "Invalid conversation ID."}, status_code=400)
    if len(payload_text) > 100000:
        return JSONResponse({"detail": "Payload must be at most 100,000 characters."}, status_code=400)

    connection = open_database()
    settings = load_settings(connection)
    app_insights = load_app_insights_config()
    if not settings.agent_name or not app_insights.app_id:
        connection.close()
        return JSONResponse({"detail": "App settings are incomplete."}, status_code=400)

    result = save_override(connection, app_insights.app_id, settings.agent_name, conversation_id, payload_text)
    connection.close()
    if result["issues"]:
        return JSONResponse({"detail": "; ".join(result["issues"])}, status_code=422)
    return {"payload": result["payload"], "updated_at": result["updated_at"]}


@router.delete("/conversations/{conversation_id}/dataset-override")
def reset_conversation_dataset_override(conversation_id: str):
    if len(conversation_id) > 200 or not conversation_id.isprintable():
        return JSONResponse({"detail": "Invalid conversation ID."}, status_code=400)

    connection = open_database()
    settings = load_settings(connection)
    app_insights = load_app_insights_config()
    if not settings.agent_name or not app_insights.app_id:
        connection.close()
        return JSONResponse({"detail": "App settings are incomplete."}, status_code=400)

    reset_override(connection, app_insights.app_id, conversation_id)
    connection.close()
    return {"has_override": False}


@router.get("/conversations/{conversation_id}/raw.json")
def conversation_raw_json(conversation_id: str):
    connection = open_database()
    settings = load_settings(connection)
    connection.close()
    app_insights = load_app_insights_config()
    if not settings.agent_name or not app_insights.app_id:
        return RedirectResponse("/settings", status_code=302)

    try:
        data = load_conversation(
            ApplicationInsightsClient(), app_insights.app_id, conversation_id
        )
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    except TelemetryError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)

    raw_telemetry = {
        "traces": data.get("traces", []),
        "spans": data.get("spans", []),
        "content": data.get("content", []),
    }
    text = json.dumps(raw_telemetry, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    filename = f"{conversation_id}-raw.json"
    response = PlainTextResponse(text, media_type="application/json")
    response.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
    response.headers["Cache-Control"] = "no-store"
    return response


@router.put("/conversations/{conversation_id}/notes")
def save_conversation_notes(conversation_id: str, payload: dict):
    notes = payload.get("notes")
    if not isinstance(notes, str):
        return JSONResponse({"detail": "Notes must be a string."}, status_code=400)
    if len(conversation_id) > 200 or not conversation_id.isprintable():
        return JSONResponse({"detail": "Invalid conversation ID."}, status_code=400)
    if len(notes) > 10000:
        return JSONResponse({"detail": "Notes must be at most 10,000 characters."}, status_code=400)

    connection = open_database()
    settings = load_settings(connection)
    app_insights = load_app_insights_config()
    if not settings.agent_name or not app_insights.app_id:
        connection.close()
        return JSONResponse({"detail": "App settings are incomplete."}, status_code=400)

    if not notes:
        connection.execute(
            "DELETE FROM conversation_notes WHERE app_id = ? AND conversation_id = ?",
            (app_insights.app_id, conversation_id),
        )
        connection.commit()
        connection.close()
        return {"notes": "", "updated_at": None}

    connection.execute(
        "INSERT INTO conversation_notes "
        "(app_id, agent_name, conversation_id, notes, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, datetime('now'), datetime('now')) "
        "ON CONFLICT(app_id, conversation_id) DO UPDATE SET "
        "agent_name = excluded.agent_name, notes = excluded.notes, updated_at = datetime('now')",
        (app_insights.app_id, settings.agent_name, conversation_id, notes),
    )
    connection.commit()
    row = connection.execute(
        "SELECT updated_at FROM conversation_notes WHERE app_id = ? AND conversation_id = ?",
        (app_insights.app_id, conversation_id),
    ).fetchone()
    connection.close()
    return {"notes": notes, "updated_at": row["updated_at"]}
