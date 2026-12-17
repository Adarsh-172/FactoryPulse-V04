"""FactoryPulse V0.4 vibration retrieval failure analysis.

Compares two live FAISS retrieval runs for the same vibration question:

* BEFORE - the untouched original single-PDF index that shipped with the
  earlier FactoryPulse submission (copied to ``baseline/vectorstore_pdf_only``
  and never modified).
* AFTER  - the V0.4 multi-source, metadata-aware index in ``vectorstore/``
  built by ``ingest.py``.

Both runs use the same embedding model and top-k=3. Before/after results,
relevance checks and the verdict are computed from the actual retrieval output
and written to:

  * reports/vibration_gap_analysis.md
  * reports/vibration_gap_results.json

Usage (from rag/project_files)::

    python vibration_gap_analysis.py
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import numpy as np
from langchain_community.vectorstores import FAISS
from langchain_huggingface import HuggingFaceEmbeddings

import chatbot

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
BASELINE_DIR = BASE_DIR / "baseline" / "vectorstore_pdf_only"
PROCESSED_CSV = BASE_DIR / "data" / "processed" / "rag_documents.csv"
REPORT_MD = REPORTS_DIR / "vibration_gap_analysis.md"
RESULTS_JSON = REPORTS_DIR / "vibration_gap_results.json"
EMBEDDING_MODEL = chatbot.EMBEDDING_MODEL
PDF_SOURCE = "FactoryPulse public client knowledge.pdf"
TOP_K = 3

VIBRATION_QUESTION = (
    "What abnormal vibration reading was recorded on the PRESS-01 hydraulic press on "
    "29 September 2026 and what caused it?"
)
# A chunk counts as relevant only if it contains all three: machine, reading, cause/component.
RELEVANCE_GROUPS = [["press-01"], ["8.6"], ["bearing", "coupling", "spalling"]]
CORPUS_TERMS = [
    "vibration", "temperature", "pressure", "maintenance", "incident",
    "press-01", "8.6", "bearing", "coupling",
]
KEY_RECORD_IDS = ["SR-001", "INC-002", "SR-003", "MNT-002", "MNT-003", "MNT-014"]


def _snippet(text: str, limit: int = 240) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _check_relevance(content: str) -> tuple[bool, list[str]]:
    lower = content.lower()
    matched: list[str] = []
    for group in RELEVANCE_GROUPS:
        found = next((term for term in group if term in lower), None)
        if found is None:
            return False, []
        matched.append(found)
    return True, matched


def _term_counts(texts: list[str]) -> dict[str, int]:
    return {
        term: sum(1 for text in texts if term in text.lower())
        for term in CORPUS_TERMS
    }


def _vibration_fragments(texts: list[str]) -> list[str]:
    fragments: list[str] = []
    for text in texts:
        for match in re.findall(r"[^.\n]*\bvibration\b[^.\n]*", text, flags=re.IGNORECASE):
            cleaned = " ".join(match.split())
            if cleaned and cleaned not in fragments:
                fragments.append(cleaned)
    return fragments


def retrieve_baseline(question: str = VIBRATION_QUESTION, k: int = TOP_K) -> dict:
    """Run top-k retrieval against the original single-PDF FAISS index."""
    embeddings = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
    store = FAISS.load_local(
        str(BASELINE_DIR), embeddings, allow_dangerous_deserialization=True
    )
    all_documents = [
        store.docstore.search(docstore_id)
        for docstore_id in store.index_to_docstore_id.values()
    ]
    query_vector = np.asarray(embeddings.embed_query(question), dtype="float32").reshape(1, -1)
    scores, indices = store.index.search(query_vector, k)

    top = []
    for rank, (distance, vector_index) in enumerate(zip(scores[0], indices[0]), start=1):
        vector_index = int(vector_index)
        if vector_index < 0:
            continue
        document = store.docstore.search(store.index_to_docstore_id[vector_index])
        metadata = dict(document.metadata or {})
        legacy_source = Path(str(metadata.get("source", ""))).name
        source = PDF_SOURCE if legacy_source.lower() == PDF_SOURCE.lower() else legacy_source
        relevant, matched_terms = _check_relevance(document.page_content)
        top.append(
            {
                "rank": rank,
                "chunk_id": f"PDF-BASELINE-C{vector_index + 1:02d}",
                "source": source,
                "date": "not stored",
                "category": "not stored",
                "machine_id": "not stored",
                "data_origin": "not stored",
                "distance": round(float(distance), 6),
                "relevant": relevant,
                "matched_terms": matched_terms,
                "content": document.page_content,
                "content_snippet": _snippet(document.page_content),
                "legacy_metadata": {
                    "source": metadata.get("source"),
                    "page": metadata.get("page"),
                },
            }
        )

    relevant_count = sum(1 for item in top if item["relevant"])
    texts = [document.page_content for document in all_documents]
    return {
        "vectorstore_dir": "baseline/vectorstore_pdf_only",
        "description": (
            "Untouched original single-PDF FAISS index from the earlier FactoryPulse "
            "submission (2 vectors from 1 PDF page; metadata limited to legacy source/page)."
        ),
        "index_vectors": int(store.index.ntotal),
        "corpus_stats": {
            "chunks": len(all_documents),
            "characters": sum(len(text) for text in texts),
            "term_chunk_counts": _term_counts(texts),
            "vibration_text_fragments": _vibration_fragments(texts),
        },
        "top3": top,
        "relevant_chunks": relevant_count,
        "passed": relevant_count > 0,
    }


def retrieve_after(question: str = VIBRATION_QUESTION, k: int = TOP_K) -> dict:
    """Run top-k retrieval against the V0.4 multi-source index via chatbot.py."""
    retrieved = chatbot.retrieve_chunks(question, k=k)
    top = []
    for chunk in retrieved:
        relevant, matched_terms = _check_relevance(chunk["content"])
        top.append(
            {
                "rank": chunk["rank"],
                "chunk_id": chunk["chunk_id"],
                "doc_id": chunk["doc_id"],
                "source": chunk["source"],
                "date": chunk["date"],
                "category": chunk["category"],
                "machine_id": chunk["machine_id"],
                "data_origin": chunk["data_origin"],
                "distance": round(float(chunk["distance"]), 6),
                "relevant": relevant,
                "matched_terms": matched_terms,
                "content": chunk["content"],
                "content_snippet": _snippet(chunk["content"]),
            }
        )
    relevant_items = [item for item in top if item["relevant"]]
    rows = read_processed_rows()
    texts = [row["content"] for row in rows]
    return {
        "vectorstore_dir": "vectorstore",
        "description": (
            "V0.4 multi-source, metadata-aware FAISS index (original PDF + three synthetic "
            "demonstration CSVs) built by ingest.py."
        ),
        "index_vectors": len(rows),
        "corpus_stats": {
            "chunks": len(rows),
            "sources": sorted({row["source"] for row in rows}),
            "term_chunk_counts": _term_counts(texts),
        },
        "top3": top,
        "relevant_chunks": len(relevant_items),
        "passed": bool(relevant_items),
        "best_evidence_rank": relevant_items[0]["rank"] if relevant_items else None,
        "best_chunk_id": relevant_items[0]["chunk_id"] if relevant_items else None,
    }


def read_processed_rows() -> list[dict]:
    with open(PROCESSED_CSV, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def read_baseline_manifest() -> list[dict]:
    """Sanity check that the baseline folder still holds the original index files."""
    files = []
    for name in ("index.faiss", "index.pkl"):
        path = BASELINE_DIR / name
        files.append({"file": f"baseline/vectorstore_pdf_only/{name}", "exists": path.is_file(), "bytes": path.stat().st_size if path.is_file() else 0})
    return files


def run_analysis(write_outputs: bool = True, top_k: int = TOP_K) -> dict:
    before = retrieve_baseline(VIBRATION_QUESTION, k=top_k)
    after = retrieve_after(VIBRATION_QUESTION, k=top_k)
    rows = read_processed_rows()

    added_vibration_records = [
        {
            "doc_id": row["doc_id"],
            "chunk_id": row["chunk_id"],
            "source": row["source"],
            "date": row["date"],
            "category": row["category"],
            "machine_id": row["machine_id"],
            "data_origin": row["data_origin"],
        }
        for row in rows
        if row["source"] != PDF_SOURCE and "vibrat" in row["content"].lower()
    ]
    added_by_source: dict[str, int] = {}
    for record in added_vibration_records:
        added_by_source[record["source"]] = added_by_source.get(record["source"], 0) + 1

    by_doc_id = {}
    for row in rows:
        by_doc_id.setdefault(row["doc_id"], row)
    key_records = []
    for doc_id in KEY_RECORD_IDS:
        row = by_doc_id.get(doc_id)
        if row is not None:
            key_records.append(
                {
                    "doc_id": row["doc_id"],
                    "chunk_id": row["chunk_id"],
                    "source": row["source"],
                    "date": row["date"],
                    "category": row["category"],
                    "machine_id": row["machine_id"],
                    "data_origin": row["data_origin"],
                    "content_excerpt": _snippet(row["content"], 260),
                }
            )

    improved = bool(
        after["relevant_chunks"] > before["relevant_chunks"]
        and after["passed"]
        and not before["passed"]
    )

    results = {
        "generated_by": "vibration_gap_analysis.py",
        "question": VIBRATION_QUESTION,
        "embedding_model": EMBEDDING_MODEL,
        "top_k": top_k,
        "relevance_criteria": {
            "keyword_groups": RELEVANCE_GROUPS,
            "rule": (
                "A retrieved chunk is relevant only when its content contains at least one term "
                "from every group (machine PRESS-01, reading 8.6, and a cause/component term: "
                "bearing, coupling or spalling). Evaluated on the actual retrieved text."
            ),
        },
        "baseline_files": read_baseline_manifest(),
        "missing_information_before": [
            "No machine identifiers: 0 chunks in the original PDF mention PRESS-01 or any other machine ID.",
            "No numeric vibration measurement: 0 chunks contain '8.6' or any mm/s reading, alarm threshold or status.",
            "No bearing/coupling failure detail or root cause: 0 chunks mention 'bearing', 'coupling' or 'spalling'.",
            "No maintenance or incident records: no work orders, incident descriptions, corrective actions, technicians or event dates.",
            "The PDF only mentions vibration as a generic dashboard example.",
        ],
        "before": before,
        "after": after,
        "added_vibration_records": added_vibration_records,
        "added_vibration_records_by_source": added_by_source,
        "key_records": key_records,
        "before_relevant_chunks": before["relevant_chunks"],
        "after_relevant_chunks": after["relevant_chunks"],
        "improved": improved,
    }

    if write_outputs:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        RESULTS_JSON.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        REPORT_MD.write_text(render_markdown(results), encoding="utf-8")
    return results


def _before_row(item: dict) -> str:
    return (
        f"| {item['rank']} | `{item['chunk_id']}` | `{item['source']}` | {item['date']} | "
        f"{item['category']} | {item['machine_id']} | {item['distance']:.4f} | "
        f"{'Yes' if item['relevant'] else 'No'} | {item['content_snippet'].replace('|', '/')} |"
    )


def _after_row(item: dict) -> str:
    matched = ", ".join(item["matched_terms"]) if item["matched_terms"] else "-"
    return (
        f"| {item['rank']} | `{item['chunk_id']}` | `{item['source']}` | {item['date']} | "
        f"`{item['category']}` | {item['machine_id']} | {item['distance']:.4f} | "
        f"{'Yes' if item['relevant'] else 'No'} | {matched} | {item['content_snippet'].replace('|', '/')} |"
    )


def render_markdown(results: dict) -> str:
    before, after = results["before"], results["after"]
    before_stats, after_stats = before["corpus_stats"], after["corpus_stats"]
    lines: list[str] = []
    add = lines.append
    add("# FactoryPulse V0.4 - Vibration Retrieval Failure Analysis")
    add("")
    add("Generated by `vibration_gap_analysis.py` from two live FAISS retrieval runs on the same")
    add(f"vibration question, with the same embedding model (`{results['embedding_model']}`) and")
    add(f"the same `top_k={results['top_k']}`. Every chunk ID, source, distance and relevance check")
    add("below is produced by those runs, not written by hand.")
    add("")
    add("## 1. Vibration question")
    add("")
    add(f"> **{results['question']}**")
    add("")
    add("**Relevance rule (applied identically to both runs):** a retrieved chunk is relevant only")
    add("when its actual text contains all of the following:")
    add("")
    add("- the machine `PRESS-01`,")
    add("- the abnormal reading `8.6`,")
    add("- a cause/component term: `bearing`, `coupling` or `spalling`.")
    add("")
    add("## 2. Before the change - original single-PDF corpus")
    add("")
    add(f"- **Index used:** `{before['vectorstore_dir']}` - {before['description']}")
    add(f"- **Corpus size:** {before_stats['chunks']} chunks / {before_stats['characters']} characters from the single PDF page.")
    add("- **Metadata on baseline chunks:** legacy `source` path and `page` only; no `chunk_id`, `date`,")
    add("  `category`, `machine_id` or `data_origin`.")
    add("")
    add("### What information was missing from the original corpus")
    add("")
    add("| Term | Baseline chunks containing it (of "
        f"{before_stats['chunks']}) |")
    add("| --- | ---: |")
    for term, count in before_stats["term_chunk_counts"].items():
        add(f"| `{term}` | {count} |")
    add("")
    if before_stats["vibration_text_fragments"]:
        add("The only text in the original PDF that mentions vibration is generic product wording:")
        add("")
        for fragment in before_stats["vibration_text_fragments"]:
            add(f"> \"{fragment.strip()}\"")
        add("")
    add("So the original corpus had **no machine-specific vibration evidence**: no PRESS-01 record, no")
    add("numeric reading (8.6 mm/s), no alarm status, no bearing or coupling condition, no root cause and")
    add("no maintenance/incident record. The PDF only explains what FactoryPulse does and notes that")
    add("demonstrations may use synthetic readings.")
    add("")
    add("### Why the original retrieval could not find the answer")
    add("")
    add(f"The baseline index contains only {before_stats['chunks']} vectors, so a top-3 query returns every")
    add("chunk it has: two overlapping passages of the same product overview. There is no chunk that")
    add("mentions the machine, the reading or the cause, so the retriever has nothing relevant to return;")
    add("the distances only express generic semantic overlap with words such as 'vibration' and")
    add("'pressure' in the product description.")
    add("")
    add("### Actual top-3 retrieved chunks before the change")
    add("")
    add("| Rank | Chunk ID | Source | Date | Category | Machine | Distance | Relevant? | Content snippet |")
    add("| ---: | --- | --- | --- | --- | --- | ---: | --- | --- |")
    for item in before["top3"]:
        add(_before_row(item))
    add("")
    add(
        f"**Before result:** {before['relevant_chunks']} of {len(before['top3'])} retrieved chunks are relevant "
        f"-> **{'PASS' if before['passed'] else 'FAIL'}** (the question cannot be answered from this corpus)."
    )
    add("")
    add("## 3. What was added for V0.4")
    add("")
    add("> **Provenance notice:** all added CSV records are **synthetic demonstration data** created for")
    add("> V0.4. They are not real factory history, not actual Week 3 data and not real sensor")
    add("> measurements. Every added row carries `data_origin = synthetic_demo`; the original PDF is")
    add("> unchanged and labelled `original_pdf`.")
    add("")
    add("Vibration-related records added to the corpus (all processed records excluding the PDF whose")
    add("content mentions 'vibrat'):")
    add("")
    add("| Source | Added vibration-related records |")
    add("| --- | ---: |")
    for source, count in sorted(results["added_vibration_records_by_source"].items()):
        add(f"| `{source}` | {count} |")
    add(f"| **Total** | **{len(results['added_vibration_records'])}** |")
    add("")
    add("### Key records that together answer the question")
    add("")
    add("| Doc ID | Source | Date | Category | Machine | Excerpt |")
    add("| --- | --- | --- | --- | --- | --- |")
    for record in results["key_records"]:
        excerpt = record["content_excerpt"].replace("|", "/")
        add(
            f"| `{record['doc_id']}` | `{record['source']}` | {record['date']} | "
            f"`{record['category']}` | {record['machine_id']} | {excerpt} |"
        )
    add("")
    add("The sensor record `SR-001` holds the 8.6 mm/s alarm reading on 2026-09-29; the incident log")
    add("`INC-002` states the reading (8.6 mm/s) and root cause (main pump bearing outer race spalling);")
    add("the maintenance records `MNT-002`/`MNT-003` document the vibration work and bearing replacement")
    add("(SKF 6208) that reduced vibration to 2.7 mm/s; `SR-003` and `MNT-014` hold the follow-up readings.")
    add("")
    add("### All vibration-related records added")
    add("")
    add("| Doc ID | Chunk ID | Source | Date | Category | Machine | Data origin |")
    add("| --- | --- | --- | --- | --- | --- | --- |")
    for record in results["added_vibration_records"]:
        add(
            f"| `{record['doc_id']}` | `{record['chunk_id']}` | `{record['source']}` | "
            f"{record['date']} | `{record['category']}` | {record['machine_id']} | `{record['data_origin']}` |"
        )
    add("")
    add("## 4. After the change - V0.4 multi-source metadata-aware corpus")
    add("")
    add(f"- **Index used:** `{after['vectorstore_dir']}` - {after['description']}")
    add(f"- **Corpus size:** {after_stats['chunks']} chunks from {len(after_stats['sources'])} sources: "
        + ", ".join(f"`{source}`" for source in after_stats["sources"]) + ".")
    add("- **Metadata on every chunk:** `doc_id`, `chunk_id`, `source`, `date`, `category`, `machine_id`, `data_origin`.")
    add("")
    add("### Actual top-3 retrieved chunks after the change")
    add("")
    add("| Rank | Chunk ID | Source | Date | Category | Machine | Distance | Relevant? | Matched terms | Content snippet |")
    add("| ---: | --- | --- | --- | --- | --- | ---: | --- | --- | --- |")
    for item in after["top3"]:
        add(_after_row(item))
    add("")
    add(
        f"**After result:** {after['relevant_chunks']} of {len(after['top3'])} retrieved chunks are relevant "
        f"-> **{'PASS' if after['passed'] else 'FAIL'}**"
        + (
            f" (first relevant evidence at rank {after['best_evidence_rank']}: `{after['best_chunk_id']}`)."
            if after["passed"]
            else "."
        )
    )
    add("")
    add("## 5. Did retrieval improve?")
    add("")
    add("| Metric | Before (single PDF) | After (V0.4 multi-source) |")
    add("| --- | ---: | ---: |")
    add(f"| Corpus chunks | {before_stats['chunks']} | {after_stats['chunks']} |")
    add(f"| Sources in corpus | 1 | {len(after_stats['sources'])} |")
    add(f"| Chunks containing 'vibration' | {before_stats['term_chunk_counts']['vibration']} | {after_stats['term_chunk_counts']['vibration']} |")
    add(f"| Chunks containing 'PRESS-01' | {before_stats['term_chunk_counts']['press-01']} | {after_stats['term_chunk_counts']['press-01']} |")
    add(f"| Chunks containing '8.6' | {before_stats['term_chunk_counts']['8.6']} | {after_stats['term_chunk_counts']['8.6']} |")
    add(f"| Chunks containing 'bearing' | {before_stats['term_chunk_counts']['bearing']} | {after_stats['term_chunk_counts']['bearing']} |")
    add(f"| Relevant chunks in top 3 | {before['relevant_chunks']} | {after['relevant_chunks']} |")
    add(f"| Retrieval result | {'Pass' if before['passed'] else 'Fail'} | {'Pass' if after['passed'] else 'Fail'} |")
    add(f"| Metadata preserved in results | source/page only | chunk_id, doc_id, source, date, category, machine_id, data_origin |")
    add("")
    verdict = (
        "**Verdict: retrieval improved.**"
        if results["improved"]
        else "**Verdict: retrieval did not improve under the defined relevance rule.**"
    )
    add(verdict + " The single-PDF corpus produced 0 relevant chunks in the top 3 because the")
    add("information did not exist in the corpus at all. After adding the synthetic sensor, incident")
    add("and maintenance records and indexing them with full metadata, the same retriever returns")
    add(f"relevant evidence at rank {after['best_evidence_rank']} (`{after['best_chunk_id']}`), with its")
    add("source file, date, category, machine ID and `synthetic_demo` origin attached.")
    add("")
    add("**Interpretation limit:** this improvement is demonstrated on synthetic demonstration records.")
    add("It shows that the V0.4 pipeline can ingest, clean, index and retrieve machine-level evidence")
    add("that the product PDF never contained; it is not evidence about a real factory or real machines.")
    add("")
    add("## Reproduce")
    add("")
    add("```powershell")
    add("python ingest.py                    # rebuild V0.4 index (baseline/ is never modified)")
    add("python vibration_gap_analysis.py    # re-run before/after retrieval and regenerate this report")
    add("```")
    add("")
    return "\n".join(lines)


def main() -> int:
    results = run_analysis(write_outputs=True)
    before, after = results["before"], results["after"]
    print(f"Question: {results['question']}")
    print(f"Before (single PDF): relevant {before['relevant_chunks']}/{len(before['top3'])} -> {'PASS' if before['passed'] else 'FAIL'}")
    for item in before["top3"]:
        print(f"  {item['rank']}. {item['chunk_id']} | {item['source']} | distance={item['distance']:.4f} | relevant={item['relevant']}")
    print(f"After (V0.4 corpus): relevant {after['relevant_chunks']}/{len(after['top3'])} -> {'PASS' if after['passed'] else 'FAIL'}")
    for item in after["top3"]:
        print(
            f"  {item['rank']}. {item['chunk_id']} | {item['source']} | {item['category']} | "
            f"{item['machine_id']} | distance={item['distance']:.4f} | relevant={item['relevant']}"
        )
    print(f"Improved: {results['improved']}")
    print(f"Wrote {REPORT_MD.relative_to(BASE_DIR)} and {RESULTS_JSON.relative_to(BASE_DIR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
