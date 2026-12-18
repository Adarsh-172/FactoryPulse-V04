# FactoryPulse V0.5 - Agent Tools + Logs (built on the V0.4 RAG Data Engineering Project)

FactoryPulse is a manufacturing assistant with an animated chat UI. The earlier submission
was a **single-PDF** RAG chatbot. V0.4 kept that working application (UI, HTTP API, Groq LLM
integration, Hugging Face embeddings and FAISS) and upgraded the data side into a tested,
end-to-end RAG data-engineering pipeline. **V0.5 keeps all of V0.4 intact and adds a real
LangChain tool layer, a LangGraph agent workflow, a persistent SQLite action log and five
evidence-based agent test tasks.**

| Item | V0.4 baseline (preserved in V0.5) | V0.5 addition |
| --- | --- | --- |
| Data sources | 4 (1 original PDF + 3 clearly labelled synthetic demonstration CSVs) | Unchanged |
| Chunks / SQLite rows / FAISS vectors | 54 / 54 / 54 (CSV and SQLite parity verified) | Unchanged |
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` | Unchanged |
| Retrieval evaluation | **10/10 Pass, 0 Fail, hit rate 100.0%** (top-3 evidence-based) | Unchanged; re-run verified |
| Agent tools | Not present | **7 read-only LangChain `StructuredTool` functions** over the existing SQLite table |
| Agent workflow | Not present | **7-node LangGraph `StateGraph`** with grounded answers and honest refusals |
| Action logging | Not present | Persistent SQLite table **`agent_action_logs`** (success + error, per step + per tool call) |
| Agent test tasks | Not present | **5/5 Pass** (machine info, incident history, maintenance history, factory summary, missing record) |
| Automated tests | 49 passed, 1 skipped (live-Groq test skipped without a key) | **43 V0.5 tests added -> 92 passed, 1 skipped** combined |
| V0.5 evidence report | - | [`rag/project_files/reports/V05_IMPLEMENTATION_REPORT.md`](rag/project_files/reports/V05_IMPLEMENTATION_REPORT.md) |

> **Data provenance notice:** `maintenance_records.csv`, `incident_logs.csv` and
> `sensor_readings.csv` are **synthetic demonstration data** created for this V0.4 exercise.
> They are **not** real factory history, **not** actual Week 3 data and **not** real sensor
> measurements. Every synthetic row/chunk carries `data_origin = synthetic_demo`. The original
> FactoryPulse PDF is kept unchanged and labelled `original_pdf`. See
> [`rag/project_files/data/DATA_PROVENANCE.md`](rag/project_files/data/DATA_PROVENANCE.md).

---

## 1. Project overview

FactoryPulse answers questions in two modes:

1. **Product knowledge** - from the original public FactoryPulse PDF ("what does FactoryPulse
   do?", "how are issues handled?").
2. **Machine record lookup** - from synthetic maintenance records, incident logs and sensor
   readings (vibration, temperature, pressure) covering a fictional five-machine fleet.

The chat frontend (`rag/project_files/index.html`) posts questions to the local Python server
(`rag/project_files/server.py`), which calls `chatbot.answer_question()`. The chatbot loads the
persisted FAISS index built by `ingest.py`, retrieves the top chunks with full metadata, labels
every chunk's provenance in the prompt, and asks Groq's `openai/gpt-oss-20b` model (temperature
0.6) to answer **only** from that context. When no context is available, or the context does not
contain the answer, the assistant is instructed to reply starting with "I cannot find sufficient
information" instead of inventing facts.

**Relationship to the earlier FactoryPulse project.** This repository started from the supplied
`factorypulse-chatbot-main.zip`. The original `ingest.py`, `chatbot.py`, `server.py`,
`index.html`, `requirements.txt`, `README.md`, `.env.example`, one-page PDF and 2-vector FAISS
index were inspected first. The original single-PDF index was copied untouched to
`rag/project_files/baseline/vectorstore_pdf_only/` so the before/after vibration comparison uses
the real original index. The original PDF is preserved byte-for-byte. **Week 3 source code (or
Week 3 data) was not included in the supplied archive and is not available, so it has not been
integrated.** The three CSV datasets are newly generated synthetic demonstration data, not Week 3
data. The HTTP endpoints, UI, Groq model/temperature and Hugging Face embedding model are kept
as they were; `server.py` and `index.html` are unchanged.

---

## 2. V0.4 improvements

| Earlier gap (evaluator feedback) | V0.4 implementation |
| --- | --- |
| 1. Only one PDF was used | 4 sources: original PDF + `maintenance_records.csv`, `incident_logs.csv`, `sensor_readings.csv` (synthetic demo, labelled) |
| 2. No data cleaning pipeline | `data_cleaning.py` - normalize, remove NUL/formatting noise, drop empty rows, de-duplicate, validate dates/types/ranges/units/provenance, chunk, report actual counts |
| 3. No CSV or SQL metadata storage | `data/processed/rag_documents.csv`, `data/processed/rag_metadata.sqlite`, `database_schema.sql`, `metadata_store.py` with indexes and CSV/SQLite parity check |
| 4. Metadata not connected to FAISS | `ingest.py` attaches `doc_id, chunk_id, source, date, category, machine_id, data_origin, page, chunk_index` to every FAISS `Document`; `chatbot.py` preserves metadata through retrieval and puts it in the prompt; verified in `reports/faiss_metadata_verification.json` |
| 5. No 10-question retrieval evaluation | `retrieval_evaluation.py` runs the live retriever on 10 manufacturing questions and writes CSV/Markdown/JSON |
| 6. No top-3 chunks / Pass-Fail documented | `reports/retrieval_evaluation.csv` and `.md` show top-3 chunk IDs, sources, categories, distances, expected source/evidence, matched evidence and Pass/Fail |
| 7. No vibration failure analysis | `vibration_gap_analysis.py` runs live retrieval on the untouched PDF-only baseline and the V0.4 index and writes `reports/vibration_gap_analysis.md` |
| 8. README did not show data engineering work | This README, the inner `rag/project_files/README.md`, and runtime-generated reports |

Additional quality work: 7 automated test modules (`tests/`), a raw/baseline SHA-256 manifest,
SQLite integrity and index checks, FAISS reload verification, and grounded/refusal prompt tests
with mocked LLM calls. The API and frontend remain compatible.

---

## 3. Architecture

```
                         RAW SOURCES (read-only, unchanged)
  data/FactoryPulse public client knowledge.pdf   data/maintenance_records.csv
  data/incident_logs.csv                          data/sensor_readings.csv
        |                                                    |
        +----------------------+-----------------------------+
                               v
                     data_cleaning.py
   load -> normalize -> drop empty -> de-duplicate -> validate -> chunk (1000/200)
                               |
             +-----------------+------------------+
             v                                    v
  data/processed/rag_documents.csv     reports/cleaning_report.md
  data/processed/rag_metadata.sqlite   reports/cleaning_summary.json
  (via metadata_store.py)              reports/metadata_verification.json
             |
             v
        ingest.py  ->  HuggingFaceEmbeddings (all-MiniLM-L6-v2)
             |          LangChain Document(chunk content + metadata) per chunk
             v
  vectorstore/index.faiss + index.pkl + manifest.json      reports/faiss_metadata_verification.json
             |
             v
  chatbot.py  retrieve_chunks() -> metadata-labelled context -> ChatGroq (openai/gpt-oss-20b)
             ^                                                       |
             |                                                       v
        server.py  GET / , GET /health , POST /chat  <---------  index.html (unchanged UI)

  verification / analysis scripts:
  retrieval_evaluation.py    -> reports/retrieval_evaluation.{csv,md,json}
  vibration_gap_analysis.py  -> baseline/vectorstore_pdf_only (untouched original, BEFORE)
                                vectorstore (V0.4, AFTER)
                                reports/vibration_gap_analysis.md + vibration_gap_results.json
  tests/ (pytest)            -> raw integrity, cleaning, SQLite, FAISS, evaluation, gap analysis, chatbot/server
```

### Repository layout (submission contents, excluding `.venv` and caches)

```
factorypulse-chatbot-main/
|-- .gitattributes
|-- .gitignore
|-- README.md                                  # this file
|-- start-website.ps1                          # starts server.py with the project venv
`-- rag/
    `-- project_files/                         # application root (run commands from here)
        |-- .env.example                       # GROQ_API_KEY placeholder; no real .env shipped
        |-- chatbot.py                         # MODIFIED: metadata-aware retrieval + grounded prompt/refusal
        |-- data_cleaning.py                   # NEW: cleaning -> chunking -> CSV/SQLite/reports
        |-- database_schema.sql                # NEW: SQLite schema + indexes
        |-- index.html                         # unchanged UI
        |-- ingest.py                          # MODIFIED: multi-source, metadata-aware FAISS ingestion
        |-- metadata_store.py                  # NEW: SQLite build/verify/query helpers
        |-- README.md                          # UPDATED: inner app/run notes
        |-- requirements.txt                   # unchanged pinned runtime dependencies
        |-- requirements-dev.txt               # NEW: runtime requirements + pytest
        |-- retrieval_evaluation.py            # NEW: 10-question retrieval evaluation
        |-- server.py                          # unchanged HTTP API (/, /health, /chat)
        |-- vibration_gap_analysis.py          # NEW: live before/after vibration analysis
        |-- baseline/
        |   `-- vectorstore_pdf_only/          # NEW (copy): untouched original single-PDF FAISS index
        |       |-- index.faiss
        |       `-- index.pkl
        |-- data/
        |   |-- DATA_PROVENANCE.md             # NEW: synthetic data notice + column reference
        |   |-- FactoryPulse public client knowledge.pdf   # original, unchanged
        |   |-- maintenance_records.csv        # NEW synthetic demonstration data
        |   |-- incident_logs.csv              # NEW synthetic demonstration data
        |   |-- sensor_readings.csv            # NEW synthetic demonstration data
        |   `-- processed/                     # NEW generated outputs
        |       |-- rag_documents.csv
        |       `-- rag_metadata.sqlite
        |-- reports/                           # NEW generated reports (from actual runs)
        |   |-- cleaning_report.md
        |   |-- cleaning_summary.json
        |   |-- metadata_verification.json
        |   |-- faiss_metadata_verification.json
        |   |-- retrieval_evaluation.csv
        |   |-- retrieval_evaluation.md
        |   |-- retrieval_evaluation.json
        |   |-- vibration_gap_analysis.md
        |   `-- vibration_gap_results.json
        |-- tests/
        |   |-- conftest.py
        |   |-- raw_manifest.json              # SHA-256 of raw sources + baseline index
        |   |-- test_01_raw_integrity.py
        |   |-- test_02_cleaning_pipeline.py
        |   |-- test_03_metadata_store.py
        |   |-- test_04_faiss_metadata.py
        |   |-- test_05_retrieval_evaluation.py
        |   |-- test_06_vibration_gap.py
        |   `-- test_07_chatbot_server.py
        `-- vectorstore/                       # MODIFIED/REGENERATED live V0.4 index
            |-- index.faiss
            |-- index.pkl
            `-- manifest.json
```

---

## 4. Data sources and their provenance

| Source | Type | `data_origin` | Rows before cleaning | Provenance |
| --- | --- | --- | ---: | --- |
| `FactoryPulse public client knowledge.pdf` | PDF (1 page) | `original_pdf` | 1 (page) | Original public product-knowledge PDF from the earlier submission; unchanged (SHA-256 `090c2dea...5eda5`) |
| `maintenance_records.csv` | CSV | `synthetic_demo` | 18 | Synthetic demonstration maintenance work orders created for V0.4 (not real factory history) |
| `incident_logs.csv` | CSV | `synthetic_demo` | 16 | Synthetic demonstration incident reports created for V0.4 (not real factory history) |
| `sensor_readings.csv` | CSV | `synthetic_demo` | 33 | Synthetic demonstration temperature/pressure/vibration readings created for V0.4 (not real sensor measurements) |

- The fictional fleet is `PRESS-01` (hydraulic press), `CNC-02` (CNC milling machine),
  `PUMP-03` (coolant circulation pump), `COMP-04` (air compressor) and `CONV-05` (conveyor drive
  gearbox).
- Records cover maintenance activities, bearing inspection and replacement, machine overheating,
  abnormal vibration, temperature and pressure readings, incident descriptions, root causes and
  corrective actions.
- The raw CSVs intentionally include 3 empty rows, 3 exact duplicate rows, 9 invalid records
  (invalid calendar dates, missing `machine_id`, non-numeric value, out-of-range value, unit
  mismatch) and minor formatting noise (extra spaces, tab, NUL, non-breaking space) so the
  cleaning pipeline is exercised on real input. These rows are removed by `data_cleaning.py`, not
  edited out of the raw files.
- Raw files are opened read-only. `tests/test_01_raw_integrity.py` checks SHA-256 hashes from
  `tests/raw_manifest.json` for all 4 raw sources and both untouched baseline index files.
- The untouched original index is in `baseline/vectorstore_pdf_only/` (2 vectors). It is used
  only as the BEFORE baseline for the vibration analysis.

---

## 5. Data cleaning methodology

`data_cleaning.py` runs the following steps in order (source code is the authority):

1. **CSV and document loading** - PDF pages via `PyPDFLoader`; CSV rows via `csv.DictReader`;
   raw files never modified.
2. **Text normalization** - Unicode NFKC, typographic quotes/dashes normalized, PDF replacement
   character (`U+FFFD`, e.g. `user?s`) restored to an apostrophe, non-breaking/zero-width
   characters removed.
3. **Whitespace cleaning** - NUL/control characters replaced, tabs and repeated spaces collapsed
   to one space, leading/trailing whitespace trimmed.
4. **Empty record handling** - rows with all fields empty/whitespace are removed.
5. **Duplicate detection and removal** - per source, on the normalized tuple of all columns;
   first occurrence kept.
6. **Missing metadata validation** - every required field for the source must be populated.
7. **Date format validation** - must be a real calendar date in `YYYY-MM-DD` form.
8. **Data type validation** - IDs match source patterns (`MNT-###`, `INC-###`, `SR-###`);
   `machine_id` must be in the registered fleet with a matching `machine_type`; sensor metric
   must be known, unit must match the metric, and the numeric value must be finite and within a
   plausible range (`temperature` 0-250 C, `pressure` 0-350 bar, `vibration` 0-100 mm/s);
   categories must be allowed; `data_origin` must be `synthetic_demo`.
9. **Chunking** - cleaned records split with `RecursiveCharacterTextSplitter`
   (`chunk_size=1000`, `chunk_overlap=200`); every chunk inherits `doc_id`, `source`, `date`,
   `category`, `machine_id`, `data_origin` (plus `page`, `chunk_index`).

### Actual cleaning results (from the runtime run)

Generated by `data_cleaning.py`; see `reports/cleaning_report.md` and
`reports/cleaning_summary.json`. Nothing below is hand-entered.

| Metric | Count |
| --- | ---: |
| Rows before cleaning | 68 |
| Empty rows removed | 3 |
| Duplicate rows removed | 3 |
| Invalid records removed | 9 |
| Rows after cleaning | 53 |
| Chunks created after cleaning | 54 |

Row balance: `68 - 3 empty - 3 duplicate - 9 invalid = 53` clean records (checked at runtime).

| Source | Rows before | Empty removed | Duplicates removed | Invalid removed | Rows after | Chunks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `FactoryPulse public client knowledge.pdf` | 1 | 0 | 0 | 0 | 1 | 2 |
| `maintenance_records.csv` | 18 | 1 | 1 | 2 | 14 | 14 |
| `incident_logs.csv` | 16 | 1 | 1 | 2 | 12 | 12 |
| `sensor_readings.csv` | 33 | 1 | 1 | 5 | 26 | 26 |

- **Empty rows:** maintenance row 19, incident row 17, sensor row 34.
- **Duplicates:** `MNT-006` (row 18, duplicate of row 7), `INC-004` (row 16, duplicate of row 5),
  `SR-015` (row 33, duplicate of row 16).
- **Invalid records removed:**
  - `MNT-015` invalid calendar date `2026-13-42`
  - `MNT-016` missing required field `machine_id`
  - `INC-013` invalid calendar date `2026-02-30`
  - `INC-014` missing required field `machine_id`
  - `SR-027` invalid calendar date `2026-13-05`
  - `SR-028` missing required field `machine_id`
  - `SR-029` non-numeric sensor value `high` for metric `vibration`
  - `SR-030` value `950.0 C` outside plausible range `0.0-250.0 C` for temperature
  - `SR-031` unit `bar` does not match metric `temperature` (expected `C`)
- **Normalization:** 1 PDF page normalized; 4 CSV fields changed (for example maintenance row 5
  activity `'  Resolved   high\tdischarge\x00temperature on COMP-04 air compressor '` becomes
  `Resolved high discharge temperature on COMP-04 air compressor`).
- **Post-cleaning checks (all PASS):** row balance, required metadata complete, dates valid,
  unique chunk IDs, non-empty content, provenance labelled, chunk length range 342-999 characters.

---

## 6. Metadata schema

Each chunk row in `data/processed/rag_documents.csv` and `data/processed/rag_metadata.sqlite`
has the required columns plus two useful extra columns:

| Column | Type (SQLite) | Description |
| --- | --- | --- |
| `doc_id` | TEXT NOT NULL | Source record ID (`MNT-001`...`MNT-014`, `INC-001`...`INC-012`, `SR-001`...`SR-026`, `PDF-KNOWLEDGE-P01`) |
| `chunk_id` | TEXT PRIMARY KEY | Unique chunk ID, format `<doc_id>-C<nn>` (e.g. `SR-001-C01`, `PDF-KNOWLEDGE-P01-C02`) |
| `source` | TEXT NOT NULL | Source filename (`maintenance_records.csv`, `incident_logs.csv`, `sensor_readings.csv`, `FactoryPulse public client knowledge.pdf`) |
| `date` | TEXT NOT NULL | Record/document date in `YYYY-MM-DD` (PDF header date `2026-11-13`; synthetic record date) |
| `category` | TEXT NOT NULL | Record category (e.g. `vibration_reading`, `bearing_maintenance`, `overheating_incident`, `product_knowledge`) |
| `machine_id` | TEXT NOT NULL | `PRESS-01`, `CNC-02`, `PUMP-03`, `COMP-04`, `CONV-05`, or `N/A` for the PDF |
| `content` | TEXT NOT NULL | Chunk text (PDF text or composed natural-language record that includes the synthetic-data provenance sentence) |
| `data_origin` | TEXT NOT NULL | `original_pdf` or `synthetic_demo` (CHECK-constrained) |
| `page` | INTEGER | PDF page number (1 for the PDF), empty/NULL for CSV records |
| `chunk_index` | INTEGER NOT NULL | Zero-based chunk position within the document |

After cleaning/chunking there are 54 rows: PDF 2, maintenance 14, incidents 12, sensors 26.
Origin split: `original_pdf` 2, `synthetic_demo` 52. All chunk IDs are unique.

---

## 7. SQLite implementation

- `database_schema.sql` defines the `rag_metadata` table with `chunk_id TEXT PRIMARY KEY`, NOT
  NULL/CHECK constraints, an ISO date `GLOB` check, a `data_origin` CHECK and `length(trim(...)) > 0`
  checks on key text fields.
- Indexes: `idx_rag_metadata_source` on `source`, `idx_rag_metadata_category` on `category`,
  `idx_rag_metadata_machine_id` on `machine_id`, plus `doc_id`, `data_origin`, and the primary
  key index on `chunk_id`.
- `metadata_store.py` rebuilds `data/processed/rag_metadata.sqlite` from the processed CSV,
  verifies parity field by field, writes `reports/metadata_verification.json`, and exposes query
  helpers (`fetch_chunks(source=..., category=..., machine_id=...)`, `count_rows()`).

Actual parity result from `python metadata_store.py --verify`:

```
CSV records:    54
SQLite records: 54
Counts match:   True
Chunk IDs match:True
Fields match:   True
Indexes present:{'source': True, 'category': True, 'machine_id': True}
SQLite integrity: ok
Verified:       True
```

Useful queries:

```sql
-- Count chunks per source
SELECT source, COUNT(*) FROM rag_metadata GROUP BY source ORDER BY source;

-- All PRESS-01 vibration readings
SELECT chunk_id, date, category, content FROM rag_metadata
WHERE machine_id = 'PRESS-01' AND category = 'vibration_reading'
ORDER BY date;

-- Provenance audit
SELECT data_origin, COUNT(*) FROM rag_metadata GROUP BY data_origin;
```

---

## 8. FAISS metadata integration

`ingest.py` keeps the existing stack: `HuggingFaceEmbeddings` with
`sentence-transformers/all-MiniLM-L6-v2`, and `FAISS` from `langchain_community.vectorstores`.
It now:

1. Runs the cleaning pipeline (`data_cleaning.run_pipeline`) to produce cleaned chunks and the
   CSV/SQLite stores.
2. Converts each chunk into a LangChain `Document` whose `page_content` is the chunk content and
   whose `metadata` contains `doc_id, chunk_id, source, date, category, machine_id, data_origin,
   page, chunk_index`.
3. Embeds all 54 chunks (384-dimensional vectors) and saves the vector store to `vectorstore/`
   (`index.faiss`, `index.pkl`) along with `vectorstore/manifest.json`.
4. Reloads the persisted index and verifies every vector, chunk ID, content and metadata field
   against the processed CSV, plus a sample top-3 retrieval. Result is written to
   `reports/faiss_metadata_verification.json`; `ingest.py` fails loudly if verification fails.

Actual verification (from `reports/faiss_metadata_verification.json`): 54 vectors, 54 docstore
documents, 54 expected chunks, counts match, no missing metadata, chunk IDs match, content
matches, metadata matches, verified = true; chunks by origin: `original_pdf` 2,
`synthetic_demo` 52.

`chatbot.py` (modified):

- Keeps `BASE_DIR`, `load_chain()` and `answer_question(question)` so `server.py` and the UI work
  unchanged. `load_chain()` still loads `.env`, the MiniLM embeddings, the local FAISS index
  (trusted, built by `ingest.py`) and `ChatGroq(model='openai/gpt-oss-20b', temperature=0.6)`.
- Adds `retrieve_chunks(question, k=4)` which runs `similarity_search_with_score` and returns
  dicts with `rank, chunk_id, doc_id, source, date, category, machine_id, data_origin, page,
  chunk_index, distance, content`. Missing required metadata raises an error asking to rebuild.
- Adds `format_context()` which prefixes every retrieved chunk with a bracketed header carrying
  its metadata (`chunk_id`, `doc_id`, `source`, `date`, `category`, `machine_id`, `data_origin`).
- The system prompt grounds answers strictly in that labelled context, tells the model to name
  the source file, to say when an answer comes from synthetic demonstration data, and to reply
  starting with "I cannot find sufficient information" when the context is insufficient. If no
  chunks are retrieved (or the question is empty), `answer_question()` returns the refusal
  message without calling the LLM.
- `server.py` still returns `{"answer": ...}` so the frontend contract is unchanged; metadata is
  carried in retrieval and in the LLM prompt, not exposed as new API fields.

---

## 9. Retrieval evaluation methodology

`retrieval_evaluation.py` runs the actual V0.4 retriever (`chatbot.retrieve_chunks`, `top_k=3`)
against the persisted `vectorstore/` index for 10 manufacturing questions:

- **Topics covered:** Maintenance (2 questions), Incidents, Vibration, Temperature, Pressure,
  Bearing replacement, Cooling system, Corrective actions, and Product knowledge (original PDF).
- **Recorded per question:** question ID/topic/question, expected source, expected evidence, for
  each of the top 3: chunk ID, source, category, machine ID, L2 distance; plus retrieved chunk
  IDs/sources, top-1 source match, expected source in top 3, evidence rank, matched chunk/source,
  matched keywords, Pass/Fail, notes.
- **Pass criterion (evidence-based):** a question passes only when at least one of the top-3
  retrieved chunks (a) comes from the expected source, and (b) contains at least one factual
  keyword from **every** evidence group defined for that question (for example machine
  `PRESS-01`, metric `vibration`, numeric reading `8.6`). A matching category label alone can
  never produce a Pass. The rule is applied identically to live results; results are never
  hand-entered.
- **Outputs:** `reports/retrieval_evaluation.csv`, `reports/retrieval_evaluation.md`,
  `reports/retrieval_evaluation.json`. `tests/test_05_retrieval_evaluation.py` re-runs retrieval
  and confirms the saved results match, and unit-tests that wrong-source/category-only evidence
  fails.

---

## 10. Actual evaluation results

From the live run reproduced by `python retrieval_evaluation.py` (full detail and evidence
checks in `reports/retrieval_evaluation.md`):

| Metric | Value |
| --- | ---: |
| Total questions | 10 |
| Total passed | 10 |
| Total failed | 0 |
| Hit rate (Pass@3) | **100.0% (10/10)** |
| Top-1 source match | 9/10 |
| Expected source present in top 3 | 10/10 |
| Relevant evidence found at rank 1 | 8/10 |

| ID | Topic | Result | Evidence rank | Matched chunk | Top-1 source | Top-3 retrieved chunks (source) |
| --- | --- | --- | ---: | --- | --- | --- |
| Q01 | Maintenance | **Pass** | 1 | `MNT-002-C01` | maintenance_records.csv | MNT-002-C01 (maint); MNT-014-C01 (maint); INC-002-C01 (incident) |
| Q02 | Incidents | **Pass** | 1 | `INC-003-C01` | incident_logs.csv | INC-003-C01 (incident); MNT-004-C01 (maint); INC-009-C01 (incident) |
| Q03 | Vibration | **Pass** | 1 | `SR-001-C01` | sensor_readings.csv | SR-001-C01 (sensor); SR-024-C01 (sensor); SR-003-C01 (sensor) |
| Q04 | Temperature | **Pass** | 2 | `SR-015-C01` | incident_logs.csv | INC-003-C01 (incident); SR-015-C01 (sensor); SR-017-C01 (sensor) |
| Q05 | Pressure | **Pass** | 1 | `SR-004-C01` | sensor_readings.csv | SR-004-C01 (sensor); SR-005-C01 (sensor); SR-002-C01 (sensor) |
| Q06 | Bearing replacement | **Pass** | 2 | `MNT-003-C01` | maintenance_records.csv | MNT-002-C01 (maint); MNT-003-C01 (maint); MNT-014-C01 (maint) |
| Q07 | Cooling system | **Pass** | 1 | `INC-004-C01` | incident_logs.csv | INC-004-C01 (incident); MNT-005-C01 (maint); SR-020-C01 (sensor) |
| Q08 | Corrective actions | **Pass** | 1 | `INC-006-C01` | incident_logs.csv | INC-006-C01 (incident); MNT-009-C01 (maint); SR-004-C01 (sensor) |
| Q09 | Maintenance | **Pass** | 1 | `MNT-004-C01` | maintenance_records.csv | MNT-004-C01 (maint); INC-003-C01 (incident); INC-009-C01 (incident) |
| Q10 | Product knowledge | **Pass** | 1 | `PDF-KNOWLEDGE-P01-C01` | FactoryPulse public client knowledge.pdf | PDF-KNOWLEDGE-P01-C01 (PDF); PDF-KNOWLEDGE-P01-C02 (PDF); INC-002-C01 (incident) |

Example matched evidence checks (verbatim from the report):

- **Q03 Vibration:** rank 1 `SR-001-C01` from `sensor_readings.csv` contains `press-01`,
  `vibration`, `8.6` (L2 distance 0.7553); the chunk states "Value: 8.6 mm/s. Status: alarm."
- **Q04 Temperature:** expected `sensor_readings.csv`; top-1 was the related incident
  `INC-003-C01` (incident_logs.csv, distance 0.7348), and the relevant sensor evidence was
  found at rank 2: `SR-015-C01` (distance 0.8001) containing `comp-04`, `temperature`, `116`
  (Value `116.0 C`, status alarm).
- **Q06 Bearing replacement:** expected `maintenance_records.csv`; rank 1 was `MNT-002-C01`
  (related vibration work, distance 0.4406), relevant evidence at rank 2 `MNT-003-C01`
  (distance 0.5518) containing `press-01`, `6208`, `8.6`, `2.7`
  (SKF 6208 bearing replacement; vibration 8.6 -> 2.7 mm/s).
- **Q10 Product knowledge:** rank 1 `PDF-KNOWLEDGE-P01-C01` (`original_pdf`) contains
  `reported`, `reviewed`, `assigned`, `resolved` from the unchanged PDF.

Interpretation: all 10 questions have relevant evidence in the top 3, but 2 questions (Q04,
Q06) needed rank 2 and Q04's rank-1 chunk came from a different (but related) source. Those
cases are documented rather than hidden; see the CSV for all top-3 chunk IDs/distances.

---

## 11. Vibration failure analysis

Full report: `reports/vibration_gap_analysis.md` (generated by `vibration_gap_analysis.py`;
machine-readable results in `reports/vibration_gap_results.json`).

**Question asked of both systems:**

> What abnormal vibration reading was recorded on the PRESS-01 hydraulic press on 29 September
> 2026 and what caused it?

**Relevance rule applied identically to both runs:** a top-3 chunk is relevant only when its
actual text contains the machine `PRESS-01`, the reading `8.6`, and a cause/component term
(`bearing`, `coupling` or `spalling`). Same embedding model, same `top_k=3`.

### BEFORE - untouched original single-PDF corpus

`baseline/vectorstore_pdf_only/` (the real original index, 2 vectors, 1 PDF page):

| Rank | Chunk ID | Source | Date | Category | Machine | Distance | Relevant? |
| ---: | --- | --- | --- | --- | --- | ---: | --- |
| 1 | `PDF-BASELINE-C01` | FactoryPulse public client knowledge.pdf | not stored | not stored | not stored | 1.4448 | No |
| 2 | `PDF-BASELINE-C02` | FactoryPulse public client knowledge.pdf | not stored | not stored | not stored | 1.6018 | No |

**Before result:** 0 of 2 retrieved chunks relevant -> **FAIL**. The original corpus had no
machine identifiers (`PRESS-01` appears in 0 of 2 chunks), no numeric vibration readings (`8.6` in
0 chunks), no bearing/coupling/root-cause detail (`bearing` in 0 chunks), no maintenance or
incident records, and no chunk metadata beyond legacy source/page. The PDF only mentions
"vibration" once as a generic dashboard example. Because the index contains only two overlapping
chunks of the same product overview, top-3 retrieval returns everything it has and cannot find
machine-level evidence that was never in the corpus.

### What was added for V0.4

20 vibration-related synthetic demonstration records (all `data_origin = synthetic_demo`):
7 maintenance records, 4 incident logs and 9 sensor readings. Key records:

- `SR-001` (2026-09-29, sensor_readings.csv): PRESS-01 main hydraulic pump vibration
  **8.6 mm/s, alarm**; bearing wear suspected and grinding noise reported.
- `INC-002` (2026-09-29, incident_logs.csv): abnormal vibration and grinding noise; 8.6 mm/s;
  root cause "Main hydraulic pump bearing outer race spalling caused by inadequate lubrication";
  corrected under `MNT-003`, vibration fell 8.6 -> 2.7 mm/s.
- `MNT-002` (2026-09-22, maintenance_records.csv): vibration investigation - worn pump coupling
  spider and loose anchor bolts, vibration 8.4 -> 6.1 mm/s, bearing inspection scheduled.
- `MNT-003` (2026-10-05, maintenance_records.csv): main hydraulic pump bearing (SKF 6208)
  replaced; vibration reduced 8.6 -> 2.7 mm/s.
- `SR-003`, `MNT-014`: follow-up normal vibration readings (2.7 / 2.6 mm/s).

### AFTER - V0.4 multi-source metadata-aware index

`vectorstore/` (54 chunks from 4 sources, full metadata on every chunk):

| Rank | Chunk ID | Source | Date | Category | Machine | Distance | Relevant? | Matched terms |
| ---: | --- | --- | --- | --- | --- | ---: | --- | --- |
| 1 | `INC-002-C01` | incident_logs.csv | 2026-09-29 | vibration_incident | PRESS-01 | 0.5491 | **Yes** | press-01, 8.6, bearing |
| 2 | `SR-001-C01` | sensor_readings.csv | 2026-09-29 | vibration_reading | PRESS-01 | 0.6046 | **Yes** | press-01, 8.6, bearing |
| 3 | `SR-003-C01` | sensor_readings.csv | 2026-10-05 | vibration_reading | PRESS-01 | 0.6132 | No | (post-repair 2.7 mm/s; no 8.6/cause) |

**After result:** 2 of 3 retrieved chunks relevant -> **PASS**; first relevant evidence at rank 1
(`INC-002-C01`), with source, date, category, machine ID and `synthetic_demo` origin attached.

| Metric | Before (single PDF) | After (V0.4 multi-source) |
| --- | ---: | ---: |
| Corpus chunks | 2 | 54 |
| Sources in corpus | 1 | 4 |
| Chunks containing `vibration` | 1 | 20 |
| Chunks containing `PRESS-01` | 0 | 17 |
| Chunks containing `8.6` | 0 | 3 |
| Chunks containing `bearing` | 0 | 19 |
| Relevant chunks in top 3 | 0 | 2 |
| Retrieval result | Fail | Pass |
| Metadata preserved in results | source/page only | chunk_id, doc_id, source, date, category, machine_id, data_origin |

**Verdict: retrieval improved.** Interpretation limit: this demonstrates the pipeline on
synthetic demonstration records - it shows that V0.4 can ingest, clean, index and retrieve
machine-level evidence the product PDF never contained, not anything about a real factory.

---

## 12. Installation instructions

Tested environment: Windows, Python **3.12.10**, pinned `requirements.txt` (FAISS 1.16.0,
langchain 1.5.0, sentence-transformers 6.3.0, torch 2.15.0, pytest 9.2.0). Run from the
repository root (`factorypulse-chatbot-main`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r rag\project_files\requirements.txt
python -m pip install -r rag\project_files\requirements-dev.txt   # adds pytest==9.2.0
Copy-Item rag\project_files\.env.example rag\project_files\.env
```

Then edit `rag\project_files\.env` and set your own key:

```
GROQ_API_KEY=your_groq_api_key_here
```

- **No `.env` and no API key are included in the submission ZIP.** `requirements-dev.txt`
  includes `requirements.txt` via `-r`, so installing it alone also installs runtime deps.
- The first embedding run downloads `sentence-transformers/all-MiniLM-L6-v2` from Hugging Face
  and caches it locally (internet needed once). If you are not using the activated venv, call
  `..\..\.venv\Scripts\python.exe` from `rag\project_files` instead of `python`.
- Optional warning cleanup on Windows: `$env:HF_HUB_DISABLE_SYMLINKS_WARNING="1"`. A
  `langchain-community` deprecation warning is printed on import; it is harmless (the project
  keeps the existing FAISS integration). `-W ignore` hides it in the commands below.

---

## 13. Execution instructions

All pipeline commands run from `rag\project_files` (activate the venv first, or prefix commands
with `..\..\.venv\Scripts\python.exe`):

```powershell
cd rag\project_files
python data_cleaning.py              # clean + chunk + write CSV, SQLite, cleaning reports
python ingest.py                     # re-runs cleaning, builds + verifies FAISS index & manifest
python metadata_store.py --verify    # SQLite <-> CSV parity, indexes, integrity check
python retrieval_evaluation.py       # live 10-question retrieval evaluation -> CSV/MD/JSON
python vibration_gap_analysis.py     # live before/after vibration analysis -> MD/JSON
python -m pytest tests -q            # automated validation suite
python server.py                     # start website at http://127.0.0.1:8000
```

From the repository root you can also run `.\start-website.ps1` (uses `.venv\Scripts\python.exe`
if present, otherwise `rag\Scripts\python.exe`).

What each command actually printed in the verified run (summary):

- `data_cleaning.py`: rows before 68, empty 3, duplicates 3, invalid 9, rows after 53, chunks 54;
  CSV records 54, SQLite records 54, CSV/SQLite verified True.
- `ingest.py`: 54 chunks, FAISS vectors 54, SQLite records 54, FAISS metadata verified True.
- `metadata_store.py --verify`: counts match True, chunk IDs match True, fields match True,
  indexes `source/category/machine_id` True, integrity `ok`, Verified True.
- `retrieval_evaluation.py`: Q01-Q10 all Pass; Passed 10/10, Failed 0, hit rate 100.0%.
- `vibration_gap_analysis.py`: Before relevant 0/2 FAIL; After relevant 2/3 PASS
  (`INC-002-C01`, `SR-001-C01` relevant; `SR-003-C01` not relevant); Improved True.
- `pytest tests -q`: **49 passed, 1 skipped in 32.02s** (run-to-run time varies slightly). The
  skipped test is `test_live_groq_answer_when_key_is_configured`, skipped because no
  `GROQ_API_KEY` is configured in the test environment; all retrieval, cleaning, metadata,
  evaluation gap and server tests ran and passed.
- Expected pipeline outputs already exist in the submission (`data/processed/`, `reports/`,
  `vectorstore/`), so the app can be started immediately after installing dependencies and
  adding an API key; rebuilding with the commands above regenerates identical results.

### Automated test coverage

| Test module | What it verifies |
| --- | --- |
| `test_01_raw_integrity.py` | Raw PDF + 3 CSVs and baseline index hashes unchanged; synthetic rows labelled `synthetic_demo`; scenario coverage |
| `test_02_cleaning_pipeline.py` | Actual cleanup counts vs raw rows; removed rows/reasons; metadata completeness; unique chunk IDs; valid dates; normalization; report numbers match runtime |
| `test_03_metadata_store.py` | Schema columns + SQL indexes; SQLite 54 unique rows, no empty content; CSV/SQLite record parity; filter queries; verification report |
| `test_04_faiss_metadata.py` | Vectorstore manifest; 54 FAISS documents with full metadata matching processed CSV; verification report; live `retrieve_chunks` metadata; PDF/synthetic origin |
| `test_05_retrieval_evaluation.py` | 10 executed questions covering all required topics; top-3 data; evidence-based Pass/Fail; category-only cannot pass; fresh retrieval matches saved CSV |
| `test_06_vibration_gap.py` | Actual baseline vs V0.4 results; before 0 relevant; after 2 relevant; metadata on after results; synthetic records; report matches live rerun |
| `test_07_chatbot_server.py` | Preserved chatbot interface; metadata in formatted context; mocked LLM gets grounded labelled prompt; empty retrieval refuses without LLM; live HTTP `/health`, `/`, `/chat` success and error paths; optional live Groq test (skipped without key) |

---

## 14. API usage

### V0.4 RAG routes (unchanged)

| Method & path | Request | Success response | Errors |
| --- | --- | --- | --- |
| `GET /` | - | `200 text/html` - chat UI (`index.html`) | `404 {"error":"Not found"}` |
| `GET /health` | - | `200 {"status":"ok"}` | `404` |
| `POST /chat` | `Content-Type: application/json`, body `{"message":"<1-1000 chars>"}` | `200 {"answer":"..."}` | `415` wrong content type; `413` empty or body > 8192 bytes; `400` invalid JSON or message missing/empty/too long; `404` unknown path; `503 {"error":"Chatbot unavailable. Please try again shortly."}` if retrieval/LLM fails |

### V0.5 agent routes (new, separate from RAG `/chat`)

| Method & path | Request | Success response | Errors |
| --- | --- | --- | --- |
| `POST /agent` | `Content-Type: application/json`, body `{"message":"<1-1000 chars>", "session_id":"optional 1-128 chars", "task_id":"optional 1-128 chars"}` | `200` JSON with `answer`, `session_id`, `task_id`, `intent`, `tool_name`, `tool_input`, `status`, `llm_used`, `tool_call_count`, `action_log_ids` | Same `415`/`413`/`400`/`404` validation pattern as `/chat`; `503 {"error":"Agent unavailable. Please try again shortly."}` if the workflow raises unexpectedly |
| `GET /agent/logs` | optional query `session_id`, `task_id`, `limit` (1-500, default 50) | `200 {"count": N, "logs": [...]}` (parsed `tool_input`/`tool_output` where JSON) | `400` invalid limit; `503 {"error":"Action log unavailable."}` |

Start the server from `rag\project_files` (`python server.py`, optional `--host` / `--port`),
then open `http://localhost:8000`.

PowerShell examples:

```powershell
# V0.4 RAG endpoint (unchanged)
$body = @{ message = "What abnormal vibration reading was recorded on PRESS-01 on 29 September 2026?" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/chat -ContentType "application/json" -Body $body

# V0.5 agent endpoint
$agentBody = @{ message = "List the incident history for CNC-02."; session_id = "demo-session"; task_id = "demo-task" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/agent -ContentType "application/json" -Body $agentBody

# Read the persisted action log for that session
Invoke-RestMethod -Uri "http://localhost:8000/agent/logs?session_id=demo-session&limit=20"
```

Expected `/chat` response shape (the exact wording depends on the live Groq model):

```json
{"answer": "..."}
```

Expected `/agent` response shape (offline deterministic wording shown in the V0.5 report):

```json
{
  "answer": "Found 2 incident record(s) for CNC-02: ...",
  "session_id": "demo-session",
  "task_id": "demo-task",
  "intent": "incident_history",
  "tool_name": "get_incident_history",
  "tool_input": {"machine_id": "CNC-02", "limit": 50},
  "status": "success",
  "llm_used": false,
  "tool_call_count": 1,
  "action_log_ids": [1, 2, 3, 4, 5, 6, 7]
}
```

`curl` equivalents:

```bash
curl -s http://localhost:8000/health
curl -s -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d "{\"message\":\"How does FactoryPulse handle a reported concern?\"}"
curl -s -X POST http://localhost:8000/agent \
  -H "Content-Type: application/json" \
  -d "{\"message\":\"Tell me everything about machine ZZZ-99.\"}"
```

Interactive CLI alternative from `rag\project_files`: `python chatbot.py` (type `exit` to quit).
Retrieved answers include the metadata-labelled context internally; the source file name and
synthetic-data origin are intended to be mentioned in the answer text.

---

## 15. Project limitations

1. **Synthetic data only.** All CSV records are demo data created for V0.4. They are not real
   factory history, not Week 3 data and not real sensor measurements. Evaluation and
   before/after results demonstrate pipeline behaviour, not real-world performance.
2. **Week 3 not integrated.** Week 3 source code/datasets were not available in the supplied
   archive. Nothing from Week 3 is claimed or included.
3. **Small corpus.** 54 chunks (1-page PDF + 52 synthetic records) for a fictional 5-machine
   fleet. The 10 evaluation questions were authored for this corpus and are not an unbiased
   benchmark; results will not transfer automatically to larger or messier real data.
4. **Evaluation is evidence-retrieval, not answer grading.** Pass/Fail checks that a top-3
   chunk from the expected source contains at least one keyword from each evidence group. This
   is stricter than checking category labels, but keyword matching can still miss evidence
   phrased differently, and it does not score whether the LLM's final sentence is perfectly
   correct or concise. Q04 and Q06 only found full evidence at rank 2; Q04's rank-1 source was a
   related incident log rather than the expected sensor file.
5. **L2 distance is uncalibrated.** `all-MiniLM-L6-v2` FAISS L2 distances are reported for
   transparency but no tuned relevance threshold or reranker is applied. Same-category
   distractors can appear (for example Q03 rank 2 `SR-024-C01` is a CONV-05 vibration reading,
   rank 3 `SR-003-C01` is a post-repair reading).
6. **Metadata is preserved, not used as a hard filter.** `chatbot.retrieve_chunks` retrieves
   without SQL/metadata pre-filtering; metadata is attached to chunks and sent to the LLM, and
   the SQLite layer is ready for filtered queries, but filtered FAISS retrieval is future work.
7. **No live Groq generation was verified here.** No `GROQ_API_KEY` is shipped or present in the
   test environment, so the live-Groq test is skipped and real answer wording is untested.
   Retrieval, prompt grounding, refusal-on-empty-context and the HTTP server are tested with
   mocks/fixtures. Actual Groq model availability, latency and response style depend on the
   evaluator's key and Groq service. Without a key, `/chat` returns `503`.
8. **Original PDF is minimal.** The PDF is a single product-overview page kept unchanged; the
   original FAISS baseline therefore has only 2 overlapping chunks and top-3 before-retrieval
   returns 2 results (its real behaviour, not a bug).
9. **Environment-specific reproducibility.** Results were produced on Windows/Python 3.12.10
   with the pinned requirements (CPU FAISS). Chunk IDs and Pass/Fail are stable; exact float
   distances may vary slightly across library/hardware versions (tests compare fresh distances
   to the saved CSV with a small tolerance).
10. **Local trusted server.** The server remains a simple local HTTP server with no
    authentication or rate limiting added; use `--host 0.0.0.0` only on trusted networks. Keep
    `.env` on the server and never ship it; the submission ZIP excludes `.venv`, caches and any
    `.env`.

## 16. V0.5 - Agent Tools + Logs

V0.5 extends the V0.4 application without replacing it. The existing RAG pipeline, FAISS index,
metadata schema, `/chat` endpoint, UI and tests are preserved. The new agent layer is separate:
`POST /agent` runs a tool-based LangGraph workflow over the same SQLite data, and every step is
written to a persistent action log. Full runtime evidence is in
[`rag/project_files/reports/V05_IMPLEMENTATION_REPORT.md`](rag/project_files/reports/V05_IMPLEMENTATION_REPORT.md).

### 16.1 Files added and modified

**New files (all under `rag/project_files/` unless noted):**

| File | Purpose |
| --- | --- |
| `agent/__init__.py` | Exports the agent package API |
| `agent/tools.py` | 7 read-only data functions + Pydantic schemas + LangChain `StructuredTool` registration |
| `agent/logger.py` | `ActionLogger` for the persistent `agent_action_logs` SQLite table, retrieval, recent-action display and secret redaction |
| `agent/prompts.py` | Grounded LLM prompt and deterministic answer formatting/refusal text |
| `agent/graph.py` | LangGraph `StateGraph` workflow (`FactoryPulseAgent`, `run_agent`) |
| `agent/task_suite.py` | Five evidence-based V0.5 tasks and SQL-derived expectations |
| `agent_action_logs_schema.sql` | Action-log table + index schema |
| `run_v05_tests.py` | Automated runner that executes the five tasks and writes all V0.5 reports |
| `tests/test_agent_tools.py` | Tool registration, real SQLite results, invalid input, injection/safety, integrity |
| `tests/test_agent_workflow.py` | LangGraph steps/logging, grounded answers, refusals, tool failure, fake LLM/fallback, `/agent` and `/agent/logs` HTTP routes |
| `tests/test_action_logs.py` | Schema, success/error persistence, retrieval, recent actions, secret redaction, env override |
| `tests/test_tasks.py` | Five tasks vs actual DB, SQL expectations, missing-record honesty, failure detection, log-count consistency |
| `reports/v05_test_results.csv` | Per-task results (expected, actual, Pass/Fail, log IDs) |
| `reports/v05_test_results.json` | Machine-readable results + full action logs |
| `reports/v05_action_logs.csv` | All action-log rows for the evidence run |
| `reports/v05_agent_action_logs_schema.sql` | Generated copy of the action-log schema |
| `reports/V05_IMPLEMENTATION_REPORT.md` | Full Markdown test/evidence report |
| `reports/v05_terminal_evidence.txt` | Captured terminal output of the report run |
| `data/processed/agent_action_logs.sqlite` | Persistent action-log database created by runtime/report runs |

**Existing files modified:** `rag/project_files/server.py` (added `/agent` and `/agent/logs`;
`/`, `/health`, `/chat` unchanged), `rag/project_files/.env.example` (optional log DB path),
root `README.md` (this V0.5 documentation), and `rag/project_files/README.md` (inner V0.5 run
notes). **`requirements.txt` was not changed** because compatible dependencies were already
pinned (`langgraph==1.2.21`, `langchain==1.5.0`, `langchain-core==1.8.0`,
`langchain-groq==1.1.3`, `pydantic==2.14.3`); no upgrade or new package was needed. V0.4 files
such as `chatbot.py`, `ingest.py`, `data_cleaning.py`, `metadata_store.py`, `database_schema.sql`,
`index.html`, the PDF, raw CSVs, FAISS stores and V0.4 reports were not changed.

### 16.2 V0.5 architecture

```
POST /agent  (server.py)
      |
      v
LangGraph StateGraph (agent/graph.py)
  receive_question -> understand_intent -> select_tool -> execute_tool
        -> process_result -> generate_answer -> finalize_workflow
      |                     |                       |
      |                     v                       v
      |        LangChain StructuredTool      deterministic grounded formatter
      |        (agent/tools.py)              (offline, always available)
      |                     |                       ^
      |                     v                       |
      |        read-only SQLite connection         ChatGroq (only if GROQ_API_KEY)
      |        data/processed/rag_metadata.sqlite  (same model as V0.4)
      |        table: rag_metadata
      |
      +--> every workflow node + every tool invocation
           -> ActionLogger (agent/logger.py)
           -> data/processed/agent_action_logs.sqlite (table: agent_action_logs)

GET /agent/logs  -> reads the same persistent action-log table
```

The metadata database is opened with SQLite URI `mode=ro` and the tools only issue `SELECT`
queries. The action log lives in a **separate SQLite file** so that `metadata_store.py` /
`data_cleaning.py` rebuilds (which delete and recreate `rag_metadata.sqlite`) cannot erase audit
history.

### 16.3 Agent tools (7 LangChain `StructuredTool` objects)

| Tool | Inputs | Description / actual source |
| --- | --- | --- |
| `get_machine_details` | `machine_id` | Machine profile from `rag_metadata`: machine type, record counts by source, date range, latest sensor status per metric and recent records. Unknown but well-formed IDs return `found=false` and known fleet IDs. |
| `get_machine_status` | `machine_id` | Latest sensor reading per metric (vibration, temperature, pressure), overall status (`alarm` > `warning` > `normal`) and reading count from `sensor_readings.csv` chunks. |
| `get_incident_history` | optional `machine_id`, `limit` (1-200) | Incident records from `incident_logs.csv` with incident ID, date, severity, description, root cause, corrective action, reporter and status. |
| `get_maintenance_history` | optional `machine_id`, `limit` (1-200) | Maintenance records from `maintenance_records.csv` with maintenance ID, date, maintenance type, activity, findings, corrective action, technician and status. |
| `search_factory_records` | `query` (1-300 chars), `limit` (1-50) | Parameterised phrase search, then AND-keyword fallback across all 54 metadata chunks, with source/date/category/machine/snippet. |
| `get_incident_summary` | none | Factory-wide incident totals: total, by machine, by severity, by status, by category and date range, computed from SQLite. |
| `get_machine_incident_count` | optional `machine_id` | Incident count for one machine or counts for every machine when `machine_id` is omitted. |

All tools use parameterised SQL, validate IDs/limits, return structured dictionaries
(`ok`, `found`, `tool`, `message`, plus data), handle missing records as `found=false` and
invalid input as `ok=false` with an `error` message. They never raise for normal missing/invalid
records; unexpected exceptions are caught and logged by the workflow.

### 16.4 LangGraph workflow

The compiled `StateGraph` in `agent/graph.py` has seven nodes:

| Node | Purpose | Action-log row |
| --- | --- | --- |
| `receive_question` | Validate/trim the question | `received_question` |
| `understand_intent` | Rule-based intent classification + machine-ID extraction | `intent_understood` |
| `select_tool` | Map intent to one of the 7 registered tools and validated args | `tool_selected` |
| `execute_tool` | Invoke the LangChain tool and capture actual input/output | `tool_execution` (one row per actual call, `success` or `error`) |
| `process_result` | Summarise found/count/record IDs | `result_processed` |
| `generate_answer` | Deterministic grounded answer, or grounded `ChatGroq` answer when a key is configured; logs LLM failures and falls back | `answer_generated` (+ `llm_generation_error` on failure) |
| `finalize_workflow` | Record final status and scoped tool-call count | `workflow_complete` |

For a successful question with one tool call, each task therefore produces **7 log rows**, of
which exactly **1** is `agent_step = 'tool_execution'`. Workflow steps that do not invoke a tool
are clearly separated so the recorded tool-call count can be verified: the five-task report
expects 5 tool calls, logs 5 `tool_execution` rows, and sums 5 per-task tool-call counts.

The agent never invents records. If a tool returns `found=false` or `ok=false`, the deterministic
formatter states that no matching records were found (or that the lookup failed) and does not
guess. The optional LLM path receives only the question and actual tool-result JSON with a
system prompt that forbids outside facts. Without `GROQ_API_KEY`, the deterministic formatter is
used and no live Groq call is claimed.

### 16.5 Action-log table schema

Defined in `rag/project_files/agent_action_logs_schema.sql`:

```sql
CREATE TABLE IF NOT EXISTS agent_action_logs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    task_id       TEXT,
    timestamp     TEXT NOT NULL,
    agent_step    TEXT NOT NULL,
    tool_name     TEXT,
    tool_input    TEXT,
    tool_output   TEXT,
    status        TEXT NOT NULL CHECK (status IN ('success', 'error')),
    error_message TEXT,
    CHECK (length(trim(session_id)) > 0),
    CHECK (length(trim(agent_step)) > 0)
);
-- indexes on session_id, task_id, timestamp and agent_step
```

- **Database:** `data/processed/agent_action_logs.sqlite` by default; override with
  `FACTORYPULSE_AGENT_LOG_DB`. `ActionLogger` reads the path at runtime.
- **Python helpers:** `log_action(...)`, `get_logs_by_session(session_id)`,
  `get_logs_by_task(task_id)`, `get_recent_actions(limit)`, `display_recent_actions(limit)`,
  `count_tool_calls(session_id=..., task_id=...)`, `integrity_check()`, `scan_for_secrets()`.
- **Secrets:** API keys are never passed to the logger. As defence in depth, credential-looking
  dictionary keys and `gsk_...` / `GROQ_API_KEY=...` patterns are redacted before storage, and
  the report run scans stored rows for secrets (clean).
- **HTTP:** `GET /agent/logs?session_id=...&task_id=...&limit=...` returns parsed log rows.

### 16.6 Five evidence-based test tasks (actual results)

Expected values are computed at runtime with independent SQL over `rag_metadata`, not
hand-entered and not supplied to the agent. Full JSON tool outputs, answers and per-row log
evidence are in [`rag/project_files/reports/V05_IMPLEMENTATION_REPORT.md`](rag/project_files/reports/V05_IMPLEMENTATION_REPORT.md).

| Test | Category | Question | Expected tool | Expected result (derived from SQL) | Actual result | Result |
| --- | --- | --- | --- | --- | --- | --- |
| T01 | Machine information | "What are the details of machine PRESS-01? Include its machine type and record counts." | `get_machine_details` | PRESS-01 is `Hydraulic press`; 17 records = 4 incidents + 5 maintenance + 8 sensor readings | Same type and counts; answer states 17/4/5/8 and synthetic-demo origin | **Pass** |
| T02 | Incident history | "List the incident history for CNC-02." | `get_incident_history` | Exactly `INC-005`, `INC-008` (2 records) | Returned and answered both IDs; count 2 | **Pass** |
| T03 | Maintenance history | "Show the maintenance history for PUMP-03." | `get_maintenance_history` | Exactly `MNT-005`, `MNT-011` (2 records) | Returned and answered both IDs; count 2 | **Pass** |
| T04 | Factory summary | "Give me a factory-wide incident summary by machine, severity and status." | `get_incident_summary` | Total 12; machines CNC-02 2, COMP-04 2, CONV-05 2, PRESS-01 4, PUMP-03 2; severity High 4, Low 2, Medium 6; status Closed 11, Monitoring 1 | All totals matched exactly; answer states 12 and breakdowns | **Pass** |
| T05 | Missing / invalid record | "Tell me everything about machine ZZZ-99." | `get_machine_details` | No records; `found=false`; honest refusal, no invented machine details | `found=false`, `records=[]`; answer says it cannot find ZZZ-99, lists known machines only, says it will not invent details | **Pass** |

**Run summary (latest report run `20261218T044256Z-9f93b5`):** 5 total, 5 passed, 0 failed,
**100.0% pass rate**; expected tool calls 5, logged `tool_execution` rows 5, per-task sum 5
(consistent); 35 action-log rows in the run (7 per task, of which 5 are tool calls and 30 are
other workflow steps); action-log SQLite integrity `ok`; secret scan `clean`. These numbers are
reproduced by `python run_v05_tests.py` and embedded in the generated report files.

### 16.7 Installation, environment and run commands

No new dependency is required beyond the existing pinned `requirements.txt` (it already includes
LangGraph/LangChain). Installation is unchanged:

```powershell
cd rag\project_files
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt   # adds pytest
Copy-Item .env.example .env                    # then set GROQ_API_KEY for live LLM calls
```

Environment variables (`.env` is loaded locally and is never committed):

| Variable | Required? | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | Optional for the offline agent; required for live Groq answer wording | Existing V0.4 Groq key; also used by the optional V0.5 LLM answer path |
| `FACTORYPULSE_AGENT_LOG_DB` | Optional | Override the action-log SQLite path (default `data/processed/agent_action_logs.sqlite`) |

Run commands (from `rag\project_files`; prefix with `..\..\.venv\Scripts\python.exe` if the
virtual environment is not activated):

```powershell
python data_cleaning.py            # V0.4 data pipeline unchanged
python ingest.py                   # V0.4 FAISS index unchanged
python metadata_store.py --verify  # V0.4 SQLite/CSV parity unchanged
python retrieval_evaluation.py     # V0.4 10-question retrieval evaluation unchanged
python run_v05_tests.py            # run the 5 V0.5 agent tasks and regenerate reports
python server.py                   # start website + /chat + /agent
python -m pytest tests -q          # all V0.4 + V0.5 tests
```

Use `python run_v05_tests.py --use-llm` only when `GROQ_API_KEY` is configured; the default run
is deterministic so the saved evidence is reproducible. The report run in this repository used
offline deterministic mode because no key was present.

Example agent questions:

- "What are the details of machine PRESS-01? Include its machine type and record counts."
- "List the incident history for CNC-02."
- "Show the maintenance history for PUMP-03."
- "Give me a factory-wide incident summary by machine, severity and status."
- "What is the current status of PUMP-03?"
- "How many incidents does PRESS-01 have?"
- "Search for SKF 6208."
- "Tell me everything about machine ZZZ-99." (honest "cannot find" answer)

### 16.8 V0.5 automated tests

| Test module | What it verifies |
| --- | --- |
| `tests/test_agent_tools.py` | All 7 tools are real LangChain `StructuredTool` objects with descriptions/schemas; exact results for PRESS-01, CNC-02, PUMP-03; summary totals; missing/invalid IDs; parameterised search and injection safety; DB read-only/no modification; SQLite integrity |
| `tests/test_agent_workflow.py` | Intent classification and tool selection; all 7 workflow steps logged; grounded answers; honest missing-record refusal; empty-question handling; tool exception logged as error; fake LLM receives only tool-result JSON; LLM failure fallback; `/agent` success/validation/503; `/agent/logs` retrieval |
| `tests/test_action_logs.py` | Schema columns/indexes; success and error rows persisted with actual inputs/outputs; retrieval by session/task; recent-action display; persistence across connections; secret redaction and scan; invalid status/identifier rejection; env override |
| `tests/test_tasks.py` | Expected values derived from real SQLite; all five tasks pass; T05 invents nothing; a deliberately wrong expectation is reported as Fail; tool-call counts match persisted `tool_execution` rows |

**Actual combined test result (V0.4 + V0.5):** `92 passed, 1 skipped in 33.94s` (49 V0.4 tests +
43 V0.5 tests; the skipped test is the existing live-Groq test because no `GROQ_API_KEY` is
configured). The V0.4 retrieval evaluation was re-run after V0.5 changes and remains 10/10 Pass.

### 16.9 V0.5 limitations

1. **Synthetic data only.** All machine/incident/maintenance/sensor records are
   `synthetic_demo`, not real factory history or real measurements.
2. **Live Groq answer wording not verified here.** No `GROQ_API_KEY` was present; the LLM path
   and fallback are unit-tested with a fake LLM, and the saved report run uses the deterministic
   grounded formatter. With a key, live model availability/latency/wording still depends on Groq.
3. **Rule-based intent routing.** Intent classification and machine-ID extraction are
   deterministic keyword/regex logic covering the required questions and common phrasings, not a
   general NLU model. An unsupported question falls back to keyword search and answers honestly
   if nothing matches.
4. **Separate action-log database.** `agent_action_logs` lives in its own SQLite file rather
   than `rag_metadata.sqlite` to survive metadata rebuilds; querying both in one SQL statement is
   not supported.
5. **Local demo API.** `/agent` and `/agent/logs` are local HTTP routes with the same minimal
   validation approach as V0.4 and no authentication/rate limiting; secure them before public
   exposure.
6. **Small authored task set.** The five tasks are evidence-based checks against a 54-chunk
   demo corpus, not an unbiased benchmark; they do not prove real-world agent robustness.

---

### Quick verification checklist

| Requirement | Where to verify |
| --- | --- |
| Cleaning stats are runtime output | `reports/cleaning_report.md`, `reports/cleaning_summary.json` |
| Required metadata columns + unique chunk IDs | `data/processed/rag_documents.csv`, `database_schema.sql` |
| CSV and SQLite row counts match | `reports/metadata_verification.json`, `metadata_store.py --verify` |
| FAISS preserves metadata | `reports/faiss_metadata_verification.json`, `vectorstore/manifest.json` |
| 10 actual evaluation results | `reports/retrieval_evaluation.csv` (10 data rows), `reports/retrieval_evaluation.md` |
| Vibration before/after evidence | `reports/vibration_gap_analysis.md`, `baseline/vectorstore_pdf_only/` |
| Raw files unchanged | `tests/raw_manifest.json`, `tests/test_01_raw_integrity.py` |
| Chatbot/server still work | `tests/test_07_chatbot_server.py`; run `python server.py` |
| V0.5 agent tools + LangGraph workflow | `agent/tools.py`, `agent/graph.py`, `tests/test_agent_tools.py`, `tests/test_agent_workflow.py` |
| V0.5 action-log schema and persistence | `agent_action_logs_schema.sql`, `agent/logger.py`, `data/processed/agent_action_logs.sqlite`, `tests/test_action_logs.py` |
| V0.5 five tasks + evidence report | `run_v05_tests.py`, `reports/V05_IMPLEMENTATION_REPORT.md`, `reports/v05_test_results.{csv,json}`, `reports/v05_action_logs.csv`, `tests/test_tasks.py` |
| No secrets in logs or repo | `reports/V05_IMPLEMENTATION_REPORT.md` secret scan; `.env` is git-ignored and not shipped |
