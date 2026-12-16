"""JSON Lines records for payment-document extractions and human review.

* ``extractions.jsonl`` — one record per processed invoice or bank statement (fields, line items,
  reconciliation, provenance). Reports and exports read this file.
* ``review_queue.jsonl`` — invoices a human should check, and what the human decided.

Records live under ``logs/`` by default; tests may redirect ``LOG_DIR``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[1] / "logs"


def log_dir() -> Path:
    return LOG_DIR


def _append(name: str, entry: dict) -> dict:
    record = {"timestamp": datetime.now(timezone.utc).isoformat(), **entry}
    path = log_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    return record


def _read(name: str) -> list[dict]:
    path = log_dir() / name
    if not path.exists():
        return []
    records = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def append_extraction(entry: dict) -> dict:
    return _append("extractions.jsonl", entry)


def load_extractions() -> list[dict]:
    """Latest record per document and invoice identity."""
    latest: dict[str, dict] = {}
    for record in _read("extractions.jsonl"):
        record.setdefault("doc_type", "invoice")  # records written before other types existed
        fields = record.get("fields") or {}
        key = f"{record.get('name')}|{record['doc_type']}|{fields.get('invoice_id') or ''}"
        latest[key] = record
    return list(latest.values())


def all_extractions() -> list[dict]:
    """Every extraction record ever written, oldest first (duplicate detection needs all of them)."""
    return _read("extractions.jsonl")


def append_review(entry: dict) -> dict:
    return _append("review_queue.jsonl", entry)


def pending_reviews() -> list[dict]:
    """Documents whose latest review entry is still pending."""
    latest: dict[str, dict] = {}
    for record in _read("review_queue.jsonl"):
        latest[record.get("name", "")] = record
    return [r for r in latest.values() if r.get("status") == "pending"]
