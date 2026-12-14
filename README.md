![Tests](https://github.com/namita-tj/local-idp-agent/actions/workflows/ci.yml/badge.svg)

# 🧾 Local IDP Agent

A local **intelligent document processing (IDP)** pipeline. Point it at a folder and it works out what each document is, pulls structured data out of its tables, checks that the numbers add up, sends doubtful documents to a human, and files everything into tidy folders with an audit trail you can undo.

Everything runs on your machine: classification uses a **local LLM (Llama 3.2 via Ollama)** and tables are read by [table-rag](https://github.com/namita-tj/table-rag), so document contents never leave the computer.

```bash
python main.py --path ~/Downloads                 # dry run: classify, extract, check — nothing moves
python main.py --path ~/Downloads --move --feedback
python main.py --report documents --export documents.csv
```

**Supported document types:** invoices, receipts, bank statements and payslips (English and German), from PDF, DOCX, XLSX and CSV. Each type is a short YAML schema, so adding another one is configuration rather than code.

**Measured, not claimed:** on a 107-document labelled benchmark the pipeline extracts **94.1 %** of fields correctly (**100 %** on ruled-table PDFs, DOCX, XLSX and CSV) against **45.2 %** for the same regex without table structure, catches **93 %** of deliberately injected errors and **every** duplicate with no false alarms, and recognises every document's type with the LLM switched off. [Details below](#-evaluation).

![Demo: the agent processing a Downloads folder](docs/images/demo.gif)

*A real run, recorded by [`docs/demo/make_demo.py`](docs/demo/make_demo.py) with Ollama off: a receipt whose items don't add up, a bank statement with a misprinted balance, an invoice saved twice, and a payslip kept out of the search index because it is sensitive.*

---

## 🔁 The pipeline

```mermaid
flowchart LR
    A[📂 Folder<br/>PDF · DOCX · XLSX · CSV] --> B[Tables<br/>table-rag]
    B --> C[Classify<br/>memory · LLM · rules<br/>+ table layout]
    C --> D[Extract<br/>schema per type]
    D --> E{Checks<br/>arithmetic · IBAN<br/>duplicates}
    E -- all good --> G[File<br/>+ audit log]
    E -- doubt --> F[👤 Human review]
    F --> G
    G --> H[(Search index)]
    G --> I[Reports · export]
```

| IDP stage | What happens |
|---|---|
| **Ingest** | Scans a folder; reads PDF, DOCX, XLSX, CSV, TXT and MD. Scanned PDFs fall back to OCR. |
| **Understand tables** | table-rag reads PDF tables row by row, keeping page, table and row ids. DOCX, XLSX and CSV tables are converted into the same shape. Each PDF is parsed once per run. |
| **Classify** | Learned memory → local LLM → rules, plus evidence from the document's text and table layout (*Qty / Unit price / Amount* means invoice, *Soll / Haben / Saldo* means bank statement). Works with Ollama switched off. |
| **Extract** | A schema per document type says which row labels and columns mean what. Values come from table rows first, then the text; missing fields can be asked of the document through table-rag. |
| **Validate** | Arithmetic checks per type, an IBAN checksum, schema validation, and detection of text/table disagreements. |
| **Catch duplicates** | An identical file seen elsewhere, or the same document re-sent as a different file (same vendor and invoice number, same IBAN and period, ...). A re-run or a file the agent moved is recognised as the same document, not a duplicate. |
| **Score & route** | Every field records its source and a confidence. Failed checks, open conflicts, rule violations, duplicates or missing required fields mean **needs review**. |
| **Human in the loop** | With `--feedback`, documents needing review are shown field by field to accept or correct before filing. `--review` lists what is still waiting. |
| **File** | Moves documents into category folders, with an audit log and `--undo`. |
| **Search & report** | Moved PDFs are kept in a table-rag index for table-grounded questions. Reports and CSV/JSON export across everything processed. |

### Document types

| Type | Fields | Line items | Checks | Duplicate when the same |
|---|---|---|---|---|
| **Invoice** | vendor, invoice number, total, VAT rate, due date, currency, net, VAT amount | description, qty, unit price, amount | qty × price = amount · items = net · net + VAT = total | vendor + invoice number, or vendor + total + due date |
| **Receipt** | merchant, receipt number, date, total, VAT rate and amount, payment method, currency | item, qty, price, amount | qty × price = amount · items = total | merchant + receipt number + date |
| **Bank statement** | account holder, IBAN, period, opening and closing balance, total credits and debits, currency | date, description, debit, credit (or signed amount), balance | opening + credits − debits = closing · running balance on every line · totals rows · IBAN checksum | IBAN + period, or balances + period |
| **Payslip** | employee, employer, pay period, gross, total deductions, net, currency | earnings and deductions (classified automatically) | gross − deductions = net | employee + employer + period |

Bank statements and payslips are treated as **sensitive**: flagged in the audit log and never added to the search index unless you pass `--index-sensitive`.

### Adding a document type

Write `extractors/schemas/<type>.yaml`:

```yaml
doc_type: bank_statement
fields:
  opening_balance: {type: money, required: true}
  closing_balance: {type: money, required: true}
label_rules:                       # first match wins
  - {field: opening_balance, starts: [opening balance, anfangssaldo, alter saldo]}
  - {field: closing_balance, starts: [closing balance, endsaldo, neuer saldo]}
line_items:
  columns:
    debit:  {type: money, words: [debit, soll]}
    credit: {type: money, words: [credit, haben]}
  require_any: [debit, credit]
checks: [bank_balance]             # named check functions in extractors/engine.py
validators: [iban]
duplicate_keys:                    # any one complete match flags a duplicate
  - [iban, statement_period]
```

Fields, label words and columns are pure configuration. Only a new kind of arithmetic needs a new check function in `extractors/engine.py`. Then add the type's words to `src/entities.py` (or header hints to `src/tables.py`) so it is recognised.

---

## 📊 Evaluation

`python -m benchmark.run` generates a labelled corpus, runs the real pipeline on it with the LLM off, and scores every field. CI runs it on every push, posts the table to the run summary, and fails if accuracy drops below the gates.

The corpus varies language (EN/DE), number format, layout (key/value tables, header-style tables, metadata only in running text, totals inside or outside the item table, renamed and extra columns) and file format. A quarter of the documents carry a planted error: a wrong total, a wrong line amount, a broken running balance, a wrong net pay, a bad IBAN or a missing invoice number. Some invoices are added twice (an identical copy, or re-sent as a newly generated PDF) and one bank statement is "downloaded" twice; genuine documents never share a duplicate key by chance, so every duplicate flag on them counts as a false alarm.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/benchmark-dark.svg">
  <img alt="Field accuracy by document type: the table-grounded pipeline reaches 91 to 96 percent, the same regex without tables 25 to 56 percent" src="docs/images/benchmark-light.svg">
</picture>

**Latest run** (107 documents, seed 7, LLM off; full report in [`benchmark/results/latest.md`](benchmark/results/latest.md), chart from `python -m benchmark.chart`):

| Metric | Result |
|---|---|
| Document type recognised | 100.0 % |
| Field accuracy — pipeline | **94.1 %** |
| Field accuracy — same regex, full text, no tables | 45.2 % |
| Field precision (no invented values) | 100.0 % |
| Clean documents arithmetically verified | 92.2 % |
| Injected errors caught | 93.3 % |
| Duplicates caught / false duplicate flags | **100 % / 0** |
| Review precision / recall | 96.5 % / 93.3 % |

| File format | Docs | Field accuracy | Errors caught |
|---|---|---|---|
| PDF with ruled tables | 86 | 100.0 % | 100.0 % |
| DOCX / XLSX / CSV | 9 | 100.0 % | 100.0 % |
| PDF with borderless tables | 12 | 47.7 % | 50.0 % |

All remaining failures are borderless PDFs, which table-rag does not read as tables (see limitations). On three different seeds the ruled-table results stay between 99.6 % and 100 %, and duplicates are caught with no false alarms on all three.

**Read these numbers honestly.** The synthetic documents come from the same project that extracts them, so they measure the pipeline's logic, not its robustness to real-world layouts; treat them as an upper bound.

**Your own documents:** put 15–20 anonymised files in `benchmark/real/` (git-ignored) and run

```bash
python -m benchmark.label benchmark/real     # drafts labels from the pipeline's own guesses
# check every value against its document, set "verified": true, save as labels.json
python -m benchmark.run --corpus benchmark/real
```

The benchmark refuses labels nobody has verified, so a draft can never quietly grade the pipeline against itself. Details in [`benchmark/README.md`](benchmark/README.md).

The benchmark has already paid for itself: its first run found that a regex read "Subtotal" as the total, German invoice numbers and due dates were missed, CSV bank exports were never filed, and table-rag dropped single-row tables such as a lone "Net pay" box. All of these are fixed; the last one in table-rag itself, with a fallback to the PDF's raw text layer for older table-rag versions.

---

## 🎯 How a document gets its category

| Layer | When it decides | Confidence |
|---|---|---|
| **1. Memory** | A past correction matches: the same filename (`0.98`), the same extension (`0.92`), or shared filename keywords (`0.5` + `0.1` per shared word, max `0.75`). Used only if the score is at least `0.6`. | 0.6 – 0.98 |
| **2. Local LLM** | Ollama is running and returns valid JSON with a known category. An invented category is corrected to `Unknown`. | model's own, 0 – 1 |
| **3. Rules** | Fallback. Extension match `+0.6`, each filename keyword `+0.2`. A file whose content identifies a supported document type (for example a bank's CSV export) counts as Documents at `0.7`. | 0 – 1 |

The document type (invoice, receipt, bank statement, payslip) comes from the LLM's subcategory or, without the LLM, from keywords in the text and the table layout. A document is filed only if its confidence is at least `--threshold` (default `0.6`) and its category is not `Unknown`.

Default categories: Documents, Images, Code, Archives, Installers, Videos, Audio, Unknown. Add your own with `--feedback`.

---

## 🏗️ Architecture

```
 folder
   │
   ▼
 observer.py      → scans files and collects metadata
   │
   ▼
 tables.py        → table-rag (PDF) / DOCX / XLSX / CSV tables, cached per file,
   │                 header hints for the document type
   ▼
 classifier.py    → memory → local LLM → rules, with text and table evidence
   │
   ▼
 extraction       → invoice:   extractors/invoice.py (regex) + invoice_tables.py
   │                 others:    extractors/engine.py + schemas/<type>.yaml
   │                 → fields with provenance, line items, checks, validators,
   │                   confidence, needs-review decision
   │                 → (optional) table-rag reader for fields still missing
   ▼
 review           → --feedback: accept / correct before filing
   │
   ▼
 actor.py         → files into <folder>/Organised/<Category>/, writes logs/moves.log
   │
   ├─ moved PDF   → table_rag.index_document → table-rag index (new path)
   └─ extraction  → logs/extractions.jsonl (reports) + logs/review_queue.jsonl

 --table-rag-ask / --table-rag-ask-corpus → tablerag CLI → logs/table-rag.log
 --report / --review                       → src/reports.py
 python -m benchmark.run                   → benchmark/results/
```

| Module | Responsibility |
|---|---|
| `src/observer.py` | Scans the target folder and builds a metadata record per file |
| `src/tables.py` | Shared table layer: cached table-rag ingestion, DOCX/XLSX/CSV tables, document-type hints from headers |
| `src/extractor.py` | Text from PDF (table-rag, raw text layer, OCR), DOCX, XLSX, CSV and TXT/MD |
| `src/entities.py` | Amounts, dates, references, sensitivity and document type from text |
| `src/classifier.py` | Memory → LLM → rules, with text and table evidence in the prompt and the result |
| `extractors/engine.py` | Schema-driven extraction: label rules, line items, checks, validators, provenance, review |
| `extractors/schemas/*.yaml` | One file per document type |
| `extractors/invoice.py` | Regex invoice fields from text (OCR-tolerant, EN/DE, EU and US number formats) |
| `extractors/invoice_tables.py` | Invoices on the engine, in the record shape used by the audit log and reports |
| `src/memory.py` | Learned corrections and custom categories |
| `src/actor.py` | Files documents, handles collisions, writes the audit log, supports undo |
| `src/table_rag.py` | table-rag adapter: in-process indexing after moves, CLI for questions |
| `src/duplicates.py` | Exact-copy (SHA-256) and business-duplicate detection against everything processed before |
| `src/idp_store.py` | JSON Lines records for extractions and the review queue |
| `src/reports.py` | Document, invoice, spend-by-vendor, VAT and review reports with CSV/JSON export |
| `benchmark/` | Labelled corpus generator, evaluation runner, label drafting for real documents, chart, latest results |
| `docs/demo/make_demo.py` | Records the README demo GIF from a real run in a sandbox |

---

## 🚀 Quickstart

Requires **Python 3.11+** (the same as table-rag, which the agent imports directly).

**1. Install the dependencies**

```bash
pip install -r requirements.txt
```

This includes table-rag, pinned to a tested commit. OCR also needs the [Tesseract](https://github.com/tesseract-ocr/tesseract) binary. If table-rag is missing, the agent still runs: PDFs fall back to plain text and OCR, and table-based features are skipped.

**2. Optional: Ollama for LLM classification** (without it, memory, rules and the text/table evidence decide)

```bash
# install from https://ollama.com, then:
ollama pull llama3.2
```

**3. Preview, then process for real**

```bash
python main.py --path ~/Downloads
python main.py --path ~/Downloads --move --feedback
```

---

## ⚙️ Commands

| Command | What it does |
|---|---|
| `python main.py` | Dry run on `~/Desktop`: classify, extract and check, move nothing |
| `--path ~/Downloads` | Process a different folder (`Organised/` is created inside it) |
| `--move` | Actually file the documents |
| `--feedback` | Confirm or correct each classification, and review documents that need it |
| `--threshold 0.7` | Only act on classifications at or above this confidence (default `0.6`) |
| `--review` | List documents waiting for human review |
| `--report NAME` | `documents`, `invoices`, `spend-by-vendor`, `vat-summary` or `review` |
| `--export FILE` | With `--report`: write the rows to `.csv` or `.json` |
| `--undo` | Move the files from the last run back, and update the index |
| `--audit` | Show recent audit log entries (`--audit-lines N` for more) |
| `--stats` / `--clear-memory` | Show or wipe what the agent has learned |
| `--no-index` | Don't add filed PDFs to the table-rag index |
| `--index-sensitive` | Also index documents flagged as sensitive |
| `--table-rag-ask PDF "QUESTION"` | Ask one PDF a table-grounded question |
| `--table-rag-ask-corpus "QUESTION"` | Ask across every indexed document |
| `--table-rag-index PATH [PATH ...]` | Index PDFs or folders by hand |
| `--table-rag-db PATH` | Choose the SQLite index (default: `table-rag-index.db`) |
| `--table-rag-reader MODEL` | Optional Hugging Face reader; while processing, it answers fields the tables didn't give |
| `--table-rag-retriever`, `--table-rag-rerank`, `--table-rag-k`, `--table-rag-embed-model` | Retrieval options for questions and indexing |

```bash
python main.py --review
python main.py --report spend-by-vendor --export spend.csv
python main.py --report vat-summary
python main.py --table-rag-ask-corpus "Which invoice has the highest amount?"
python main.py --table-rag-ask-corpus "Compare totals across invoices" \
  --table-rag-retriever hybrid --table-rag-reader Qwen/Qwen2.5-3B-Instruct
```

Without `--table-rag-reader`, table-rag answers lookups, counts, totals and highest/lowest values directly; other questions return the best evidence instead of an answer.

---

## 🧾 Audit log and undo

Every filed document is appended to `logs/moves.log` as one JSON object per line, including the classification, the extracted fields and a summary of the checks:

```json
{
  "action": "moved",
  "name": "kontoauszug_maerz.csv",
  "destination": "/Users/you/Downloads/Organised/Documents/kontoauszug_maerz.csv",
  "category": "Documents",
  "subcategory": "bank_statement",
  "is_sensitive": true,
  "document_fields": {"opening_balance": 1000.0, "closing_balance": 2300.0, "currency": "EUR"},
  "document_check": {"doc_type": "bank_statement", "status": "ok", "confidence": 1.0,
                     "needs_review": false, "line_items": 7}
}
```

Invoices carry `invoice_fields` and `invoice_check` instead. The full records (line items, every check, per-field sources) are in `logs/extractions.jsonl`; review decisions in `logs/review_queue.jsonl`; table-rag activity in `logs/table-rag.log`. `--undo` moves the last run's files back and points the index at their old locations.

---

## 🔒 Privacy

- Classification runs on your machine through Ollama; table-rag runs locally. Nothing is sent to a cloud service.
- Bank statements and payslips are sensitive by schema, as is any document with IBAN-, passport- or SSN-like content: flagged, and kept out of the search index unless you pass `--index-sensitive`.
- `logs/`, the index and `src/memory.json` contain file names, paths and extracted values. `logs/` is git-ignored.

---

## 🧠 Design decisions

| Decision | Reason |
|---|---|
| Tables before text | A labelled table row ("Subtotal \| 1,200.00") is far less ambiguous than a regex over flattened text, and it has a page and row to point to |
| Arithmetic as the referee | When text and table disagree on a number, a passing check settles it; otherwise a human does |
| Schemas as configuration | A new document type should be a YAML file, not a new module |
| Confidence from evidence type | A table row is trusted more than a table-rag answer, which is trusted more than a regex; humans override everything |
| Review instead of guessing | A doubtful document goes to a person with the reasons, rather than into the books |
| Local LLM, memory first, rule fallback | Private, cheap, and still working when Ollama is off |
| Dry run by default, confidence threshold, undo | A wrong move is worse than no move |
| A benchmark in CI | Accuracy claims should be reproducible and regressions should fail the build |

---

## 🧪 Testing

```bash
pytest tests/ -v              # 264 tests
python -m benchmark.run       # extraction benchmark (writes benchmark/results/)
python -m benchmark.chart     # redraws the README chart from the latest results
python docs/demo/make_demo.py # re-records the demo GIF (needs ffmpeg and Noto Color Emoji)
python tests/eval.py          # small classification check on 42 filenames
```

Unit tests use a fake `tablerag` module, so they need neither Ollama nor table-rag. Integration tests and the benchmark gate run the real table-rag on generated documents and are skipped when it is not installed. GitHub Actions runs everything on Python 3.11 and 3.12, then the full benchmark.

---

## 🔭 Limitations and next steps

- **Borderless tables:** table-rag reads ruled tables. Tables without lines, scans and photos fall back to text and score about 48 % on fields. Receipt photos (JPG/PNG) are not read yet.
- **Single-row tables:** table-rag versions before pipeline version 2 drop a table with only one row (it is read as a header). The agent recovers such values from the PDF's raw text layer; newer table-rag keeps them as data.
- **Synthetic evaluation:** the benchmark is generated by this project. Real, anonymised documents are needed for an honest accuracy figure.
- **Not learned yet:** corrected field values are saved, but the label words a reviewer confirms are not yet learned for the next document.
- **Duplicates by content only:** a duplicate is caught when its key fields match; a re-sent invoice with a *corrected* total and a new invoice number is a different document to the agent.
- **Not covered:** contracts and other prose documents (they need text or LLM extraction, not tables), multi-document PDFs, a watch folder, and export to accounting/ERP systems.
- table-rag identifies a document by its file name, so two different PDFs with the same name share one index entry.
- Memory matching by extension is broad: one correction for a `.xyz` file applies to every `.xyz` file at `0.92` confidence.
