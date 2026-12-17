"""Raw source files and the original baseline index must remain unchanged."""
import csv
import hashlib
import json
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((Path(__file__).parent / "raw_manifest.json").read_text(encoding="utf-8"))
SYNTHETIC_FILES = ["maintenance_records.csv", "incident_logs.csv", "sensor_readings.csv"]
EXPECTED_RAW_HEADER_COLUMNS = {"date", "machine_id", "machine_type", "category", "data_origin"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("relative_path", sorted(MANIFEST["raw_files"]))
def test_raw_source_file_unchanged(relative_path):
    path = PROJECT_DIR / relative_path
    assert path.is_file(), f"Raw source missing: {relative_path}"
    assert sha256(path) == MANIFEST["raw_files"][relative_path], (
        f"Raw file {relative_path} was modified; raw data must be preserved"
    )


@pytest.mark.parametrize("relative_path", sorted(MANIFEST["baseline_files"]))
def test_baseline_pdf_only_index_unchanged(relative_path):
    path = PROJECT_DIR / relative_path
    assert path.is_file()
    assert sha256(path) == MANIFEST["baseline_files"][relative_path], (
        f"Baseline artifact {relative_path} was modified; before/after comparison would be invalid"
    )


def test_original_pdf_is_kept_alongside_synthetic_csvs():
    pdf = PROJECT_DIR / "data" / "FactoryPulse public client knowledge.pdf"
    assert pdf.is_file() and pdf.stat().st_size > 0
    for filename in SYNTHETIC_FILES:
        assert (PROJECT_DIR / "data" / filename).is_file()


@pytest.mark.parametrize("filename", SYNTHETIC_FILES)
def test_every_non_empty_synthetic_raw_row_is_labelled(filename):
    with open(PROJECT_DIR / "data" / filename, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = set(reader.fieldnames or [])
        assert EXPECTED_RAW_HEADER_COLUMNS <= header
        rows = list(reader)
    non_empty = [row for row in rows if any(str(value or "").strip() for value in row.values())]
    assert len(non_empty) >= 12, "Synthetic demonstration dataset is too small to test retrieval"
    assert {row["data_origin"] for row in non_empty} == {"synthetic_demo"}


def test_synthetic_rows_cover_required_manufacturing_scenarios():
    with open(PROJECT_DIR / "data" / "maintenance_records.csv", newline="", encoding="utf-8") as handle:
        maintenance = " ".join(" ".join(row.values()) for row in csv.DictReader(handle)).lower()
    for term in ["bearing", "replac", "overheat", "vibration", "temperature", "pressure", "corrective"]:
        assert term in maintenance, f"maintenance_records.csv missing scenario term: {term}"

    with open(PROJECT_DIR / "data" / "incident_logs.csv", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        incident_header = " ".join(reader.fieldnames or []).lower()
        incidents = " ".join(" ".join(row.values()) for row in reader).lower()
    for column in ["description", "root_cause", "corrective_action"]:
        assert column in incident_header, f"incident_logs.csv missing column: {column}"
    for term in ["overheating", "vibration", "pressure", "cooling"]:
        assert term in incidents, f"incident_logs.csv missing scenario term: {term}"

    with open(PROJECT_DIR / "data" / "sensor_readings.csv", newline="", encoding="utf-8") as handle:
        sensors = " ".join(" ".join(row.values()) for row in csv.DictReader(handle)).lower()
    for term in ["temperature", "pressure", "vibration"]:
        assert term in sensors, f"sensor_readings.csv missing metric: {term}"
