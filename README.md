![Tests](https://github.com/namita-tj/desktop-organizer-agent/actions/workflows/ci.yml/badge.svg)

# 🗂️ Desktop Organiser Agent

A local AI agent that scans a folder, works out what each file is, and sorts it into tidy category folders. It classifies files with a **local LLM (Llama 3.2 via Ollama)**, so file contents never leave your machine. It **learns from your corrections**, and it records every move in an audit log that you can undo.

```bash
python main.py --move --feedback
```

It can also run an opt-in, table-grounded IDP query through a separately installed **table-rag** process:

```bash
python main.py --table-rag-index report.pdf
python main.py --table-rag-ask report.pdf "What is the maximum pressure?"
```

---

## 👀 What it looks like

A dry run (the default) shows what would happen and moves nothing:

```
── Desktop Organiser Agent ──────────────
  Mode:      DRY RUN
  Threshold: 0.6 confidence minimum
─────────────────────────────────────────

Found 3 file(s).

  [🤖 LLM] acme_invoice.pdf
    Category:   Documents
    Confidence: 0.93
    Reason:     Invoice with INV id and due date
    Suggested:  2026-12-30_Acme_Invoice_0042.pdf
  [DRY RUN] Would move:
    /Users/you/Desktop/acme_invoice.pdf
    → /Users/you/Desktop/Organised/Documents/acme_invoice.pdf

  [📐 RULES] build_script.py
    Category:   Code
    Confidence: 0.8
  [DRY RUN] Would move:
    /Users/you/Desktop/build_script.py
    → /Users/you/Desktop/Organised/Code/build_script.py

  [📐 RULES] mystery_thing.xyz
    Category:   Unknown
    Confidence: 0.0
    ⚠ Skipping — below threshold (0.6)
```

---

## ✨ Features

- **Three-stage classification:** learned memory first, then the local LLM, then a rule-based fallback, so the agent still works offline or without Ollama.
- **Reads file contents, not just names:** text is extracted from PDFs (with an OCR fallback for scanned pages), DOCX, XLSX, CSV and plain-text (TXT, MD) files. Key entities such as amounts, dates and reference numbers are passed to the LLM along with the text.
- **Learns from feedback:** with `--feedback` you confirm or correct each decision. Corrections are stored in persistent memory and reused on similar files. You can also create new categories on the fly.
- **Safe by default:** nothing moves without `--move`, files below the confidence threshold are skipped, and duplicate filenames get a timestamp instead of being overwritten.
- **Audit trail and undo:** every move is written as a JSON Lines audit entry, and `--undo` reverses the last run (running it again is a safe no-op).
- **Sensitive-document flag:** documents that look sensitive (SSN-like numbers, passport numbers, IBAN, "patient", "confidential", "privileged") are marked in the output and the audit log.
- **Invoice field extraction:** files classified as invoices are enriched with vendor, invoice ID, total, VAT rate, due date and currency. These fields are included in the move audit entry. Extraction handles OCR noise and both EU (`€29.155,00`) and US (`$29,155.00`) number formats.
- **Table-RAG queries:** selected PDFs can be indexed and queried with a separate table-rag Python 3.11+ installation. Answers include document/page/table/row provenance and are appended to `logs/table-rag.log`.

---

## 🎯 How a file gets its category

Each file goes through the layers in order and the first one that is confident enough decides.

| Layer | When it decides | Confidence |
|---|---|---|
| **1. Memory** | A past correction matches: the same filename (`0.98`), the same extension (`0.92`), or shared filename keywords (`0.5` + `0.1` per shared word, max `0.75`). Used only if the score is at least `0.6`. | 0.6 – 0.98 |
| **2. Local LLM** | Ollama is running and returns valid JSON with a known category. An invented category is corrected to `Unknown`. | model's own, 0 – 1 |
| **3. Rules** | Fallback. Extension match `+0.6`, each filename keyword `+0.2`. | 0 – 1 |

A file is moved only if its confidence is at least `--threshold` (default `0.6`) and its category is not `Unknown`. Everything else is skipped and left where it is.

Default categories: Documents, Images, Code, Archives, Installers, Videos, Audio, Unknown. Add your own with `--feedback`.

---

## 🏗️ Architecture

```
 folder
   │
   ▼
 observer.py     → scans files and collects metadata
   │
   ▼
 classifier.py   → 1. memory.py      learned patterns from your corrections
                   2. local LLM      Ollama (llama3.2), using extracted content
                                     from extractor.py + entities.py
                   3. rule-based     extension and keyword fallback
   │
   └─ invoice classification → extractors/invoice.py → structured invoice fields
   │
   ▼
 actor.py        → moves the file to <folder>/Organised/<Category>/
                   and writes classification and invoice fields to logs/moves.log

 selected PDF
   │
   ▼
 main.py --table-rag-* → src/table_rag.py → separate table-rag CLI → logs/table-rag.log
```

| Module | Responsibility |
|---|---|
| `src/observer.py` | Scans the target folder and builds a metadata record per file |
| `src/classifier.py` | Orchestrates memory → LLM → rules and validates the LLM's JSON output |
| `src/extractor.py` | Extracts text from PDF (incl. OCR fallback), DOCX, XLSX, CSV and TXT/MD |
| `src/entities.py` | Regex-based extraction of amounts, dates, references and document type |
| `src/memory.py` | Persistent learning layer: stores corrections and custom categories |
| `src/actor.py` | Moves files, handles collisions, writes the audit log, supports undo |
| `src/table_rag.py` | Thin subprocess adapter for table-rag indexing and table-grounded queries |
| `src/logger.py` | Central logging to console and a rotating log file |
| `extractors/invoice.py` | Extracts structured invoice fields for invoice-classified files |

---

## 🚀 Quickstart

Requires **Python 3.10+** for the desktop organiser.

**1. Install the dependencies**

```bash
pip install -r requirements.txt
```

`pydantic` is required. PDF, DOCX and spreadsheet reading and OCR are optional: if a library is missing, that file type is simply classified by name. OCR also needs the [Tesseract](https://github.com/tesseract-ocr/tesseract) binary installed on your system.

**2. Install Ollama and pull the model** (optional; without it the agent uses memory and rules only)

```bash
# install from https://ollama.com, then:
ollama pull llama3.2
```

**3. Install table-rag separately** (optional; table-rag requires Python 3.11+)

```bash
# In a separate Python 3.11+ environment:
git clone https://github.com/namita-tj/table-rag.git
cd table-rag
pip install -e .
```

Make sure `tablerag` is on `PATH`. Override the executable name with `TABLE_RAG_COMMAND` if needed.

**4. Preview what would happen (nothing is moved)**

```bash
python main.py
```

**5. Organise for real, and teach the agent as it goes**

```bash
python main.py --move --feedback
```

---

## ⚙️ Commands

| Command | What it does |
|---|---|
| `python main.py` | Dry run on `~/Desktop` |
| `--move` | Actually move files |
| `--feedback` | Ask for a correction after each classification and learn from it |
| `--threshold 0.7` | Only act on classifications at or above this confidence (default `0.6`) |
| `--path ~/Downloads` | Scan a different folder (`Organised/` is created inside it) |
| `--stats` | Show what the agent has learned |
| `--clear-memory` | Wipe all learned patterns |
| `--audit` | Show the most recent audit log entries (`--audit-lines N` to change how many) |
| `--undo` | Move the files from the last run back to where they were |
| `--table-rag-index PATH [PATH ...]` | Index PDF files or folders in the table-rag SQLite database |
| `--table-rag-ask PDF "QUESTION"` | Ask a selected PDF a table-grounded question |
| `--table-rag-ask-corpus "QUESTION"` | Ask across all documents in the index |
| `--table-rag-db PATH` | Choose the SQLite index (default: `table-rag-index.db`) |
| `--table-rag-embed-model MODEL` | Add embeddings while indexing (optional Table-RAG extras required) |
| `--table-rag-retriever {bm25,dense,hybrid}` | Choose retrieval strategy for a question |
| `--table-rag-reader MODEL` | Use an optional Hugging Face reader model |
| `--table-rag-rerank MODEL` | Rerank retrieved evidence with an optional cross-encoder |
| `--table-rag-k N` | Set the number of retrieved candidates (default: `30`) |

### Table-RAG examples

```bash
python main.py --table-rag-index ./reports
python main.py --table-rag-index report.pdf --table-rag-db work.db
python main.py --table-rag-ask report.pdf "What is the maximum pressure?" --table-rag-db work.db
python main.py --table-rag-ask-corpus "Which report has the highest pressure?" --table-rag-db work.db
python main.py --table-rag-index ./reports --table-rag-db work.db --table-rag-embed-model BAAI/bge-small-en-v1.5
python main.py --table-rag-ask-corpus "Compare the maximum pressure across reports" --table-rag-db work.db \
  --table-rag-retriever hybrid --table-rag-reader Qwen/Qwen2.5-3B-Instruct
```

Table-RAG is opt-in and does not change normal classification or file moves. It works best with digital PDFs containing ruled tables. Scanned pages and image-only tables are outside the MVP's current support.
Corpus queries search the whole selected index; document-scoped queries still require the indexed PDF path. BM25 is the default and does not require embeddings. Dense/hybrid retrieval requires indexing with an embedding model, and embedding, reader, and reranker models may require Table-RAG's optional extras.

---

## 🧾 Audit log and undo

Every move is appended to `logs/moves.log` as one JSON object per line:

```json
{
  "timestamp": "2026-12-14T12:23:22.852218+00:00",
  "action": "moved",
  "name": "acme_invoice.pdf",
  "source": "/Users/you/Desktop/acme_invoice.pdf",
  "destination": "/Users/you/Desktop/Organised/Documents/acme_invoice.pdf",
  "category": "Documents",
  "confidence": 0.93,
  "operator": "llm",
  "reasoning": "Invoice with INV id and due date",
  "entities": { "amounts": ["EUR 1250.00"], "dates": ["30/12/2026"], "references": ["INV-2026"] },
  "invoice_fields": {
    "vendor": "Acme Ltd",
    "invoice_id": "INV-2026",
    "total_amount": 1250.0,
    "vat_rate": 0.2,
    "due_date": "30/12/2026",
    "currency": "EUR"
  },
  "is_sensitive": false
}
```

Table-RAG queries are appended separately to `logs/table-rag.log` with the question, answer, route, document, database, sources and timestamp.

`--undo` reverses the file moves from the last run. It does not undo table-rag indexing or queries.

---

## 🔒 Privacy

- Classification runs on your machine through Ollama. File contents are never sent to a cloud service.
- Table-RAG runs locally in its own environment. The SQLite index and `logs/` contain file names, paths and extracted table evidence, so keep them out of version control.
- The agent stores learned memory in `src/memory.json` and logs in `logs/`. Both contain local file information.

---

## 🧠 Design Decisions

| Decision | Reason |
|---|---|
| Local LLM instead of a cloud API | File contents can be private; nothing should leave the machine |
| Memory before the LLM | A user's own corrections are the most reliable signal and the cheapest to apply |
| Rule-based fallback | The agent keeps working when Ollama isn't running |
| LLM output validated against known categories | A malformed or invented category is never acted on |
| Dry run by default | Destructive operations should always need explicit opt-in |
| Confidence threshold | A wrong move is worse than no move |
| Separate table-rag process | It requires Python 3.11+ and keeps the organizer at Python 3.10 compatibility |
| JSON Lines audit log + undo | Every action is traceable and reversible |

---

## 🧪 Testing

```bash
pytest tests/ -v
```

Unit tests cover the observer, classifier, memory, actor (including undo and audit entries), extractor, entities, `--path` wiring, invoice field extraction and its integration into the move audit, and the table-rag subprocess adapter. GitHub Actions runs them on every push (Python 3.10). The tests don't require Ollama or table-rag; external calls are mocked.

There is also a small classification evaluation on a labelled set of 42 example filenames:

```bash
python tests/eval.py
```

It reports overall accuracy plus per-category precision, recall, F1 and a confusion matrix. The set is small and hand-written, so treat it as a regression check rather than a benchmark.

---

## 🔭 Limitations and Next Steps

- Invoice fields depend on readable text extraction; fields that cannot be found remain `null`.
- Memory matching by extension is broad: one correction for a `.xyz` file applies to every `.xyz` file at `0.92` confidence.
- Table-RAG remains opt-in and separate from normal sorting. Explicit commands support PDF indexing, document- or corpus-wide queries, and optional embedding, retrieval, reader, and reranking settings; normal sorting does not automatically index or query PDFs.
- The evaluation set is small. A larger set of real, anonymised files would give a more honest accuracy figure.
