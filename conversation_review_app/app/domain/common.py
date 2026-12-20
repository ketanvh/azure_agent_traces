import json
import math
from datetime import datetime, timezone
from typing import Any


def decode(value: Any) -> Any:
    if value is None or isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


def property_bag(value: Any) -> dict:
    value = decode(value)
    return value if isinstance(value, dict) else {}


def present(value: Any) -> str:
    value = decode(value)
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    return str(value)


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


def duration_ms(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, result) if math.isfinite(result) else 0.0
