import sqlite3
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
load_dotenv(ENV_PATH)


@dataclass
class Settings:
    agent_name: str = ""
    lookback_days: int = 30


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

    return Settings(
        agent_name=stored.get("agent_name", ""),
        lookback_days=int(stored.get("lookback_days", "30")),
    )


def validate_settings(agent_name: str, lookback_days: int) -> dict[str, str]:
    errors: dict[str, str] = {}
    agent_name = agent_name.strip()
    if not 1 <= len(agent_name) <= 200:
        errors["agent_name"] = "Agent name must be between 1 and 200 characters."

    if not 1 <= lookback_days <= 90:
        errors["lookback_days"] = "Lookback days must be between 1 and 90."

    return errors


def save_settings(connection: sqlite3.Connection, settings: Settings) -> None:
    values = {
        "agent_name": settings.agent_name,
        "lookback_days": str(settings.lookback_days),
    }
    connection.executemany(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        [(key, value) for key, value in values.items()],
    )
    connection.commit()

