"""SQLite metadata layer: schema, indexes, row parity with CSV, query helpers."""
import csv
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

import metadata_store

PROJECT_DIR = Path(__file__).resolve().parents[1]
PROCESSED_CSV = PROJECT_DIR / "data" / "processed" / "rag_documents.csv"
SQLITE_DB = PROJECT_DIR / "data" / "processed" / "rag_metadata.sqlite"
SCHEMA_SQL = PROJECT_DIR / "database_schema.sql"
VERIFICATION_JSON = PROJECT_DIR / "reports" / "metadata_verification.json"
REQUIRED_COLUMNS = [
    "doc_id", "chunk_id", "source", "date", "category", "machine_id", "content", "data_origin",
]


def read_csv_rows():
    with open(PROCESSED_CSV, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def db_rows():
    connection = sqlite3.connect(str(SQLITE_DB))
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute("SELECT * FROM rag_metadata ORDER BY chunk_id")]
    finally:
        connection.close()


def test_schema_file_has_required_columns_and_indexes():
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS rag_metadata" in sql
    for column in REQUIRED_COLUMNS + ["page", "chunk_index"]:
        assert re.search(rf"^\s+{column}\s+TEXT|^\s+{column}\s+INTEGER", sql, flags=re.MULTILINE), (
            f"Column {column} missing from database_schema.sql"
        )
    assert "chunk_id    TEXT PRIMARY KEY" in sql
    for column in ("source", "category", "machine_id"):
        assert re.search(
            rf"CREATE INDEX IF NOT EXISTS \w+ ON rag_metadata\({column}\)", sql
        ), f"Missing SQL index on {column}"
    assert "data_origin IN ('original_pdf', 'synthetic_demo')" in sql


def test_sqlite_table_has_required_columns_and_unique_chunk_ids():
    connection = sqlite3.connect(str(SQLITE_DB))
    try:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(rag_metadata)")]
        for column in REQUIRED_COLUMNS + ["page", "chunk_index"]:
            assert column in columns
        total = connection.execute("SELECT COUNT(*) FROM rag_metadata").fetchone()[0]
        distinct_ids = connection.execute("SELECT COUNT(DISTINCT chunk_id) FROM rag_metadata").fetchone()[0]
        empty_content = connection.execute("SELECT COUNT(*) FROM rag_metadata WHERE length(trim(content)) = 0").fetchone()[0]
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        connection.close()
    assert total == 54
    assert distinct_ids == total
    assert empty_content == 0
    assert integrity == "ok"


def test_csv_and_sqlite_row_counts_and_records_match():
    csv_rows = read_csv_rows()
    sql_rows = db_rows()
    assert len(csv_rows) == len(sql_rows)
    csv_by_id = {row["chunk_id"]: row for row in csv_rows}
    sql_by_id = {row["chunk_id"]: row for row in sql_rows}
    assert set(csv_by_id) == set(sql_by_id)
    for chunk_id, csv_row in csv_by_id.items():
        sql_row = sql_by_id[chunk_id]
        for column in ["doc_id", "chunk_id", "source", "date", "category", "machine_id", "content", "data_origin"]:
            assert sql_row[column] == csv_row[column], f"{chunk_id}.{column} differs between CSV and SQLite"
            assert str(sql_row[column]).strip()
        expected_page = int(csv_row["page"]) if csv_row["page"] else None
        assert sql_row["page"] == expected_page
        assert sql_row["chunk_index"] == int(csv_row["chunk_index"])
        assert re.match(r"^\d{4}-\d{2}-\d{2}$", sql_row["date"])
        date.fromisoformat(sql_row["date"])


def test_required_sql_indexes_exist_on_metadata_columns():
    connection = sqlite3.connect(str(SQLITE_DB))
    try:
        index_list = connection.execute("PRAGMA index_list(rag_metadata)").fetchall()
        indexed_columns = {}
        for index in index_list:
            index_name = index[1]
            columns = [info[2] for info in connection.execute(f"PRAGMA index_info('{index_name}')")]
            for column in columns:
                indexed_columns.setdefault(column, []).append(index_name)
    finally:
        connection.close()
    for column in ("source", "category", "machine_id", "doc_id", "chunk_id"):
        assert column in indexed_columns, f"No SQL index found for column {column}"
    assert any(name == "idx_rag_metadata_source" for name in indexed_columns["source"])
    assert any(name == "idx_rag_metadata_category" for name in indexed_columns["category"])
    assert any(name == "idx_rag_metadata_machine_id" for name in indexed_columns["machine_id"])


def test_metadata_queries_filter_by_source_category_and_machine():
    sensors = metadata_store.fetch_chunks(source="sensor_readings.csv")
    assert len(sensors) == 26
    assert {row["source"] for row in sensors} == {"sensor_readings.csv"}

    press = metadata_store.fetch_chunks(machine_id="PRESS-01")
    assert len(press) == 17
    assert {row["machine_id"] for row in press} == {"PRESS-01"}

    vibration_readings = metadata_store.fetch_chunks(category="vibration_reading")
    assert len(vibration_readings) == 8
    assert {row["category"] for row in vibration_readings} == {"vibration_reading"}

    pdf_chunks = metadata_store.fetch_chunks(source="FactoryPulse public client knowledge.pdf")
    assert len(pdf_chunks) == 2
    assert {row["data_origin"] for row in pdf_chunks} == {"original_pdf"}

    synthetic_press_sensors = metadata_store.fetch_chunks(
        source="sensor_readings.csv", machine_id="PRESS-01"
    )
    assert len(synthetic_press_sensors) == 8
    assert all(row["data_origin"] == "synthetic_demo" for row in synthetic_press_sensors)

    assert metadata_store.count_rows() == 54
    assert metadata_store.count_rows() == len(read_csv_rows())


def test_metadata_verification_report_matches_live_state():
    report = json.loads(VERIFICATION_JSON.read_text(encoding="utf-8"))
    assert report["verified"] is True
    assert report["csv_records"] == report["sqlite_records"] == 54
    assert report["counts_match"] is True
    assert report["chunk_ids_match"] is True
    assert report["content_and_fields_match"] is True
    assert report["sqlite_integrity_check"] == "ok"
    assert all(report["required_indexes_present"].values())
    assert report["by_source"] == {
        "FactoryPulse public client knowledge.pdf": 2,
        "incident_logs.csv": 12,
        "maintenance_records.csv": 14,
        "sensor_readings.csv": 26,
    }
    assert report["by_data_origin"] == {"original_pdf": 2, "synthetic_demo": 52}

    live = metadata_store.verify_metadata_csv_sqlite(PROCESSED_CSV, SQLITE_DB)
    assert live["verified"] is True
    assert live["csv_records"] == report["csv_records"]
    assert live["sqlite_records"] == report["sqlite_records"]
    assert live["by_source"] == report["by_source"]
