![Tests](https://github.com/namita-tj/desktop-organizer-agent/actions/workflows/ci.yml/badge.svg)

# 🗂️ Desktop Organiser Agent

A local AI agent that scans a folder, works out what each file is, and sorts it into tidy category folders. It classifies files with a **local LLM (Llama 3.2 via Ollama)**, so file contents never leave your machine. It **learns from your corrections**, and it records every move in an audit log that you can undo.

```bash
python main.py --move --feedback
```

It doubles as an **intelligent document processing (IDP)** tool. Using [table-rag](https://github.com/namita-tj/table-rag), it reads invoices from their tables. It pulls out line items and totals, checks that the numbers add up, records where every value came from, and sends doubtful invoices to human review. Moved PDFs are indexed, so you can ask table-grounded questions and run reports across all of them:

```bash
python main.py --move                         # sort, extract, check and index
python main.py --report spend-by-vendor --export spend.csv
python main.py --table-rag-ask-corpus "Which invoice has the highest amount?"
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
- **Tables as evidence (table-rag):** PDF tables are read by table-rag, and DOCX, XLSX and CSV tables are converted into the same shape. Each PDF is parsed once per run and the result is shared by classification, extraction and indexing.
- **Table-aware classification:** column headers such as *Qty / Unit price / Amount*, *Debit / Credit* or *ECTS / Grade* identify invoices, bank statements and transcripts even when the text is unclear or Ollama is off. They also go into the LLM prompt and the classification evidence.
- **Invoice IDP:** for invoices, the organiser extracts vendor, invoice ID, total, VAT rate, due date and currency. It also extracts **line items, net amount and VAT amount from the table rows**. Table values replace regex guesses (regex can read "Subtotal" as "Total"). Fields still missing can be asked of the document through table-rag when a reader model is set.
- **Reconciliation:** each line's quantity × unit price must equal its amount, the line items must add up to the net amount, and net + VAT must equal the total. An invoice that fails, has conflicting values or lacks required fields is marked **needs review**.
- **Provenance and confidence:** every field records its source (table row with page/table/row id, table-rag answer, regex, derived value or human) and a confidence. The six main fields go into the audit entry, and the full record goes to `logs/extractions.jsonl`.
- **Human in the loop:** with `--feedback`, invoices that need review are shown field by field to accept or correct before the move. `--review` lists the ones still waiting.
- **Index kept in sync:** moved PDFs are added to the table-rag index at their new location, and `--undo` moves the index entries back. Sensitive documents are not indexed unless you pass `--index-sensitive`.
- **Reports and export:** `--report invoices | spend-by-vendor | vat-summary | review`, with `--export file.csv|.json`.
- **Table-RAG questions:** ask one PDF or the whole index. Answers include document/page/table/row provenance and are appended to `logs/table-rag.log`.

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
   │             tables.py: table-rag (PDF) / DOCX / XLSX / CSV tables, cached per file
   │             → header hints (invoice, bank statement, transcript, ...)
   │
   └─ invoice → extractors/invoice.py         regex fields from text
              → extractors/invoice_tables.py  line items, totals, reconciliation,
                                              provenance, needs-review decision
              → (optional) table-rag reader   answers for fields still missing
   │
   ▼
 actor.py        → moves the file to <folder>/Organised/<Category>/
                   and writes classification and invoice fields to logs/moves.log
   │
   ├─ moved PDF  → table_rag.index_document → table-rag SQLite index (new path)
   └─ invoice    → logs/extractions.jsonl (reports) + logs/review_queue.jsonl

 main.py --table-rag-ask / --table-rag-ask-corpus → tablerag CLI → logs/table-rag.log
 main.py --report / --review                       → src/reports.py
```

| Module | Responsibility |
|---|---|
| `src/observer.py` | Scans the target folder and builds a metadata record per file |
| `src/classifier.py` | Orchestrates memory → LLM → rules and validates the LLM's JSON output |
| `src/extractor.py` | Extracts text from PDF (table-rag, then PyMuPDF/OCR fallback), DOCX, XLSX, CSV and TXT/MD |
| `src/tables.py` | Shared table layer: table-rag ingestion (cached), DOCX/XLSX/CSV tables, header-based document-type hints |
| `src/entities.py` | Regex-based extraction of amounts, dates, references and document type |
| `src/memory.py` | Persistent learning layer: stores corrections and custom categories |
| `src/actor.py` | Moves files, handles collisions, writes the audit log, supports undo |
| `src/table_rag.py` | table-rag adapter: in-process indexing after moves, CLI for questions |
| `src/idp_store.py` | JSON Lines records for invoice extractions and the review queue |
| `src/reports.py` | Invoice, spend-by-vendor, VAT and review reports with CSV/JSON export |
| `src/logger.py` | Central logging to console and a rotating log file |
| `extractors/invoice.py` | Regex invoice fields from text (OCR-tolerant, EU and US number formats) |
| `extractors/invoice_tables.py` | Table-grounded invoice extraction: line items, totals, reconciliation, provenance, review |

---

## 🚀 Quickstart

Requires **Python 3.11+** (the same as table-rag, which the organiser imports directly).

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

**3. table-rag** is installed by `requirements.txt`, pinned to a tested commit. It reads PDF tables for classification and invoice extraction, and it provides the `tablerag` command used by the `--table-rag-*` options. Override the executable name with `TABLE_RAG_COMMAND` if needed.

If table-rag is missing, the organiser still runs: PDFs fall back to PyMuPDF text and OCR, and table-based features are skipped.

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
| `--report NAME` | `invoices`, `spend-by-vendor`, `vat-summary` or `review` across processed invoices |
| `--export FILE` | With `--report`: write the rows to `.csv` or `.json` |
| `--review` | List invoices waiting for human review |
| `--no-index` | Don't add moved PDFs to the table-rag index |
| `--index-sensitive` | Also index documents flagged as sensitive |
| `--table-rag-index PATH [PATH ...]` | Index PDF files or folders in the table-rag SQLite database |
| `--table-rag-ask PDF "QUESTION"` | Ask a selected PDF a table-grounded question |
| `--table-rag-ask-corpus "QUESTION"` | Ask across all documents in the index |
| `--table-rag-db PATH` | Choose the SQLite index (default: `table-rag-index.db`) |
| `--table-rag-embed-model MODEL` | Add embeddings while indexing (optional Table-RAG extras required) |
| `--table-rag-retriever {bm25,dense,hybrid}` | Choose retrieval strategy for a question |
| `--table-rag-reader MODEL` | Use an optional Hugging Face reader model; while organising, it answers invoice fields the tables didn't give |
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

While organising, moved PDFs are indexed automatically (`--no-index` turns this off), so corpus questions cover everything the agent has sorted. table-rag works best with digital PDFs containing ruled tables. Scanned pages and image-only tables fall back to OCR text. Without `--table-rag-reader`, questions that are not a lookup, count, total or extreme return the best evidence rather than an answer.

### IDP examples

```bash
python main.py --path ~/Downloads                 # dry run: shows invoice checks, nothing moves
python main.py --path ~/Downloads --move --feedback
python main.py --review                           # invoices whose numbers didn't add up
python main.py --report vat-summary
python main.py --report invoices --export invoices.json
```

A typical invoice line in the output:

```
    Invoice:    INV-2026-002 from Acme Tools AG, total 1482.0 EUR
    Line items: 2   Check: ✗ numbers do NOT add up   Confidence: 0.5
    ⚠  NEEDS REVIEW:
       - numbers do not add up: net + VAT = total
```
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
- table-rag runs locally. The SQLite index and `logs/` contain file names, paths and extracted table evidence, so `logs/` is git-ignored. Sensitive documents are not indexed unless you pass `--index-sensitive`.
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
| table-rag imported in-process, CLI for questions | One cached parse per PDF feeds classification, extraction and indexing; optional reader and reranker models stay out of the organiser process |
| JSON Lines audit log + undo | Every action is traceable and reversible |

---

## 🧪 Testing

```bash
pytest tests/ -v
```

Unit tests cover the observer, classifier, memory, actor (including undo and audit entries), extractor, entities, `--path` wiring, invoice field extraction and its integration into the move audit, the table layer, and the table-rag adapter. Unit tests use a fake `tablerag` module, so they need neither Ollama nor table-rag; `tests/test_table_rag_integration.py` runs the real table-rag package on generated invoice PDFs and is skipped when it is not installed. GitHub Actions runs everything on Python 3.11 and 3.12.

There is also a small classification evaluation on a labelled set of 42 example filenames:

```bash
python tests/eval.py
```

It reports overall accuracy plus per-category precision, recall, F1 and a confusion matrix. The set is small and hand-written, so treat it as a regression check rather than a benchmark.

---

## 🔭 Limitations and Next Steps

- Invoice fields depend on readable text or ruled tables; fields that cannot be found remain `null` and send the invoice to review.
- table-rag identifies a document by its file name without the extension, so two different PDFs with the same name share one index entry.
- Memory matching by extension is broad: one correction for a `.xyz` file applies to every `.xyz` file at `0.92` confidence.
- Table-aware extraction is built for invoices. Bank statements and payslips are recognised from their tables but don't have field extractors yet.
- The evaluation set is small. A larger set of real, anonymised files would give a more honest accuracy figure.
