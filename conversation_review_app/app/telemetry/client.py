import time
from typing import Any

import requests
from azure.identity import DefaultAzureCredential


class TelemetryError(RuntimeError):
    pass


class AuthError(TelemetryError):
    pass


class AppNotFound(TelemetryError):
    pass


class Throttled(TelemetryError):
    pass


class QueryError(TelemetryError):
    pass


class ApplicationInsightsClient:
    def __init__(self, credential: Any | None = None, session: Any | None = None) -> None:
        self.credential = credential or DefaultAzureCredential()
        self.session = session or requests.Session()

    def query(self, app_id: str, kql: str, tenant_id: str = "", timespan_hours: int = 24) -> list[dict[str, Any]]:
        try:
            token = self.credential.get_token(
                "https://api.applicationinsights.io/.default"
            )
        except Exception as exc:
            raise AuthError("Authentication failed. Run az login.") from exc

        url = f"https://api.applicationinsights.io/v1/apps/{app_id}/query"
        headers = {"Authorization": f"Bearer {token.token}"}
        payload = {"query": kql, "timespan": f"PT{timespan_hours}H"}

        for attempt in range(3):
            try:
                response = self.session.post(url, headers=headers, json=payload, timeout=120)
            except requests.RequestException as exc:
                raise QueryError("Application Insights request failed.") from exc

            if response.status_code == 404:
                raise AppNotFound("Application Insights application was not found.")
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                if response.status_code == 429:
                    raise Throttled("Application Insights was throttled. Try again later.")
                raise QueryError("Application Insights query failed.")
            if response.status_code >= 400:
                raise QueryError("Application Insights query failed.")

            result = response.json()
            if "error" in result:
                raise QueryError("Application Insights returned an incomplete result.")

            tables = result.get("tables", [])
            if len(tables) != 1:
                raise QueryError("Application Insights returned an unexpected result shape.")

            table = tables[0]
            columns = [column["name"] for column in table["columns"]]
            return [dict(zip(columns, row, strict=True)) for row in table["rows"]]

        raise QueryError("Application Insights query failed.")
