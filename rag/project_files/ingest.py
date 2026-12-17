"""FactoryPulse V0.4 ingestion.

Upgraded from the original single-PDF loader to a multi-source, metadata-aware
pipeline while keeping the existing stack (Hugging Face sentence-transformer
embeddings + FAISS):

1. Load the original FactoryPulse PDF and the three synthetic demonstration CSVs.
2. Clean, normalize, validate and de-duplicate every record (data_cleaning.py).
3. Split cleaned documents into chunks and attach metadata to every chunk.
4. Write ``data/processed/rag_documents.csv`` and ``data/processed/rag_metadata.sqlite``.
5. Embed chunks with ``sentence-transformers/all-MiniLM-L6-v2``.
6. Store each chunk as a FAISS ``Document`` whose ``metadata`` carries the full
   provenance record (doc_id, chunk_id, source, date, category, machine_id,
   data_origin, page, chunk_index).
7. Persist the vector store, its manifest and a metadata verification report.

Run (from rag/project_files)::

    python ingest.py
"""
from __future__ import annotations

import json
from pathlib import Path

from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings

import data_cleaning
import metadata_store

BASE_DIR = Path(__file__).resolve().parent
VECTORSTORE_DIR = BASE_DIR / "vectorstore"
MANIFEST_PATH = VECTORSTORE_DIR / "manifest.json"
REPORTS_DIR = BASE_DIR / "reports"
FAISS_VERIFICATION_JSON = REPORTS_DIR / "faiss_metadata_verification.json"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

REQUIRED_METADATA_FIELDS = [
    "doc_id",
    "chunk_id",
    "source",
    "date",
    "category",
    "machine_id",
    "data_origin",
]
DOCUMENT_METADATA_FIELDS = REQUIRED_METADATA_FIELDS + ["page", "chunk_index"]
SAMPLE_QUERY = "What was the abnormal vibration reading on the PRESS-01 hydraulic press?"


def build_embeddings() -> HuggingFaceEmbeddings:
    """Create the same Hugging Face embedding model used by the original project."""
    return HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)


def chunks_to_documents(chunks: list[dict]) -> list[Document]:
    """Convert cleaned chunk dicts into LangChain Documents with full metadata."""
    documents: list[Document] = []
    for chunk in chunks:
        metadata = {
            "doc_id": chunk["doc_id"],
            "chunk_id": chunk["chunk_id"],
            "source": chunk["source"],
            "date": chunk["date"],
            "category": chunk["category"],
            "machine_id": chunk["machine_id"],
            "data_origin": chunk["data_origin"],
            "page": chunk["page"],
            "chunk_index": int(chunk["chunk_index"]),
        }
        documents.append(Document(page_content=chunk["content"], metadata=metadata))
    return documents


def _relative(path: Path, base_dir: Path) -> str:
    try:
        return Path(path).resolve().relative_to(base_dir.resolve()).as_posix()
    except ValueError:
        return str(path)


def verify_persisted_vectorstore(
    base_dir: Path,
    embeddings: HuggingFaceEmbeddings,
    chunks: list[dict],
) -> dict:
    """Reload the saved FAISS index and verify metadata against the chunk table."""
    vectorstore_dir = base_dir / "vectorstore"
    store = FAISS.load_local(
        str(vectorstore_dir), embeddings, allow_dangerous_deserialization=True
    )

    expected_by_chunk = {chunk["chunk_id"]: chunk for chunk in chunks}
    stored_docs: list[Document] = []
    for docstore_id in store.index_to_docstore_id.values():
        stored_docs.append(store.docstore.search(docstore_id))

    missing_metadata: list[dict] = []
    mismatches: list[dict] = []
    chunk_ids: list[str] = []
    for index, doc in enumerate(stored_docs):
        metadata = dict(doc.metadata)
        missing = [
            field
            for field in REQUIRED_METADATA_FIELDS
            if not str(metadata.get(field, "")).strip() or metadata.get(field) is None
        ]
        if missing:
            missing_metadata.append({"document_index": index, "missing_fields": missing})
        chunk_id = metadata.get("chunk_id")
        if not chunk_id:
            continue
        chunk_ids.append(chunk_id)
        expected = expected_by_chunk.get(chunk_id)
        if expected is None:
            mismatches.append({"chunk_id": chunk_id, "reason": "chunk_id not found in processed chunks"})
            continue
        if doc.page_content != expected["content"]:
            mismatches.append({"chunk_id": chunk_id, "field": "content", "reason": "content differs from processed CSV"})
        for field in DOCUMENT_METADATA_FIELDS:
            if metadata.get(field) != expected.get(field):
                mismatches.append(
                    {
                        "chunk_id": chunk_id,
                        "field": field,
                        "stored_value": metadata.get(field),
                        "expected_value": expected.get(field),
                    }
                )

    expected_chunk_ids = set(expected_by_chunk)
    stored_chunk_ids = set(chunk_ids)
    counts_match = (
        store.index.ntotal == len(chunks) == len(stored_docs) == len(stored_chunk_ids)
    )

    sample_results = []
    for rank, (doc, distance) in enumerate(
        store.similarity_search_with_score(SAMPLE_QUERY, k=3), start=1
    ):
        metadata = dict(doc.metadata)
        sample_results.append(
            {
                "rank": rank,
                "chunk_id": metadata.get("chunk_id"),
                "source": metadata.get("source"),
                "category": metadata.get("category"),
                "machine_id": metadata.get("machine_id"),
                "date": metadata.get("date"),
                "data_origin": metadata.get("data_origin"),
                "distance": round(float(distance), 6),
            }
        )

    source_counts: dict[str, int] = {}
    origin_counts: dict[str, int] = {}
    for doc in stored_docs:
        source = str(doc.metadata.get("source", ""))
        origin = str(doc.metadata.get("data_origin", ""))
        source_counts[source] = source_counts.get(source, 0) + 1
        origin_counts[origin] = origin_counts.get(origin, 0) + 1

    result = {
        "generated_by": "ingest.py",
        "vectorstore_dir": _relative(vectorstore_dir, base_dir),
        "embedding_model": EMBEDDING_MODEL,
        "faiss_index_total_vectors": int(store.index.ntotal),
        "faiss_dimension": int(store.index.d),
        "docstore_documents": len(stored_docs),
        "expected_chunks": len(chunks),
        "counts_match": counts_match,
        "document_metadata_fields": DOCUMENT_METADATA_FIELDS,
        "required_metadata_fields": REQUIRED_METADATA_FIELDS,
        "missing_metadata": missing_metadata,
        "all_documents_have_required_metadata": not missing_metadata,
        "chunk_ids_match": stored_chunk_ids == expected_chunk_ids,
        "content_matches": all(
            mismatch.get("field") != "content" for mismatch in mismatches
        ),
        "metadata_matches": not mismatches,
        "metadata_mismatches": mismatches[:25],
        "chunks_by_source": dict(sorted(source_counts.items())),
        "chunks_by_data_origin": dict(sorted(origin_counts.items())),
        "sample_retrieval": {"query": SAMPLE_QUERY, "top_3": sample_results},
    }
    result["verified"] = bool(
        counts_match
        and not missing_metadata
        and result["chunk_ids_match"]
        and result["content_matches"]
        and result["metadata_matches"]
    )
    return result


def build_index(base_dir: Path = BASE_DIR) -> dict:
    """Run the full V0.4 cleaning + embedding + FAISS build pipeline."""
    base_dir = Path(base_dir)
    vectorstore_dir = base_dir / "vectorstore"
    reports_dir = base_dir / "reports"

    # Steps 1-4: load, clean, chunk, persist CSV + SQLite metadata.
    pipeline = data_cleaning.run_pipeline(base_dir=base_dir, write_outputs=True)
    chunks = pipeline["chunks"]
    print(f"Number of chunks created: {len(chunks)}")

    # Step 5: attach metadata to every chunk as a LangChain Document.
    documents = chunks_to_documents(chunks)

    # Step 6: embed with the existing Hugging Face model and build FAISS.
    embeddings = build_embeddings()
    vectorstore = FAISS.from_documents(documents, embeddings)

    # Step 7: persist the vector database (replacing the old PDF-only index).
    vectorstore_dir.mkdir(parents=True, exist_ok=True)
    vectorstore.save_local(str(vectorstore_dir))

    chunks_by_source: dict[str, int] = {}
    for chunk in chunks:
        chunks_by_source[chunk["source"]] = chunks_by_source.get(chunk["source"], 0) + 1
    manifest = {
        "schema_version": "0.4",
        "embedding_model": EMBEDDING_MODEL,
        "chunking": pipeline["summary"]["chunking"],
        "total_chunks": len(chunks),
        "chunks_by_source": dict(sorted(chunks_by_source.items())),
        "doc_ids": sorted({chunk["doc_id"] for chunk in chunks}),
        "chunk_ids": [chunk["chunk_id"] for chunk in chunks],
        "document_metadata_fields": DOCUMENT_METADATA_FIELDS,
        "metadata_storage": "FAISS Document.metadata (pickled docstore via save_local)",
        "sqlite_database": "data/processed/rag_metadata.sqlite",
        "csv_documents": "data/processed/rag_documents.csv",
    }
    (vectorstore_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )

    # Step 8: reload the persisted index and verify every metadata field.
    verification = verify_persisted_vectorstore(base_dir, embeddings, chunks)
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "faiss_metadata_verification.json").write_text(
        json.dumps(verification, indent=2) + "\n", encoding="utf-8"
    )
    if not verification["verified"]:
        raise RuntimeError(f"FAISS metadata verification failed: {verification}")

    sqlite_count = metadata_store.count_rows(base_dir / "data" / "processed" / "rag_metadata.sqlite")
    if sqlite_count != len(chunks):
        raise RuntimeError(
            f"SQLite metadata count ({sqlite_count}) does not match FAISS chunks ({len(chunks)})"
        )
    print(f"FAISS vectors: {verification['faiss_index_total_vectors']}")
    print(f"SQLite records: {sqlite_count}")
    print(f"FAISS metadata verified: {verification['verified']}")
    return {"pipeline": pipeline, "manifest": manifest, "verification": verification}


def main() -> int:
    build_index(BASE_DIR)
    print("Vector database created successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
