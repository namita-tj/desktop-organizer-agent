![Tests](https://github.com/namita-tj/desktop-organizer-agent/actions/workflows/ci.yml/badge.svg)

# 🗂️ Desktop Organiser Agent

A local AI agent that scans a folder, works out what each file is, and sorts it into tidy category folders. It classifies files with a **local LLM (Llama 3.2 via Ollama)**, so file contents never leave your machine. It **learns from your corrections**, and it records every move in an audit log that you can undo.

```bash
python main.py --move --feedback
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
- **Invoice field extraction:** a standalone module pulls vendor, invoice ID, total, VAT rate, due date and currency from invoice text. It handles OCR noise and both EU (`€29.155,00`) and US (`$29,155.00`) number formats.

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
   ▼
 actor.py        → moves the file to <folder>/Organised/<Category>/
                   and writes an audit entry to logs/moves.log
```

| Module | Responsibility |
|---|---|
| `src/observer.py` | Scans the target folder and builds a metadata record per file |
| `src/classifier.py` | Orchestrates memory → LLM → rules and validates the LLM's JSON output |
| `src/extractor.py` | Extracts text from PDF (incl. OCR fallback), DOCX, XLSX, CSV and TXT/MD |
| `src/entities.py` | Regex-based extraction of amounts, dates, references and document type |
| `src/memory.py` | Persistent learning layer: stores corrections and custom categories |
| `src/actor.py` | Moves files, handles collisions, writes the audit log, supports undo |
| `src/logger.py` | Central logging to console and a rotating log file |
| `extractors/invoice.py` | Structured invoice field extraction (standalone, not yet wired into the pipeline) |

---

## 🚀 Quickstart

Requires **Python 3.10+**.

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

**3. Preview what would happen (nothing is moved)**

```bash
python main.py
```

**4. Organise for real, and teach the agent as it goes**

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

---

## 🧾 Audit log and undo

Every move is appended to `logs/moves.log` as one JSON object per line:

```json
{
  "timestamp": "2026-12-14T12:23:22.852218+00:00",
  "run_id": "20261214T122322-a1b2c3",
  "action": "moved",
  "name": "acme_invoice.pdf",
  "source": "/Users/you/Desktop/acme_invoice.pdf",
  "destination": "/Users/you/Desktop/Organised/Documents/acme_invoice.pdf",
  "category": "Documents",
  "subcategory": "invoice",
  "confidence": 0.93,
  "operator": "llm",
  "reasoning": "Invoice with INV id and due date",
  "entities": { "amounts": ["EUR 1250.00"], "dates": ["30/12/2026"], "references": ["INV-2026"], "document_type": "invoice", "is_sensitive": false },
  "is_sensitive": false
}
```

`--undo` reverses exactly one run (all entries sharing the latest `run_id`), removes the empty category folders it leaves behind, and logs each restore as an `undone` entry. Running it twice does nothing the second time. It only reverses the most recent run.

---

## 🔒 Privacy

- Classification runs on your machine through Ollama. File contents are never sent to a cloud service.
- The agent stores two things locally: the learned memory in `src/memory.json` and the logs in `logs/`. Both contain your file names and paths, so keep them out of version control (`src/memory.json` and `logs/*.log` are in `.gitignore`).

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
| JSON Lines audit log + undo | Every action is traceable and reversible |

---

## 🧪 Testing

```bash
pytest tests/ -v
```

Unit tests cover the observer, classifier, memory, actor (including undo), extractor, entities, `--path` wiring and the invoice extractor. GitHub Actions runs them on every push (Python 3.10). The tests don't need Ollama; the LLM call is mocked.

There is also a small classification evaluation on a labelled set of 42 example filenames:

```bash
python tests/eval.py
```

It reports overall accuracy plus per-category precision, recall, F1 and a confusion matrix. The set is small and hand-written, so treat it as a regression check rather than a benchmark.

---

## 🔭 Limitations and Next Steps

- The invoice extractor is tested but not yet connected to the main pipeline. The next step is to run it on files classified as invoices and attach the fields to the audit entry.
- Memory matching by extension is broad: one correction for a `.xyz` file applies to every `.xyz` file at `0.92` confidence.
- Classifications are not yet explained in detail. Planned: show the matching filename and content signals, name the exact memory rule that fired, and mark uncertain or conflicting classifications as "needs review" instead of moving them.
- The evaluation set is small. A larger set of real, anonymised files would give a more honest accuracy figure.
