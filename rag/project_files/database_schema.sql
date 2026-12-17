-- FactoryPulse V0.4 metadata schema (SQLite)
-- One row per RAG chunk. Every chunk keeps the metadata of its source document
-- so FAISS retrieval results can be traced back to the originating record.

CREATE TABLE IF NOT EXISTS rag_metadata (
    doc_id      TEXT NOT NULL,
    chunk_id    TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    date        TEXT NOT NULL,
    category    TEXT NOT NULL,
    machine_id  TEXT NOT NULL,
    content     TEXT NOT NULL,
    data_origin TEXT NOT NULL CHECK (data_origin IN ('original_pdf', 'synthetic_demo')),
    page        INTEGER,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    CHECK (length(trim(doc_id)) > 0),
    CHECK (length(trim(chunk_id)) > 0),
    CHECK (length(trim(source)) > 0),
    CHECK (length(trim(category)) > 0),
    CHECK (length(trim(machine_id)) > 0),
    CHECK (length(trim(content)) > 0),
    CHECK (date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);

-- Indexes for metadata-aware lookups and filtering.
CREATE INDEX IF NOT EXISTS idx_rag_metadata_source ON rag_metadata(source);
CREATE INDEX IF NOT EXISTS idx_rag_metadata_category ON rag_metadata(category);
CREATE INDEX IF NOT EXISTS idx_rag_metadata_machine_id ON rag_metadata(machine_id);
CREATE INDEX IF NOT EXISTS idx_rag_metadata_doc_id ON rag_metadata(doc_id);
CREATE INDEX IF NOT EXISTS idx_rag_metadata_data_origin ON rag_metadata(data_origin);
