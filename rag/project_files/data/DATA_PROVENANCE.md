# Data Provenance Notice

This folder contains one original document and three synthetic demonstration datasets.
They are deliberately kept separate and labelled, and the raw files are opened read-only
by the pipeline (the automated tests verify their SHA-256 hashes never change).

## 1. Original document (unchanged)

| File | Origin label | Description |
| --- | --- | --- |
| `FactoryPulse public client knowledge.pdf` | `original_pdf` | The single-page public FactoryPulse product-knowledge PDF shipped with the earlier FactoryPulse submission. Kept byte-for-byte unchanged (SHA-256 `090c2dea74e2d959fd1d657929b8e79f333fd62452e5170952ef9530f765eda5`). It describes FactoryPulse product features, not real machine history. |

## 2. Synthetic demonstration datasets (not real factory data)

| File | Origin label | Rows in raw file | Description |
| --- | --- | ---: | --- |
| `maintenance_records.csv` | `synthetic_demo` | 18 | Synthetic maintenance work orders for a fictional five-machine fleet. |
| `incident_logs.csv` | `synthetic_demo` | 16 | Synthetic incident reports with descriptions, root causes and corrective actions. |
| `sensor_readings.csv` | `synthetic_demo` | 33 | Synthetic temperature, pressure and vibration readings with units and status. |

**These three CSV files are synthetic demonstration data created for the FactoryPulse V0.4
data-engineering exercise.** They are:

- **not** real factory history,
- **not** actual Week 3 data (the Week 3 source code and any Week 3 datasets were not part of
  the supplied project archive and have not been integrated),
- **not** real sensor measurements,
- **not** evidence about any real machine, customer, production line or site.

Every non-empty synthetic row carries `data_origin = synthetic_demo`. After cleaning and
chunking, every RAG chunk keeps that label, and the chatbot system prompt instructs the
assistant to tell the user when an answer comes from synthetic demonstration data.

The machine fleet is fictional: `PRESS-01` (hydraulic press), `CNC-02` (CNC milling machine),
`PUMP-03` (coolant circulation pump), `COMP-04` (air compressor) and `CONV-05` (conveyor drive
gearbox). Names such as technicians/reporters are placeholders, and all dates fall in a
fictional September-November 2026 window.

### Why some rows are deliberately "dirty"

To exercise the cleaning pipeline honestly, the raw CSVs include a small number of
intentionally malformed rows and formatting artefacts:

- 1 fully empty row per CSV (3 total),
- 1 exact duplicate record per CSV (3 total: `MNT-006`, `INC-004`, `SR-015`),
- 9 invalid records: invalid calendar dates (`MNT-015`, `INC-013`, `SR-027`), missing
  `machine_id` (`MNT-016`, `INC-014`, `SR-028`), non-numeric value (`SR-029`),
  out-of-range value (`SR-030`) and unit/metric mismatch (`SR-031`),
- minor formatting noise such as leading/trailing spaces, double spaces, a tab, a NUL
  character and a non-breaking space.

`data_cleaning.py` removes these at runtime; `reports/cleaning_report.md` lists every removed
row and reason from the actual run.

### Column reference

- **`maintenance_records.csv`**: `record_id, date, machine_id, machine_type, category,
  maintenance_type, activity, findings, corrective_action, technician, status, data_origin`
- **`incident_logs.csv`**: `incident_id, date, machine_id, machine_type, category, severity,
  description, root_cause, corrective_action, reported_by, status, data_origin`
- **`sensor_readings.csv`**: `reading_id, date, reading_time, machine_id, machine_type,
  category, metric, value, unit, status, notes, data_origin`

## 3. Processed outputs

`processed/rag_documents.csv` and `processed/rag_metadata.sqlite` are generated from the
four raw sources by `data_cleaning.py`. They contain both origins, each row/chunk labelled
`original_pdf` or `synthetic_demo`, so downstream retrieval results can always be traced back
to the right provenance.

## 4. Untouched baseline index

`../baseline/vectorstore_pdf_only/` is a copy of the original single-PDF FAISS index from the
earlier submission (2 vectors). It is kept unchanged only so
`vibration_gap_analysis.py` can run a real before/after comparison. It is not the live
chatbot index; the live index is `../vectorstore/`.
