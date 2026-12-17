# FactoryPulse V0.4 application root (`rag/project_files`)

This directory contains the working FactoryPulse chatbot plus the V0.4 data-engineering
pipeline. See the repository root [`README.md`](../../README.md) for the full documentation
(architecture, provenance, cleaning, metadata schema, SQLite, FAISS integration, evaluation,
vibration analysis, installation, API and limitations).

> **Provenance:** `data/maintenance_records.csv`, `data/incident_logs.csv` and
> `data/sensor_readings.csv` are **synthetic demonstration data**, not real factory history, not
> Week 3 data and not real sensor measurements. `data/FactoryPulse public client knowledge.pdf`
> is the original, unchanged product PDF. Detailed notice:
> [`data/DATA_PROVENANCE.md`](data/DATA_PROVENANCE.md).

## Run the website

From this directory with your environment activated (or use the project venv at
`..\..\.venv\Scripts\python.exe`):

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env    # then set GROQ_API_KEY in .env
python server.py
```

Open http://localhost:8000. Keep the terminal running; Ctrl+C stops the server. The first
request may take longer while the embedding model loads. `.env` must contain `GROQ_API_KEY`;
the key stays on the server. No `.env` or key is shipped with this project.

For trusted local-network sharing: `python server.py --host 0.0.0.0`, then visit
`http://YOUR-PC-LAN-IP:8000`. Allow the port on your private network if Windows Firewall asks.
`/health` checks the HTTP server only, not model/API readiness. The server serves only the page
and named API routes, so local configuration and knowledge files are not downloadable.

A public website needs a Python/container host for this backend (PyTorch, embedding model and
the trusted vectorstore files). Configure `GROQ_API_KEY` as a hosting secret and start with
`python server.py --host 0.0.0.0 --port PORT_NUMBER` behind the host's HTTPS reverse proxy. Add
request rate limits and authentication before exposing the paid model endpoint publicly. Do not
upload `.env` or the virtual environment.

## Rebuild and verify V0.4

```powershell
python data_cleaning.py              # clean, chunk, write CSV + SQLite + cleaning reports
python ingest.py                     # cleaning + embeddings + FAISS + metadata verification
python metadata_store.py --verify    # CSV <-> SQLite parity, indexes, integrity
python retrieval_evaluation.py       # 10-question live retrieval evaluation
python vibration_gap_analysis.py     # live before/after vibration retrieval analysis
python -m pytest tests -q            # automated tests (install pytest via requirements-dev.txt)
```

Outputs: `data/processed/rag_documents.csv`, `data/processed/rag_metadata.sqlite`,
`vectorstore/`, `reports/` (all reports are generated from actual runs).
`baseline/vectorstore_pdf_only/` is the untouched original single-PDF index used only for the
BEFORE side of the vibration analysis.

## API (unchanged)

- `GET /` - chat page (`index.html`)
- `GET /health` - `{"status": "ok"}`
- `POST /chat` - JSON `{"message": "..."}` (1-1000 characters) -> `{"answer": "..."}`

Errors: `415` non-JSON content type, `413` empty/too-large body, `400` invalid JSON or message,
`404` unknown path, `503` chatbot/LLM unavailable. Answers are grounded only in retrieved,
metadata-labelled chunks; when no evidence is available the chatbot replies that it cannot find
sufficient information.

## CLI check

```powershell
python chatbot.py    # type a question, or "exit"
```
