"""Recognition tests for the two supported payment-document types."""

from unittest.mock import patch

from src.classifier import classify_file


def test_invoice_filename_is_recognized_without_a_model():
    with patch("src.classifier._call_llm") as call_model:
        result = classify_file({"name": "invoice_4521.pdf", "extension": ".pdf", "size_bytes": 100})
    assert result["doc_type"] == "invoice"
    assert result["method"] == "rules"
    call_model.assert_not_called()


def test_bank_statement_table_hint_is_recognized_without_a_model(monkeypatch, tmp_path):
    path = tmp_path / "export.csv"
    path.write_text("Date,Description,Debit,Credit,Balance\n")
    tables = [{"table_id": "d:t1", "title": "", "headers": ["Date", "Description", "Debit", "Credit", "Balance"],
               "pages": [1], "source": "csv", "rows": []}]
    monkeypatch.setattr("src.classifier.extract_text", lambda _: "")
    monkeypatch.setattr("src.classifier.extract_tables", lambda _: tables)
    monkeypatch.setattr("src.classifier.extract_entities", lambda _: {"document_type": "unknown"})
    with patch("src.classifier._call_llm") as call_model:
        result = classify_file({"name": path.name, "path": str(path), "extension": ".csv", "size_bytes": 100})
    assert result["doc_type"] == "bank_statement"
    assert result["table_signals"]["doc_type_hint"] == "bank_statement"
    call_model.assert_not_called()


def test_ambiguous_supported_document_uses_local_classifier(monkeypatch, tmp_path):
    path = tmp_path / "document.pdf"
    path.write_bytes(b"pdf")
    monkeypatch.setattr("src.classifier.extract_text", lambda _: "payment due 150 EUR")
    monkeypatch.setattr("src.classifier.extract_tables", lambda _: [])
    monkeypatch.setattr("src.classifier.extract_entities",
                        lambda _: {"document_type": "unknown", "is_sensitive": False})
    monkeypatch.setattr("src.classifier._call_llm",
                        lambda _: {"doc_type": "invoice", "confidence": 0.91, "reasoning": "invoice payment"})
    result = classify_file({"name": path.name, "path": str(path), "extension": ".pdf", "size_bytes": 100})
    assert result["doc_type"] == "invoice"
    assert result["confidence"] == 0.91 and result["method"] == "llm"


def test_unsupported_type_from_model_is_rejected(monkeypatch, tmp_path):
    path = tmp_path / "document.pdf"
    path.write_bytes(b"pdf")
    monkeypatch.setattr("src.classifier.extract_text", lambda _: "text")
    monkeypatch.setattr("src.classifier.extract_tables", lambda _: [])
    monkeypatch.setattr("src.classifier.extract_entities", lambda _: {})
    monkeypatch.setattr("src.classifier._call_llm",
                        lambda _: {"doc_type": "receipt", "confidence": 1.0, "reasoning": "receipt"})
    result = classify_file({"name": path.name, "path": str(path), "extension": ".pdf", "size_bytes": 100})
    assert result["doc_type"] == "unknown"


def test_unsupported_file_extension_is_never_classified_as_payment_document():
    with patch("src.classifier._call_llm") as call_model:
        result = classify_file({"name": "invoice.png", "extension": ".png", "size_bytes": 100})
    assert result["doc_type"] == "unknown"
    call_model.assert_not_called()


def test_unrelated_pdf_does_not_wait_for_local_model(monkeypatch, tmp_path):
    path = tmp_path / "meeting-notes.pdf"
    path.write_bytes(b"pdf")
    monkeypatch.setattr("src.classifier.extract_text", lambda _: "Team meeting notes and action items")
    monkeypatch.setattr("src.classifier.extract_tables", lambda _: [])
    monkeypatch.setattr("src.classifier.extract_entities", lambda _: {"document_type": "unknown"})

    def fail(_):
        raise AssertionError("model called for an unrelated document")

    monkeypatch.setattr("src.classifier._call_llm", fail)
    result = classify_file({"name": path.name, "path": str(path), "extension": ".pdf", "size_bytes": 100})
    assert result["doc_type"] == "unknown"
