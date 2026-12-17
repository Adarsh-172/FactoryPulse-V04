"""FactoryPulse V0.4 metadata layer: CSV + SQLite store for RAG chunks.

The cleaned, chunked documents live in ``data/processed/rag_documents.csv``.
This module mirrors that CSV into a SQLite table defined by
``database_schema.sql`` and verifies that both stores agree row for row.

Usage (from rag/project_files)::

    python metadata_store.py            # build SQLite from CSV, then verify
    python metadata_store.py --verify   # verify existing SQLite against CSV
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROCESSED_DIR = BASE_DIR / "data" / "processed"
RAG_DOCUMENTS_CSV = PROCESSED_DIR / "rag_documents.csv"
RAG_METADATA_DB = PROCESSED_DIR / "rag_metadata.sqlite"
SCHEMA_PATH = BASE_DIR / "database_schema.sql"
VERIFICATION_JSON = BASE_DIR / "reports" / "metadata_verification.json"

REQUIRED_COLUMNS = [
    "doc_id",
    "chunk_id",
    "source",
    "date",
    "category",
    "machine_id",
    "content",
    "data_origin",
]
OPTIONAL_COLUMNS = ["page", "chunk_index"]
ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
TABLE_NAME = "rag_metadata"
# Index name required for each metadata column (see database_schema.sql).
REQUIRED_INDEXES = {
    "source": "idx_rag_metadata_source",
    "category": "idx_rag_metadata_category",
    "machine_id": "idx_rag_metadata_machine_id",
}


def _rel(path: Path) -> str:
    """Return a project-relative POSIX path when possible."""
    try:
        return Path(path).resolve().relative_to(BASE_DIR).as_posix()
    except ValueError:
        return str(path)


def read_rag_documents_csv(csv_path: Path = RAG_DOCUMENTS_CSV) -> list[dict]:
    """Read and validate the processed RAG documents CSV."""
    csv_path = Path(csv_path)
    if not csv_path.is_file():
        raise FileNotFoundError(
            f"Processed documents CSV not found: {csv_path}. Run data_cleaning.py first."
        )
    rows: list[dict] = []
    seen_chunk_ids: set[str] = set()
    with open(csv_path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        missing = [col for col in REQUIRED_COLUMNS if col not in header]
        if missing:
            raise ValueError(f"{csv_path} is missing required columns: {missing}")
        for line_number, raw in enumerate(reader, start=2):
            page_raw = (raw.get("page") or "").strip()
            chunk_index_raw = (raw.get("chunk_index") or "").strip()
            row = {col: (raw.get(col) or "") for col in REQUIRED_COLUMNS}
            row["page"] = int(page_raw) if page_raw else None
            row["chunk_index"] = int(chunk_index_raw) if chunk_index_raw else 0
            chunk_id = row["chunk_id"].strip()
            if not chunk_id:
                raise ValueError(f"Empty chunk_id on line {line_number} of {csv_path}")
            if chunk_id in seen_chunk_ids:
                raise ValueError(f"Duplicate chunk_id '{chunk_id}' on line {line_number}")
            seen_chunk_ids.add(chunk_id)
            rows.append(row)
    return rows


def connect(db_path: Path = RAG_METADATA_DB) -> sqlite3.Connection:
    """Open a SQLite connection with row access by column name."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    return connection


def build_database(
    csv_path: Path = RAG_DOCUMENTS_CSV,
    db_path: Path = RAG_METADATA_DB,
    schema_path: Path = SCHEMA_PATH,
) -> dict:
    """Recreate the SQLite metadata database from the processed CSV."""
    csv_path, db_path, schema_path = Path(csv_path), Path(db_path), Path(schema_path)
    rows = read_rag_documents_csv(csv_path)
    schema_sql = schema_path.read_text(encoding="utf-8")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Fresh build so stale chunks can never survive a rebuild.
    if db_path.exists():
        db_path.unlink()

    connection = connect(db_path)
    try:
        connection.executescript(schema_sql)
        connection.executemany(
            f"""
            INSERT INTO {TABLE_NAME} (
                doc_id, chunk_id, source, date, category, machine_id,
                content, data_origin, page, chunk_index
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    row["doc_id"],
                    row["chunk_id"],
                    row["source"],
                    row["date"],
                    row["category"],
                    row["machine_id"],
                    row["content"],
                    row["data_origin"],
                    row["page"],
                    row["chunk_index"],
                )
                for row in rows
            ],
        )
        connection.commit()
        table_columns = [
            info["name"] for info in connection.execute(f"PRAGMA table_info({TABLE_NAME})")
        ]
        sqlite_count = connection.execute(f"SELECT COUNT(*) FROM {TABLE_NAME}").fetchone()[0]
    finally:
        connection.close()

    return {
        "csv_path": _rel(csv_path),
        "sqlite_path": _rel(db_path),
        "schema_path": _rel(schema_path),
        "csv_records_read": len(rows),
        "sqlite_records_written": int(sqlite_count),
        "table_columns": table_columns,
    }


def verify_metadata_csv_sqlite(
    csv_path: Path = RAG_DOCUMENTS_CSV,
    db_path: Path = RAG_METADATA_DB,
) -> dict:
    """Compare the processed CSV with the SQLite table field by field."""
    csv_path, db_path = Path(csv_path), Path(db_path)
    csv_rows = read_rag_documents_csv(csv_path)
    if not db_path.is_file():
        raise FileNotFoundError(
            f"SQLite metadata database not found: {db_path}. Run metadata_store.py first."
        )

    connection = connect(db_path)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        table_exists = connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE_NAME,),
        ).fetchone()[0] > 0
        if not table_exists:
            raise RuntimeError(f"Table '{TABLE_NAME}' is missing from {db_path}")
        table_columns = [
            info["name"] for info in connection.execute(f"PRAGMA table_info({TABLE_NAME})")
        ]
        sqlite_rows = connection.execute(
            f"SELECT {', '.join(ALL_COLUMNS)} FROM {TABLE_NAME}"
        ).fetchall()

        index_rows = connection.execute(f"PRAGMA index_list({TABLE_NAME})").fetchall()
        indexes = {}
        for index in index_rows:
            index_name = index["name"]
            columns = [
                info["name"] for info in connection.execute(f"PRAGMA index_info('{index_name}')")
            ]
            indexes[index_name] = {"columns": columns, "unique": bool(index["unique"])}
        index_presence = {}
        for column, expected_name in REQUIRED_INDEXES.items():
            index_presence[column] = any(
                column in details["columns"] for details in indexes.values()
            )
        by_source = {
            row["source"]: int(row["n"])
            for row in connection.execute(
                f"SELECT source, COUNT(*) AS n FROM {TABLE_NAME} GROUP BY source ORDER BY source"
            )
        }
        by_origin = {
            row["data_origin"]: int(row["n"])
            for row in connection.execute(
                f"SELECT data_origin, COUNT(*) AS n FROM {TABLE_NAME} "
                f"GROUP BY data_origin ORDER BY data_origin"
            )
        }
        by_category = {
            row["category"]: int(row["n"])
            for row in connection.execute(
                f"SELECT category, COUNT(*) AS n FROM {TABLE_NAME} "
                f"GROUP BY category ORDER BY category"
            )
        }
    finally:
        connection.close()

    sqlite_by_id = {row["chunk_id"]: dict(row) for row in sqlite_rows}
    csv_by_id = {row["chunk_id"]: row for row in csv_rows}
    missing_in_sqlite = sorted(set(csv_by_id) - set(sqlite_by_id))
    missing_in_csv = sorted(set(sqlite_by_id) - set(csv_by_id))

    field_mismatches = []
    for chunk_id in sorted(set(csv_by_id) & set(sqlite_by_id)):
        csv_row, sql_row = csv_by_id[chunk_id], sqlite_by_id[chunk_id]
        for column in ALL_COLUMNS:
            if csv_row[column] != sql_row[column]:
                field_mismatches.append(
                    {
                        "chunk_id": chunk_id,
                        "column": column,
                        "csv_value": csv_row[column],
                        "sqlite_value": sql_row[column],
                    }
                )

    required_columns_present = all(col in table_columns for col in REQUIRED_COLUMNS)
    result = {
        "generated_by": "metadata_store.py",
        "csv_path": _rel(csv_path),
        "sqlite_path": _rel(db_path),
        "schema_path": _rel(SCHEMA_PATH),
        "csv_records": len(csv_rows),
        "sqlite_records": len(sqlite_rows),
        "counts_match": len(csv_rows) == len(sqlite_rows),
        "chunk_ids_match": not missing_in_sqlite and not missing_in_csv,
        "content_and_fields_match": not field_mismatches,
        "missing_in_sqlite": missing_in_sqlite,
        "missing_in_csv": missing_in_csv,
        "field_mismatches": field_mismatches[:25],
        "required_columns_present": required_columns_present,
        "table_columns": table_columns,
        "required_indexes_present": index_presence,
        "indexes": indexes,
        "sqlite_integrity_check": integrity,
        "by_source": by_source,
        "by_data_origin": by_origin,
        "by_category": by_category,
    }
    result["verified"] = bool(
        result["counts_match"]
        and result["chunk_ids_match"]
        and result["content_and_fields_match"]
        and required_columns_present
        and all(index_presence.values())
        and integrity == "ok"
    )
    return result


def sync_metadata(
    csv_path: Path = RAG_DOCUMENTS_CSV,
    db_path: Path = RAG_METADATA_DB,
    schema_path: Path = SCHEMA_PATH,
    verification_path: Path = VERIFICATION_JSON,
) -> dict:
    """Build SQLite from CSV, verify parity and write the verification report."""
    verification_path = Path(verification_path)
    build_info = build_database(csv_path, db_path, schema_path)
    result = verify_metadata_csv_sqlite(csv_path, db_path)
    result["build"] = build_info
    verification_path.parent.mkdir(parents=True, exist_ok=True)
    verification_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if not result["verified"]:
        raise RuntimeError(f"Metadata verification failed: {result}")
    return result


def fetch_chunks(
    db_path: Path = RAG_METADATA_DB,
    source: str | None = None,
    category: str | None = None,
    machine_id: str | None = None,
) -> list[dict]:
    """Fetch chunk rows filtered by optional metadata columns."""
    clauses, params = [], []
    for column, value in (("source", source), ("category", category), ("machine_id", machine_id)):
        if value is not None:
            clauses.append(f"{column} = ?")
            params.append(value)
    query = f"SELECT {', '.join(ALL_COLUMNS)} FROM {TABLE_NAME}"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY chunk_id"
    connection = connect(db_path)
    try:
        return [dict(row) for row in connection.execute(query, params).fetchall()]
    finally:
        connection.close()


def count_rows(db_path: Path = RAG_METADATA_DB) -> int:
    """Return the number of chunk rows stored in SQLite."""
    connection = connect(db_path)
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {TABLE_NAME}").fetchone()[0])
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build/verify the FactoryPulse SQLite metadata store.")
    parser.add_argument("--csv", type=Path, default=RAG_DOCUMENTS_CSV)
    parser.add_argument("--db", type=Path, default=RAG_METADATA_DB)
    parser.add_argument("--schema", type=Path, default=SCHEMA_PATH)
    parser.add_argument(
        "--verify-only",
        "--verify",
        dest="verify_only",
        action="store_true",
        help="Verify without rebuilding SQLite (aliases: --verify, --verify-only).",
    )
    args = parser.parse_args(argv)

    if args.verify_only:
        result = verify_metadata_csv_sqlite(args.csv, args.db)
        result["build"] = None
        VERIFICATION_JSON.parent.mkdir(parents=True, exist_ok=True)
        VERIFICATION_JSON.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    else:
        result = sync_metadata(args.csv, args.db, args.schema, VERIFICATION_JSON)

    print(f"CSV records:    {result['csv_records']}")
    print(f"SQLite records: {result['sqlite_records']}")
    print(f"Counts match:   {result['counts_match']}")
    print(f"Chunk IDs match:{result['chunk_ids_match']}")
    print(f"Fields match:   {result['content_and_fields_match']}")
    print(f"Indexes present:{result['required_indexes_present']}")
    print(f"SQLite integrity: {result['sqlite_integrity_check']}")
    print(f"Verified:       {result['verified']}")
    if not result["verified"]:
        print("METADATA VERIFICATION FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
