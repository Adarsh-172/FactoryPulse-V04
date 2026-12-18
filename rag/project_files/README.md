# FactoryPulse V0.5 application root (`rag/project_files`)

This directory contains the working FactoryPulse chatbot, the preserved V0.4
data-engineering pipeline, and the **V0.5 Agent Tools + Logs** layer (seven real LangChain
tools, a LangGraph workflow, a persistent SQLite action log and five evidence-based test
tasks). See the repository root [`README.md`](../../README.md) for the full project
documentation; the generated V0.5 runtime evidence is in
[`reports/V05_IMPLEMENTATION_REPORT.md`](reports/V05_IMPLEMENTATION_REPORT.md).

> **Provenance:** `data/maintenance_records.csv`, `data/incident_logs.csv` and
> `data/sensor_readings.csv` are **synthetic demonstration data**, not real factory history, not
> Week 3 data and not real sensor measurements. `data/FactoryPulse public client knowledge.pdf`
> is the original, unchanged product PDF. Detailed notice:
> [`data/DATA_PROVENANCE.md`](data/DATA_PROVENANCE.md).

## V0.5 at a glance

| Item | Result |
| --- | --- |
| Preserved V0.4 baseline | 4 sources, 54 chunks / SQLite rows / FAISS vectors, retrieval evaluation 10/10 Pass (100.0%) |
| Agent tools | 7 read-only LangChain `StructuredTool` functions over `rag_metadata` |
| Workflow | 7-node LangGraph `StateGraph` (`receive_question` -> `finalize_workflow`) |
| Action log | `agent_action_logs` in `data/processed/agent_action_logs.sqlite` (separate from the metadata DB) |
| Five evidence-based tasks | **5/5 Pass, 100.0%**, 5 logged tool calls, 35 action-log rows (latest report run `20261218T044256Z-9f93b5`) |
| Full test suite (V0.4 + V0.5) | **92 passed, 1 skipped** (latest run 33.94s; skip = live Groq test with no key) |
| Report answer mode | Deterministic offline formatter (no `GROQ_API_KEY` was configured); optional Groq wording path is unit-tested with a fake LLM |

### V0.5 architecture

```
POST /agent  (server.py)
      |
      v
LangGraph StateGraph (agent/graph.py)
  receive_question -> understand_intent -> select_tool -> execute_tool
        -> process_result -> generate_answer -> finalize_workflow
      |                     |                       |
      |        LangChain StructuredTool      deterministic grounded formatter
      |        (agent/tools.py)              (offline; always available)
      |                     |                       ^
      |                     v                       |
      |        read-only SQLite (mode=ro)      ChatGroq (only if GROQ_API_KEY)
      |        data/processed/rag_metadata.sqlite
      |        table: rag_metadata
      |
      +--> every workflow node + every actual tool invocation
           -> ActionLogger (agent/logger.py)
           -> data/processed/agent_action_logs.sqlite (table: agent_action_logs)

GET /agent/logs  -> reads the same persistent action-log table
```

The metadata database is opened read-only and all tools execute parameterised `SELECT`
queries only. The action log is a **separate SQLite file** so rebuilding the V0.4 metadata
database (which deletes/recreates `rag_metadata.sqlite`) never erases audit history.

### The seven agent tools (`agent/tools.py`)

| Tool | Inputs | Returns |
| --- | --- | --- |
| `get_machine_details` | `machine_id` | Machine type, record counts by source, date range, latest sensor status, recent records; `found=false` for unknown IDs |
| `get_machine_status` | `machine_id` | Overall sensor status (`alarm` > `warning` > `normal`), latest reading per metric (vibration/temperature/pressure), reading count |
| `get_incident_history` | optional `machine_id`, `limit` 1-200 | Incident IDs, dates, severity, description, root cause, corrective action, reporter, status |
| `get_maintenance_history` | optional `machine_id`, `limit` 1-200 | Maintenance IDs, dates, maintenance type, activity, findings, corrective action, technician, status |
| `search_factory_records` | `query` 1-300 chars, `limit` 1-50 | Phrase search then AND-keyword fallback across all metadata chunks, with source/date/category/machine/snippet |
| `get_incident_summary` | none | Factory-wide incident total, counts by machine, severity, status and category, date range |
| `get_machine_incident_count` | optional `machine_id` | Incident count for one machine, or per-machine counts and total for the factory |

All tools validate inputs, return structured dictionaries (`ok`, `found`, `tool`, `message`,
plus data), report missing records as `found=false` and invalid inputs as `ok=false` with an
`error` message, and never invent records.

### LangGraph workflow and action logging

| Node | Logged `agent_step` |
| --- | --- |
| `receive_question` | `received_question` |
| `understand_intent` | `intent_understood` |
| `select_tool` | `tool_selected` |
| `execute_tool` | `tool_execution` (one row per actual tool call, `success` or `error`) |
| `process_result` | `result_processed` |
| `generate_answer` | `answer_generated` (plus `llm_generation_error` if the optional LLM call fails and the deterministic formatter is used) |
| `finalize_workflow` | `workflow_complete` |

A successful question makes exactly 7 log rows, one of which is `tool_execution`. For the
five-task report run that means 5 expected tool calls, 5 logged `tool_execution` rows, a
per-task sum of 5, and 35 rows in total (30 non-tool workflow steps).

Action-log schema (`agent_action_logs_schema.sql`; also copied to
`reports/v05_agent_action_logs_schema.sql`):

```sql
CREATE TABLE IF NOT EXISTS agent_action_logs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    task_id       TEXT,
    timestamp     TEXT NOT NULL,
    agent_step    TEXT NOT NULL,
    tool_name     TEXT,
    tool_input    TEXT,
    tool_output   TEXT,
    status        TEXT NOT NULL CHECK (status IN ('success', 'error')),
    error_message TEXT,
    CHECK (length(trim(session_id)) > 0),
    CHECK (length(trim(agent_step)) > 0)
);
-- indexes on session_id, task_id, timestamp, agent_step
```

`ActionLogger` (`agent/logger.py`) provides `log_action`, `get_logs_by_session`,
`get_logs_by_task`, `get_recent_actions`, `display_recent_actions`, `count_logs`,
`count_tool_calls`, `integrity_check`, `scan_for_secrets` and `table_columns`. Each row
stores the actual tool input/output JSON. API keys are never passed to the logger and
credential-looking keys/patterns are redacted before storage as defence in depth.

### Environment

Copy `.env.example` to `.env` and set values locally (`.env` is git-ignored and never shipped):

| Variable | Required? | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | Optional for the offline agent; required for live Groq wording | Existing V0.4 Groq key; also used by the optional V0.5 LLM answer path |
| `FACTORYPULSE_AGENT_LOG_DB` | Optional | Override the action-log SQLite path (default `data/processed/agent_action_logs.sqlite`) |

`requirements.txt` already pins compatible LangChain/LangGraph packages
(`langgraph==1.2.21`, `langchain==1.5.0`, `langchain-core==1.8.0`,
`langchain-groq==1.1.3`, `pydantic==2.14.3`); no dependency change was needed.

## Install, run and test

From this directory with your environment activated (or use the project venv at
`..\..\.venv\Scripts\python.exe`):

```powershell
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt   # adds pytest
Copy-Item .env.example .env                    # then set GROQ_API_KEY for live Groq calls
python server.py                               # http://localhost:8000
```

The website UI and V0.4 `/chat` RAG endpoint are unchanged. V0.5 adds separate agent routes:

| Method & path | Request | Response |
| --- | --- | --- |
| `GET /` | - | Chat UI (`index.html`) |
| `GET /health` | - | `{"status": "ok"}` |
| `POST /chat` | JSON `{"message": "..."}` (1-1000 chars) | `{"answer": "..."}` (unchanged V0.4 RAG) |
| `POST /agent` | JSON `{"message": "...", "session_id": "optional", "task_id": "optional"}` | `answer`, `session_id`, `task_id`, `intent`, `tool_name`, `tool_input`, `status`, `llm_used`, `tool_call_count`, `action_log_ids` |
| `GET /agent/logs` | optional query `session_id`, `task_id`, `limit` (1-500, default 50) | `{"count": N, "logs": [...]}` with parsed JSON inputs/outputs |

PowerShell examples (with the server running):

```powershell
# V0.4 RAG endpoint (unchanged)
$body = @{ message = "What abnormal vibration reading was recorded on PRESS-01 on 29 September 2026?" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/chat -ContentType "application/json" -Body $body

# V0.5 agent endpoint
$agentBody = @{ message = "List the incident history for CNC-02."; session_id = "demo-session"; task_id = "demo-task" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/agent -ContentType "application/json" -Body $agentBody

# Read the persisted actions for that session
Invoke-RestMethod -Uri "http://localhost:8000/agent/logs?session_id=demo-session&limit=20"

# Unknown machine -> honest "cannot find" answer, no invented data
$missing = @{ message = "Tell me everything about machine ZZZ-99." } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/agent -ContentType "application/json" -Body $missing
```

`GET /agent/logs` returns parsed `tool_input`/`tool_output` where stored values are JSON, plus
the raw strings. Validation/error responses follow the V0.4 pattern (`415` non-JSON, `413`
empty/too-large body, `400` invalid JSON or fields, `404` unknown path, `503` service
unavailable).

### Commands

```powershell
# V0.4 RAG pipeline (preserved; unchanged)
python data_cleaning.py              # clean, chunk, write CSV + SQLite + cleaning reports
python ingest.py                     # cleaning + embeddings + FAISS + metadata verification
python metadata_store.py --verify    # CSV <-> SQLite parity, indexes, integrity
python retrieval_evaluation.py       # 10-question retrieval evaluation (10/10 Pass)
python vibration_gap_analysis.py     # before/after vibration retrieval analysis

# V0.5 agent tasks and reports
python run_v05_tests.py              # run the five tasks, write CSV/JSON/SQL/report/terminal evidence
python run_v05_tests.py --use-llm    # only when GROQ_API_KEY is configured

# Automated tests (V0.4 + V0.5)
python -m pytest tests -q
python chatbot.py                    # V0.4 CLI check (type "exit" to quit)
```

`run_v05_tests.py` executes the real agent against `data/processed/rag_metadata.sqlite`,
derives expected values with independent SQL, and writes:

- `reports/v05_test_results.csv`
- `reports/v05_test_results.json`
- `reports/v05_action_logs.csv`
- `reports/v05_agent_action_logs_schema.sql`
- `reports/V05_IMPLEMENTATION_REPORT.md`
- `reports/v05_terminal_evidence.txt`

### Latest recorded results

- **V0.5 agent tasks:** 5/5 Pass, 0 Fail, 100.0% pass rate; 5 expected tool calls, 5 logged
  `tool_execution` rows, per-task sum 5 (consistent); 35 action-log rows in the run
  (30 non-tool workflow steps); SQLite integrity `ok`; secret scan clean. Run ID
  `20261218T044256Z-9f93b5`.
- **Per-task outcome:** T01 PRESS-01 details 17/4/5/8 Pass; T02 CNC-02 incidents INC-005,
  INC-008 Pass; T03 PUMP-03 maintenance MNT-005, MNT-011 Pass; T04 factory summary total 12
  with matching machine/severity/status totals Pass; T05 ZZZ-99 missing record honest refusal
  Pass.
- **Combined test suite:** 92 passed, 1 skipped (49 V0.4 + 43 V0.5; the skip is the existing
  live Groq test because no `GROQ_API_KEY` is configured), latest run 33.94s.
- **V0.4 verification after V0.5 changes:** `metadata_store.py --verify` reports 54 CSV / 54
  SQLite, fields/IDs match, integrity `ok`; retrieval evaluation remains 10/10 Pass (100.0%).
- **Persistent log database:** `data/processed/agent_action_logs.sqlite` now holds 70 rows
  from two recorded report sessions (35 each); each report shows only its own session's rows.

### Known limitations

1. All machine/incident/maintenance/sensor records are synthetic demonstration data, not real
   factory history or real sensor measurements.
2. No `GROQ_API_KEY` was available for the recorded runs, so answers came from the
   deterministic grounded formatter. The optional Groq answer path and fallback are covered
   with a fake LLM, but live wording/latency was not verified.
3. Intent routing is deterministic rule-based logic (phrases + machine-ID regex), not a
   general NLU model; unsupported questions fall back to keyword search and answer honestly.
4. The action log is a separate SQLite database from `rag_metadata.sqlite` so metadata
   rebuilds cannot erase audit history; cross-database joins are not supported.
5. `/agent` and `/agent/logs` are local demonstration APIs without authentication or rate
   limiting; add those controls before exposing them publicly.
6. The five tasks are evidence-based checks against a 54-chunk demo corpus, not an unbiased
   benchmark.
