# Conversation Review App

Local FastAPI app for reviewing Foundry agent conversations stored in Application Insights.

## Prerequisites

- Python 3.11+
- Azure CLI logged in with access to the Application Insights resource
- The Application Insights Application ID

## Setup

From the workspace root:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.vent3-14\Scripts\Activate.ps1
cd conversation_review_app
pip install -e .[dev]
```

Create `.env` in the application folder:

```dotenv
APPLICATION_INSIGHTS_APP_ID=00000000-0000-0000-0000-000000000000
TENANT_ID=
AGENT_NAME=Agent-Fabric-IQ
```

Set `AGENT_NAME` to the exact `gen_ai.agent.name` value used in telemetry.

## Run

```powershell
.\run.ps1
```

Open http://127.0.0.1:8000.

## Main workflows

- `/conversations` lists conversations within the selected start and end dates, limited to the most recent 90 days.
- The checkbox export builds a Foundry evaluation JSONL preview. `Download JSONL` exports one row per selected conversation.
- `/conversations/{id}/trace` shows spans and raw telemetry details.
- `/conversations/{id}/flow` shows the turn-by-turn tool flow.
- `/conversations/{id}/dataset` shows the read-only Eval JSON page. Editing controls and the Edited JSON view are hidden and can be re-enabled later.
- Edited JSON overrides, retained for future re-enablement, are validated against the Foundry evaluation messages schema before saving.
- Reset restores the generated payload and removes the local override.

## Data storage

SQLite data is stored in `data/app.db`.

Back it up while the app is stopped:

```powershell
Copy-Item data\app.db data\app-backup.db
```

Only settings, notes, and Edited JSON payload overrides are stored locally. Raw telemetry is not copied into SQLite.

## Adding a field

1. Add a numbered migration under `app/migrations/`.
2. Update the repository module that owns the field.
3. Add focused tests.
4. Run `pytest -q`.

## Security

The app binds locally and serves only the loopback host. Mutating requests require same-origin browser headers and JSON content for JSON APIs. Telemetry and note pages send `no-store` caching headers.

## Troubleshooting

- **Access denied:** run `az login` and verify Azure CLI access to the Application Insights resource.
- **No conversations:** confirm the App ID, agent name, and selected date range.
- **Ingestion delay:** telemetry can take several minutes to appear.
- **Missing developer/system message:** the source trace may not have recorded it. The Dataset page reports this explicitly.
- **No trace for a selected conversation:** verify the conversation ID; Trace/Flow/Dataset lookup uses the conversation ID and a ±12-hour trace window, not the Conversations list lookback.
