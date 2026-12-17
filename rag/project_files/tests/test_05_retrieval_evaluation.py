"""Retrieval evaluation: 10 executed questions, evidence-based Pass/Fail, report parity."""
import csv
import json
from pathlib import Path

import retrieval_evaluation

PROJECT_DIR = Path(__file__).resolve().parents[1]
EVAL_CSV = PROJECT_DIR / "reports" / "retrieval_evaluation.csv"
EVAL_MD = PROJECT_DIR / "reports" / "retrieval_evaluation.md"
EVAL_JSON = PROJECT_DIR / "reports" / "retrieval_evaluation.json"
VALID_SOURCES = {
    "FactoryPulse public client knowledge.pdf",
    "maintenance_records.csv",
    "incident_logs.csv",
    "sensor_readings.csv",
}
REQUIRED_TOPICS = [
    "Maintenance",
    "Incidents",
    "Vibration",
    "Temperature",
    "Pressure",
    "Bearing replacement",
    "Cooling system",
    "Corrective actions",
]


def read_eval_csv():
    with open(EVAL_CSV, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_evaluation_csv_contains_10_actual_results():
    rows = read_eval_csv()
    assert len(rows) == 10
    assert [row["question_id"] for row in rows] == [f"Q{n:02d}" for n in range(1, 11)]
    assert all(row["question"].strip().endswith("?") for row in rows)
    for row in rows:
        for rank in (1, 2, 3):
            assert row[f"top{rank}_chunk_id"].strip()
            assert row[f"top{rank}_source"] in VALID_SOURCES
            assert row[f"top{rank}_category"].strip()
            assert row[f"top{rank}_machine_id"].strip()
            float(row[f"top{rank}_distance"])
        chunk_ids = [row[f"top{rank}_chunk_id"] for rank in (1, 2, 3)]
        assert len(set(chunk_ids)) == 3
        assert row["retrieved_chunk_ids"] == "; ".join(chunk_ids)
        assert row["retrieved_sources"] == "; ".join(row[f"top{rank}_source"] for rank in (1, 2, 3))
        assert row["expected_source"] in VALID_SOURCES
        assert row["expected_evidence"].strip()
        assert row["result"] in {"Pass", "Fail"}
        assert row["notes"].strip()


def test_questions_cover_all_required_topics():
    rows = read_eval_csv()
    topics = {row["topic"] for row in rows}
    for topic in REQUIRED_TOPICS:
        assert topic in topics, f"Evaluation does not cover required topic: {topic}"
    expected_sources = {row["expected_source"] for row in rows}
    assert expected_sources == VALID_SOURCES


def test_pass_fail_is_based_on_retrieved_evidence():
    rows = read_eval_csv()
    for row in rows:
        if row["result"] == "Pass":
            rank = int(row["evidence_rank"])
            assert 1 <= rank <= 3
            assert row["matched_chunk_id"] == row[f"top{rank}_chunk_id"]
            assert row["matched_source"] == row[f"top{rank}_source"] == row["expected_source"]
            assert row["matched_keywords"].strip()
        else:
            assert row["evidence_rank"] == ""
            assert row["matched_chunk_id"] == ""
            assert row["matched_keywords"] == ""
    # Spot-check that passing rows carry genuine factual terms, not just category labels.
    by_id = {row["question_id"]: row for row in rows}
    assert by_id["Q03"]["result"] == "Pass"
    assert by_id["Q03"]["matched_chunk_id"] == "SR-001-C01"
    assert "8.6" in by_id["Q03"]["matched_keywords"]
    assert by_id["Q04"]["evidence_rank"] == "2"
    assert by_id["Q04"]["matched_chunk_id"] == "SR-015-C01"
    assert "116" in by_id["Q04"]["matched_keywords"]
    assert by_id["Q06"]["evidence_rank"] == "2"
    assert by_id["Q06"]["matched_chunk_id"] == "MNT-003-C01"
    assert "6208" in by_id["Q06"]["matched_keywords"]


def test_evaluate_retrieval_rejects_weak_or_misleading_evidence():
    spec = {
        "question_id": "T01",
        "topic": "Test",
        "question": "test question",
        "expected_source": "sensor_readings.csv",
        "expected_evidence": "test evidence",
        "keyword_groups": [["press-01"], ["vibration"], ["8.6"]],
    }

    def chunk(rank, chunk_id, source, content):
        return {"rank": rank, "chunk_id": chunk_id, "source": source, "content": content}

    wrong_source = [
        chunk(1, "SR-001-C01", "maintenance_records.csv", "PRESS-01 vibration 8.6 mm/s"),
        chunk(2, "X-C01", "incident_logs.csv", "unrelated"),
        chunk(3, "Y-C01", "sensor_readings.csv", "unrelated"),
    ]
    outcome = retrieval_evaluation.evaluate_retrieval(spec, wrong_source)
    assert outcome["result"] == "Fail"
    assert outcome["evidence_rank"] == ""

    category_only = [
        chunk(1, "Z-C01", "sensor_readings.csv", "Category: vibration_reading for PRESS-01"),
        chunk(2, "X-C01", "maintenance_records.csv", "PRESS-01 vibration 8.6 mm/s"),
        chunk(3, "Y-C01", "incident_logs.csv", "unrelated"),
    ]
    outcome = retrieval_evaluation.evaluate_retrieval(spec, category_only)
    assert outcome["result"] == "Fail", "Category label alone must not produce a Pass"
    assert outcome["source_in_top3"] == "Yes"

    correct = [
        chunk(1, "Z-C01", "sensor_readings.csv", "Category: vibration_reading for PRESS-01"),
        chunk(2, "SR-001-C01", "sensor_readings.csv", "PRESS-01 vibration reading 8.6 mm/s alarm"),
        chunk(3, "Y-C01", "incident_logs.csv", "unrelated"),
    ]
    outcome = retrieval_evaluation.evaluate_retrieval(spec, correct)
    assert outcome["result"] == "Pass"
    assert outcome["evidence_rank"] == 2
    assert outcome["matched_chunk_id"] == "SR-001-C01"
    assert outcome["top1_source_match"] == "Yes"

    no_match = [
        chunk(1, "X-C01", "maintenance_records.csv", "unrelated"),
        chunk(2, "Y-C01", "incident_logs.csv", "unrelated"),
        chunk(3, "W-C01", "FactoryPulse public client knowledge.pdf", "unrelated"),
    ]
    outcome = retrieval_evaluation.evaluate_retrieval(spec, no_match)
    assert outcome["result"] == "Fail"
    assert outcome["source_in_top3"] == "No"


def test_fresh_retrieval_run_matches_saved_evaluation():
    fresh = retrieval_evaluation.run_evaluation(write_outputs=False)
    saved = read_eval_csv()
    assert len(fresh["rows"]) == len(saved) == 10
    for fresh_row, saved_row in zip(fresh["rows"], saved):
        assert fresh_row["question_id"] == saved_row["question_id"]
        assert fresh_row["question"] == saved_row["question"]
        assert fresh_row["expected_source"] == saved_row["expected_source"]
        for rank in (1, 2, 3):
            assert fresh_row[f"top{rank}_chunk_id"] == saved_row[f"top{rank}_chunk_id"]
            assert fresh_row[f"top{rank}_source"] == saved_row[f"top{rank}_source"]
            assert abs(
                float(fresh_row[f"top{rank}_distance"]) - float(saved_row[f"top{rank}_distance"])
            ) < 1e-6
        assert fresh_row["result"] == saved_row["result"]
        assert str(fresh_row["evidence_rank"]) == saved_row["evidence_rank"]
        assert fresh_row["matched_chunk_id"] == saved_row["matched_chunk_id"]
        assert fresh_row["matched_keywords"] == saved_row["matched_keywords"]


def test_summary_and_markdown_match_csv_results():
    rows = read_eval_csv()
    saved = json.loads(EVAL_JSON.read_text(encoding="utf-8"))
    markdown = EVAL_MD.read_text(encoding="utf-8")

    total = len(rows)
    passed = sum(1 for row in rows if row["result"] == "Pass")
    failed = total - passed
    hit_rate = 100.0 * passed / total
    top1_matches = sum(1 for row in rows if row["top1_source_match"] == "Yes")
    source_hits = sum(1 for row in rows if row["source_in_top3"] == "Yes")
    rank1 = sum(1 for row in rows if row["result"] == "Pass" and row["evidence_rank"] == "1")

    assert saved["summary"]["total_questions"] == total
    assert saved["summary"]["passed"] == passed
    assert saved["summary"]["failed"] == failed
    assert saved["summary"]["hit_rate"] == round(passed / total, 4)
    assert saved["summary"]["top1_source_matches"] == top1_matches
    assert saved["summary"]["source_in_top3"] == source_hits
    assert saved["summary"]["evidence_at_rank1"] == rank1

    assert f"| Total questions | {total} |" in markdown
    assert f"| Total passed | {passed} |" in markdown
    assert f"| Total failed | {failed} |" in markdown
    assert f"| Hit rate (Pass@3) | {hit_rate:.1f}% ({passed}/{total}) |" in markdown
    assert f"| Top-1 source match | {top1_matches}/{total} |" in markdown
    for row in rows:
        assert f"### {row['question_id']} - {row['topic']} - {row['result']}" in markdown
        assert row["top1_chunk_id"] in markdown
        assert row["top2_chunk_id"] in markdown
        assert row["top3_chunk_id"] in markdown
    assert "no retrieval result is hand-entered" in markdown
    assert "A matching category label alone is not enough" in markdown or "Category labels alone do not count" in markdown
