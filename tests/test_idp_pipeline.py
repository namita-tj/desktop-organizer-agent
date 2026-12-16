"""Persistence, reports, and exports for payment-document extractions."""

import csv
import json

import pytest

import main
from src import reports
from src.idp_store import append_extraction


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr("src.idp_store.LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("src.idp_memory.MEMORY_PATH", tmp_path / "memory.json")
    return tmp_path


def _seed():
    base = {"line_items": [{}], "reconciliation": {"status": "ok"}, "needs_review": False, "confidence": 1.0}
    append_extraction({"name": "a.pdf", "doc_type": "invoice",
                       "fields": {"vendor": "Acme", "invoice_id": "1", "currency": "EUR",
                                  "total_amount": 119.0, "vat_rate": 0.19},
                       "net_amount": 100.0, "vat_amount": 19.0, **base})
    append_extraction({"name": "b.pdf", "doc_type": "invoice",
                       "fields": {"vendor": "Acme", "invoice_id": "2", "currency": "EUR",
                                  "total_amount": 238.0, "vat_rate": 0.19},
                       "net_amount": 200.0, "vat_amount": 38.0, **base})
    append_extraction({"name": "c.pdf", "doc_type": "invoice",
                       "fields": {"vendor": "Bolt", "invoice_id": "3", "currency": "EUR",
                                  "total_amount": 50.0, "vat_rate": None},
                       "net_amount": None, "vat_amount": None, **base, "needs_review": True})
    append_extraction({"name": "statement.csv", "doc_type": "bank_statement",
                       "fields": {"closing_balance": 300.0, "currency": "EUR"},
                       "line_items": [], "status": "ok", "needs_review": False})
    # A later extraction replaces the earlier record for the same document.
    append_extraction({"name": "a.pdf", "doc_type": "invoice",
                       "fields": {"vendor": "Acme", "invoice_id": "1", "currency": "EUR",
                                  "total_amount": 119.0, "vat_rate": 0.19},
                       "net_amount": 100.0, "vat_amount": 19.0, **base})


class TestReports:
    def test_spend_by_vendor(self, env):
        _seed()
        assert reports.spend_by_vendor() == [
            {"vendor": "Acme", "currency": "EUR", "invoices": 2, "total": 357.0, "unverified": 0},
            {"vendor": "Bolt", "currency": "EUR", "invoices": 1, "total": 50.0, "unverified": 1},
        ]

    def test_vat_summary(self, env):
        _seed()
        assert reports.vat_summary() == [
            {"currency": "EUR", "vat_rate": "19%", "invoices": 2, "net": 300.0, "vat": 57.0, "total": 357.0},
            {"currency": "EUR", "vat_rate": "?", "invoices": 1, "net": 0.0, "vat": 0.0, "total": 50.0},
        ]

    def test_document_report_contains_payment_document_types(self, env):
        _seed()
        rows = {row["name"]: row for row in reports.build_report("documents")}
        assert rows["statement.csv"]["key_figure"] == "closing_balance"
        assert rows["statement.csv"]["value"] == 300.0
        assert rows["a.pdf"]["key_figure"] == "total_amount"

    def test_export_csv_and_json(self, env):
        _seed()
        csv_path = reports.export_rows(reports.invoice_rows(), env / "out" / "invoices.csv")
        with open(csv_path, newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert [row["invoice_id"] for row in rows] == ["1", "2", "3"]
        json_path = reports.export_rows(reports.spend_by_vendor(), env / "spend.json")
        assert json.loads(json_path.read_text())[0]["vendor"] == "Acme"
        with pytest.raises(ValueError):
            reports.export_rows([], env / "x.txt")

    def test_run_report_prints_and_exports(self, env, capsys):
        _seed()
        assert main.run_report("spend-by-vendor", str(env / "s.csv")) == 0
        output = capsys.readouterr().out
        assert "Acme" in output and "Exported 2 row(s)" in output

    def test_empty_report(self, env, capsys):
        main.run_report("invoices")
        assert "Nothing yet" in capsys.readouterr().out
