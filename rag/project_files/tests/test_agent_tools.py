"""V0.5 agent tools: real LangChain tools over the existing SQLite schema."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from langchain_core.tools import StructuredTool

import agent.tools as tools

PROJECT_DIR = Path(__file__).resolve().parents[1]
SQLITE_DB = PROJECT_DIR / "data" / "processed" / "rag_metadata.sqlite"


def table_count() -> int:
    connection = sqlite3.connect(str(SQLITE_DB))
    try:
        return int(connection.execute("SELECT COUNT(*) FROM rag_metadata").fetchone()[0])
    finally:
        connection.close()


def test_tools_are_registered_as_langchain_structured_tools():
    names = {tool.name for tool in tools.TOOLS}
    assert names == {
        "get_machine_details",
        "get_machine_status",
        "get_incident_history",
        "get_maintenance_history",
        "search_factory_records",
        "get_incident_summary",
        "get_machine_incident_count",
    }
    assert set(tools.TOOL_MAP) == names
    for tool in tools.TOOLS:
        assert isinstance(tool, StructuredTool)
        assert tool.description and len(tool.description) > 40
        assert tool.args_schema is not None


def test_machine_details_returns_actual_press_records():
    result = tools.get_machine_details("PRESS-01")
    assert result["ok"] is True
    assert result["found"] is True
    assert result["machine_type"] == "Hydraulic press"
    assert result["counts"] == {
        "total": 17,
        "incidents": 4,
        "maintenance": 5,
        "sensor_readings": 8,
        "product_knowledge": 0,
    }
    assert result["date_range"] == {"first": "2026-09-18", "last": "2026-11-08"}
    assert result["latest_status"] == "normal"
    assert result["data_origin"] == "synthetic_demo"


def test_machine_details_unknown_and_invalid_ids_are_honest():
    unknown = tools.get_machine_details("ZZZ-99")
    assert unknown["ok"] is True
    assert unknown["found"] is False
    assert unknown["records"] == []
    assert unknown["counts"]["total"] == 0
    assert "ZZZ-99" in unknown["message"]
    assert set(unknown["known_machine_ids"]) == {
        "PRESS-01", "CNC-02", "PUMP-03", "COMP-04", "CONV-05"
    }

    invalid = tools.get_machine_details("not a machine")
    assert invalid["ok"] is False
    assert invalid["found"] is False
    assert "Invalid machine_id" in invalid["error"]


def test_machine_status_reports_latest_reading_per_metric():
    press = tools.get_machine_status("PRESS-01")
    assert press["ok"] is True and press["found"] is True
    assert press["overall_status"] == "normal"
    assert press["reading_count"] == 8
    assert set(press["latest_by_metric"]) == {"vibration", "temperature", "pressure"}
    assert press["latest_by_metric"]["temperature"]["record_id"] == "SR-007"
    assert press["latest_by_metric"]["temperature"]["value"] == "62.0"

    pump = tools.get_machine_status("PUMP-03")
    assert pump["overall_status"] == "warning"
    assert pump["latest_by_metric"]["vibration"]["status"] == "warning"

    missing = tools.get_machine_status("ZZZ-99")
    assert missing["ok"] is True and missing["found"] is False


def test_incident_history_returns_exact_machine_records():
    cnc = tools.get_incident_history("CNC-02")
    assert cnc["ok"] is True and cnc["found"] is True
    assert cnc["count"] == 2
    assert {record["record_id"] for record in cnc["records"]} == {"INC-005", "INC-008"}
    assert all(record["machine_id"] == "CNC-02" for record in cnc["records"])
    assert all(record["data_origin"] == "synthetic_demo" for record in cnc["records"])

    all_incidents = tools.get_incident_history()
    assert all_incidents["count"] == 12

    missing = tools.get_incident_history("ZZZ-99")
    assert missing["ok"] is True and missing["found"] is False

    bad_limit = tools.get_incident_history("PRESS-01", limit=0)
    assert bad_limit["ok"] is False
    assert "limit" in bad_limit["error"]


def test_maintenance_history_returns_exact_machine_records():
    pump = tools.get_maintenance_history("PUMP-03")
    assert pump["ok"] is True and pump["found"] is True
    assert pump["count"] == 2
    assert {record["record_id"] for record in pump["records"]} == {"MNT-005", "MNT-011"}
    assert all(record["machine_id"] == "PUMP-03" for record in pump["records"])
    assert all(record["maintenance_type"] for record in pump["records"])

    all_maintenance = tools.get_maintenance_history()
    assert all_maintenance["count"] == 14

    missing = tools.get_maintenance_history("ZZZ-99")
    assert missing["ok"] is True and missing["found"] is False


def test_search_factory_records_is_parameterised_and_safe():
    result = tools.search_factory_records("bearing replacement")
    assert result["ok"] is True and result["found"] is True
    assert result["count"] >= 1
    assert any(record["record_id"] == "SR-025" for record in result["records"])

    specific = tools.search_factory_records("SKF 6208")
    assert specific["ok"] is True and specific["found"] is True
    assert any(record["record_id"] == "MNT-003" for record in specific["records"])

    no_match = tools.search_factory_records("zzzz-no-such-record-zzzz")
    assert no_match["ok"] is True and no_match["found"] is False

    injection = tools.search_factory_records("'; DROP TABLE rag_metadata; --")
    assert injection["ok"] is True
    assert injection["found"] is False
    assert table_count() == 54

    empty = tools.search_factory_records("   ")
    assert empty["ok"] is False


def test_incident_summary_matches_actual_sqlite_totals():
    summary = tools.get_incident_summary()
    assert summary["ok"] is True and summary["found"] is True
    assert summary["total"] == 12
    assert summary["by_machine"] == {
        "CNC-02": 2, "COMP-04": 2, "CONV-05": 2, "PRESS-01": 4, "PUMP-03": 2
    }
    assert summary["by_severity"] == {"Medium": 6, "High": 4, "Low": 2}
    assert summary["by_status"] == {"Closed": 11, "Monitoring": 1}
    assert summary["date_range"] == {"first": "2026-09-18", "last": "2026-11-04"}


def test_machine_incident_count_single_and_factory_wide():
    press = tools.get_machine_incident_count("PRESS-01")
    assert press["ok"] is True and press["found"] is True
    assert press["count"] == 4
    assert press["machine_exists"] is True

    all_machines = tools.get_machine_incident_count()
    assert all_machines["ok"] is True
    assert all_machines["count"] == 12
    assert all_machines["by_machine"]["PRESS-01"] == 4

    missing = tools.get_machine_incident_count("ZZZ-99")
    assert missing["ok"] is True and missing["found"] is False
    assert missing["count"] == 0


def test_tools_do_not_modify_the_metadata_database():
    before = table_count()
    tools.get_machine_details("PRESS-01")
    tools.get_machine_status("CNC-02")
    tools.get_incident_history("COMP-04")
    tools.get_maintenance_history("CONV-05")
    tools.search_factory_records("vibration")
    tools.get_incident_summary()
    tools.get_machine_incident_count("PUMP-03")
    assert table_count() == before == 54

    connection = sqlite3.connect(str(SQLITE_DB))
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()
