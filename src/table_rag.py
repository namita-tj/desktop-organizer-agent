"""Local adapter for invoking the table-rag command-line tool.

This module deliberately uses a separate table-rag executable instead of importing
its package, because table-rag requires Python 3.11+ while this project supports
Python 3.10.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


DEFAULT_DB = Path("table-rag-index.db")
DEFAULT_COMMAND = os.environ.get("TABLE_RAG_COMMAND", "tablerag")


class TableRagError(RuntimeError):
    """Raised when table-rag is unavailable or returns invalid data."""


def _run(command: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise TableRagError(
            "table-rag executable was not found. Install table-rag in a Python 3.11+ "
            "environment and make 'tablerag' available on PATH (or set TABLE_RAG_COMMAND)."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise TableRagError("table-rag timed out") from exc


def index_pdfs(paths: list[Path | str], db: Path | str = DEFAULT_DB,
               command: str = DEFAULT_COMMAND) -> dict:
    """Index one or more PDFs/folders through table-rag."""
    db_path = Path(db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    cli = [command, "index", *[str(Path(path)) for path in paths], "--db", str(db_path)]
    result = _run(cli)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise TableRagError(detail)

    return {
        "status": "indexed",
        "db": str(db_path),
        "paths": [str(Path(path)) for path in paths],
        "output": result.stdout.strip(),
    }


def ask_pdf(question: str, pdf: Path | str, db: Path | str = DEFAULT_DB,
            command: str = DEFAULT_COMMAND) -> dict:
    """Ask one document a table-grounded question and return parsed JSON provenance."""
    pdf_path = Path(pdf)
    if not pdf_path.is_file():
        raise TableRagError(f"PDF not found: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise TableRagError(f"table-rag only accepts PDF files: {pdf_path}")

    db_path = Path(db)
    cli = [
        command,
        "ask",
        question,
        "--db",
        str(db_path),
        "--doc",
        pdf_path.stem,
        "--json",
    ]
    result = _run(cli)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise TableRagError(detail)

    try:
        parsed = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise TableRagError("table-rag returned output that was not valid JSON") from exc

    if not isinstance(parsed, dict):
        raise TableRagError("table-rag returned an unexpected JSON result")

    return {
        "question": parsed.get("question", question),
        "answer": parsed.get("answer", "NOT FOUND"),
        "how": parsed.get("how", "unknown"),
        "source": parsed.get("source", []),
        "explanation": parsed.get("explanation"),
        "document": str(pdf_path),
        "db": str(db_path),
    }


def write_table_rag_audit(entry: dict, log_path: Optional[Path | str] = None) -> None:
    """Append one table-rag operation to a JSON Lines audit log."""
    path = Path(log_path) if log_path is not None else Path(__file__).parent.parent / "logs" / "table-rag.log"
    path.parent.mkdir(parents=True, exist_ok=True)

    record = dict(entry)
    record.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def print_table_rag_result(result: dict) -> None:
    """Print a table-rag answer with its provenance."""
    print("\n── table-rag ─────────────────────────────")
    print(f"  Question: {result['question']}")
    print(f"  Answer:   {result['answer']}")
    print(f"  Route:    {result.get('how', 'unknown')}")
    if result.get("explanation"):
        print(f"  Because:  {result['explanation']}")

    sources = result.get("source", [])
    if sources:
        print("  Sources:")
        for source in sources:
            if "row" in source:
                print(f"    {source.get('document')}, page {source.get('page')}, {source.get('table') or 'table'}")
                cells = source.get("cells", {})
                if cells:
                    print("      " + "; ".join(f"{key}: {value}" for key, value in cells.items() if value))
            else:
                print(f"    {source.get('document')}, pages {source.get('pages')}")
    else:
        print("  Sources:  none")
    print("─────────────────────────────────────────\n")
