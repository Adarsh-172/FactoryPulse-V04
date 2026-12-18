"""Read-only SQL/data functions registered as LangChain tools.

All seven tools query the existing V0.4 SQLite table ``rag_metadata`` with
parameterised SQL.  The database is opened in SQLite read-only mode and the
functions only execute ``SELECT`` statements, so the agent cannot modify or
delete factory records.

Each tool returns a plain dictionary with a stable shape::

    {
        "ok": bool,          # did the request execute?
        "found": bool,       # were matching records found?
        "tool": str,
        "message": str,
        ...                  # tool-specific structured data
    }

A valid request for a machine that does not exist returns ``ok=True`` and
``found=False``.  Invalid input (empty ID, bad format, bad limit) returns
``ok=False`` with an ``error`` string.  Tool functions never raise for normal
missing/invalid records; the LangGraph executor still catches unexpected
exceptions and logs them.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
RAG_DB_PATH = BASE_DIR / "data" / "processed" / "rag_metadata.sqlite"
TABLE_NAME = "rag_metadata"
SYNTHETIC_SOURCES = {
    "incident_logs.csv",
    "maintenance_records.csv",
    "sensor_readings.csv",
}
MACHINE_ID_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{2,4}$")
RECORD_PREFIXES = {"MNT", "INC", "SR", "PDF"}
STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "what", "which",
    "who", "when", "where", "why", "how", "does", "did", "was", "were",
    "are", "is", "of", "on", "in", "to", "a", "an", "about", "me", "show",
    "list", "give", "tell", "please", "all", "any", "machine", "records",
    "record", "factorypulse",
}
STATUS_RANK = {"unknown": -1, "normal": 0, "warning": 1, "alarm": 2}

INCIDENT_RE = re.compile(
    r"^Synthetic incident log (?P<record_id>INC-\d+) dated (?P<date>\d{4}-\d{2}-\d{2}) "
    r"for machine (?P<machine_id>\S+) \((?P<machine_type>[^)]+)\)\. "
    r"Category: (?P<category>[^.]+)\. Severity: (?P<severity>[^.]+)\. "
    r"Incident description: (?P<description>.*?) "
    r"Root cause: (?P<root_cause>.*?) "
    r"Corrective action: (?P<corrective_action>.*?) "
    r"Reported by: (?P<reported_by>.*?) "
    r"Status: (?P<status>[^.]+)\. Data origin:",
    re.DOTALL,
)
MAINTENANCE_RE = re.compile(
    r"^Synthetic maintenance record (?P<record_id>MNT-\d+) dated (?P<date>\d{4}-\d{2}-\d{2}) "
    r"for machine (?P<machine_id>\S+) \((?P<machine_type>[^)]+)\)\. "
    r"Category: (?P<category>[^.]+)\. Maintenance type: (?P<maintenance_type>[^.]+)\. "
    r"Activity: (?P<activity>.*?) "
    r"Findings: (?P<findings>.*?) "
    r"Corrective action: (?P<corrective_action>.*?) "
    r"Technician: (?P<technician>.*?) "
    r"Status: (?P<status>[^.]+)\. Data origin:",
    re.DOTALL,
)
SENSOR_RE = re.compile(
    r"^Synthetic sensor reading (?P<record_id>SR-\d+) recorded on (?P<date>\d{4}-\d{2}-\d{2}) "
    r"at (?P<time>\S+) for machine (?P<machine_id>\S+) \((?P<machine_type>[^)]+)\)\. "
    r"Category: (?P<category>[^.]+)\. Metric: (?P<metric>[^.]+)\. "
    r"Value: (?P<value>[^ ]+) (?P<unit>[^.]+)\. Status: (?P<status>[^.]+)\. "
    r"Notes: (?P<notes>.*?) Data origin:",
    re.DOTALL,
)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _connect() -> sqlite3.Connection:
    """Open the existing metadata database in read-only mode."""
    path = Path(RAG_DB_PATH)
    if not path.is_file():
        raise FileNotFoundError(
            f"SQLite metadata database not found: {path}. Run metadata_store.py first."
        )
    uri = f"file:{quote(path.resolve().as_posix(), safe='/:')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def _error(tool: str, message: str, **extra: Any) -> dict:
    result = {"ok": False, "found": False, "tool": tool, "error": message}
    result.update(extra)
    return result


def _ok(tool: str, found: bool, message: str, **extra: Any) -> dict:
    result = {"ok": True, "found": bool(found), "tool": tool, "message": message}
    result.update(extra)
    return result


def normalize_machine_id(value: str | None) -> tuple[str | None, str | None]:
    """Normalise a machine ID and validate its format.

    Returns ``(machine_id, error)``.  A syntactically valid but unknown ID
    (for example ``ZZZ-99``) is returned normally; the caller then reports
    ``found=False`` from the database.
    """
    if not isinstance(value, str) or not value.strip():
        return None, "machine_id is required (example: PRESS-01)"
    normalized = re.sub(r"[\s_]+", "-", value.strip().upper())
    if not MACHINE_ID_RE.match(normalized):
        return None, (
            f"Invalid machine_id '{value}'. Expected a fleet-style ID such as "
            "PRESS-01, CNC-02, PUMP-03, COMP-04 or CONV-05."
        )
    return normalized, None


def _known_machine_ids(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        f"SELECT DISTINCT machine_id FROM {TABLE_NAME} "
        f"WHERE machine_id != 'N/A' AND trim(machine_id) != '' "
        f"ORDER BY machine_id"
    ).fetchall()
    return [row["machine_id"] for row in rows]


def _machine_exists(connection: sqlite3.Connection, machine_id: str) -> bool:
    row = connection.execute(
        f"SELECT COUNT(*) AS n FROM {TABLE_NAME} WHERE machine_id = ?",
        (machine_id,),
    ).fetchone()
    return bool(row and row["n"])


def _validate_limit(limit: int, maximum: int = 200) -> tuple[int | None, str | None]:
    if isinstance(limit, bool) or not isinstance(limit, int):
        return None, "limit must be an integer"
    if not 1 <= limit <= maximum:
        return None, f"limit must be between 1 and {maximum}"
    return limit, None


def _base_record(row: sqlite3.Row) -> dict:
    return {
        "record_id": row["doc_id"],
        "chunk_id": row["chunk_id"],
        "source": row["source"],
        "date": row["date"],
        "category": row["category"],
        "machine_id": row["machine_id"],
        "data_origin": row["data_origin"],
        "content": row["content"],
    }


def _parse_record(row: sqlite3.Row) -> dict:
    """Parse one composed natural-language chunk into structured fields."""
    record = _base_record(row)
    source = row["source"]
    pattern = None
    if source == "incident_logs.csv":
        pattern = INCIDENT_RE
    elif source == "maintenance_records.csv":
        pattern = MAINTENANCE_RE
    elif source == "sensor_readings.csv":
        pattern = SENSOR_RE

    if pattern is None:
        return record
    match = pattern.match(row["content"])
    if not match:
        record["parse_warning"] = "Structured fields could not be parsed from content."
        return record
    parsed = match.groupdict()
    record.update(parsed)
    record["record_id"] = parsed.get("record_id", record["record_id"])
    record["date"] = parsed.get("date", record["date"])
    record["machine_id"] = parsed.get("machine_id", record["machine_id"])
    record["category"] = parsed.get("category", record["category"])
    # These fields are followed by ". Status:" in the composed text; strip the
    # sentence-ending period so values are clean (e.g. "M. Haddad").
    for field in ("reported_by", "technician"):
        if record.get(field):
            record[field] = str(record[field]).strip().rstrip(".")
    return record


def _parse_rows(rows: list[sqlite3.Row]) -> list[dict]:
    return [_parse_record(row) for row in rows]


def _fetch_machine_rows(
    connection: sqlite3.Connection, machine_id: str
) -> list[sqlite3.Row]:
    return connection.execute(
        f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
        f"FROM {TABLE_NAME} WHERE machine_id = ? ORDER BY date, doc_id",
        (machine_id,),
    ).fetchall()


def _source_counts(rows: list[sqlite3.Row]) -> dict:
    counts = {
        "total": len(rows),
        "incidents": 0,
        "maintenance": 0,
        "sensor_readings": 0,
        "product_knowledge": 0,
    }
    mapping = {
        "incident_logs.csv": "incidents",
        "maintenance_records.csv": "maintenance",
        "sensor_readings.csv": "sensor_readings",
        "FactoryPulse public client knowledge.pdf": "product_knowledge",
    }
    for row in rows:
        key = mapping.get(row["source"])
        if key:
            counts[key] += 1
    return counts


def _machine_status(connection: sqlite3.Connection, machine_id: str) -> dict:
    rows = connection.execute(
        f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
        f"FROM {TABLE_NAME} WHERE machine_id = ? AND source = 'sensor_readings.csv' "
        f"ORDER BY date DESC, doc_id DESC",
        (machine_id,),
    ).fetchall()
    readings = _parse_rows(rows)
    readings.sort(key=lambda item: (item.get("date", ""), item.get("time", "")), reverse=True)
    latest_by_metric: dict[str, dict] = {}
    for reading in readings:
        metric = reading.get("metric") or "unknown"
        latest_by_metric.setdefault(metric, reading)

    statuses = [item.get("status", "unknown") for item in latest_by_metric.values()]
    if not statuses:
        overall = "unknown"
    elif "alarm" in statuses:
        overall = "alarm"
    elif "warning" in statuses:
        overall = "warning"
    else:
        overall = "normal"

    return {
        "overall_status": overall,
        "reading_count": len(readings),
        "latest_reading": readings[0] if readings else None,
        "latest_by_metric": latest_by_metric,
        "data_origin": "synthetic_demo" if readings else None,
    }


def _machine_type(rows: list[sqlite3.Row]) -> str | None:
    for row in rows:
        parsed = _parse_record(row)
        if parsed.get("machine_type"):
            return parsed["machine_type"]
    return None


def _empty_counts() -> dict:
    return {
        "total": 0,
        "incidents": 0,
        "maintenance": 0,
        "sensor_readings": 0,
        "product_knowledge": 0,
    }


# ----------------------------------------------------------------------
# Tool 1: machine details
# ----------------------------------------------------------------------
def get_machine_details(machine_id: str) -> dict:
    """Return a machine profile with record counts and latest status."""
    machine_id, error = normalize_machine_id(machine_id)
    if error:
        return _error("get_machine_details", error)

    connection = _connect()
    try:
        known = _known_machine_ids(connection)
        if not _machine_exists(connection, machine_id):
            return _ok(
                "get_machine_details",
                False,
                f"No records found for machine {machine_id}.",
                machine_id=machine_id,
                records=[],
                counts=_empty_counts(),
                known_machine_ids=known,
                data_origin="synthetic_demo",
            )
        rows = _fetch_machine_rows(connection, machine_id)
        status = _machine_status(connection, machine_id)
    finally:
        connection.close()

    parsed = _parse_rows(rows)
    counts = _source_counts(rows)
    dates = sorted(row["date"] for row in rows if row["date"])
    recent = sorted(parsed, key=lambda item: (item.get("date", ""), item.get("record_id", "")), reverse=True)[:5]
    machine_type = _machine_type(rows)

    return _ok(
        "get_machine_details",
        True,
        f"Found {counts['total']} records for machine {machine_id}.",
        machine_id=machine_id,
        machine_type=machine_type,
        counts=counts,
        date_range={"first": dates[0], "last": dates[-1]} if dates else None,
        latest_status=status["overall_status"],
        latest_reading=status["latest_reading"],
        latest_by_metric=status["latest_by_metric"],
        recent_records=recent,
        known_machine_ids=known,
        data_origin="synthetic_demo",
    )


# ----------------------------------------------------------------------
# Tool 2: machine status
# ----------------------------------------------------------------------
def get_machine_status(machine_id: str) -> dict:
    """Return the latest sensor reading per metric and an overall status."""
    machine_id, error = normalize_machine_id(machine_id)
    if error:
        return _error("get_machine_status", error)

    connection = _connect()
    try:
        known = _known_machine_ids(connection)
        if not _machine_exists(connection, machine_id):
            return _ok(
                "get_machine_status",
                False,
                f"No records found for machine {machine_id}.",
                machine_id=machine_id,
                overall_status="unknown",
                reading_count=0,
                latest_reading=None,
                latest_by_metric={},
                known_machine_ids=known,
                data_origin="synthetic_demo",
            )
        status = _machine_status(connection, machine_id)
    finally:
        connection.close()

    if status["reading_count"] == 0:
        message = f"Machine {machine_id} exists but has no sensor readings."
    else:
        message = (
            f"Latest sensor status for {machine_id}: {status['overall_status']} "
            f"({status['reading_count']} readings stored)."
        )
    return _ok(
        "get_machine_status",
        True,
        message,
        machine_id=machine_id,
        **status,
    )


# ----------------------------------------------------------------------
# Tool 3: incident history
# ----------------------------------------------------------------------
def get_incident_history(machine_id: str | None = None, limit: int = 50) -> dict:
    """Return incident records, optionally filtered by machine."""
    limit, error = _validate_limit(limit, maximum=200)
    if error:
        return _error("get_incident_history", error)

    normalized = None
    if machine_id is not None:
        normalized, error = normalize_machine_id(machine_id)
        if error:
            return _error("get_incident_history", error)

    connection = _connect()
    try:
        known = _known_machine_ids(connection)
        machine_exists = None
        if normalized is not None:
            machine_exists = _machine_exists(connection, normalized)
            if not machine_exists:
                return _ok(
                    "get_incident_history",
                    False,
                    f"No records found for machine {normalized}.",
                    machine_id=normalized,
                    count=0,
                    records=[],
                    known_machine_ids=known,
                    data_origin="synthetic_demo",
                )
        clauses = ["source = 'incident_logs.csv'"]
        params: list[Any] = []
        if normalized is not None:
            clauses.append("machine_id = ?")
            params.append(normalized)
        params.append(limit)
        rows = connection.execute(
            f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
            f"FROM {TABLE_NAME} WHERE {' AND '.join(clauses)} "
            f"ORDER BY date DESC, doc_id DESC LIMIT ?",
            params,
        ).fetchall()
    finally:
        connection.close()

    records = _parse_rows(rows)
    found = bool(records) if normalized is None else True
    scope = normalized or "the factory"
    return _ok(
        "get_incident_history",
        found,
        f"Found {len(records)} incident record(s) for {scope}.",
        machine_id=normalized,
        count=len(records),
        records=records,
        known_machine_ids=known,
        data_origin="synthetic_demo",
    )


# ----------------------------------------------------------------------
# Tool 4: maintenance history
# ----------------------------------------------------------------------
def get_maintenance_history(machine_id: str | None = None, limit: int = 50) -> dict:
    """Return maintenance records, optionally filtered by machine."""
    limit, error = _validate_limit(limit, maximum=200)
    if error:
        return _error("get_maintenance_history", error)

    normalized = None
    if machine_id is not None:
        normalized, error = normalize_machine_id(machine_id)
        if error:
            return _error("get_maintenance_history", error)

    connection = _connect()
    try:
        known = _known_machine_ids(connection)
        if normalized is not None and not _machine_exists(connection, normalized):
            return _ok(
                "get_maintenance_history",
                False,
                f"No records found for machine {normalized}.",
                machine_id=normalized,
                count=0,
                records=[],
                known_machine_ids=known,
                data_origin="synthetic_demo",
            )
        clauses = ["source = 'maintenance_records.csv'"]
        params: list[Any] = []
        if normalized is not None:
            clauses.append("machine_id = ?")
            params.append(normalized)
        params.append(limit)
        rows = connection.execute(
            f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
            f"FROM {TABLE_NAME} WHERE {' AND '.join(clauses)} "
            f"ORDER BY date DESC, doc_id DESC LIMIT ?",
            params,
        ).fetchall()
    finally:
        connection.close()

    records = _parse_rows(rows)
    found = bool(records) if normalized is None else True
    scope = normalized or "the factory"
    return _ok(
        "get_maintenance_history",
        found,
        f"Found {len(records)} maintenance record(s) for {scope}.",
        machine_id=normalized,
        count=len(records),
        records=records,
        known_machine_ids=known,
        data_origin="synthetic_demo",
    )


# ----------------------------------------------------------------------
# Tool 5: free-text search
# ----------------------------------------------------------------------
def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_factory_records(query: str, limit: int = 10) -> dict:
    """Search the existing SQLite records for a phrase or keywords."""
    if not isinstance(query, str) or not query.strip():
        return _error("search_factory_records", "query must be a non-empty string")
    if len(query.strip()) > 300:
        return _error("search_factory_records", "query must be 300 characters or fewer")
    limit, error = _validate_limit(limit, maximum=50)
    if error:
        return _error("search_factory_records", error)

    query = query.strip()
    connection = _connect()
    try:
        exact = f"%{_like_escape(query)}%"
        rows = connection.execute(
            f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
            f"FROM {TABLE_NAME} WHERE content LIKE ? ESCAPE '\\' "
            f"ORDER BY date DESC, doc_id DESC LIMIT ?",
            (exact, limit),
        ).fetchall()
        match_mode = "phrase"

        if not rows:
            tokens = [
                token
                for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]{1,}", query)
                if token.lower() not in STOPWORDS
            ][:8]
            if tokens:
                # Require every keyword (AND) so an unrelated question cannot
                # match a single common word and look like real evidence.
                clauses = []
                params: list[Any] = []
                for token in tokens:
                    clauses.append("content LIKE ? ESCAPE '\\'")
                    params.append(f"%{_like_escape(token)}%")
                params.append(limit)
                rows = connection.execute(
                    f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
                    f"FROM {TABLE_NAME} WHERE {' AND '.join(clauses)} "
                    f"ORDER BY date DESC, doc_id DESC LIMIT ?",
                    params,
                ).fetchall()
                match_mode = "keywords_all"
    finally:
        connection.close()

    records = _parse_rows(rows)
    for record in records:
        record["snippet"] = record["content"][:300]
    return _ok(
        "search_factory_records",
        bool(records),
        f"Found {len(records)} matching record(s)." if records else "No matching records found.",
        query=query,
        match_mode=match_mode if records else "none",
        count=len(records),
        records=records,
    )


# ----------------------------------------------------------------------
# Tool 6: incident summary
# ----------------------------------------------------------------------
def get_incident_summary() -> dict:
    """Return factory-wide incident totals by machine, severity and status."""
    connection = _connect()
    try:
        rows = connection.execute(
            f"SELECT doc_id, chunk_id, source, date, category, machine_id, content, data_origin "
            f"FROM {TABLE_NAME} WHERE source = 'incident_logs.csv' "
            f"ORDER BY date, doc_id"
        ).fetchall()
    finally:
        connection.close()

    records = _parse_rows(rows)
    by_machine: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    for record in records:
        machine = record.get("machine_id") or "unknown"
        severity = record.get("severity") or "unknown"
        status = record.get("status") or "unknown"
        category = record.get("category") or "unknown"
        by_machine[machine] = by_machine.get(machine, 0) + 1
        by_severity[severity] = by_severity.get(severity, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
        by_category[category] = by_category.get(category, 0) + 1

    dates = sorted(record["date"] for record in records if record.get("date"))
    return _ok(
        "get_incident_summary",
        bool(records),
        f"Found {len(records)} incident records across the factory.",
        total=len(records),
        by_machine=dict(sorted(by_machine.items())),
        by_severity=dict(sorted(by_severity.items(), key=lambda item: (-item[1], item[0]))),
        by_status=dict(sorted(by_status.items())),
        by_category=dict(sorted(by_category.items())),
        date_range={"first": dates[0], "last": dates[-1]} if dates else None,
        records=records,
        data_origin="synthetic_demo",
    )


# ----------------------------------------------------------------------
# Tool 7: machine incident count
# ----------------------------------------------------------------------
def get_machine_incident_count(machine_id: str | None = None) -> dict:
    """Count incidents for one machine, or for every machine."""
    normalized = None
    if machine_id is not None:
        normalized, error = normalize_machine_id(machine_id)
        if error:
            return _error("get_machine_incident_count", error)

    connection = _connect()
    try:
        known = _known_machine_ids(connection)
        if normalized is not None and not _machine_exists(connection, normalized):
            return _ok(
                "get_machine_incident_count",
                False,
                f"No records found for machine {normalized}.",
                machine_id=normalized,
                machine_exists=False,
                count=0,
                by_machine={},
                known_machine_ids=known,
                data_origin="synthetic_demo",
            )
        rows = connection.execute(
            f"SELECT machine_id, COUNT(*) AS n FROM {TABLE_NAME} "
            f"WHERE source = 'incident_logs.csv' "
            f"GROUP BY machine_id ORDER BY machine_id"
        ).fetchall()
    finally:
        connection.close()

    by_machine = {row["machine_id"]: int(row["n"]) for row in rows}
    total = sum(by_machine.values())
    if normalized is not None:
        count = by_machine.get(normalized, 0)
        return _ok(
            "get_machine_incident_count",
            True,
            f"Machine {normalized} has {count} incident record(s).",
            machine_id=normalized,
            machine_exists=True,
            count=count,
            by_machine=by_machine,
            known_machine_ids=known,
            data_origin="synthetic_demo",
        )
    return _ok(
        "get_machine_incident_count",
        bool(by_machine),
        f"Found {total} incident records across {len(by_machine)} machines.",
        machine_id=None,
        count=total,
        by_machine=by_machine,
        known_machine_ids=known,
        data_origin="synthetic_demo",
    )


# ----------------------------------------------------------------------
# LangChain tool schemas and registration
# ----------------------------------------------------------------------
class MachineIdArgs(BaseModel):
    machine_id: str = Field(
        ...,
        min_length=3,
        max_length=20,
        description="Fleet machine ID such as PRESS-01, CNC-02, PUMP-03, COMP-04 or CONV-05.",
    )


class OptionalMachineArgs(BaseModel):
    machine_id: str | None = Field(
        default=None,
        max_length=20,
        description="Optional fleet machine ID; omit to query the whole factory.",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of records to return (1-200).",
    )


class SearchArgs(BaseModel):
    query: str = Field(
        ...,
        min_length=1,
        max_length=300,
        description="Factory record search phrase or keywords.",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of matching records to return (1-50).",
    )


class OptionalMachineCountArgs(BaseModel):
    machine_id: str | None = Field(
        default=None,
        max_length=20,
        description="Optional fleet machine ID; omit for counts for every machine.",
    )


class EmptyArgs(BaseModel):
    """No arguments."""


get_machine_details_tool = StructuredTool.from_function(
    func=get_machine_details,
    name="get_machine_details",
    description=(
        "Return a machine profile from the FactoryPulse SQLite store: machine type, "
        "record counts by source, date range, latest sensor status and recent records. "
        "Use for 'tell me about <machine>', 'machine information' or 'details of <machine>'. "
        "Requires a fleet machine_id such as PRESS-01. Unknown but well-formed IDs return "
        "found=false instead of inventing data."
    ),
    args_schema=MachineIdArgs,
)

get_machine_status_tool = StructuredTool.from_function(
    func=get_machine_status,
    name="get_machine_status",
    description=(
        "Return the latest stored sensor status for one machine: overall status, latest "
        "reading per metric (vibration, temperature, pressure) and reading count. Use for "
        "'current status', 'latest reading' or 'machine health' questions. Requires machine_id."
    ),
    args_schema=MachineIdArgs,
)

get_incident_history_tool = StructuredTool.from_function(
    func=get_incident_history,
    name="get_incident_history",
    description=(
        "Return incident records from incident_logs.csv, optionally filtered by machine_id. "
        "Each record includes incident ID, date, severity, description, root cause, corrective "
        "action and status. Use for 'incident history', 'what happened to <machine>' or "
        "'list incidents'. Omit machine_id for all incidents."
    ),
    args_schema=OptionalMachineArgs,
)

get_maintenance_history_tool = StructuredTool.from_function(
    func=get_maintenance_history,
    name="get_maintenance_history",
    description=(
        "Return maintenance records from maintenance_records.csv, optionally filtered by "
        "machine_id. Each record includes maintenance ID, date, maintenance type, activity, "
        "findings, corrective action and technician. Use for 'maintenance history', 'service "
        "history' or 'repairs'. Omit machine_id for all maintenance records."
    ),
    args_schema=OptionalMachineArgs,
)

search_factory_records_tool = StructuredTool.from_function(
    func=search_factory_records,
    name="search_factory_records",
    description=(
        "Search all FactoryPulse SQLite chunks (PDF product knowledge, incidents, maintenance "
        "and sensor readings) for a phrase or keywords. Use when no more specific tool fits or "
        "when the user asks about a topic rather than one machine. Returns matching records with "
        "source, date, category, machine_id and a snippet."
    ),
    args_schema=SearchArgs,
)

get_incident_summary_tool = StructuredTool.from_function(
    func=get_incident_summary,
    name="get_incident_summary",
    description=(
        "Return factory-wide incident totals from SQLite: total incidents, counts by machine, "
        "severity, status and category, plus the incident date range. Use for 'incident summary', "
        "'factory overview' or 'how are incidents distributed'. Takes no arguments."
    ),
    args_schema=EmptyArgs,
)

get_machine_incident_count_tool = StructuredTool.from_function(
    func=get_machine_incident_count,
    name="get_machine_incident_count",
    description=(
        "Count incident records for one machine, or for every machine when machine_id is "
        "omitted. Use for 'how many incidents does <machine> have?' or 'incident count'."
    ),
    args_schema=OptionalMachineCountArgs,
)


TOOLS = [
    get_machine_details_tool,
    get_machine_status_tool,
    get_incident_history_tool,
    get_maintenance_history_tool,
    search_factory_records_tool,
    get_incident_summary_tool,
    get_machine_incident_count_tool,
]
TOOL_MAP = {tool.name: tool for tool in TOOLS}

__all__ = [
    "TOOLS",
    "TOOL_MAP",
    "get_machine_details",
    "get_machine_status",
    "get_incident_history",
    "get_maintenance_history",
    "search_factory_records",
    "get_incident_summary",
    "get_machine_incident_count",
    "normalize_machine_id",
]
