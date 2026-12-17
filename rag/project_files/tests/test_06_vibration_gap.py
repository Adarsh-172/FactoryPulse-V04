"""Vibration failure analysis: actual before/after retrieval evidence and report parity."""
import json
from pathlib import Path

import vibration_gap_analysis as vga

PROJECT_DIR = Path(__file__).resolve().parents[1]
REPORT_MD = PROJECT_DIR / "reports" / "vibration_gap_analysis.md"
RESULTS_JSON = PROJECT_DIR / "reports" / "vibration_gap_results.json"
PROCESSED_CSV = PROJECT_DIR / "data" / "processed" / "rag_documents.csv"


def load_results():
    return json.loads(RESULTS_JSON.read_text(encoding="utf-8"))


def test_gap_analysis_files_exist_and_question_is_vibration_related():
    assert REPORT_MD.is_file() and RESULTS_JSON.is_file()
    results = load_results()
    question = results["question"]
    assert "vibration" in question.lower()
    assert "PRESS-01" in question
    assert "29 September 2026" in question
    markdown = REPORT_MD.read_text(encoding="utf-8")
    for required_section in [
        "## 1. Vibration question",
        "## 2. Before the change - original single-PDF corpus",
        "### What information was missing from the original corpus",
        "### Why the original retrieval could not find the answer",
        "### Actual top-3 retrieved chunks before the change",
        "## 3. What was added for V0.4",
        "## 4. After the change - V0.4 multi-source metadata-aware corpus",
        "### Actual top-3 retrieved chunks after the change",
        "## 5. Did retrieval improve?",
    ]:
        assert required_section in markdown, f"Missing report section: {required_section}"
    assert question in markdown
    assert "synthetic demonstration data" in markdown.lower()
    assert "not real" in markdown.lower()
    assert "baseline/vectorstore_pdf_only" in markdown


def test_before_results_come_from_untouched_single_pdf_index():
    results = load_results()
    before = results["before"]
    assert before["vectorstore_dir"] == "baseline/vectorstore_pdf_only"
    assert before["index_vectors"] == 2
    assert before["corpus_stats"]["chunks"] == 2
    assert len(before["top3"]) == 2
    assert all(item["chunk_id"].startswith("PDF-BASELINE-C") for item in before["top3"])
    assert all(item["source"] == vga.PDF_SOURCE for item in before["top3"])
    assert all(item["relevant"] is False for item in before["top3"])
    assert before["relevant_chunks"] == 0
    assert before["passed"] is False
    # Confirm from the actual baseline content that the needed facts were absent.
    before_text = " ".join(item["content"].lower() for item in before["top3"])
    for absent in ["press-01", "8.6", "bearing", "coupling", "mm/s"]:
        assert absent not in before_text
    assert before["corpus_stats"]["term_chunk_counts"]["press-01"] == 0
    assert before["corpus_stats"]["term_chunk_counts"]["8.6"] == 0
    assert before["corpus_stats"]["term_chunk_counts"]["bearing"] == 0
    assert before["corpus_stats"]["term_chunk_counts"]["vibration"] == 1


def test_after_results_come_from_v04_index_with_metadata():
    results = load_results()
    after = results["after"]
    assert after["vectorstore_dir"] == "vectorstore"
    assert after["index_vectors"] == 54
    assert len(after["top3"]) == 3
    for item in after["top3"]:
        for field in ["chunk_id", "doc_id", "source", "date", "category", "machine_id", "data_origin"]:
            assert item[field] and item[field] != "not stored"
        assert item["source"] in {
            "maintenance_records.csv", "incident_logs.csv", "sensor_readings.csv",
            "FactoryPulse public client knowledge.pdf",
        }
        assert item["data_origin"] in {"original_pdf", "synthetic_demo"}
    assert after["top3"][0]["chunk_id"] == "INC-002-C01"
    assert after["top3"][0]["source"] == "incident_logs.csv"
    assert after["top3"][0]["machine_id"] == "PRESS-01"
    assert after["top3"][0]["relevant"] is True
    assert after["top3"][1]["chunk_id"] == "SR-001-C01"
    assert after["top3"][1]["source"] == "sensor_readings.csv"
    assert after["top3"][1]["category"] == "vibration_reading"
    assert after["top3"][1]["relevant"] is True
    assert after["relevant_chunks"] == 2
    assert after["passed"] is True
    assert after["best_evidence_rank"] == 1
    assert after["best_chunk_id"] == "INC-002-C01"
    assert results["improved"] is True
    assert results["before_relevant_chunks"] == 0
    assert results["after_relevant_chunks"] == 2


def test_added_vibration_records_are_synthetic_and_present_in_processed_corpus():
    results = load_results()
    added = results["added_vibration_records"]
    assert len(added) == 20
    assert all(record["data_origin"] == "synthetic_demo" for record in added)
    assert all(record["source"] != vga.PDF_SOURCE for record in added)
    by_source = results["added_vibration_records_by_source"]
    assert by_source == {
        "incident_logs.csv": 4,
        "maintenance_records.csv": 7,
        "sensor_readings.csv": 9,
    }
    doc_ids = {record["doc_id"] for record in added}
    assert {"SR-001", "INC-002", "MNT-002", "MNT-003", "MNT-007", "MNT-008"} <= doc_ids
    key_doc_ids = [record["doc_id"] for record in results["key_records"]]
    assert key_doc_ids == vga.KEY_RECORD_IDS

    processed_text = PROCESSED_CSV.read_text(encoding="utf-8")
    for record in added:
        assert record["doc_id"] in processed_text


def test_report_matches_actual_live_rerun():
    saved = load_results()
    fresh = vga.run_analysis(write_outputs=False)
    assert fresh["question"] == saved["question"]
    assert [item["chunk_id"] for item in fresh["before"]["top3"]] == [
        item["chunk_id"] for item in saved["before"]["top3"]
    ]
    assert [item["chunk_id"] for item in fresh["after"]["top3"]] == [
        item["chunk_id"] for item in saved["after"]["top3"]
    ]
    assert [item["distance"] for item in fresh["before"]["top3"]] == [
        item["distance"] for item in saved["before"]["top3"]
    ]
    assert [item["distance"] for item in fresh["after"]["top3"]] == [
        item["distance"] for item in saved["after"]["top3"]
    ]
    assert fresh["before"]["relevant_chunks"] == saved["before"]["relevant_chunks"] == 0
    assert fresh["after"]["relevant_chunks"] == saved["after"]["relevant_chunks"] == 2
    assert fresh["before"]["passed"] is False
    assert fresh["after"]["passed"] is True
    assert fresh["improved"] is True

    markdown = REPORT_MD.read_text(encoding="utf-8")
    for item in fresh["before"]["top3"] + fresh["after"]["top3"]:
        assert item["chunk_id"] in markdown
    assert f"**Before result:** {fresh['before']['relevant_chunks']} of {len(fresh['before']['top3'])}" in markdown
    assert f"**After result:** {fresh['after']['relevant_chunks']} of {len(fresh['after']['top3'])}" in markdown
    assert "**Verdict: retrieval improved.**" in markdown
