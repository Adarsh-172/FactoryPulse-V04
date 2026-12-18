"""V0.5 five evidence-based tasks, evaluated against the actual SQLite data."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.graph import FactoryPulseAgent
from agent.task_suite import (
    TASKS,
    build_expected,
    evaluate_task,
    run_task_suite,
    summarize,
)

PROJECT_DIR = Path(__file__).resolve().parents[1]
SQLITE_DB = PROJECT_DIR / "data" / "processed" / "rag_metadata.sqlite"


@pytest.fixture()
def agent(tmp_path):
    return FactoryPulseAgent(log_db_path=str(tmp_path / "task-logs.sqlite"), use_llm=False)


def test_expected_values_are_derived_from_the_real_sqlite_database():
    expected = build_expected(SQLITE_DB)
    assert expected["T01"]["machine_type"] == "Hydraulic press"
    assert expected["T01"]["counts"] == {
        "total": 17,
        "incidents": 4,
        "maintenance": 5,
        "sensor_readings": 8,
        "product_knowledge": 0,
    }
    assert expected["T02"]["incident_ids"] == ["INC-005", "INC-008"]
    assert expected["T03"]["maintenance_ids"] == ["MNT-005", "MNT-011"]
    assert expected["T04"] == {
        "total": 12,
        "by_machine": {
            "CNC-02": 2, "COMP-04": 2, "CONV-05": 2, "PRESS-01": 4, "PUMP-03": 2
        },
        "by_severity": {"High": 4, "Low": 2, "Medium": 6},
        "by_status": {"Closed": 11, "Monitoring": 1},
    }
    assert expected["T05"]["found"] is False
    assert expected["T05"]["known_machine_ids"] == [
        "CNC-02", "COMP-04", "CONV-05", "PRESS-01", "PUMP-03"
    ]


def test_five_tasks_against_actual_database(agent):
    records, _expected = run_task_suite(
        agent, SQLITE_DB, session_id="test-suite-session", run_id="pytest"
    )
    assert [record["test_id"] for record in records] == ["T01", "T02", "T03", "T04", "T05"]
    assert [record["category"] for record in records] == [
        "Machine information",
        "Incident history",
        "Maintenance history",
        "Factory summary",
        "Missing / invalid record",
    ]
    for record in records:
        failed_checks = [name for name, ok in record["checks"].items() if not ok]
        assert record["pass_fail"] == "Pass", (
            f"{record['test_id']} failed checks {failed_checks}; "
            f"answer={record['actual_result'].get('answer')!r}"
        )
    summary = summarize(records)
    assert summary == {
        "total_tasks": 5,
        "passed": 5,
        "failed": 0,
        "pass_rate": 100.0,
        "tool_calls_logged": 5,
    }


def test_task_five_missing_record_never_invents_details(agent):
    expected = build_expected(SQLITE_DB)["T05"]
    task = next(task for task in TASKS if task["test_id"] == "T05")
    record = evaluate_task(
        agent,
        task,
        expected,
        session_id="missing-only-session",
        task_id="T05-pytest-missing",
    )
    result = record["actual_result"]
    assert result["tool_result"]["found"] is False
    assert result["tool_result"]["records"] == []
    assert "cannot find" in result["answer"].lower()
    assert "ZZZ-99" in result["answer"]
    assert "hydraulic press" not in result["answer"].lower()
    assert record["pass_fail"] == "Pass"


def test_suite_can_report_a_fail_when_expectation_is_wrong(agent):
    expected = build_expected(SQLITE_DB)["T01"]
    wrong_task = dict(TASKS[0])
    wrong_task["expected_tool"] = "get_machine_status"
    record = evaluate_task(
        agent,
        wrong_task,
        expected,
        session_id="wrong-expectation-session",
        task_id="T01-pytest-wrong",
    )
    assert record["pass_fail"] == "Fail"
    assert record["checks"]["expected_tool_selected"] is False


def test_task_tool_calls_match_persisted_action_logs(agent):
    session_id = "test-consistency-session"
    records, _expected = run_task_suite(
        agent, SQLITE_DB, session_id=session_id, run_id="consistency"
    )
    logs = agent.logger.get_logs_by_session(session_id)
    tool_logs = [log for log in logs if log["agent_step"] == "tool_execution"]
    assert len(tool_logs) == sum(record["tool_call_count"] for record in records) == 5
    assert agent.logger.count_tool_calls(session_id=session_id) == 5
    assert len(logs) == 35
    for record in records:
        record_log_ids = {log["id"] for log in logs}
        assert set(record["action_log_ids"]).issubset(record_log_ids)
        assert len(record["action_log_evidence"]) == 7
        assert set(record["checks"].values()) == {True}
