import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv


ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
load_dotenv(ENV_PATH)
MAX_LOOKBACK_DAYS = 90


def _today_utc() -> date:
    return datetime.now(timezone.utc).date()


def _default_start_date() -> str:
    return (_today_utc() - timedelta(days=29)).isoformat()


def _default_end_date() -> str:
    return _today_utc().isoformat()


@dataclass
class Settings:
    agent_name: str = ""
    start_date: str = field(default_factory=_default_start_date)
    end_date: str = field(default_factory=_default_end_date)


@dataclass
class AppInsightsConfig:
    app_id: str


def load_app_insights_config() -> AppInsightsConfig:
    import os

    return AppInsightsConfig(
        app_id=os.getenv("APPLICATION_INSIGHTS_APP_ID", "").strip(),
    )


def load_settings(connection: sqlite3.Connection) -> Settings:
    rows = connection.execute("SELECT key, value FROM settings").fetchall()
    stored = {row["key"]: row["value"] for row in rows}
    today = _today_utc()

    if "start_date" in stored and "end_date" in stored:
        start_date = stored["start_date"]
        end_date = stored["end_date"]
    else:
        try:
            legacy_days = min(MAX_LOOKBACK_DAYS, max(1, int(stored.get("lookback_days", "30"))))
        except ValueError:
            legacy_days = 30
        start_date = (today - timedelta(days=legacy_days - 1)).isoformat()
        end_date = today.isoformat()

    return Settings(
        agent_name=stored.get("agent_name", ""),
        start_date=start_date,
        end_date=end_date,
    )


def validate_settings(agent_name: str, start_date: str, end_date: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    agent_name = agent_name.strip()
    if not 1 <= len(agent_name) <= 200:
        errors["agent_name"] = "Agent name must be between 1 and 200 characters."

    parsed_start = None
    parsed_end = None
    try:
        parsed_start = date.fromisoformat(start_date)
    except ValueError:
        errors["start_date"] = "Enter a valid start date."
    try:
        parsed_end = date.fromisoformat(end_date)
    except ValueError:
        errors["end_date"] = "Enter a valid end date."

    if parsed_start and parsed_end:
        if parsed_start > parsed_end:
            errors["end_date"] = "End date must be on or after the start date."
        elif parsed_end > _today_utc():
            errors["end_date"] = "End date cannot be in the future."
        elif parsed_start < _today_utc() - timedelta(days=MAX_LOOKBACK_DAYS - 1):
            errors["start_date"] = "Start date must be within the last 90 days."
        elif (parsed_end - parsed_start).days >= MAX_LOOKBACK_DAYS:
            errors["end_date"] = "Date range must not exceed 90 days."

    return errors


def save_settings(connection: sqlite3.Connection, settings: Settings) -> None:
    values = {
        "agent_name": settings.agent_name,
        "start_date": settings.start_date,
        "end_date": settings.end_date,
    }
    connection.executemany(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        [(key, value) for key, value in values.items()],
    )
    connection.commit()

