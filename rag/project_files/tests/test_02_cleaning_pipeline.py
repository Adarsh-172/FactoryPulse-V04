"""Data cleaning pipeline outputs: counts, normalization, validation, provenance."""
import csv
import hashlib
import json
import re
from datetime import date
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[1]
SUMMARY_PATH = PROJECT_DIR / "reports" / "cleaning_summary.json"
REPORT_PATH = PROJECT_DIR / "reports" / "cleaning_report.md"
PROCESSED_CSV = PROJECT_DIR / "data" / "processed" / "rag_documents.csv"
REQUIRED_COLUMNS = [
    "doc_id", "chunk_id", "source", "date", "category", "machine_id", "content", "data_origin",
]
PDF_SOURCE = "FactoryPulse public client knowledge.pdf"
CSV_SOURCES = ["maintenance_records.csv", "incident_logs.csv", "sensor_readings.csv"]
ALL_SOURCES = [PDF_SOURCE] + CSV_SOURCES
MACHINE_IDS = {"PRESS-01", "CNC-02", "PUMP-03", "COMP-04", "CONV-05"}
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def load_summary():
    return json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))


def load_processed():
    with open(PROCESSED_CSV, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_cleaning_outputs_exist():
    for path in (SUMMARY_PATH, REPORT_PATH, PROCESSED_CSV, PROJECT_DIR / "data" / "processed" / "rag_metadata.sqlite"):
        assert path.is_file(), f"Missing cleaning output: {path}"


def test_summary_rows_before_matches_actual_raw_rows():
    summary = load_summary()
    assert summary["by_source"][PDF_SOURCE]["rows_before"] == 1
    for filename in CSV_SOURCES:
        with open(PROJECT_DIR / "data" / filename, newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            header = next(reader)
            data_rows = sum(1 for _ in reader)
        assert header, f"{filename} has no header"
        assert summary["by_source"][filename]["rows_before"] == data_rows, (
            f"Cleaning summary rows_before for {filename} does not match the raw file"
        )


def test_summary_counts_are_internally_consistent():
    summary = load_summary()
    totals = summary["totals"]
    assert totals["rows_before_cleaning"] == sum(
        summary["by_source"][source]["rows_before"] for source in ALL_SOURCES
    )
    assert totals["empty_rows_removed"] == len(summary["empty_rows"])
    assert totals["duplicate_rows_removed"] == len(summary["duplicate_rows"])
    assert totals["invalid_records_removed"] == len(summary["invalid_records"])
    assert (
        totals["rows_before_cleaning"]
        - totals["empty_rows_removed"]
        - totals["duplicate_rows_removed"]
        - totals["invalid_records_removed"]
        == totals["rows_after_cleaning"]
    )
    assert totals["rows_after_cleaning"] == sum(
        summary["by_source"][source]["rows_after"] for source in ALL_SOURCES
    )
    rows = load_processed()
    assert totals["chunks_created"] == len(rows)
    assert totals["chunks_created"] == sum(
        summary["by_source"][source]["chunks_created"] for source in ALL_SOURCES
    )
    assert len({row["doc_id"] for row in rows}) == totals["rows_after_cleaning"]


def test_summary_raw_hashes_match_actual_raw_files():
    summary = load_summary()
    for source in ALL_SOURCES:
        assert summary["by_source"][source]["raw_sha256"] == sha256(PROJECT_DIR / "data" / source)


def test_removed_rows_were_actually_removed():
    summary = load_summary()
    rows = load_processed()
    all_content = " ".join(row["content"] for row in rows)
    all_ids = {row["doc_id"] for row in rows}

    empty_sources = sorted(item["source"] for item in summary["empty_rows"])
    assert empty_sources == sorted(CSV_SOURCES)
    assert {item["source"] for item in summary["duplicate_rows"]} == set(CSV_SOURCES)
    assert {item["record_id"] for item in summary["duplicate_rows"]} == {"MNT-006", "INC-004", "SR-015"}

    invalid_ids = {item["record_id"] for item in summary["invalid_records"]}
    assert invalid_ids == {
        "MNT-015", "MNT-016", "INC-013", "INC-014",
        "SR-027", "SR-028", "SR-029", "SR-030", "SR-031",
    }
    assert invalid_ids.isdisjoint(all_ids)
    for reason_fragment in ["missing required field 'machine_id'", "invalid calendar date", "non-numeric", "outside plausible range", "does not match metric"]:
        assert any(
            reason_fragment in reason
            for item in summary["invalid_records"]
            for reason in item["reasons"]
        ), f"Expected validation reason not recorded: {reason_fragment}"
    # Removed dirty rows must not leak into the RAG content.
    for token in ["MNT-015", "MNT-016", "INC-013", "INC-014", "SR-027", "SR-028", "SR-029", "SR-030", "SR-031"]:
        assert token not in all_content
    assert "\x00" not in all_content


def test_retained_clean_records_present():
    rows = load_processed()
    doc_ids = {row["doc_id"] for row in rows}
    expected = (
        {f"MNT-{n:03d}" for n in range(1, 15)}
        | {f"INC-{n:03d}" for n in range(1, 13)}
        | {f"SR-{n:03d}" for n in range(1, 27)}
        | {"PDF-KNOWLEDGE-P01"}
    )
    assert doc_ids == expected
    assert len(rows) == 54
    assert sum(1 for row in rows if row["source"] == PDF_SOURCE) == 2


def test_processed_records_have_complete_metadata_and_clean_content():
    rows = load_processed()
    assert list(rows[0].keys()) == REQUIRED_COLUMNS + ["page", "chunk_index"]
    chunk_ids = set()
    for row in rows:
        for column in REQUIRED_COLUMNS + ["chunk_index"]:
            assert str(row[column]).strip(), f"Empty {column} in {row.get('chunk_id')}"
        assert row["chunk_id"] not in chunk_ids
        chunk_ids.add(row["chunk_id"])
        assert row["chunk_id"] == f"{row['doc_id']}-C{int(row['chunk_index']) + 1:02d}"
        assert row["source"] in ALL_SOURCES
        assert ISO_DATE_RE.match(row["date"])
        date.fromisoformat(row["date"])  # raises if not a real calendar date
        assert row["data_origin"] in {"original_pdf", "synthetic_demo"}
        content = row["content"]
        assert content == content.strip() and len(content) <= 1000
        assert "\x00" not in content and "\t" not in content and "  " not in content
        assert "\ufffd" not in content and ".." not in content
        if row["source"] == PDF_SOURCE:
            assert row["data_origin"] == "original_pdf"
            assert row["machine_id"] == "N/A"
            assert row["page"] == "1"
            assert row["date"] == "2026-11-13"
            assert row["category"] == "product_knowledge"
        else:
            assert row["data_origin"] == "synthetic_demo"
            assert row["machine_id"] in MACHINE_IDS
            assert row["page"] == ""
            assert content.startswith("Synthetic ")
            assert "Data origin: synthetic demonstration data" in content
            assert "not real" in content


def test_text_normalization_was_applied():
    rows = {row["chunk_id"]: row for row in load_processed()}
    mnt_001 = rows["MNT-001-C01"]["content"]
    assert "Activity: Spindle bearing inspection during planned downtime." in mnt_001
    assert "\u00a0" not in mnt_001

    mnt_004 = rows["MNT-004-C01"]["content"]
    assert "Activity: Resolved high discharge temperature on COMP-04 air compressor." in mnt_004
    assert ".." not in mnt_004

    inc_003 = rows["INC-003-C01"]["content"]
    assert "Air compressor COMP-04 raised a high discharge temperature alarm at 116 C;" in inc_003
    assert ".." not in inc_003

    pdf_c01 = rows["PDF-KNOWLEDGE-P01-C01"]["content"]
    assert "user's authorized access" in pdf_c01
    assert "\n" not in pdf_c01

    summary = load_summary()
    assert summary["normalization"]["csv_fields_changed"] >= 4
    assert summary["normalization"]["pdf_pages_normalized"] == 1
    assert any(
        item["after"] == "Resolved high discharge temperature on COMP-04 air compressor"
        for item in summary["normalization"]["examples"]
    )


def test_post_cleaning_and_metadata_checks_passed():
    summary = load_summary()
    checks = summary["post_cleaning_checks"]
    for key in [
        "rows_balance_ok", "required_metadata_complete", "dates_valid",
        "chunk_ids_unique", "content_non_empty", "data_origin_labelled",
    ]:
        assert checks[key] is True, f"Post-cleaning check failed: {key}"
    verification = summary["metadata_verification"]
    assert verification["verified"] is True
    assert verification["counts_match"] is True
    assert verification["chunk_ids_match"] is True
    assert verification["content_and_fields_match"] is True
    assert verification["csv_records"] == verification["sqlite_records"] == 54


def test_cleaning_report_shows_actual_numbers_and_provenance():
    summary = load_summary()
    report = REPORT_PATH.read_text(encoding="utf-8")
    totals = summary["totals"]
    assert f"| Rows before cleaning | {totals['rows_before_cleaning']} |" in report
    assert f"| Empty rows removed | {totals['empty_rows_removed']} |" in report
    assert f"| Duplicate rows removed | {totals['duplicate_rows_removed']} |" in report
    assert f"| Invalid records removed | {totals['invalid_records_removed']} |" in report
    assert f"| Rows after cleaning | {totals['rows_after_cleaning']} |" in report
    assert f"| Chunks created after cleaning | {totals['chunks_created']} |" in report
    assert "synthetic demonstration data" in report.lower()
    assert "not real factory history" in report.lower()
    for item in summary["invalid_records"]:
        assert item["record_id"] in report
    for source in CSV_SOURCES:
        assert source in report
