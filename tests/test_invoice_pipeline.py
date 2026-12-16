"""Invoice extraction wired into the payment agent."""

import main
from src.idp_store import load_extractions

INVOICE_TEXT = """\
Invoice No INV-42
Vendor: Acme Corp
Total Due: $250.00
VAT: 10%
Due Date: 30/12/2026
"""


def test_run_agent_extracts_invoice_without_moving_source(tmp_path, monkeypatch):
    source = tmp_path / "acme_invoice.txt"
    source.write_text(INVOICE_TEXT, encoding="utf-8")
    file_obs = {
        "name": source.name,
        "path": str(source),
        "extension": source.suffix,
        "size_bytes": source.stat().st_size,
    }
    original = source.read_bytes()
    monkeypatch.setattr("src.idp_store.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("src.idp_memory.MEMORY_PATH", tmp_path / "memory.json")
    monkeypatch.setattr(main, "observe_files", lambda path=None: [file_obs])

    main.run_agent()

    record = load_extractions()[0]
    expected_fields = {
        "vendor": "Acme Corp",
        "invoice_id": "INV-42",
        "total_amount": 250.0,
        "vat_rate": 0.1,
        "due_date": "30/12/2026",
        "currency": "USD",
    }
    assert {key: record["fields"][key] for key in expected_fields} == expected_fields
    assert record["fields"]["iban"] is None
    assert source.read_bytes() == original
    assert not (tmp_path / "Organised").exists()


def test_entity_detected_invoice_is_enriched_without_classifier_type(monkeypatch):
    extracted_fields = {"invoice_id": "INV-42"}
    calls = []
    monkeypatch.setattr(main, "extract_text", lambda file_obs, max_chars, **kwargs: INVOICE_TEXT)
    monkeypatch.setattr(main, "extract_invoice_fields", lambda text: calls.append(text) or extracted_fields)
    classification = {"entities": {"document_type": "invoice"}}

    main._attach_invoice_fields({"name": "invoice.txt"}, classification)

    assert calls == [INVOICE_TEXT]
    assert classification["invoice_fields"] == extracted_fields


def test_non_invoice_classification_skips_invoice_extraction(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "extract_invoice_fields", lambda _: calls.append(True))
    classification = {"doc_type": "bank_statement"}

    main._attach_invoice_fields({"name": "statement.csv"}, classification)

    assert calls == []
    assert "invoice_fields" not in classification
