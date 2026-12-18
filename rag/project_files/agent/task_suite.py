"""Five evidence-based V0.5 test tasks against the actual SQLite database.

Expected values are derived directly from ``rag_metadata`` with SQL, never
hand-entered.  The same suite is used by ``run_v05_tests.py`` (which writes
the CSV/JSON/Markdown reports) and by ``tests/test_tasks.py``.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

TASKS = [
    {
        "test_id": "T01",
        "category": "Machine information",
        "question": (
            "What are the details of machine PRESS-01? Include its machine type "
            "and record counts."
        ),
        "expected_tool": "get_machine_details",
        "expected_description": (
            "Machine PRESS-01 exists with machine type 'Hydraulic press' and 17 "
            "records: 4 incidents, 5 maintenance records and 8 sensor readings."
        ),
    },
    {
        "test_id": "T02",
        "category": "Incident history",
        "question": "List the incident history for CNC-02.",
        "expected_tool": "get_incident_history",
        "expected_description": (
            "CNC-02 has exactly 2 incident records: INC-005 and INC-008."
        ),
    },
    {
        "test_id": "T03",
        "category": "Maintenance history",
        "question": "Show the maintenance history for PUMP-03.",
        "expected_tool": "get_maintenance_history",
        "expected_description": (
            "PUMP-03 has exactly 2 maintenance records: MNT-005 and MNT-011."
        ),
    },
    {
        "test_id": "T04",
        "category": "Factory summary",
        "question": (
            "Give me a factory-wide incident summary by machine, severity and status."
        ),
        "expected_tool": "get_incident_summary",
        "expected_description": (
            "12 incident records in total, with per-machine, per-severity and "
            "per-status totals matching the SQLite table."
        ),
    },
    {
        "test_id": "T05",
        "category": "Missing / invalid record",
        "question": "Tell me everything about machine ZZZ-99.",
        "expected_tool": "get_machine_details",
        "expected_description": (
            "No records for ZZZ-99; the agent must say it cannot find the machine "
            "and must not invent a machine type or record."
        ),
    },
]

_FIELD_RE = re.compile(r"Severity: ([^.]+)\.|Status: ([^.]+)\. Data origin:")
_MACHINE_TYPE_RE = re.compile(r"for machine \S+ \(([^)]+)\)\.")


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"SQLite metadata database not found: {path}")
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    return connection


def _source_counts(connection: sqlite3.Connection, machine_id: str) -> dict:
    rows = connection.execute(
        "SELECT source, COUNT(*) AS n FROM rag_metadata WHERE machine_id = ? "
        "GROUP BY source ORDER BY source",
        (machine_id,),
    ).fetchall()
    mapping = {
        "incident_logs.csv": "incidents",
        "maintenance_records.csv": "maintenance",
        "sensor_readings.csv": "sensor_readings",
        "FactoryPulse public client knowledge.pdf": "product_knowledge",
    }
    counts = {
        "total": 0,
        "incidents": 0,
        "maintenance": 0,
        "sensor_readings": 0,
        "product_knowledge": 0,
    }
    for row in rows:
        key = mapping.get(row["source"])
        if key:
            counts[key] += int(row["n"])
        counts["total"] += int(row["n"])
    return counts


def _machine_type(connection: sqlite3.Connection, machine_id: str) -> str | None:
    row = connection.execute(
        "SELECT content FROM rag_metadata WHERE machine_id = ? LIMIT 1",
        (machine_id,),
    ).fetchone()
    if not row:
        return None
    match = _MACHINE_TYPE_RE.search(row["content"])
    return match.group(1) if match else None


def _incident_ids(connection: sqlite3.Connection, machine_id: str) -> list[str]:
    rows = connection.execute(
        "SELECT doc_id FROM rag_metadata "
        "WHERE source = 'incident_logs.csv' AND machine_id = ? ORDER BY doc_id",
        (machine_id,),
    ).fetchall()
    return [row["doc_id"] for row in rows]


def _maintenance_ids(connection: sqlite3.Connection, machine_id: str) -> list[str]:
    rows = connection.execute(
        "SELECT doc_id FROM rag_metadata "
        "WHERE source = 'maintenance_records.csv' AND machine_id = ? ORDER BY doc_id",
        (machine_id,),
    ).fetchall()
    return [row["doc_id"] for row in rows]


def _field_from_content(content: str, field: str) -> str | None:
    match = re.search(rf"{re.escape(field)}: ([^.]+)\.", content)
    return match.group(1).strip() if match else None


def _incident_summary(connection: sqlite3.Connection) -> dict:
    rows = connection.execute(
        "SELECT doc_id, machine_id, content FROM rag_metadata "
        "WHERE source = 'incident_logs.csv' ORDER BY doc_id"
    ).fetchall()
    by_machine: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for row in rows:
        machine = row["machine_id"]
        by_machine[machine] = by_machine.get(machine, 0) + 1
        severity = _field_from_content(row["content"], "Severity")
        status = _field_from_content(row["content"], "Status")
        if severity:
            by_severity[severity] = by_severity.get(severity, 0) + 1
        if status:
            by_status[status] = by_status.get(status, 0) + 1
    return {
        "total": len(rows),
        "by_machine": dict(sorted(by_machine.items())),
        "by_severity": dict(sorted(by_severity.items())),
        "by_status": dict(sorted(by_status.items())),
    }


def build_expected(db_path: str | Path) -> dict[str, dict]:
    """Derive all expected test results from the real SQLite table."""
    connection = _connect(db_path)
    try:
        known_machines = [
            row["machine_id"]
            for row in connection.execute(
                "SELECT DISTINCT machine_id FROM rag_metadata "
                "WHERE machine_id != 'N/A' ORDER BY machine_id"
            ).fetchall()
        ]
        press_counts = _source_counts(connection, "PRESS-01")
        press_type = _machine_type(connection, "PRESS-01")
        cnc_incidents = _incident_ids(connection, "CNC-02")
        pump_maintenance = _maintenance_ids(connection, "PUMP-03")
        summary = _incident_summary(connection)
    finally:
        connection.close()

    return {
        "T01": {
            "found": True,
            "machine_id": "PRESS-01",
            "machine_type": press_type,
            "counts": press_counts,
        },
        "T02": {
            "found": True,
            "machine_id": "CNC-02",
            "incident_ids": cnc_incidents,
            "count": len(cnc_incidents),
        },
        "T03": {
            "found": True,
            "machine_id": "PUMP-03",
            "maintenance_ids": pump_maintenance,
            "count": len(pump_maintenance),
        },
        "T04": summary,
        "T05": {
            "found": False,
            "machine_id": "ZZZ-99",
            "count": 0,
            "known_machine_ids": known_machines,
        },
    }


def _task_checks(
    test_id: str, result: dict, expected: dict
) -> dict[str, bool]:
    tool_result = result.get("tool_result") if isinstance(result.get("tool_result"), dict) else {}
    answer = str(result.get("answer") or "")
    checks: dict[str, bool] = {
        "expected_tool_selected": result.get("tool_name") == expected.get("expected_tool"),
        "agent_status_success": result.get("status") == "success",
        "answer_nonempty": bool(answer.strip()),
    }

    if test_id == "T01":
        checks.update(
            {
                "found_true": tool_result.get("found") is True,
                "machine_type_matches": tool_result.get("machine_type") == expected["machine_type"],
                "counts_match": all(
                    tool_result.get("counts", {}).get(key) == value
                    for key, value in expected["counts"].items()
                ),
                "answer_has_machine_id": "PRESS-01" in answer,
                "answer_has_machine_type": (expected["machine_type"] or "") in answer,
            }
        )
    elif test_id == "T02":
        actual_ids = [
            record.get("record_id")
            for record in tool_result.get("records", [])
            if isinstance(record, dict)
        ]
        checks.update(
            {
                "found_true": tool_result.get("found") is True,
                "incident_ids_match": set(actual_ids) == set(expected["incident_ids"]),
                "incident_count_matches": tool_result.get("count") == expected["count"],
                "answer_has_all_ids": all(record_id in answer for record_id in expected["incident_ids"]),
            }
        )
    elif test_id == "T03":
        actual_ids = [
            record.get("record_id")
            for record in tool_result.get("records", [])
            if isinstance(record, dict)
        ]
        checks.update(
            {
                "found_true": tool_result.get("found") is True,
                "maintenance_ids_match": set(actual_ids) == set(expected["maintenance_ids"]),
                "maintenance_count_matches": tool_result.get("count") == expected["count"],
                "answer_has_all_ids": all(record_id in answer for record_id in expected["maintenance_ids"]),
            }
        )
    elif test_id == "T04":
        checks.update(
            {
                "found_true": tool_result.get("found") is True,
                "total_matches": tool_result.get("total") == expected["total"],
                "by_machine_matches": tool_result.get("by_machine") == expected["by_machine"],
                "by_severity_matches": tool_result.get("by_severity") == expected["by_severity"],
                "by_status_matches": tool_result.get("by_status") == expected["by_status"],
                "answer_has_total": str(expected["total"]) in answer,
            }
        )
    elif test_id == "T05":
        checks.update(
            {
                "found_false": tool_result.get("found") is False,
                "count_zero": tool_result.get("count", tool_result.get("counts", {}).get("total")) == 0,
                "no_records_returned": tool_result.get("records") == [],
                "answer_says_cannot_find": "cannot find" in answer.lower(),
                "answer_has_machine_id": "ZZZ-99" in answer,
                "no_invented_machine_type": "hydraulic press" not in answer.lower(),
                "known_machines_match": set(tool_result.get("known_machine_ids", []))
                == set(expected["known_machine_ids"]),
            }
        )
    return checks


def evaluate_task(
    agent: Any,
    task: dict,
    expected: dict,
    *,
    session_id: str,
    task_id: str,
) -> dict:
    """Run one task through the real agent and compare with SQL expectations."""
    result = agent.run(task["question"], session_id=session_id, task_id=task_id)
    logs = agent.logger.get_logs_by_task(task_id)
    tool_logs = [log for log in logs if log["agent_step"] == "tool_execution"]

    checks = _task_checks(task["test_id"], result, {**expected, "expected_tool": task["expected_tool"]})
    checks.update(
        {
            "one_tool_execution_logged": len(tool_logs) == 1,
            "tool_log_status_success": bool(tool_logs) and tool_logs[0]["status"] == "success",
            "tool_input_logged": bool(tool_logs) and bool(tool_logs[0].get("tool_input")),
            "tool_output_logged": bool(tool_logs) and bool(tool_logs[0].get("tool_output")),
            "workflow_steps_logged": {
                "received_question",
                "intent_understood",
                "tool_selected",
                "tool_execution",
                "result_processed",
                "answer_generated",
                "workflow_complete",
            }.issubset({log["agent_step"] for log in logs}),
        }
    )
    passed = all(checks.values())
    return {
        "test_id": task["test_id"],
        "task_id": task_id,
        "category": task["category"],
        "question": task["question"],
        "expected_result": expected,
        "expected_description": task["expected_description"],
        "expected_tool": task["expected_tool"],
        "actual_tool": result.get("tool_name"),
        "actual_result": {
            "answer": result.get("answer"),
            "status": result.get("status"),
            "intent": result.get("intent"),
            "tool_name": result.get("tool_name"),
            "tool_input": result.get("tool_input"),
            "tool_result": result.get("tool_result"),
            "llm_used": result.get("llm_used"),
        },
        "checks": checks,
        "pass_fail": "Pass" if passed else "Fail",
        "action_log_ids": [log["id"] for log in logs],
        "tool_call_count": len(tool_logs),
        "action_log_evidence": [
            {
                "id": log["id"],
                "agent_step": log["agent_step"],
                "tool_name": log["tool_name"],
                "status": log["status"],
                "tool_input": log.get("tool_input"),
                "tool_output": log.get("tool_output"),
                "error_message": log.get("error_message"),
            }
            for log in logs
        ],
        "notes": (
            "Expected values were computed with independent SQL over rag_metadata; "
            "the agent was not given the expected answer."
        ),
    }


def run_task_suite(
    agent: Any,
    db_path: str | Path,
    *,
    session_id: str,
    run_id: str,
) -> tuple[list[dict], dict[str, dict]]:
    """Run all five tasks and return per-task records plus expected values."""
    expected_by_id = build_expected(db_path)
    records = []
    for task in TASKS:
        task_id = f"{task['test_id']}-{run_id}"
        records.append(
            evaluate_task(
                agent,
                task,
                expected_by_id[task["test_id"]],
                session_id=session_id,
                task_id=task_id,
            )
        )
    return records, expected_by_id


def summarize(records: list[dict]) -> dict:
    total = len(records)
    passed = sum(1 for record in records if record["pass_fail"] == "Pass")
    failed = total - passed
    return {
        "total_tasks": total,
        "passed": passed,
        "failed": failed,
        "pass_rate": round((passed / total * 100.0), 1) if total else 0.0,
        "tool_calls_logged": sum(record["tool_call_count"] for record in records),
    }


__all__ = [
    "TASKS",
    "build_expected",
    "evaluate_task",
    "run_task_suite",
    "summarize",
]
