"""FAISS vector store: document count, preserved metadata, live retrieval."""
import csv
import json
from pathlib import Path

import pytest

import chatbot

PROJECT_DIR = Path(__file__).resolve().parents[1]
PROCESSED_CSV = PROJECT_DIR / "data" / "processed" / "rag_documents.csv"
MANIFEST_PATH = PROJECT_DIR / "vectorstore" / "manifest.json"
VERIFICATION_PATH = PROJECT_DIR / "reports" / "faiss_metadata_verification.json"
REQUIRED_METADATA = ["doc_id", "chunk_id", "source", "date", "category", "machine_id", "data_origin"]


def read_processed_rows():
    with open(PROCESSED_CSV, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_vectorstore_files_and_manifest_exist():
    for name in ("index.faiss", "index.pkl", "manifest.json"):
        assert (PROJECT_DIR / "vectorstore" / name).is_file(), f"Missing vectorstore/{name}"
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    rows = read_processed_rows()
    assert manifest["embedding_model"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert manifest["total_chunks"] == len(rows) == 54
    assert manifest["chunk_ids"] == [row["chunk_id"] for row in rows]
    assert manifest["chunks_by_source"] == {
        "FactoryPulse public client knowledge.pdf": 2,
        "incident_logs.csv": 12,
        "maintenance_records.csv": 14,
        "sensor_readings.csv": 26,
    }
    assert manifest["document_metadata_fields"][:7] == REQUIRED_METADATA


def test_faiss_documents_preserve_metadata_and_content():
    rows = read_processed_rows()
    expected = {row["chunk_id"]: row for row in rows}
    store = chatbot.load_vectorstore()
    assert store.index.ntotal == len(rows) == 54
    documents = [store.docstore.search(docstore_id) for docstore_id in store.index_to_docstore_id.values()]
    assert len(documents) == len(rows)

    seen = set()
    for document in documents:
        metadata = document.metadata
        for field in REQUIRED_METADATA:
            assert field in metadata, f"Missing metadata field {field}"
            assert str(metadata[field]).strip(), f"Empty metadata field {field}"
        chunk_id = metadata["chunk_id"]
        assert chunk_id not in seen
        seen.add(chunk_id)
        row = expected[chunk_id]
        assert document.page_content == row["content"]
        for field in ["doc_id", "source", "date", "category", "machine_id", "data_origin"]:
            assert metadata[field] == row[field]
        assert str(metadata["chunk_index"]) == row["chunk_index"]
        if row["page"]:
            assert metadata["page"] == int(row["page"])
        else:
            assert metadata.get("page") is None
    assert seen == set(expected)


def test_faiss_verification_report_is_verified_and_consistent():
    verification = json.loads(VERIFICATION_PATH.read_text(encoding="utf-8"))
    assert verification["verified"] is True
    assert verification["embedding_model"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert verification["faiss_index_total_vectors"] == verification["docstore_documents"] == 54
    assert verification["expected_chunks"] == 54
    assert verification["counts_match"] is True
    assert verification["all_documents_have_required_metadata"] is True
    assert verification["chunk_ids_match"] is True
    assert verification["content_matches"] is True
    assert verification["metadata_matches"] is True
    assert verification["missing_metadata"] == []
    assert verification["metadata_mismatches"] == []
    assert verification["chunks_by_source"] == {
        "FactoryPulse public client knowledge.pdf": 2,
        "incident_logs.csv": 12,
        "maintenance_records.csv": 14,
        "sensor_readings.csv": 26,
    }
    assert verification["chunks_by_data_origin"] == {"original_pdf": 2, "synthetic_demo": 52}
    sample = verification["sample_retrieval"]["top_3"]
    assert len(sample) == 3
    for item in sample:
        assert item["chunk_id"] and item["source"] and item["category"] and item["machine_id"] and item["date"]
        assert item["data_origin"] in {"original_pdf", "synthetic_demo"}


def test_retrieve_chunks_preserves_metadata_in_results():
    chunks = chatbot.retrieve_chunks(
        "What abnormal vibration reading was recorded on PRESS-01 on 29 September 2026?", k=3
    )
    assert len(chunks) == 3
    distances = [chunk["distance"] for chunk in chunks]
    assert distances == sorted(distances)
    top = chunks[0]
    assert top["rank"] == 1
    assert top["chunk_id"] == "SR-001-C01"
    assert top["doc_id"] == "SR-001"
    assert top["source"] == "sensor_readings.csv"
    assert top["date"] == "2026-09-29"
    assert top["category"] == "vibration_reading"
    assert top["machine_id"] == "PRESS-01"
    assert top["data_origin"] == "synthetic_demo"
    assert "8.6 mm/s" in top["content"]
    for chunk in chunks:
        for field in REQUIRED_METADATA:
            assert chunk[field]
        assert chunk["source"] in {
            "FactoryPulse public client knowledge.pdf",
            "maintenance_records.csv",
            "incident_logs.csv",
            "sensor_readings.csv",
        }

    pdf_chunks = chatbot.retrieve_chunks(
        "How does FactoryPulse handle a concern that is reported by an operator?", k=3
    )
    assert pdf_chunks[0]["source"] == "FactoryPulse public client knowledge.pdf"
    assert pdf_chunks[0]["data_origin"] == "original_pdf"
    assert pdf_chunks[0]["machine_id"] == "N/A"
    assert pdf_chunks[0]["chunk_id"] == "PDF-KNOWLEDGE-P01-C01"
    assert "reported, reviewed, assigned for repair and marked resolved" in pdf_chunks[0]["content"]

    assert chatbot.retrieve_chunks("   ", k=3) == []


def test_multisource_retrieval_returns_non_pdf_evidence_with_metadata():
    chunks = chatbot.retrieve_chunks(
        "Which bearing was replaced on the PRESS-01 main hydraulic pump and how did the vibration change?",
        k=3,
    )
    assert any(
        chunk["chunk_id"] == "MNT-003-C01"
        and chunk["source"] == "maintenance_records.csv"
        and chunk["category"] == "bearing_maintenance"
        and chunk["machine_id"] == "PRESS-01"
        and chunk["data_origin"] == "synthetic_demo"
        and "SKF 6208" in chunk["content"]
        for chunk in chunks
    )
