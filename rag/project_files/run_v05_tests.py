"""Run the five V0.5 agent tasks and generate the evidence reports.

Usage (from ``rag/project_files``)::

    python run_v05_tests.py
    python run_v05_tests.py --use-llm     # only if GROQ_API_KEY is configured

Outputs in ``reports/``:

* ``v05_test_results.csv``
* ``v05_test_results.json``
* ``v05_action_logs.csv``
* ``V05_IMPLEMENTATION_REPORT.md``
* ``v05_terminal_evidence.txt`` (practical terminal evidence)
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.graph import FactoryPulseAgent
from agent.logger import ActionLogger
from agent.task_suite import TASKS, run_task_suite, summarize

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "data" / "processed" / "rag_metadata.sqlite"
DEFAULT_REPORTS_DIR = BASE_DIR / "reports"

LIMITATIONS = [
    "All CSV records are synthetic demonstration data (`data_origin = synthetic_demo`), not real factory history or real sensor measurements.",
    "The five tasks are authored for this 54-chunk demonstration corpus; they are evidence-based checks, not an unbiased benchmark.",
    "No `GROQ_API_KEY` was present in the environment used to generate this report, so the agent ran in deterministic offline mode. The live Groq answer path is implemented and unit-tested with a fake LLM, but its real wording/latency was not verified here.",
    "Intent selection is rule-based and deterministic. It covers the required questions and common phrasings, but it is not a general natural-language classifier.",
    "The action log database is separate from `rag_metadata.sqlite` so V0.4 metadata rebuilds cannot delete audit history. This means logs are not in the same SQLite file as the metadata table.",
    "The HTTP `/agent` endpoint is a local demonstration API with no authentication or rate limiting; do not expose it publicly without adding those controls.",
]

IMPROVEMENTS = [
    "Added seven read-only, parameterised SQL tools registered as real LangChain `StructuredTool` objects with descriptions and Pydantic argument schemas.",
    "Added a real LangGraph `StateGraph` workflow with seven nodes and per-step logging.",
    "Added a persistent `agent_action_logs` SQLite table with session/task retrieval, recent-action display, integrity checking and secret redaction.",
    "Added five evidence-based tasks whose expected values are derived from independent SQL, plus an automated report generator.",
    "Preserved the V0.4 `/chat` RAG endpoint, UI, FAISS index, metadata schema and all existing tests.",
    "Added `/agent` and `/agent/logs` HTTP routes without changing `/`, `/health` or `/chat`.",
]


def _json(value: Any, indent: int = 2) -> str:
    return json.dumps(value, indent=indent, ensure_ascii=False, default=str)


def _cell(value: Any, limit: int = 220) -> str:
    text = " ".join(str(value if value is not None else "").split())
    text = text.replace("|", "\\|")
    if len(text) > limit:
        return text[: limit - 3].rstrip() + "..."
    return text


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(value) for value in row) + " |")
    return "\n".join(lines)


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json(payload) + "\n", encoding="utf-8")


def _build_markdown(
    *,
    run_id: str,
    session_id: str,
    records: list[dict],
    summary: dict,
    logs: list[dict],
    tool_logs: list[dict],
    integrity: str,
    secrets: list[str],
    consistency: bool,
    llm_mode: str,
    db_path: Path,
    log_db_path: Path,
    reports_dir: Path,
) -> str:
    lines: list[str] = []
    add = lines.append
    add("# FactoryPulse V0.5 - Agent Tools + Logs: Test Report")
    add("")
    add(f"- **Generated:** {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    add(f"- **Run ID:** `{run_id}`")
    add(f"- **Session ID:** `{session_id}`")
    add(f"- **Metadata database:** `{db_path}`")
    add(f"- **Action-log database:** `{log_db_path}`")
    add(f"- **Answer mode:** {llm_mode}")
    add("")

    add("## 1. Summary")
    add("")
    add(
        _md_table(
            ["Metric", "Value"],
            [
                ["Total test tasks", summary["total_tasks"]],
                ["Passed tasks", summary["passed"]],
                ["Failed tasks", summary["failed"]],
                ["Pass rate", f"{summary['pass_rate']:.1f}%"],
                ["Tool calls expected (1 per task)", summary["total_tasks"]],
                ["Tool calls logged (`tool_execution` rows)", len(tool_logs)],
                ["Tool-call count consistency", "PASS" if consistency else "FAIL"],
                ["Total action-log rows", len(logs)],
                ["Workflow-step rows (non-tool)", len(logs) - len(tool_logs)],
                ["Action-log SQLite integrity", integrity],
                ["Secrets found in logs", "none" if not secrets else ", ".join(secrets)],
            ],
        )
    )
    add("")

    add("## 2. Test results")
    add("")
    add(
        _md_table(
            ["Test ID", "Category", "Expected tool", "Actual tool", "Result"],
            [
                [
                    record["test_id"],
                    record["category"],
                    record["expected_tool"],
                    record["actual_tool"],
                    f"**{record['pass_fail']}**",
                ]
                for record in records
            ],
        )
    )
    add("")

    add("## 3. Per-task evidence")
    add("")
    for record in records:
        add(f"### {record['test_id']} - {record['category']} ({record['pass_fail']})")
        add("")
        add(f"**Question:** {record['question']}")
        add("")
        add(f"**Expected tool:** `{record['expected_tool']}`  ")
        add(f"**Actual tool:** `{record['actual_tool']}`  ")
        add(f"**Task ID:** `{record['task_id']}`")
        add("")
        add("**Expected result (derived from SQL):**")
        add("")
        add("```json")
        add(_json(record["expected_result"]))
        add("```")
        add("")
        add("**Actual answer:**")
        add("")
        add("> " + (record["actual_result"].get("answer") or "").replace("\n", "\n> "))
        add("")
        add("**Actual tool result:**")
        add("")
        add("```json")
        add(_json(record["actual_result"].get("tool_result")))
        add("```")
        add("")
        add("**Checks:**")
        add("")
        add(
            _md_table(
                ["Check", "Result"],
                [[name, "PASS" if value else "FAIL"] for name, value in record["checks"].items()],
            )
        )
        add("")
        add("**Action-log evidence:**")
        add("")
        add(
            _md_table(
                ["Log ID", "Step", "Tool", "Status", "Input", "Output"],
                [
                    [
                        item["id"],
                        item["agent_step"],
                        item["tool_name"],
                        item["status"],
                        item["tool_input"],
                        item["tool_output"],
                    ]
                    for item in record["action_log_evidence"]
                ],
            )
        )
        add("")
        add(f"**Result:** **{record['pass_fail']}**")
        add("")

    add("## 4. Tool execution details")
    add("")
    add(
        _md_table(
            ["Log ID", "Task ID", "Tool", "Status", "Input", "Output (truncated)"],
            [
                [
                    log["id"],
                    log["task_id"],
                    log["tool_name"],
                    log["status"],
                    log.get("tool_input"),
                    log.get("tool_output"),
                ]
                for log in tool_logs
            ],
        )
    )
    add("")

    add("## 5. Action-log verification")
    add("")
    add(f"- Rows in this run: **{len(logs)}**")
    add(f"- Actual tool invocations (`agent_step = 'tool_execution'`): **{len(tool_logs)}**")
    add(f"- Sum of per-task tool-call counts: **{summary['tool_calls_logged']}**")
    add(f"- Expected tool calls (one per task): **{summary['total_tasks']}**")
    add(
        "- Consistency: **"
        + ("PASS" if consistency else "FAIL")
        + "** (logged tool calls = per-task counts = one per task)"
    )
    add(f"- Workflow steps without a tool invocation: **{len(logs) - len(tool_logs)}**")
    add(f"- SQLite integrity check: **{integrity}**")
    add(f"- Secret scan: **{'clean' if not secrets else 'ISSUES: ' + ', '.join(secrets)}**")
    add("")
    add("Every row stores the actual tool input/output JSON; no API keys are written. The logger also redacts credential-looking values as a defence in depth.")
    add("")

    add("## 6. Action-log table schema")
    add("")
    add("```sql")
    add((BASE_DIR / "agent_action_logs_schema.sql").read_text(encoding="utf-8").rstrip())
    add("```")
    add("")

    add("## 7. Commands")
    add("")
    add("```powershell")
    add("cd rag\\project_files")
    add("..\\..\\.venv\\Scripts\\python.exe -W ignore run_v05_tests.py")
    add("..\\..\\.venv\\Scripts\\python.exe -W ignore -m pytest tests -q")
    add("..\\..\\.venv\\Scripts\\python.exe -W ignore server.py")
    add("```")
    add("")
    add("Example agent request:")
    add("")
    add("```powershell")
    add('$body = @{ message = "List the incident history for CNC-02." } | ConvertTo-Json')
    add('Invoke-RestMethod -Method Post -Uri http://localhost:8000/agent -ContentType "application/json" -Body $body')
    add("```")
    add("")

    add("## 8. Known limitations")
    add("")
    for item in LIMITATIONS:
        add(f"- {item}")
    add("")

    add("## 9. Improvements made")
    add("")
    for item in IMPROVEMENTS:
        add(f"- {item}")
    add("")

    add("## 10. Generated files")
    add("")
    for name in (
        "v05_test_results.csv",
        "v05_test_results.json",
        "v05_action_logs.csv",
        "v05_agent_action_logs_schema.sql",
        "V05_IMPLEMENTATION_REPORT.md",
        "v05_terminal_evidence.txt",
    ):
        add(f"- `{reports_dir / name}`")
    add("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the FactoryPulse V0.5 agent tasks and write evidence reports.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Metadata SQLite database.")
    parser.add_argument("--log-db", type=Path, default=None, help="Action-log SQLite database (default: env or data/processed/agent_action_logs.sqlite).")
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR, help="Report output directory.")
    parser.add_argument("--run-id", default=None, help="Stable run identifier (default: UTC timestamp + short UUID).")
    parser.add_argument("--use-llm", action="store_true", help="Use Groq for answer wording when GROQ_API_KEY is configured.")
    args = parser.parse_args(argv)

    run_id = args.run_id or (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    )
    session_id = f"v05-session-{run_id}"
    reports_dir = args.reports_dir
    reports_dir.mkdir(parents=True, exist_ok=True)

    logger = ActionLogger(args.log_db)
    agent = FactoryPulseAgent(log_db_path=str(logger.db_path), use_llm=args.use_llm)
    llm_mode = (
        f"Groq `{agent.llm.model_name}` (live key configured)"
        if agent.llm is not None
        else "Deterministic offline formatter (no GROQ_API_KEY configured)"
    )
    if args.use_llm and agent.llm is None:
        llm_mode += "; --use-llm was requested but no key was available"

    lines: list[str] = []
    def emit(text: str = "") -> None:
        lines.append(text)
        print(text)

    emit("FactoryPulse V0.5 - Agent Tools + Logs test run")
    emit(f"Run ID:   {run_id}")
    emit(f"Session:  {session_id}")
    emit(f"Metadata: {args.db}")
    emit(f"Log DB:   {logger.db_path}")
    emit(f"Mode:     {llm_mode}")
    emit("")

    records, _expected = run_task_suite(
        agent, args.db, session_id=session_id, run_id=run_id
    )
    logs = logger.get_logs_by_session(session_id, limit=5000)
    tool_logs = [log for log in logs if log["agent_step"] == "tool_execution"]
    summary = summarize(records)
    integrity = logger.integrity_check()
    secrets = logger.scan_for_secrets()
    consistency = (
        len(tool_logs) == summary["tool_calls_logged"] == summary["total_tasks"]
    )

    emit(
        f"{'Test':<5} {'Category':<26} {'Expected tool':<30} {'Actual tool':<30} Result"
    )
    emit("-" * 110)
    for record in records:
        emit(
            f"{record['test_id']:<5} {record['category']:<26} "
            f"{record['expected_tool']:<30} {str(record['actual_tool']):<30} {record['pass_fail']}"
        )
    emit("")
    emit(
        f"Total: {summary['total_tasks']} | Passed: {summary['passed']} | "
        f"Failed: {summary['failed']} | Pass rate: {summary['pass_rate']:.1f}%"
    )
    emit(
        f"Tool calls: expected {summary['total_tasks']} | logged {len(tool_logs)} | "
        f"per-task sum {summary['tool_calls_logged']} | consistent: {consistency}"
    )
    emit(f"Action-log rows: {len(logs)} (workflow steps without tools: {len(logs) - len(tool_logs)})")
    emit(f"Action-log SQLite integrity: {integrity}")
    emit(f"Secret scan: {'clean' if not secrets else secrets}")
    emit("")

    # CSV / JSON test results
    csv_rows = []
    for record in records:
        csv_rows.append(
            {
                "test_id": record["test_id"],
                "category": record["category"],
                "question": record["question"],
                "expected_result": _json(record["expected_result"], indent=None),
                "expected_tool": record["expected_tool"],
                "actual_tool": record["actual_tool"],
                "actual_result": _json(record["actual_result"], indent=None),
                "pass_fail": record["pass_fail"],
                "action_log_ids": ",".join(str(log_id) for log_id in record["action_log_ids"]),
                "tool_call_count": record["tool_call_count"],
                "notes": record["notes"],
            }
        )
    _write_csv(
        reports_dir / "v05_test_results.csv",
        [
            "test_id", "category", "question", "expected_result", "expected_tool",
            "actual_tool", "actual_result", "pass_fail", "action_log_ids",
            "tool_call_count", "notes",
        ],
        csv_rows,
    )

    payload = {
        "project": "FactoryPulse V0.5 - Agent Tools + Logs",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run_id": run_id,
        "session_id": session_id,
        "metadata_db": str(args.db),
        "action_log_db": str(logger.db_path),
        "answer_mode": llm_mode,
        "summary": {
            **summary,
            "tool_calls_logged": len(tool_logs),
            "workflow_steps_logged": len(logs) - len(tool_logs),
            "total_action_log_rows": len(logs),
            "tool_call_count_consistent": consistency,
            "sqlite_integrity": integrity,
            "secrets_found": secrets,
        },
        "tasks": records,
        "action_logs": logs,
        "limitations": LIMITATIONS,
        "improvements": IMPROVEMENTS,
    }
    _write_json(reports_dir / "v05_test_results.json", payload)

    _write_csv(
        reports_dir / "v05_action_logs.csv",
        [
            "id", "session_id", "task_id", "timestamp", "agent_step",
            "tool_name", "tool_input", "tool_output", "status", "error_message",
        ],
        logs,
    )

    report = _build_markdown(
        run_id=run_id,
        session_id=session_id,
        records=records,
        summary=summary,
        logs=logs,
        tool_logs=tool_logs,
        integrity=integrity,
        secrets=secrets,
        consistency=consistency,
        llm_mode=llm_mode,
        db_path=args.db,
        log_db_path=logger.db_path,
        reports_dir=reports_dir,
    )
    (reports_dir / "V05_IMPLEMENTATION_REPORT.md").write_text(report + "\n", encoding="utf-8")
    (reports_dir / "v05_agent_action_logs_schema.sql").write_text(
        logger.schema_sql().rstrip() + "\n", encoding="utf-8"
    )

    evidence = [
        "FactoryPulse V0.5 - terminal evidence",
        f"Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"Command: python run_v05_tests.py",
        "",
        *lines,
        "",
        "Generated report files:",
        f"  {reports_dir / 'v05_test_results.csv'}",
        f"  {reports_dir / 'v05_test_results.json'}",
        f"  {reports_dir / 'v05_action_logs.csv'}",
        f"  {reports_dir / 'v05_agent_action_logs_schema.sql'}",
        f"  {reports_dir / 'V05_IMPLEMENTATION_REPORT.md'}",
        "",
    ]
    (reports_dir / "v05_terminal_evidence.txt").write_text("\n".join(evidence), encoding="utf-8")

    emit("Reports written:")
    emit(f"  {reports_dir / 'v05_test_results.csv'}")
    emit(f"  {reports_dir / 'v05_test_results.json'}")
    emit(f"  {reports_dir / 'v05_action_logs.csv'}")
    emit(f"  {reports_dir / 'v05_agent_action_logs_schema.sql'}")
    emit(f"  {reports_dir / 'V05_IMPLEMENTATION_REPORT.md'}")
    emit(f"  {reports_dir / 'v05_terminal_evidence.txt'}")

    ok = (
        summary["failed"] == 0
        and consistency
        and integrity == "ok"
        and not secrets
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
