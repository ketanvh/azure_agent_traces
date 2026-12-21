# Agent Traces

Utilities for exploring Microsoft Foundry and Fabric agent conversations recorded in Azure Application Insights. This repository contains focused Jupyter notebooks and a local web app for reviewing conversations and preparing evaluation datasets.

## Contents

- `notebooks/foundry_trace_appinsights_only.ipynb` queries one Application Insights application and displays recorded traces, spans, and conversation content.
- `notebooks/foundry_conversation_flow.ipynb` reconstructs a conversation as a chronological flow, including agent tool calls and recorded generated SQL.
- `notebooks/foundry_golden_dataset.ipynb` prepares a manually reviewed JSONL evaluation record for a conversation.
- `conversation_review_app/` is a local FastAPI application for browsing conversations, inspecting traces and flows, taking notes, and exporting reviewed evaluation data. See its [README](conversation_review_app/README.md) for app-specific details.
- `old/` contains archived notebooks and examples; it is not part of the current workflow.

## Prerequisites

- Python 3.11 or newer
- Azure CLI, signed in with access to the relevant Application Insights application
- The Application Insights **Application ID** (not the instrumentation key)
- Jupyter support in VS Code or another Jupyter environment to run the notebooks

The notebooks use `DefaultAzureCredential`, which can authenticate through Azure CLI, a supported IDE credential, or a managed identity. If your tenant requires it, sign in with `az login --tenant <tenant-id>`.

## Install

From the repository root, create and activate a virtual environment, then install the shared dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

On macOS or Linux, activate the environment with:

```bash
source .venv/bin/activate
```

## Run a Notebook

1. Open a notebook under `notebooks/`.
2. In its configuration cell, set the Application Insights Application ID and conversation ID. An optional tenant ID can be supplied when needed.
3. Run the cells from top to bottom. Authenticate first with `az login` if you have not already signed in.

The notebooks query the Application Insights `dependencies` and `genAIContent` tables. Results depend on what was recorded in telemetry; missing messages or tool details cannot be reconstructed if they were not captured.

## Run the Review App

Create `conversation_review_app/.env` with the Application Insights Application ID:

```dotenv
APPLICATION_INSIGHTS_APP_ID=00000000-0000-0000-0000-000000000000
```

Then start the app from its directory:

```powershell
cd conversation_review_app
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. The app's Settings page selects an agent and a date range within the most recent 90 days. The detailed trace lookup after opening a conversation uses its conversation ID rather than that list-page date range.

Run the test suite from `conversation_review_app/`:

```powershell
..\.venv\Scripts\python.exe -m pytest -q
```

## Data and Privacy

Notebook and app output may contain prompts, responses, tool results, or generated SQL. Treat outputs and exported JSONL as sensitive, avoid committing them, and clear notebook outputs before sharing. The app stores settings, notes, and local dataset overrides in SQLite under `conversation_review_app/data/`; raw telemetry is queried from Application Insights and is not copied into that database.
