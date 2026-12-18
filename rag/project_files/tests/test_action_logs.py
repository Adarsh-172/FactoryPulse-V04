"""V0.5 action-log SQLite table, persistence, retrieval and secret handling."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from agent.logger import ActionLogger, TABLE_NAME, resolve_log_db_path

PROJECT_DIR = Path(__file__).resolve().parents[1]
SCHEMA_PATH = PROJECT_DIR / "agent_action_logs_schema.sql"
REQUIRED_COLUMNS = [
    "id", "session_id", "task_id", "timestamp", "agent_step",
    "tool_name", "tool_input", "tool_output", "status", "error_message",
]


def test_schema_file_has_table_columns_and_indexes():
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    assert f"CREATE TABLE IF NOT EXISTS {TABLE_NAME}" in sql
    for column in REQUIRED_COLUMNS:
        assert re.search(
            rf"^\s+{column}\s+(INTEGER|TEXT)", sql, flags=re.MULTILINE
        ), f"Missing column {column}"
    assert "id            INTEGER PRIMARY KEY AUTOINCREMENT" in sql
    assert "status        TEXT NOT NULL CHECK (status IN ('success', 'error'))" in sql
    for suffix in ("session_id", "task_id", "timestamp", "step"):
        assert f"idx_agent_action_logs_{suffix}" in sql


def test_logger_creates_table_and_persists_success_and_error(tmp_path):
    db_path = tmp_path / "logs.sqlite"
    logger = ActionLogger(db_path)
    assert logger.table_columns() == REQUIRED_COLUMNS
    assert logger.integrity_check() == "ok"

    success_id = logger.log_action(
        session_id="session-a",
        task_id="task-1",
        agent_step="tool_execution",
        tool_name="get_machine_details",
        tool_input={"machine_id": "PRESS-01"},
        tool_output={"ok": True, "counts": {"total": 17}},
        status="success",
    )
    error_id = logger.log_action(
        session_id="session-a",
        task_id="task-1",
        agent_step="tool_execution",
        tool_name="get_machine_details",
        tool_input={"machine_id": "bad id"},
        tool_output={"ok": False, "error": "Invalid machine_id"},
        status="error",
        error_message="Invalid machine_id",
    )

    logs = logger.get_logs_by_session("session-a")
    assert [log["id"] for log in logs] == [success_id, error_id]
    assert [log["status"] for log in logs] == ["success", "error"]
    assert logs[0]["tool_input_parsed"] == {"machine_id": "PRESS-01"}
    assert logs[0]["tool_output_parsed"] == {"ok": True, "counts": {"total": 17}}
    assert logs[1]["error_message"] == "Invalid machine_id"
    assert logs[0]["timestamp"]
    assert logger.count_logs(session_id="session-a") == 2
    assert logger.count_tool_calls(session_id="session-a") == 2


def test_retrieval_by_session_task_recent_and_tool_call_count(tmp_path):
    logger = ActionLogger(tmp_path / "logs.sqlite")
    logger.log_action(
        session_id="s1", task_id="t1", agent_step="received_question",
        tool_input={"question": "q1"},
    )
    first_tool = logger.log_action(
        session_id="s1", task_id="t1", agent_step="tool_execution",
        tool_name="get_machine_status", tool_input={"machine_id": "PRESS-01"},
        tool_output={"ok": True},
    )
    logger.log_action(
        session_id="s2", task_id="t2", agent_step="received_question",
        tool_input={"question": "q2"},
    )
    second_tool = logger.log_action(
        session_id="s2", task_id="t2", agent_step="tool_execution",
        tool_name="get_incident_summary", tool_input={}, tool_output={"total": 12},
    )

    assert [log["id"] for log in logger.get_logs_by_session("s1")] == [1, first_tool]
    assert [log["id"] for log in logger.get_logs_by_task("t2")] == [3, second_tool]
    assert logger.count_logs() == 4
    assert logger.count_tool_calls() == 2
    assert logger.count_tool_calls(task_id="t1") == 1
    recent = logger.get_recent_actions(limit=2)
    assert [log["id"] for log in recent] == [second_tool, 3]
    assert recent[0]["agent_step"] == "tool_execution"
    display = logger.display_recent_actions(limit=2)
    assert "tool=get_incident_summary" in display
    assert "session=s2" in display


def test_logs_persist_across_new_logger_instances(tmp_path):
    db_path = tmp_path / "persistent.sqlite"
    first = ActionLogger(db_path)
    row_id = first.log_action(
        session_id="persist-session", task_id="persist-task",
        agent_step="answer_generated", tool_output={"answer": "stored"},
    )
    second = ActionLogger(db_path)
    logs = second.get_logs_by_session("persist-session")
    assert len(logs) == 1
    assert logs[0]["id"] == row_id
    assert logs[0]["tool_output_parsed"] == {"answer": "stored"}
    assert second.integrity_check() == "ok"


def test_secrets_are_redacted_and_never_stored(tmp_path):
    logger = ActionLogger(tmp_path / "logs.sqlite")
    fake_key = "gsk_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
    logger.log_action(
        session_id="secret-session",
        agent_step="tool_execution",
        tool_name="get_machine_details",
        tool_input={"machine_id": "PRESS-01", "api_key": fake_key},
        tool_output={"nested": {"password": "hunter2"}, "text": f"GROQ_API_KEY={fake_key}"},
        status="error",
        error_message=f"failed with {fake_key}",
    )
    logs = logger.get_logs_by_session("secret-session")
    assert len(logs) == 1
    serialized = " ".join(
        str(logs[0].get(key) or "")
        for key in ("tool_input", "tool_output", "error_message")
    )
    assert fake_key not in serialized
    assert "hunter2" not in serialized
    assert "[REDACTED]" in serialized
    assert logger.scan_for_secrets() == []


def test_invalid_status_and_identifiers_are_rejected(tmp_path):
    logger = ActionLogger(tmp_path / "logs.sqlite")
    with pytest.raises(ValueError):
        logger.log_action(session_id="s", agent_step="step", status="maybe")
    with pytest.raises(ValueError):
        logger.log_action(session_id="", agent_step="step")
    with pytest.raises(ValueError):
        logger.log_action(session_id="s", agent_step="  ")
    with pytest.raises(ValueError):
        logger.log_action(session_id="s", task_id=" ", agent_step="step")


def test_log_db_path_resolution_and_env_override(tmp_path, monkeypatch):
    explicit = tmp_path / "explicit.sqlite"
    assert resolve_log_db_path(explicit) == explicit
    monkeypatch.setenv("FACTORYPULSE_AGENT_LOG_DB", str(tmp_path / "env.sqlite"))
    assert resolve_log_db_path() == tmp_path / "env.sqlite"
    logger = ActionLogger()
    assert logger.db_path == tmp_path / "env.sqlite"
    assert logger.integrity_check() == "ok"
    connection = sqlite3.connect(str(tmp_path / "env.sqlite"))
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    finally:
        connection.close()
    assert TABLE_NAME in tables
