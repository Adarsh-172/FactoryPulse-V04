"""FactoryPulse V0.4 retrieval evaluation.

Runs the actual V0.4 retrieval implementation (``chatbot.retrieve_chunks``) for
10 manufacturing questions, retrieves the top 3 chunks per question, and
records chunk IDs, sources, distances, matched evidence and Pass/Fail.

A question passes only when a single retrieved chunk in the top 3:
  1. comes from the expected source, AND
  2. contains at least one factual keyword from every evidence group defined
     for that question (e.g. machine ID, measurement value, component/root
     cause). A matching category label alone is not enough.

Outputs (generated from the live run, never hand-edited):
  * reports/retrieval_evaluation.csv
  * reports/retrieval_evaluation.md

Usage (from rag/project_files)::

    python retrieval_evaluation.py
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import chatbot

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
EVALUATION_CSV = REPORTS_DIR / "retrieval_evaluation.csv"
EVALUATION_MD = REPORTS_DIR / "retrieval_evaluation.md"
EVALUATION_JSON = REPORTS_DIR / "retrieval_evaluation.json"
TOP_K = 3
PDF_SOURCE = "FactoryPulse public client knowledge.pdf"

# 10 manufacturing test questions covering maintenance, incidents, vibration,
# temperature, pressure, bearing replacement, cooling system and corrective
# actions (plus the original product-knowledge PDF source).
EVALUATION_QUESTIONS = [
    {
        "question_id": "Q01",
        "topic": "Maintenance",
        "question": (
            "What maintenance was carried out on the PRESS-01 hydraulic pump after the "
            "abnormal vibration report in September 2026?"
        ),
        "expected_source": "maintenance_records.csv",
        "expected_evidence": (
            "Maintenance record for PRESS-01 describing the vibration corrective work "
            "(pump coupling and/or main pump bearing, with vibration reduction). Target record: MNT-002."
        ),
        "keyword_groups": [["press-01"], ["vibration"], ["coupling", "pump bearing", "main hydraulic pump bearing"]],
    },
    {
        "question_id": "Q02",
        "topic": "Incidents",
        "question": (
            "What caused the overheating incident on the COMP-04 air compressor and what "
            "corrective action was taken?"
        ),
        "expected_source": "incident_logs.csv",
        "expected_evidence": (
            "Incident INC-003: blocked oil cooler / low coolant / stuck thermostat as root cause "
            "and the corrective action that restored normal discharge temperature."
        ),
        "keyword_groups": [["comp-04"], ["overheating", "discharge temperature"], ["oil cooler"], ["thermostat", "coolant"]],
    },
    {
        "question_id": "Q03",
        "topic": "Vibration",
        "question": "What abnormal vibration reading was recorded on PRESS-01 on 29 September 2026?",
        "expected_source": "sensor_readings.csv",
        "expected_evidence": "Sensor reading SR-001: PRESS-01 vibration 8.6 mm/s in alarm status.",
        "keyword_groups": [["press-01"], ["vibration"], ["8.6"]],
    },
    {
        "question_id": "Q04",
        "topic": "Temperature",
        "question": "What discharge temperature alarm was recorded for COMP-04 on 3 October 2026?",
        "expected_source": "sensor_readings.csv",
        "expected_evidence": "Sensor reading SR-015: COMP-04 temperature 116.0 C in alarm status.",
        "keyword_groups": [["comp-04"], ["temperature"], ["116"]],
    },
    {
        "question_id": "Q05",
        "topic": "Pressure",
        "question": "What hydraulic pressure reading was recorded for PRESS-01 on 16 October 2026?",
        "expected_source": "sensor_readings.csv",
        "expected_evidence": "Sensor reading SR-004: PRESS-01 pressure 96.0 bar in alarm status.",
        "keyword_groups": [["press-01"], ["pressure"], ["96.0"]],
    },
    {
        "question_id": "Q06",
        "topic": "Bearing replacement",
        "question": (
            "Which bearing was replaced on the PRESS-01 main hydraulic pump and how did the "
            "vibration change after replacement?"
        ),
        "expected_source": "maintenance_records.csv",
        "expected_evidence": (
            "Maintenance record MNT-003: SKF 6208 main hydraulic pump bearing replaced; "
            "vibration reduced from 8.6 mm/s to 2.7 mm/s."
        ),
        "keyword_groups": [["press-01"], ["6208"], ["8.6"], ["2.7"]],
    },
    {
        "question_id": "Q07",
        "topic": "Cooling system",
        "question": "What caused the low-flow alarm on the PUMP-03 coolant circulation pump?",
        "expected_source": "incident_logs.csv",
        "expected_evidence": (
            "Incident INC-004: scale blockage on the pump impeller and a partially blocked suction strainer."
        ),
        "keyword_groups": [["pump-03"], ["low-flow", "cooling"], ["scale"], ["strainer", "impeller"]],
    },
    {
        "question_id": "Q08",
        "topic": "Corrective actions",
        "question": "What corrective action resolved the low hydraulic pressure incident on PRESS-01?",
        "expected_source": "incident_logs.csv",
        "expected_evidence": (
            "Incident INC-006: return filter element replaced and relief valve reseated; "
            "hydraulic pressure restored to 142 bar."
        ),
        "keyword_groups": [["press-01"], ["pressure"], ["filter"], ["relief valve"], ["142"]],
    },
    {
        "question_id": "Q09",
        "topic": "Maintenance",
        "question": (
            "What maintenance was performed to fix the high discharge temperature on the "
            "COMP-04 air compressor?"
        ),
        "expected_source": "maintenance_records.csv",
        "expected_evidence": (
            "Maintenance record MNT-004: oil cooler cleaned, coolant refilled, thermostat replaced; "
            "discharge temperature returned to 78 C."
        ),
        "keyword_groups": [["comp-04"], ["oil cooler"], ["thermostat"], ["78"]],
    },
    {
        "question_id": "Q10",
        "topic": "Product knowledge",
        "question": "How does FactoryPulse handle a concern that is reported by an operator?",
        "expected_source": PDF_SOURCE,
        "expected_evidence": (
            "Original FactoryPulse knowledge PDF: a concern can be reported, reviewed, assigned "
            "for repair and marked resolved."
        ),
        "keyword_groups": [["reported"], ["reviewed"], ["assigned"], ["resolved"]],
    },
]

CSV_COLUMNS = [
    "question_id",
    "topic",
    "question",
    "expected_source",
    "expected_evidence",
    "top1_chunk_id",
    "top1_source",
    "top1_category",
    "top1_machine_id",
    "top1_distance",
    "top2_chunk_id",
    "top2_source",
    "top2_category",
    "top2_machine_id",
    "top2_distance",
    "top3_chunk_id",
    "top3_source",
    "top3_category",
    "top3_machine_id",
    "top3_distance",
    "retrieved_chunk_ids",
    "retrieved_sources",
    "top1_source_match",
    "source_in_top3",
    "evidence_rank",
    "matched_chunk_id",
    "matched_source",
    "matched_keywords",
    "result",
    "notes",
]


def evaluate_retrieval(spec: dict, retrieved_chunks: list[dict]) -> dict:
    """Decide Pass/Fail from actual retrieved evidence (source + factual terms)."""
    expected_source = spec["expected_source"]
    keyword_groups = spec["keyword_groups"]
    matched_rank = ""
    matched_chunk_id = ""
    matched_source = ""
    matched_keywords = ""
    source_ranks = [chunk["rank"] for chunk in retrieved_chunks if chunk["source"] == expected_source]

    for chunk in retrieved_chunks:
        if chunk["source"] != expected_source:
            continue
        content_lower = chunk["content"].lower()
        terms = []
        all_groups_found = True
        for group in keyword_groups:
            found = next((term for term in group if term.lower() in content_lower), None)
            if found is None:
                all_groups_found = False
                break
            terms.append(found)
        if all_groups_found:
            matched_rank = chunk["rank"]
            matched_chunk_id = chunk["chunk_id"]
            matched_source = chunk["source"]
            matched_keywords = "; ".join(terms)
            break

    passed = matched_rank != ""
    source_in_top3 = bool(source_ranks)
    if passed:
        notes = (
            f"Relevant evidence found at rank {matched_rank} in {matched_chunk_id} "
            f"({matched_source}); matched terms: {matched_keywords}."
        )
    elif source_in_top3:
        notes = (
            f"Expected source appeared at rank(s) {source_ranks}, but no retrieved chunk from it "
            "contained all required evidence terms."
        )
    else:
        notes = "No chunk in the top 3 came from the expected source."

    return {
        "evidence_rank": matched_rank,
        "matched_chunk_id": matched_chunk_id,
        "matched_source": matched_source,
        "matched_keywords": matched_keywords,
        "top1_source_match": "Yes" if retrieved_chunks and retrieved_chunks[0]["source"] == expected_source else "No",
        "source_in_top3": "Yes" if source_in_top3 else "No",
        "result": "Pass" if passed else "Fail",
        "notes": notes,
    }


def summarize(rows: list[dict]) -> dict:
    total = len(rows)
    passed = sum(1 for row in rows if row["result"] == "Pass")
    failed = total - passed
    top1_source_matches = sum(1 for row in rows if row["top1_source_match"] == "Yes")
    source_in_top3 = sum(1 for row in rows if row["source_in_top3"] == "Yes")
    evidence_at_rank1 = sum(
        1 for row in rows if row["result"] == "Pass" and str(row["evidence_rank"]) == "1"
    )
    return {
        "total_questions": total,
        "passed": passed,
        "failed": failed,
        "hit_rate": round(passed / total, 4) if total else 0.0,
        "hit_rate_percent": round(100.0 * passed / total, 1) if total else 0.0,
        "top1_source_matches": top1_source_matches,
        "source_in_top3": source_in_top3,
        "evidence_at_rank1": evidence_at_rank1,
        "top_k": TOP_K,
    }


def run_evaluation(write_outputs: bool = True, top_k: int = TOP_K) -> dict:
    """Execute the actual retrieval for all questions and build result records."""
    rows: list[dict] = []
    for spec in EVALUATION_QUESTIONS:
        retrieved = chatbot.retrieve_chunks(spec["question"], k=top_k)
        if len(retrieved) != top_k:
            raise RuntimeError(
                f"Expected {top_k} retrieved chunks for {spec['question_id']}, got {len(retrieved)}"
            )
        evaluation = evaluate_retrieval(spec, retrieved)
        row = {
            "question_id": spec["question_id"],
            "topic": spec["topic"],
            "question": spec["question"],
            "expected_source": spec["expected_source"],
            "expected_evidence": spec["expected_evidence"],
        }
        for chunk in retrieved:
            rank = chunk["rank"]
            row[f"top{rank}_chunk_id"] = chunk["chunk_id"]
            row[f"top{rank}_source"] = chunk["source"]
            row[f"top{rank}_category"] = chunk["category"]
            row[f"top{rank}_machine_id"] = chunk["machine_id"]
            row[f"top{rank}_distance"] = round(float(chunk["distance"]), 6)
        row["retrieved_chunk_ids"] = "; ".join(chunk["chunk_id"] for chunk in retrieved)
        row["retrieved_sources"] = "; ".join(chunk["source"] for chunk in retrieved)
        row.update(evaluation)
        row["_retrieved"] = retrieved
        rows.append(row)

    summary = summarize(rows)
    result = {
        "generated_by": "retrieval_evaluation.py",
        "embedding_model": chatbot.EMBEDDING_MODEL,
        "vectorstore": "vectorstore",
        "top_k": top_k,
        "pass_criterion": (
            "Pass when at least one of the top-3 retrieved chunks comes from the expected source "
            "and its content contains at least one factual keyword from every evidence group for "
            "that question. Category labels alone do not count."
        ),
        "summary": summary,
        "rows": rows,
    }

    if write_outputs:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        with open(EVALUATION_CSV, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({column: row.get(column, "") for column in CSV_COLUMNS})
        (REPORTS_DIR / "retrieval_evaluation.json").write_text(
            json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8"
        )
        EVALUATION_MD.write_text(render_markdown(result), encoding="utf-8")

    return result


def render_markdown(result: dict) -> str:
    summary = result["summary"]
    rows = result["rows"]
    lines: list[str] = []
    add = lines.append
    add("# FactoryPulse V0.4 - Retrieval Evaluation")
    add("")
    add("Generated by `retrieval_evaluation.py` by running the actual V0.4 retriever")
    add(f"(`chatbot.retrieve_chunks`, top_k={result['top_k']}) against the persisted FAISS index in")
    add(f"`vectorstore/` with the `{result['embedding_model']}` embedding model.")
    add("Every chunk ID, source, distance and Pass/Fail value below comes from that live run;")
    add("no retrieval result is hand-entered.")
    add("")
    add("## Method")
    add("")
    add("- **Test set:** 10 manufacturing questions covering maintenance, incidents, vibration,")
    add("  temperature, pressure, bearing replacement, cooling system, corrective actions and")
    add("  FactoryPulse product knowledge.")
    add(f"- **Retrieval:** top {result['top_k']} chunks per question using FAISS similarity search on the")
    add("  V0.4 multi-source index (54 chunks: original PDF + synthetic demonstration CSVs).")
    add("- **Distance:** FAISS L2 distance on sentence-transformer embeddings (lower = more similar).")
    add("- **Pass criterion:** " + result["pass_criterion"])
    add("- **Expected source** is the source file that holds the authoritative record for the question;")
    add("  **expected evidence** describes the target record and facts checked.")
    add("")
    add("## Summary")
    add("")
    add("| Metric | Value |")
    add("| --- | ---: |")
    add(f"| Total questions | {summary['total_questions']} |")
    add(f"| Total passed | {summary['passed']} |")
    add(f"| Total failed | {summary['failed']} |")
    add(f"| Hit rate (Pass@{result['top_k']}) | {summary['hit_rate_percent']:.1f}% ({summary['passed']}/{summary['total_questions']}) |")
    add(f"| Top-1 source match | {summary['top1_source_matches']}/{summary['total_questions']} |")
    add(f"| Expected source present in top 3 | {summary['source_in_top3']}/{summary['total_questions']} |")
    add(f"| Relevant evidence found at rank 1 | {summary['evidence_at_rank1']}/{summary['total_questions']} |")
    add("")
    add("## Results overview")
    add("")
    add("| ID | Topic | Result | Evidence rank | Matched chunk | Top-1 source | Top-3 chunk IDs |")
    add("| --- | --- | --- | ---: | --- | --- | --- |")
    for row in rows:
        rank = row["evidence_rank"] if row["evidence_rank"] != "" else "-"
        matched = row["matched_chunk_id"] or "-"
        top3_ids = "<br>".join(
            f"{row[f'top{i}_chunk_id']} ({row[f'top{i}_source']})" for i in (1, 2, 3)
        )
        add(
            f"| {row['question_id']} | {row['topic']} | **{row['result']}** | {rank} | {matched} | "
            f"{row['top1_source']} | {top3_ids} |"
        )
    add("")
    add("## Per-question evidence")
    add("")
    for row in rows:
        add(f"### {row['question_id']} - {row['topic']} - {row['result']}")
        add("")
        add(f"**Question:** {row['question']}")
        add("")
        add(f"**Expected source:** `{row['expected_source']}`  ")
        add(f"**Expected evidence:** {row['expected_evidence']}")
        add("")
        add("| Rank | Chunk ID | Source | Category | Machine | Distance |")
        add("| ---: | --- | --- | --- | --- | ---: |")
        for chunk in row["_retrieved"]:
            add(
                f"| {chunk['rank']} | `{chunk['chunk_id']}` | `{chunk['source']}` | "
                f"`{chunk['category']}` | {chunk['machine_id']} | {float(chunk['distance']):.4f} |"
            )
        add("")
        if row["result"] == "Pass":
            add(
                f"**Evidence check:** PASS - rank {row['evidence_rank']} chunk `{row['matched_chunk_id']}` "
                f"from `{row['matched_source']}` contains the matched terms: {row['matched_keywords']}."
            )
        else:
            add(f"**Evidence check:** FAIL - {row['notes']}")
        add("")
    add("## Reproduce")
    add("")
    add("```powershell")
    add("python ingest.py                # rebuild index and metadata")
    add("python retrieval_evaluation.py  # regenerate this report from a live retrieval run")
    add("```")
    add("")
    return "\n".join(lines)


def main() -> int:
    result = run_evaluation(write_outputs=True)
    summary = result["summary"]
    for row in result["rows"]:
        rank = row["evidence_rank"] if row["evidence_rank"] != "" else "-"
        print(
            f"{row['question_id']} [{row['topic']}] {row['result']} "
            f"(evidence_rank={rank}, matched={row['matched_chunk_id'] or '-'}, "
            f"top3={row['retrieved_chunk_ids']})"
        )
    print("-" * 78)
    print(
        f"Passed: {summary['passed']}/{summary['total_questions']}  "
        f"Failed: {summary['failed']}  Hit rate: {summary['hit_rate_percent']:.1f}% "
        f"({summary['passed']}/{summary['total_questions']})"
    )
    print(f"Wrote {EVALUATION_CSV.relative_to(BASE_DIR)} and {EVALUATION_MD.relative_to(BASE_DIR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
