"""Bank-statement extraction, checks and human review in the payment pipeline."""

import csv

import pytest

import main
from src import reports
from src.idp_store import load_extractions, pending_reviews

ROWS = [["Date", "Description", "Debit", "Credit", "Balance"],
        ["", "Opening balance", "", "", "1,000.00"],
        ["01.03.2026", "Salary", "", "2,500.00", "3,500.00"],
        ["02.03.2026", "Rent", "1,200.00", "", "2,300.00"],
        ["", "Closing balance", "", "", "2,300.00"]]


@pytest.fixture
def env(tmp_path, monkeypatch):
    folder = tmp_path / "Documents"
    folder.mkdir()
    monkeypatch.setattr("src.idp_store.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("src.idp_memory.MEMORY_PATH", tmp_path / "memory.json")
    monkeypatch.setattr("src.classifier._call_llm", lambda _: None)
    return {"folder": folder, "tmp": tmp_path, "monkeypatch": monkeypatch}


def _run(env, files, **kwargs):
    observations = [{"name": f.name, "path": str(f), "extension": f.suffix, "size_bytes": f.stat().st_size}
                    for f in files]
    env["monkeypatch"].setattr(main, "observe_files", lambda path=None: [dict(o) for o in observations])
    main.run_agent(**kwargs)


def _csv(path, rows):
    with open(path, "w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return path


def test_bank_statement_csv_is_extracted_and_source_is_unchanged(env):
    statement = _csv(env["folder"] / "statement_march.csv", ROWS)
    original = statement.read_bytes()
    _run(env, [statement])
    record = load_extractions()[0]
    assert record["doc_type"] == "bank_statement"
    assert record["status"] == "ok"
    assert record["fields"]["closing_balance"] == 2300.0
    assert record["is_sensitive"] is True
    assert len(record["line_items"]) == 2
    assert statement.read_bytes() == original
    assert not (env["folder"] / "Organised").exists()


def test_broken_statement_goes_to_review(env):
    rows = [row[:] for row in ROWS]
    rows[-1][-1] = "2,400.00"
    _run(env, [_csv(env["folder"] / "statement.csv", rows)])
    pending = pending_reviews()
    assert pending[0]["doc_type"] == "bank_statement"
    assert "opening + credits - debits = closing" in pending[0]["reasons"][0]


def test_human_review_corrects_statement_and_closes_queue(env, monkeypatch):
    rows = [row[:] for row in ROWS]
    rows[-1][-1] = "2,400.00"
    answers = iter(["e", "", "", "", "", "2300", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    _run(env, [_csv(env["folder"] / "statement.csv", rows)], collect_feedback=True)
    record = load_extractions()[0]
    assert record["reviewed_by"] == "human"
    assert record["fields"]["closing_balance"] == 2300.0
    assert pending_reviews() == []


def test_document_report_includes_supported_types(env):
    _run(env, [_csv(env["folder"] / "statement.csv", ROWS)])
    rows = reports.build_report("documents")
    assert rows[0]["doc_type"] == "bank_statement"
    assert (rows[0]["key_figure"], rows[0]["value"], rows[0]["check"]) == ("closing_balance", 2300.0, "ok")
    assert reports.build_report("invoices") == []


@pytest.mark.parametrize("classification,expected", [
    ({"doc_type": "invoice"}, "invoice"),
    ({"doc_type": "bank_statement"}, "bank_statement"),
    ({"entities": {"document_type": "payslip"}}, None),
    ({"entities": {"document_type": "receipt"}}, None),
    ({"entities": {"document_type": "unknown"}}, None),
])
def test_document_type_mapping(classification, expected):
    assert main.document_type(classification) == expected
