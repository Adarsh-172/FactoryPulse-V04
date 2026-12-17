"""FactoryPulse V0.4 data cleaning pipeline.

Loads the original FactoryPulse product-knowledge PDF and the three synthetic
demonstration CSVs, cleans and validates every record, splits the cleaned
documents into chunks, and writes:

* ``data/processed/rag_documents.csv``       (chunked documents + metadata)
* ``data/processed/rag_metadata.sqlite``     (SQLite metadata store)
* ``reports/cleaning_report.md``             (runtime-generated report)
* ``reports/cleaning_summary.json``          (machine-readable summary)
* ``reports/metadata_verification.json``     (CSV <-> SQLite parity check)

Raw files in ``data/`` are opened read-only and are never modified.

Usage (from rag/project_files)::

    python data_cleaning.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import unicodedata
from datetime import date as date_cls
from pathlib import Path

from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter

import metadata_store

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PROCESSED_DIR = DATA_DIR / "processed"
REPORTS_DIR = BASE_DIR / "reports"
RAG_DOCUMENTS_CSV = PROCESSED_DIR / "rag_documents.csv"
RAG_METADATA_DB = PROCESSED_DIR / "rag_metadata.sqlite"
SCHEMA_PATH = BASE_DIR / "database_schema.sql"
CLEANING_REPORT_MD = REPORTS_DIR / "cleaning_report.md"
CLEANING_SUMMARY_JSON = REPORTS_DIR / "cleaning_summary.json"

PDF_FILENAME = "FactoryPulse public client knowledge.pdf"
PDF_DATE_FALLBACK = "2026-11-13"  # printed on the PDF: "13 November 2026"
PDF_CATEGORY = "product_knowledge"
PDF_MACHINE_ID = "N/A"
PDF_ORIGIN = "original_pdf"
SYNTHETIC_ORIGIN = "synthetic_demo"

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
CHUNK_COLUMNS = metadata_store.ALL_COLUMNS
METADATA_FIELDS = [
    "doc_id",
    "chunk_id",
    "source",
    "date",
    "category",
    "machine_id",
    "data_origin",
]

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}

# Fictional machine fleet used only by the synthetic demonstration datasets.
MACHINE_FLEET = {
    "PRESS-01": "Hydraulic press",
    "CNC-02": "CNC milling machine",
    "PUMP-03": "Coolant circulation pump",
    "COMP-04": "Air compressor",
    "CONV-05": "Conveyor drive gearbox",
}

# Allowed units and physically plausible ranges for synthetic sensor readings.
METRIC_RULES = {
    "temperature": {"unit": "C", "min": 0.0, "max": 250.0},
    "pressure": {"unit": "bar", "min": 0.0, "max": 350.0},
    "vibration": {"unit": "mm/s", "min": 0.0, "max": 100.0},
}

SOURCE_ORDER = [PDF_FILENAME, "maintenance_records.csv", "incident_logs.csv", "sensor_readings.csv"]
CSV_FILENAMES = SOURCE_ORDER[1:]

SOURCE_SPECS = {
    PDF_FILENAME: {
        "kind": "pdf",
        "data_origin": PDF_ORIGIN,
        "provenance": "Original FactoryPulse public product-knowledge PDF from the earlier submission (kept unchanged).",
    },
    "maintenance_records.csv": {
        "kind": "csv",
        "data_origin": SYNTHETIC_ORIGIN,
        "id_field": "record_id",
        "id_pattern": r"^MNT-\d{3}$",
        "required_fields": [
            "record_id", "date", "machine_id", "machine_type", "category",
            "maintenance_type", "activity", "findings", "corrective_action",
            "technician", "status", "data_origin",
        ],
        "categories": {
            "bearing_maintenance", "vibration_maintenance", "overheating_maintenance",
            "cooling_maintenance", "pressure_maintenance", "general_maintenance",
        },
        "provenance": "Synthetic demonstration data generated for V0.4 (not real factory history).",
    },
    "incident_logs.csv": {
        "kind": "csv",
        "data_origin": SYNTHETIC_ORIGIN,
        "id_field": "incident_id",
        "id_pattern": r"^INC-\d{3}$",
        "required_fields": [
            "incident_id", "date", "machine_id", "machine_type", "category", "severity",
            "description", "root_cause", "corrective_action", "reported_by", "status", "data_origin",
        ],
        "categories": {
            "overheating_incident", "vibration_incident", "pressure_incident",
            "cooling_incident", "mechanical_incident", "bearing_incident",
        },
        "provenance": "Synthetic demonstration data generated for V0.4 (not real factory history).",
    },
    "sensor_readings.csv": {
        "kind": "csv",
        "data_origin": SYNTHETIC_ORIGIN,
        "id_field": "reading_id",
        "id_pattern": r"^SR-\d{3}$",
        "required_fields": [
            "reading_id", "date", "reading_time", "machine_id", "machine_type", "category",
            "metric", "value", "unit", "status", "notes", "data_origin",
        ],
        "categories": {"temperature_reading", "pressure_reading", "vibration_reading"},
        "provenance": "Synthetic demonstration data generated for V0.4 (not real sensor measurements).",
    },
}


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------
def normalize_text(value) -> str:
    """Normalize free text: remove noise characters and collapse whitespace."""
    if value is None:
        return ""
    text = str(value)
    # Unwanted characters: NUL, zero-width and soft-hyphen characters, BOM.
    text = text.replace("\x00", " ").replace("\ufeff", "")
    text = text.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "").replace("\u00ad", "")
    # Typographic punctuation / spacing artefacts.
    text = text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2007", " ")
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    # PDF extraction artefact: missing apostrophe appears as U+FFFD ("user?s").
    text = text.replace("\ufffd", "'")
    text = unicodedata.normalize("NFKC", text)
    # Remaining control characters (keep tab/newline as whitespace for now).
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def validate_iso_date(value: str) -> str | None:
    """Return an error message when value is not a valid YYYY-MM-DD date."""
    if not ISO_DATE_RE.match(value):
        return f"invalid date '{value}' (expected YYYY-MM-DD)"
    try:
        date_cls.fromisoformat(value)
    except ValueError:
        return f"invalid calendar date '{value}'"
    return None


def extract_pdf_date(text: str) -> str:
    """Read the document date printed in the PDF header (fallback: known date)."""
    match = re.search(
        r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        day, month_name, year = match.groups()
        try:
            return date_cls(int(year), MONTHS[month_name.lower()], int(day)).isoformat()
        except ValueError:
            pass
    return PDF_DATE_FALLBACK


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------
def load_raw_sources(base_dir: Path = BASE_DIR) -> list[dict]:
    """Load every raw source without modifying it.

    Returns one raw record per PDF page or CSV data row, including empty rows.
    """
    data_dir = Path(base_dir) / "data"
    raw_records: list[dict] = []

    pdf_path = data_dir / PDF_FILENAME
    if not pdf_path.is_file():
        raise FileNotFoundError(f"Original FactoryPulse PDF not found: {pdf_path}")
    pdf_pages = PyPDFLoader(str(pdf_path)).load()
    for page_index, page in enumerate(pdf_pages, start=1):
        raw_records.append(
            {
                "source": PDF_FILENAME,
                "kind": "pdf",
                "row_number": page_index,
                "page": page_index,
                "fields": {"text": page.page_content or ""},
                "headers": ["text"],
                "id_hint": f"PDF-KNOWLEDGE-P{page_index:02d}",
            }
        )

    for filename in CSV_FILENAMES:
        csv_path = data_dir / filename
        if not csv_path.is_file():
            raise FileNotFoundError(f"Synthetic demonstration dataset not found: {csv_path}")
        spec = SOURCE_SPECS[filename]
        with open(csv_path, newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            headers = list(reader.fieldnames or [])
            missing_columns = [col for col in spec["required_fields"] if col not in headers]
            if missing_columns:
                raise ValueError(f"{filename} is missing required columns: {missing_columns}")
            for row_number, row in enumerate(reader, start=2):
                fields = {header: (row.get(header) if row.get(header) is not None else "") for header in headers}
                raw_records.append(
                    {
                        "source": filename,
                        "kind": "csv",
                        "row_number": row_number,
                        "page": None,
                        "fields": fields,
                        "headers": headers,
                        "id_hint": fields.get(spec["id_field"], ""),
                    }
                )
    return raw_records


# --------------------------------------------------------------------------
# Record building and validation
# --------------------------------------------------------------------------
def _sentence(value: str) -> str:
    """Strip a trailing full stop so composed sentences never end with '..'."""
    return str(value).strip().rstrip(".").strip()


def compose_record_content(source: str, fields: dict) -> str:
    """Build the natural-language RAG text for one cleaned record."""
    if source == PDF_FILENAME:
        return fields["text"]
    if source == "maintenance_records.csv":
        return (
            f"Synthetic maintenance record {fields['record_id']} dated {fields['date']} for machine "
            f"{fields['machine_id']} ({fields['machine_type']}). Category: {fields['category']}. "
            f"Maintenance type: {fields['maintenance_type']}. Activity: {_sentence(fields['activity'])}. "
            f"Findings: {_sentence(fields['findings'])}. Corrective action: {_sentence(fields['corrective_action'])}. "
            f"Technician: {fields['technician']}. Status: {fields['status']}. "
            "Data origin: synthetic demonstration data, not real factory history."
        )
    if source == "incident_logs.csv":
        return (
            f"Synthetic incident log {fields['incident_id']} dated {fields['date']} for machine "
            f"{fields['machine_id']} ({fields['machine_type']}). Category: {fields['category']}. "
            f"Severity: {fields['severity']}. Incident description: {_sentence(fields['description'])}. "
            f"Root cause: {_sentence(fields['root_cause'])}. Corrective action: {_sentence(fields['corrective_action'])}. "
            f"Reported by: {fields['reported_by']}. Status: {fields['status']}. "
            "Data origin: synthetic demonstration data, not real factory history."
        )
    if source == "sensor_readings.csv":
        return (
            f"Synthetic sensor reading {fields['reading_id']} recorded on {fields['date']} at "
            f"{fields['reading_time']} for machine {fields['machine_id']} ({fields['machine_type']}). "
            f"Category: {fields['category']}. Metric: {fields['metric']}. "
            f"Value: {fields['value']} {fields['unit']}. Status: {fields['status']}. "
            f"Notes: {_sentence(fields['notes'])}. "
            "Data origin: synthetic demonstration data, not real sensor measurements or real factory history."
        )
    raise ValueError(f"Unsupported source: {source}")


def _build_pdf_record(source: str, fields: dict, page: int) -> tuple[dict, list[str]]:
    reasons: list[str] = []
    text = fields.get("text", "")
    if not text:
        reasons.append("empty PDF page text")
    document_date = extract_pdf_date(text) if text else PDF_DATE_FALLBACK
    date_error = validate_iso_date(document_date)
    if date_error:
        reasons.append(f"PDF {date_error}")
    doc_id = f"PDF-KNOWLEDGE-P{page:02d}"
    record = {
        "doc_id": doc_id,
        "source": source,
        "date": document_date,
        "category": PDF_CATEGORY,
        "machine_id": PDF_MACHINE_ID,
        "data_origin": PDF_ORIGIN,
        "page": page,
        "content": text,
    }
    return record, reasons


def _build_csv_record(source: str, fields: dict) -> tuple[dict, list[str]]:
    """Validate one normalized CSV row and build its clean record."""
    spec = SOURCE_SPECS[source]
    reasons: list[str] = []
    clean = dict(fields)

    # Canonicalise identifier-like columns.
    id_field = spec["id_field"]
    clean[id_field] = clean.get(id_field, "").upper()
    clean["machine_id"] = clean.get("machine_id", "").upper()
    clean["category"] = clean.get("category", "").lower()
    clean["data_origin"] = clean.get("data_origin", "").lower()
    clean["date"] = clean.get("date", "")

    # 1. Missing metadata validation.
    for field in spec["required_fields"]:
        if not clean.get(field, ""):
            reasons.append(f"missing required field '{field}'")

    # 2. Identifier format.
    record_id = clean.get(id_field, "")
    if record_id and not re.match(spec["id_pattern"], record_id):
        reasons.append(f"invalid {id_field} format '{record_id}'")

    # 3. Provenance label validation (synthetic rows must stay labelled).
    origin = clean.get("data_origin", "")
    if origin and origin != spec["data_origin"]:
        reasons.append(
            f"unexpected data_origin '{origin}' (expected '{spec['data_origin']}' for synthetic demonstration CSV)"
        )

    # 4. Date format validation.
    if clean.get("date"):
        date_error = validate_iso_date(clean["date"])
        if date_error:
            reasons.append(date_error)

    # 5. Machine reference validation.
    machine_id = clean.get("machine_id", "")
    machine_type = clean.get("machine_type", "")
    if machine_id:
        if machine_id not in MACHINE_FLEET:
            reasons.append(f"unknown machine_id '{machine_id}'")
        elif machine_type and machine_type != MACHINE_FLEET[machine_id]:
            reasons.append(
                f"machine_type '{machine_type}' does not match registered type '{MACHINE_FLEET[machine_id]}' for {machine_id}"
            )

    # 6. Category validation.
    category = clean.get("category", "")
    if category and category not in spec["categories"]:
        reasons.append(f"category '{category}' not in allowed set for {source}")

    # 7. Source-specific data type validation.
    if source == "sensor_readings.csv":
        reading_time = clean.get("reading_time", "")
        metric = clean.get("metric", "").lower()
        unit = clean.get("unit", "")
        value_text = clean.get("value", "")
        clean["metric"] = metric
        if reading_time and not TIME_RE.match(reading_time):
            reasons.append(f"invalid reading_time '{reading_time}' (expected HH:MM)")
        rule = METRIC_RULES.get(metric)
        if metric and rule is None:
            reasons.append(f"unsupported metric '{metric}'")
        if rule is not None:
            if category and category != f"{metric}_reading":
                reasons.append(f"category '{category}' does not match metric '{metric}'")
            if unit and unit != rule["unit"]:
                reasons.append(f"unit '{unit}' does not match metric '{metric}' (expected '{rule['unit']}')")
            if value_text:
                try:
                    numeric_value = float(value_text)
                except ValueError:
                    reasons.append(f"non-numeric sensor value '{value_text}' for metric '{metric}'")
                else:
                    if not math.isfinite(numeric_value):
                        reasons.append(f"non-finite sensor value '{value_text}'")
                    elif not (rule["min"] <= numeric_value <= rule["max"]):
                        reasons.append(
                            f"sensor value {value_text} {unit} outside plausible range "
                            f"{rule['min']}-{rule['max']} {rule['unit']} for {metric}"
                        )
                    else:
                        clean["value"] = str(numeric_value)
            clean["unit"] = rule["unit"]
            if metric:
                clean["category"] = f"{metric}_reading"

    if reasons:
        return {"doc_id": record_id}, reasons

    record = {
        "doc_id": record_id,
        "source": source,
        "date": clean["date"],
        "category": clean["category"],
        "machine_id": clean["machine_id"],
        "data_origin": clean["data_origin"],
        "page": None,
        "content": compose_record_content(source, clean),
        "_fields": clean,
    }
    return record, []


# --------------------------------------------------------------------------
# Cleaning
# --------------------------------------------------------------------------
def clean_raw_records(raw_records: list[dict]) -> tuple[list[dict], dict]:
    """Clean, de-duplicate and validate raw records.

    Order of operations: empty-row removal -> text normalization -> duplicate
    removal -> validation. Returns cleaned records and the audit trail.
    """
    per_source: dict[str, dict] = {
        source: {
            "rows_before": 0,
            "empty_rows_removed": 0,
            "duplicate_rows_removed": 0,
            "invalid_records_removed": 0,
            "rows_after": 0,
        }
        for source in SOURCE_ORDER
    }
    seen_signatures: dict[str, dict[tuple, int]] = {source: {} for source in SOURCE_ORDER}
    empty_rows: list[dict] = []
    duplicate_rows: list[dict] = []
    invalid_records: list[dict] = []
    normalization_changes: list[dict] = []
    pdf_fields_normalized = 0
    clean_records: list[dict] = []

    for raw in raw_records:
        source = raw["source"]
        stats = per_source[source]
        stats["rows_before"] += 1
        kind = raw["kind"]

        # Normalize every field (PDF page text or CSV cell).
        normalized_fields = {
            header: normalize_text(raw["fields"].get(header, "")) for header in raw["headers"]
        }
        if kind == "pdf":
            if normalized_fields.get("text", "") != raw["fields"].get("text", ""):
                pdf_fields_normalized += 1
            signature: tuple = (normalized_fields.get("text", ""),)
        else:
            for header in raw["headers"]:
                before = raw["fields"].get(header, "")
                after = normalized_fields.get(header, "")
                if before != after:
                    normalization_changes.append(
                        {
                            "source": source,
                            "row_number": raw["row_number"],
                            "field": header,
                            "before": before,
                            "after": after,
                        }
                    )
            signature = tuple(normalized_fields[header] for header in raw["headers"])

        # Empty record handling (only whitespace / NUL characters).
        if not any(value.strip() for value in normalized_fields.values()):
            stats["empty_rows_removed"] += 1
            empty_rows.append({"source": source, "row_number": raw["row_number"]})
            continue

        # Duplicate detection on normalized content.
        if signature in seen_signatures[source]:
            stats["duplicate_rows_removed"] += 1
            duplicate_rows.append(
                {
                    "source": source,
                    "row_number": raw["row_number"],
                    "record_id": raw.get("id_hint") or "(no id)",
                    "duplicate_of_row": seen_signatures[source][signature],
                }
            )
            continue
        seen_signatures[source][signature] = raw["row_number"]

        # Build and validate.
        if kind == "pdf":
            record, reasons = _build_pdf_record(source, normalized_fields, page=raw["page"])
        else:
            record, reasons = _build_csv_record(source, normalized_fields)

        if reasons:
            stats["invalid_records_removed"] += 1
            invalid_records.append(
                {
                    "source": source,
                    "row_number": raw["row_number"],
                    "record_id": raw.get("id_hint") or record.get("doc_id") or "(missing)",
                    "reasons": reasons,
                }
            )
            continue

        stats["rows_after"] += 1
        clean_records.append(record)

    # Guard against duplicate document IDs among valid records.
    seen_doc_ids: set[str] = set()
    final_records: list[dict] = []
    for record in clean_records:
        if record["doc_id"] in seen_doc_ids:
            per_source[record["source"]]["rows_after"] -= 1
            per_source[record["source"]]["invalid_records_removed"] += 1
            invalid_records.append(
                {
                    "source": record["source"],
                    "row_number": None,
                    "record_id": record["doc_id"],
                    "reasons": [f"duplicate {record['source']} record id '{record['doc_id']}' with different content"],
                }
            )
            continue
        seen_doc_ids.add(record["doc_id"])
        final_records.append(record)

    cleaning = {
        "per_source": per_source,
        "empty_rows": empty_rows,
        "duplicate_rows": duplicate_rows,
        "invalid_records": invalid_records,
        "normalization_changes": normalization_changes,
        "pdf_pages_normalized": pdf_fields_normalized,
    }
    return final_records, cleaning


# --------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------
def chunk_clean_records(
    clean_records: list[dict],
    chunk_size: int = CHUNK_SIZE,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> list[dict]:
    """Split cleaned records into chunks, attaching full metadata to every chunk."""
    splitter = RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    chunks: list[dict] = []
    for record in clean_records:
        pieces = [piece.strip() for piece in splitter.split_text(record["content"]) if piece.strip()]
        if not pieces:
            pieces = [record["content"]]
        for index, piece in enumerate(pieces, start=1):
            chunks.append(
                {
                    "doc_id": record["doc_id"],
                    "chunk_id": f"{record['doc_id']}-C{index:02d}",
                    "source": record["source"],
                    "date": record["date"],
                    "category": record["category"],
                    "machine_id": record["machine_id"],
                    "content": piece,
                    "data_origin": record["data_origin"],
                    "page": record["page"],
                    "chunk_index": index - 1,
                }
            )
    return chunks


# --------------------------------------------------------------------------
# Output writers
# --------------------------------------------------------------------------
def write_rag_documents_csv(chunks: list[dict], csv_path: Path = RAG_DOCUMENTS_CSV) -> Path:
    csv_path = Path(csv_path)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CHUNK_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for chunk in chunks:
            writer.writerow(
                {
                    column: ("" if chunk[column] is None else chunk[column])
                    for column in CHUNK_COLUMNS
                }
            )
    return csv_path


def build_cleaning_summary(
    base_dir: Path,
    cleaning: dict,
    clean_records: list[dict],
    chunks: list[dict],
) -> dict:
    data_dir = Path(base_dir) / "data"
    per_source = cleaning["per_source"]
    by_source: dict[str, dict] = {}
    for source in SOURCE_ORDER:
        stats = per_source[source]
        raw_path = data_dir / source
        by_source[source] = {
            "kind": SOURCE_SPECS[source]["kind"],
            "data_origin": SOURCE_SPECS[source]["data_origin"],
            "provenance": SOURCE_SPECS[source]["provenance"],
            "raw_sha256": sha256_file(raw_path),
            "rows_before": stats["rows_before"],
            "empty_rows_removed": stats["empty_rows_removed"],
            "duplicate_rows_removed": stats["duplicate_rows_removed"],
            "invalid_records_removed": stats["invalid_records_removed"],
            "rows_after": stats["rows_after"],
            "chunks_created": sum(1 for chunk in chunks if chunk["source"] == source),
        }

    totals = {
        "rows_before_cleaning": sum(s["rows_before"] for s in per_source.values()),
        "empty_rows_removed": len(cleaning["empty_rows"]),
        "duplicate_rows_removed": len(cleaning["duplicate_rows"]),
        "invalid_records_removed": len(cleaning["invalid_records"]),
        "rows_after_cleaning": len(clean_records),
        "chunks_created": len(chunks),
    }
    rows_balance_ok = (
        totals["rows_before_cleaning"]
        - totals["empty_rows_removed"]
        - totals["duplicate_rows_removed"]
        - totals["invalid_records_removed"]
        == totals["rows_after_cleaning"]
        and sum(s["empty_rows_removed"] for s in per_source.values()) == totals["empty_rows_removed"]
        and sum(s["duplicate_rows_removed"] for s in per_source.values()) == totals["duplicate_rows_removed"]
        and sum(s["invalid_records_removed"] for s in per_source.values()) == totals["invalid_records_removed"]
        and sum(s["rows_after"] for s in per_source.values()) == totals["rows_after_cleaning"]
    )

    chunk_ids = [chunk["chunk_id"] for chunk in chunks]
    post_checks = {
        "rows_balance_ok": rows_balance_ok,
        "required_metadata_complete": all(
            all(str(chunk[field]).strip() for field in METADATA_FIELDS) for chunk in chunks
        ),
        "dates_valid": all(validate_iso_date(chunk["date"]) is None for chunk in chunks),
        "chunk_ids_unique": len(chunk_ids) == len(set(chunk_ids)),
        "content_non_empty": all(chunk["content"].strip() for chunk in chunks),
        "data_origin_labelled": all(
            chunk["data_origin"] in {PDF_ORIGIN, SYNTHETIC_ORIGIN} for chunk in chunks
        ),
        "min_chunk_chars": min((len(chunk["content"]) for chunk in chunks), default=0),
        "max_chunk_chars": max((len(chunk["content"]) for chunk in chunks), default=0),
    }

    return {
        "schema_version": "0.4",
        "pipeline": "data_cleaning.py",
        "chunking": {
            "splitter": "RecursiveCharacterTextSplitter",
            "chunk_size": CHUNK_SIZE,
            "chunk_overlap": CHUNK_OVERLAP,
        },
        "totals": totals,
        "by_source": by_source,
        "empty_rows": cleaning["empty_rows"],
        "duplicate_rows": cleaning["duplicate_rows"],
        "invalid_records": cleaning["invalid_records"],
        "normalization": {
            "csv_fields_changed": len(cleaning["normalization_changes"]),
            "pdf_pages_normalized": cleaning["pdf_pages_normalized"],
            "examples": cleaning["normalization_changes"],
        },
        "post_cleaning_checks": post_checks,
    }


def _render_cleaning_report(summary: dict, verification: dict | None) -> str:
    totals = summary["totals"]
    by_source = summary["by_source"]
    lines: list[str] = []
    add = lines.append

    add("# FactoryPulse V0.4 - Data Cleaning Report")
    add("")
    add("Generated by `data_cleaning.py` on the raw files in `data/`. Every number, example and")
    add("removal reason below is computed at runtime from the actual input files; nothing is hand-entered.")
    add("Raw files are opened read-only and are never modified by the pipeline.")
    add("")
    add("## 1. Sources and provenance")
    add("")
    add("| Source | Type | Data origin | Provenance | Raw rows |")
    add("| --- | --- | --- | --- | ---: |")
    for source in SOURCE_ORDER:
        info = by_source[source]
        add(
            f"| `{source}` | {info['kind'].upper()} | `{info['data_origin']}` | "
            f"{info['provenance']} | {info['rows_before']} |"
        )
    add("")
    add("> **Provenance notice:** `maintenance_records.csv`, `incident_logs.csv` and")
    add("> `sensor_readings.csv` are **synthetic demonstration data** created for the V0.4")
    add("> data-engineering exercise. They are not real factory history, not actual Week 3 data")
    add("> and not real sensor measurements. Every synthetic row carries `data_origin = synthetic_demo`.")
    add("")
    add("## 2. Cleaning results (totals)")
    add("")
    add("| Metric | Count |")
    add("| --- | ---: |")
    add(f"| Rows before cleaning | {totals['rows_before_cleaning']} |")
    add(f"| Empty rows removed | {totals['empty_rows_removed']} |")
    add(f"| Duplicate rows removed | {totals['duplicate_rows_removed']} |")
    add(f"| Invalid records removed | {totals['invalid_records_removed']} |")
    add(f"| Rows after cleaning | {totals['rows_after_cleaning']} |")
    add(f"| Chunks created after cleaning | {totals['chunks_created']} |")
    add("")
    add(
        f"Row balance: {totals['rows_before_cleaning']} before "
        f"- {totals['empty_rows_removed']} empty "
        f"- {totals['duplicate_rows_removed']} duplicate "
        f"- {totals['invalid_records_removed']} invalid "
        f"= {totals['rows_after_cleaning']} clean records "
        f"({'OK' if summary['post_cleaning_checks']['rows_balance_ok'] else 'MISMATCH'})."
    )
    add("")
    add("## 3. Per-source results")
    add("")
    add("| Source | Rows before | Empty removed | Duplicates removed | Invalid removed | Rows after | Chunks |")
    add("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for source in SOURCE_ORDER:
        info = by_source[source]
        add(
            f"| `{source}` | {info['rows_before']} | {info['empty_rows_removed']} | "
            f"{info['duplicate_rows_removed']} | {info['invalid_records_removed']} | "
            f"{info['rows_after']} | {info['chunks_created']} |"
        )
    add("")
    add("For the PDF, one 'row' is one PDF page (1 page loaded, 1 clean page document).")
    add("")
    add("## 4. Cleaning steps applied")
    add("")
    add("1. **CSV and document loading** - PDF pages loaded with `PyPDFLoader`; CSV rows loaded")
    add("   with `csv.DictReader`; raw files opened read-only.")
    add("2. **Text normalization** - Unicode NFKC normalization, typographic quotes/dashes and")
    add("   replacement characters fixed, non-breaking/zero-width characters removed.")
    add("3. **Whitespace cleaning** - NUL characters and control characters replaced, tabs and")
    add("   repeated spaces collapsed to single spaces, leading/trailing whitespace trimmed.")
    add("4. **Empty record handling** - rows whose fields are all empty/whitespace removed.")
    add("5. **Duplicate detection and removal** - each source is de-duplicated on the normalized")
    add("   tuple of all of its columns; the first occurrence is kept.")
    add("6. **Missing metadata validation** - required fields for each source must be populated.")
    add("7. **Date format validation** - every date must be a real `YYYY-MM-DD` calendar date.")
    add("8. **Data type validation** - IDs must match their source pattern; `machine_id` must be in")
    add("   the registered machine fleet with a matching `machine_type`; sensor metrics must be")
    add("   known, units must match the metric, values must be numeric and within plausible ranges;")
    add("   categories must belong to the allowed set; `data_origin` must be `synthetic_demo`.")
    add("9. **Chunking** - cleaned records split with `RecursiveCharacterTextSplitter`")
    add(f"   (chunk_size={summary['chunking']['chunk_size']}, chunk_overlap={summary['chunking']['chunk_overlap']});")
    add("   every chunk inherits `doc_id`, `source`, `date`, `category`, `machine_id`, `data_origin`.")
    add("")
    add("## 5. Empty rows removed")
    add("")
    if summary["empty_rows"]:
        for item in summary["empty_rows"]:
            add(f"- `{item['source']}` row {item['row_number']} - all fields empty or whitespace.")
    else:
        add("- None.")
    add("")
    add("## 6. Duplicate rows removed")
    add("")
    if summary["duplicate_rows"]:
        add("| Source | Row | Record ID | Duplicate of row |")
        add("| --- | ---: | --- | ---: |")
        for item in summary["duplicate_rows"]:
            add(
                f"| `{item['source']}` | {item['row_number']} | `{item['record_id']}` | "
                f"{item['duplicate_of_row']} |"
            )
    else:
        add("- None.")
    add("")
    add("## 7. Invalid records removed")
    add("")
    if summary["invalid_records"]:
        add("| Source | Row | Record ID | Validation failure reasons |")
        add("| --- | ---: | --- | --- |")
        for item in summary["invalid_records"]:
            reasons = "; ".join(item["reasons"]).replace("|", "\\|")
            row_number = item["row_number"] if item["row_number"] is not None else "-"
            add(f"| `{item['source']}` | {row_number} | `{item['record_id']}` | {reasons} |")
    else:
        add("- None.")
    add("")
    add("## 8. Text normalization - actual changes")
    add("")
    examples = summary["normalization"]["examples"]
    add(
        f"- PDF pages normalized: {summary['normalization']['pdf_pages_normalized']} "
        "(whitespace/newlines collapsed, PDF replacement character restored to an apostrophe)."
    )
    add(f"- CSV fields changed by normalization: {summary['normalization']['csv_fields_changed']}")
    add("")
    if examples:
        add("| Source | Row | Field | Before (`repr`) | After |")
        add("| --- | ---: | --- | --- | --- |")
        for item in examples:
            before = repr(item["before"])
            if len(before) > 140:
                before = before[:137] + "...'"
            after = item["after"]
            if len(after) > 140:
                after = after[:137] + "..."
            add(
                f"| `{item['source']}` | {item['row_number']} | `{item['field']}` | "
                f"`{before}` | {after} |"
            )
        add("")
    add("## 9. Post-cleaning verification")
    add("")
    checks = summary["post_cleaning_checks"]
    add("| Check | Result |")
    add("| --- | --- |")
    add(f"| Row balance (before - removed = after) | {'PASS' if checks['rows_balance_ok'] else 'FAIL'} |")
    add(f"| Required metadata complete on every chunk | {'PASS' if checks['required_metadata_complete'] else 'FAIL'} |")
    add(f"| All dates valid `YYYY-MM-DD` | {'PASS' if checks['dates_valid'] else 'FAIL'} |")
    add(f"| Chunk IDs unique | {'PASS' if checks['chunk_ids_unique'] else 'FAIL'} |")
    add(f"| Chunk content non-empty | {'PASS' if checks['content_non_empty'] else 'FAIL'} |")
    add(f"| Data origin labelled (`original_pdf` / `synthetic_demo`) | {'PASS' if checks['data_origin_labelled'] else 'FAIL'} |")
    add(f"| Chunk length range (characters) | {checks['min_chunk_chars']} - {checks['max_chunk_chars']} |")
    add("")
    if verification is not None:
        add("### CSV <-> SQLite metadata parity")
        add("")
        add(f"- CSV records: **{verification['csv_records']}**")
        add(f"- SQLite records: **{verification['sqlite_records']}**")
        add(f"- Counts match: **{verification['counts_match']}**")
        add(f"- Chunk IDs match: **{verification['chunk_ids_match']}**")
        add(f"- CSV and SQLite fields match: **{verification['content_and_fields_match']}**")
        add(f"- SQLite integrity check: **{verification['sqlite_integrity_check']}**")
        add(
            "- Required indexes present: "
            + ", ".join(f"`{col}`={'yes' if ok else 'NO'}" for col, ok in verification["required_indexes_present"].items())
        )
        add("")
    add("## 10. Outputs")
    add("")
    add("- `data/processed/rag_documents.csv` - cleaned, chunked RAG documents with metadata.")
    add("- `data/processed/rag_metadata.sqlite` - SQLite metadata store (table `rag_metadata`).")
    add("- `reports/cleaning_summary.json` - machine-readable version of this report.")
    add("- `reports/metadata_verification.json` - CSV <-> SQLite parity verification.")
    add("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Pipeline entry points
# --------------------------------------------------------------------------
def run_cleaning(base_dir: Path = BASE_DIR, write_outputs: bool = True) -> dict:
    """Run load -> clean -> validate -> chunk -> persist outputs."""
    base_dir = Path(base_dir)
    raw_records = load_raw_sources(base_dir)
    clean_records, cleaning = clean_raw_records(raw_records)
    chunks = chunk_clean_records(clean_records)

    doc_ids = [record["doc_id"] for record in clean_records]
    chunk_ids = [chunk["chunk_id"] for chunk in chunks]
    if len(chunk_ids) != len(set(chunk_ids)):
        raise RuntimeError("Chunk ID collision detected while building RAG documents")
    if len(doc_ids) != len(set(doc_ids)):
        raise RuntimeError("Duplicate doc_id detected after cleaning")

    summary = build_cleaning_summary(base_dir, cleaning, clean_records, chunks)
    checks = summary["post_cleaning_checks"]
    if not all(
        checks[key]
        for key in (
            "rows_balance_ok",
            "required_metadata_complete",
            "dates_valid",
            "chunk_ids_unique",
            "content_non_empty",
            "data_origin_labelled",
        )
    ):
        raise RuntimeError(f"Post-cleaning verification failed: {checks}")

    verification = None
    if write_outputs:
        processed_dir = base_dir / "data" / "processed"
        reports_dir = base_dir / "reports"
        processed_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)

        csv_path = write_rag_documents_csv(chunks, processed_dir / "rag_documents.csv")
        verification = metadata_store.sync_metadata(
            csv_path=csv_path,
            db_path=processed_dir / "rag_metadata.sqlite",
            schema_path=base_dir / "database_schema.sql",
            verification_path=reports_dir / "metadata_verification.json",
        )
        summary["metadata_verification"] = {
            "csv_records": verification["csv_records"],
            "sqlite_records": verification["sqlite_records"],
            "counts_match": verification["counts_match"],
            "chunk_ids_match": verification["chunk_ids_match"],
            "content_and_fields_match": verification["content_and_fields_match"],
            "required_indexes_present": verification["required_indexes_present"],
            "sqlite_integrity_check": verification["sqlite_integrity_check"],
            "verified": verification["verified"],
        }
        (reports_dir / "cleaning_summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        (reports_dir / "cleaning_report.md").write_text(
            _render_cleaning_report(summary, verification), encoding="utf-8"
        )
    else:
        summary["metadata_verification"] = None

    return {
        "clean_records": clean_records,
        "chunks": chunks,
        "summary": summary,
        "verification": verification,
    }


def run_pipeline(base_dir: Path = BASE_DIR, write_outputs: bool = True) -> dict:
    """Backwards-friendly alias used by ingest.py and tests."""
    return run_cleaning(base_dir=base_dir, write_outputs=write_outputs)


def main() -> int:
    result = run_cleaning(BASE_DIR, write_outputs=True)
    summary = result["summary"]
    totals = summary["totals"]
    verification = summary["metadata_verification"]
    print("FactoryPulse V0.4 data cleaning pipeline")
    print("----------------------------------------")
    for source in SOURCE_ORDER:
        info = summary["by_source"][source]
        print(
            f"{source}: before={info['rows_before']}, empty={info['empty_rows_removed']}, "
            f"duplicates={info['duplicate_rows_removed']}, invalid={info['invalid_records_removed']}, "
            f"after={info['rows_after']}, chunks={info['chunks_created']}"
        )
    print("----------------------------------------")
    print(f"Rows before cleaning:     {totals['rows_before_cleaning']}")
    print(f"Empty rows removed:       {totals['empty_rows_removed']}")
    print(f"Duplicate rows removed:   {totals['duplicate_rows_removed']}")
    print(f"Invalid records removed:  {totals['invalid_records_removed']}")
    print(f"Rows after cleaning:      {totals['rows_after_cleaning']}")
    print(f"Chunks created:           {totals['chunks_created']}")
    print(f"CSV records:              {verification['csv_records']}")
    print(f"SQLite records:           {verification['sqlite_records']}")
    print(f"CSV/SQLite verified:      {verification['verified']}")
    print("Wrote data/processed/rag_documents.csv, data/processed/rag_metadata.sqlite,")
    print("      reports/cleaning_report.md, reports/cleaning_summary.json,")
    print("      reports/metadata_verification.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
