"""
extractor.py — Document extraction adapter for the Desktop Organiser Agent.

PDF table and text ingestion is delegated to table-rag. DOCX, XLSX, CSV,
plain text and scanned-PDF OCR remain local format adapters.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path


def extract_text(file_obs: dict, max_chars: int = 2000) -> str:
    """Backward-compatible extractor for the classifier pipeline."""
    if "path" not in file_obs:
        return ""

    path = Path(file_obs["path"])
    ext = str(file_obs.get("extension") or path.suffix).lower()

    try:
        if ext == ".pdf":
            text = _extract_pdf(path, max_chars)
        elif ext == ".docx":
            text = _extract_docx(path, max_chars)
        elif ext == ".xlsx":
            text = _extract_xlsx(path, max_chars)
        elif ext == ".csv":
            text = _extract_csv(path, max_chars)
        elif ext in (".txt", ".md"):
            text = path.read_text(encoding="utf-8", errors="replace")[:max_chars]
        else:
            text = ""
        return _clean_text(text)[:max_chars]
    except Exception:
        return ""


def extract_document(file_obs: dict, max_chars: int = 20000) -> dict:
    """Return text plus table metadata in a stable extraction envelope."""
    path_value = file_obs.get("path")
    path = Path(path_value) if path_value else None
    extension = str(file_obs.get("extension") or (path.suffix if path else "")).lower()

    envelope = {
        "path": str(path) if path else None,
        "file_type": extension.lstrip("."),
        "text": "",
        "tables": [],
        "status": "unsupported",
        "error": None,
    }

    if path is None:
        envelope.update(status="error", error="file observation has no path")
        return envelope

    supported = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md"}
    if extension not in supported:
        envelope["error"] = f"unsupported file type: {extension or '(none)'}"
        return envelope

    envelope["status"] = "ok"
    envelope["text"] = extract_text(file_obs, max_chars=max_chars)
    if not envelope["text"]:
        envelope["status"] = "empty"

    if extension == ".pdf":
        try:
            ingest = _table_rag_ingest(path)
            if ingest is not None:
                envelope["tables"] = [
                    {
                        "table_id": table.table_id,
                        "title": table.title,
                        "context": table.context,
                        "headers": list(table.headers),
                        "pages": list(table.pages),
                        "rows": [
                            {
                                "row_id": row.row_id,
                                "page": row.page,
                                "label": row.label,
                                "cells": dict(row.cells),
                            }
                            for row in table.rows
                        ],
                    }
                    for table in ingest.tables
                ]
                if envelope["text"] or envelope["tables"]:
                    envelope["status"] = "ok"
            else:
                if envelope["text"]:
                    envelope["status"] = "partial"
                else:
                    envelope["status"] = "empty"
        except Exception as exc:
            envelope["error"] = f"table-rag extraction failed: {exc}"
            envelope["status"] = "partial" if envelope["text"] else "error"

    return envelope


def _table_rag_ingest(path: Path):
    """Call table-rag's public structured-ingestion interface when available."""
    try:
        from tablerag.ingest.structured import ingest_structured
    except (ImportError, ModuleNotFoundError):
        return None
    return ingest_structured(path)


def _extract_pdf(path: Path, max_chars: int) -> str:
    """Primary: table-rag. Fallback: the existing PyMuPDF text/OCR reader."""
    try:
        ingest = _table_rag_ingest(path)
        if ingest is not None:
            parts = [chunk.text for chunk in ingest.chunks if chunk.text]
            text = "\n".join(parts)
            if text:
                return text[:max_chars]
    except Exception:
        pass
    return _extract_pdf_legacy(path, max_chars)


def _extract_pdf_legacy(path: Path, max_chars: int) -> str:
    import fitz

    doc = fitz.open(path)
    chunks = []
    try:
        for page in doc:
            blocks = page.get_text("blocks")
            if blocks:
                blocks = sorted(blocks, key=lambda block: (block[1], block[0]))
                page_text = "\n".join(block[4] for block in blocks)
            else:
                page_text = _ocr_page(page)
            chunks.append(page_text)
            if sum(len(chunk) for chunk in chunks) >= max_chars:
                break
    finally:
        doc.close()
    return "\n".join(chunks)


def _ocr_page(page) -> str:
    try:
        import io
        import pytesseract
        from PIL import Image

        pix = page.get_pixmap()
        image = Image.open(io.BytesIO(pix.tobytes()))
        return pytesseract.image_to_string(image)
    except Exception:
        return ""


def _extract_docx(path: Path, max_chars: int) -> str:
    from docx import Document

    doc = Document(path)
    return "\n".join(paragraph.text for paragraph in doc.paragraphs)[:max_chars]


def _extract_xlsx(path: Path, max_chars: int) -> str:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook.active
        rows = []
        for index, row in enumerate(worksheet.iter_rows(values_only=True)):
            if index > 20:
                break
            row_text = " | ".join(str(value) for value in row if value is not None)
            if row_text.strip():
                rows.append(row_text)
        return "\n".join(rows)[:max_chars]
    finally:
        workbook.close()


def _extract_csv(path: Path, max_chars: int) -> str:
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        rows = []
        for index, row in enumerate(csv.reader(handle)):
            if index > 20:
                break
            row_text = " | ".join(value for value in row if value)
            if row_text.strip():
                rows.append(row_text)
    return "\n".join(rows)[:max_chars]


def _clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^\x00-\x7F]+", " ", text)
    return text.strip()


def detect_document_type(text: str) -> str:
    """Lightweight heuristic pre-classifier retained for backward compatibility."""
    lowered = text.lower()
    if "invoice" in lowered:
        return "invoice"
    if "contract" in lowered:
        return "contract"
    if "curriculum vitae" in lowered or "resume" in lowered:
        return "resume"
    if "report" in lowered:
        return "report"
    return "unknown"
