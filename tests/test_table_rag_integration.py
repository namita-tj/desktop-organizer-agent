"""End-to-end tests against the real table-rag package (skipped when it is not installed)."""

import sqlite3

import pytest

pytest.importorskip("tablerag.ingest.structured", reason="table-rag is not installed")

from extractors.invoice import extract_invoice_fields  # noqa: E402
from extractors.invoice_tables import build_invoice_record  # noqa: E402
from src.extractor import extract_text  # noqa: E402
from src.table_rag import TableRagError, index_document  # noqa: E402
from src.tables import extract_tables, table_signals  # noqa: E402
from tests.helpers.pdfs import make_invoice_pdf  # noqa: E402


@pytest.fixture
def invoice_pdf(tmp_path):
    return make_invoice_pdf(tmp_path / "nordlicht_invoice.pdf")


def _stored_paths(db):
    with sqlite3.connect(db) as conn:
        return dict(conn.execute("SELECT doc_id, path FROM documents").fetchall())


def test_real_pdf_tables_are_read(invoice_pdf):
    found = extract_tables(invoice_pdf)
    items = next(t for t in found if "Qty" in t["headers"])
    assert [r["cells"]["Amount"] for r in items["rows"]][:2] == ["800.00", "400.00"]
    assert table_signals(found)["doc_type_hint"] == "invoice"


def test_real_pdf_invoice_reconciles(invoice_pdf):
    text = extract_text({"path": str(invoice_pdf), "extension": ".pdf"}, max_chars=20000, ascii_only=False)
    record = build_invoice_record(extract_invoice_fields(text), extract_tables(invoice_pdf))
    assert record["fields"]["total_amount"] == 1428.0
    assert record["fields"]["invoice_id"] == "INV-2026-001"
    assert record["fields"]["vendor"] == "Nordlicht GmbH"
    assert record["net_amount"] == 1200.0 and record["vat_amount"] == 228.0
    assert len(record["line_items"]) == 2
    assert record["reconciliation"]["status"] == "ok"
    assert record["needs_review"] is False
    assert record["field_sources"]["total_amount"]["page"] == 1


def test_real_pdf_with_wrong_total_goes_to_review(tmp_path):
    pdf = make_invoice_pdf(tmp_path / "bad_invoice.pdf", total="1,482.00")
    text = extract_text({"path": str(pdf), "extension": ".pdf"}, max_chars=20000, ascii_only=False)
    record = build_invoice_record(extract_invoice_fields(text), extract_tables(pdf))
    assert record["reconciliation"]["status"] == "mismatch"
    assert record["needs_review"] is True
    assert any("net + VAT = total" in reason for reason in record["review_reasons"])


def test_index_document_records_current_path(invoice_pdf, tmp_path):
    db = tmp_path / "index.db"
    first = index_document(invoice_pdf, db)
    assert first["status"] == "added" and first["tables"] >= 2

    moved = tmp_path / "Organised" / "Documents" / invoice_pdf.name
    moved.parent.mkdir(parents=True)
    invoice_pdf.rename(moved)
    second = index_document(moved, db)
    assert second["status"] == "replaced"
    assert _stored_paths(db) == {"nordlicht_invoice": str(moved.resolve())}


def test_index_document_rejects_non_pdf(tmp_path):
    with pytest.raises(TableRagError):
        index_document(tmp_path / "notes.txt", tmp_path / "index.db")
