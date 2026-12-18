"""Persistent SQLite action logging for the FactoryPulse V0.5 agent.

Every LangGraph workflow step and every tool invocation is written to the
``agent_action_logs`` table.  The table lives in its own database by default
(``data/processed/agent_action_logs.sqlite``) so rebuilding the V0.4 metadata
database cannot delete audit history.

Environment override
--------------------
``FACTORYPULSE_AGENT_LOG_DB`` can point the logger at another SQLite file.
That is used by the tests (temporary directory) and by the report runner.

The logger never receives API keys.  As a defence in depth it also redacts
values that look like secrets before writing them.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DB = BASE_DIR / "data" / "processed" / "agent_action_logs.sqlite"
SCHEMA_PATH = BASE_DIR / "agent_action_logs_schema.sql"
LOG_DB_ENV = "FACTORYPULSE_AGENT_LOG_DB"
TABLE_NAME = "agent_action_logs"
VALID_STATUSES = {"success", "error"}
TOOL_STEP = "tool_execution"

# Defence in depth: never persist obvious credentials, even if a caller
# accidentally passes one in a tool argument or result.
_SECRET_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|authorization)", re.IGNORECASE)
_GROQ_KEY_RE = re.compile(r"gsk_[A-Za-z0-9]{16,}")
_ENV_ASSIGN_RE = re.compile(r"(GROQ_API_KEY\s*[=:]\s*)([^\s,;]+)", re.IGNORECASE)
_REDACTED = "[REDACTED]"


def resolve_log_db_path(db_path: str | Path | None = None) -> Path:
    """Return the action-log database path (explicit, env, or default)."""
    if db_path is not None:
        return Path(db_path).expanduser()
    env_path = os.getenv(LOG_DB_ENV)
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_LOG_DB


def utc_timestamp() -> str:
    """Return a sortable UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _redact(value: Any) -> Any:
    """Recursively redact credential-looking keys and values."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if _SECRET_KEY_RE.search(str(key)):
                cleaned[str(key)] = _REDACTED
            else:
                cleaned[str(key)] = _redact(item)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        value = _GROQ_KEY_RE.sub(_REDACTED, value)
        value = _ENV_ASSIGN_RE.sub(lambda match: match.group(1) + _REDACTED, value)
    return value


def _serialize(value: Any) -> str | None:
    """Serialize a value for storage, redacting secrets first."""
    if value is None:
        return None
    cleaned = _redact(value)
    if isinstance(cleaned, str):
        return cleaned
    return json.dumps(cleaned, ensure_ascii=False, default=str)


def _deserialize(value: str | None) -> Any:
    """Best-effort JSON decoding for report/API convenience."""
    if value is None:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


class ActionLogger:
    """Create and query the persistent ``agent_action_logs`` table."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        schema_path: str | Path | None = None,
    ) -> None:
        self.db_path = resolve_log_db_path(db_path)
        self.schema_path = Path(schema_path) if schema_path else SCHEMA_PATH
        self.ensure_schema()

    # ------------------------------------------------------------------
    # Connection / schema
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.db_path), timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def ensure_schema(self) -> None:
        """Create the table and indexes if they do not exist."""
        schema_sql = self.schema_path.read_text(encoding="utf-8")
        connection = self._connect()
        try:
            connection.executescript(schema_sql)
            connection.commit()
        finally:
            connection.close()

    def schema_sql(self) -> str:
        """Return the SQL schema text (used by the V0.5 report)."""
        return self.schema_path.read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------
    def log_action(
        self,
        *,
        session_id: str,
        agent_step: str,
        task_id: str | None = None,
        tool_name: str | None = None,
        tool_input: Any = None,
        tool_output: Any = None,
        status: str = "success",
        error_message: str | None = None,
        timestamp: str | None = None,
    ) -> int:
        """Insert one workflow/tool action and return its row id."""
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if len(session_id.strip()) > 128:
            raise ValueError("session_id must be 128 characters or fewer")
        if task_id is not None:
            if not isinstance(task_id, str) or not task_id.strip():
                raise ValueError("task_id must be a non-empty string when provided")
            if len(task_id.strip()) > 128:
                raise ValueError("task_id must be 128 characters or fewer")
        if not isinstance(agent_step, str) or not agent_step.strip():
            raise ValueError("agent_step must be a non-empty string")
        if status not in VALID_STATUSES:
            raise ValueError(f"status must be one of {sorted(VALID_STATUSES)}")

        connection = self._connect()
        try:
            cursor = connection.execute(
                f"""
                INSERT INTO {TABLE_NAME} (
                    session_id, task_id, timestamp, agent_step, tool_name,
                    tool_input, tool_output, status, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id.strip(),
                    task_id.strip() if task_id else None,
                    timestamp or utc_timestamp(),
                    agent_step.strip(),
                    tool_name.strip() if tool_name else None,
                    _serialize(tool_input),
                    _serialize(tool_output),
                    status,
                    _redact(error_message) if error_message else None,
                ),
            )
            connection.commit()
            return int(cursor.lastrowid)
        finally:
            connection.close()

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict:
        record = dict(row)
        record["tool_input_parsed"] = _deserialize(record.get("tool_input"))
        record["tool_output_parsed"] = _deserialize(record.get("tool_output"))
        return record

    def get_logs(
        self,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        limit: int = 500,
        newest_first: bool = False,
    ) -> list[dict]:
        """Return log rows filtered by session and/or task."""
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise ValueError("limit must be an integer")
        limit = max(1, min(limit, 5000))

        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if task_id is not None:
            clauses.append("task_id = ?")
            params.append(task_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        order = "DESC" if newest_first else "ASC"
        query = f"SELECT * FROM {TABLE_NAME}{where} ORDER BY id {order} LIMIT ?"
        params.append(limit)

        connection = self._connect()
        try:
            rows = connection.execute(query, params).fetchall()
        finally:
            connection.close()
        return [self._row_to_dict(row) for row in rows]

    def get_logs_by_session(self, session_id: str, limit: int = 500) -> list[dict]:
        """Return all actions for one conversation/session."""
        return self.get_logs(session_id=session_id, limit=limit)

    def get_logs_by_task(self, task_id: str, limit: int = 500) -> list[dict]:
        """Return all actions for one test/user task."""
        return self.get_logs(task_id=task_id, limit=limit)

    def get_recent_actions(self, limit: int = 20) -> list[dict]:
        """Return the most recent agent actions across all sessions."""
        return self.get_logs(limit=limit, newest_first=True)

    def display_recent_actions(self, limit: int = 20) -> str:
        """Return a readable display of the most recent agent actions."""
        actions = self.get_recent_actions(limit=limit)
        if not actions:
            return "No agent actions recorded yet."
        lines = []
        for action in actions:
            lines.append(
                f"#{action['id']} {action['timestamp']} "
                f"session={action['session_id']} task={action['task_id']} "
                f"step={action['agent_step']} tool={action['tool_name']} "
                f"status={action['status']}"
            )
        return "\n".join(lines)

    def count_logs(
        self,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> int:
        """Count log rows matching optional filters."""
        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if task_id is not None:
            clauses.append("task_id = ?")
            params.append(task_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        connection = self._connect()
        try:
            return int(
                connection.execute(
                    f"SELECT COUNT(*) FROM {TABLE_NAME}{where}", params
                ).fetchone()[0]
            )
        finally:
            connection.close()

    def count_tool_calls(
        self,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> int:
        """Count actual tool invocations (``agent_step = 'tool_execution'``)."""
        clauses = ["agent_step = ?"]
        params: list[Any] = [TOOL_STEP]
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if task_id is not None:
            clauses.append("task_id = ?")
            params.append(task_id)
        where = " WHERE " + " AND ".join(clauses)
        connection = self._connect()
        try:
            return int(
                connection.execute(
                    f"SELECT COUNT(*) FROM {TABLE_NAME}{where}", params
                ).fetchone()[0]
            )
        finally:
            connection.close()

    def integrity_check(self) -> str:
        """Run SQLite's integrity check and return the result string."""
        connection = self._connect()
        try:
            return str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        finally:
            connection.close()

    def scan_for_secrets(self) -> list[str]:
        """Scan stored text for credential patterns; return redacted hits."""
        connection = self._connect()
        try:
            rows = connection.execute(
                f"SELECT session_id, task_id, agent_step, tool_input, tool_output, error_message "
                f"FROM {TABLE_NAME}"
            ).fetchall()
        finally:
            connection.close()
        hits: list[str] = []
        for row in rows:
            blob = " ".join(str(row[key] or "") for key in row.keys())
            for match in _GROQ_KEY_RE.findall(blob):
                hits.append(f"{row['agent_step']}:{match[:8]}...")
            for match in _ENV_ASSIGN_RE.finditer(blob):
                value = match.group(2)
                if value and not value.startswith(_REDACTED) and "your_groq" not in value.lower():
                    hits.append(f"{row['agent_step']}:GROQ_API_KEY assignment")
        return hits

    def table_columns(self) -> list[str]:
        """Return the actual column names of ``agent_action_logs``."""
        connection = self._connect()
        try:
            return [
                row["name"]
                for row in connection.execute(f"PRAGMA table_info({TABLE_NAME})")
            ]
        finally:
            connection.close()
