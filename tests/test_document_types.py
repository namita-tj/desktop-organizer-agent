"""Schema-driven extraction for invoices and bank statements."""

import pytest

from extractors import engine
from extractors.engine import apply_corrections, extract, get_schema, load_schemas, match_label, parse_money


def table(headers, rows, table_id="d:t1"):
    return {"table_id": table_id, "title": "", "context": "", "headers": headers, "pages": [1], "source": "csv",
            "rows": [{"row_id": f"{table_id}:r{i}", "page": 1, "label": r[0], "cells": dict(zip(headers, r))}
                     for i, r in enumerate(rows, 1)]}


VALID_IBAN = "DE89 3704 0044 0532 0130 00"


class TestSchemas:
    def test_all_types_load(self):
        assert sorted(load_schemas()) == ["bank_statement", "invoice"]

    def test_unknown_type(self):
        assert get_schema("contract") is None
        assert get_schema("receipt") is None
        assert get_schema("payslip") is None

    def test_schema_with_unknown_check_is_rejected(self, tmp_path, monkeypatch):
        (tmp_path / "bad.yaml").write_text("doc_type: bad\nchecks: [no_such_check]\n")
        monkeypatch.setattr(engine, "SCHEMA_DIR", tmp_path)
        engine.load_schemas.cache_clear()
        try:
            with pytest.raises(ValueError, match="no_such_check"):
                load_schemas()
        finally:
            monkeypatch.undo()
            engine.load_schemas.cache_clear()

    def test_two_header_labels_mean_header_style(self):
        schema = get_schema("invoice")
        record = extract(schema, [table(["Due Date", "Vendor"], [["09/08/2027", "Blue Harbor Ltd"]])])
        assert record["fields"]["due_date"] == "09/08/2027"
        assert record["fields"]["vendor"] == "Blue Harbor Ltd"

    def test_dates_are_not_money(self):
        assert parse_money("01.03.2026") is None and parse_money("09/08/2027") is None


class TestBankStatement:
    schema = staticmethod(lambda: get_schema("bank_statement"))

    def statement(self, closing="1,170.00", balance_3="1,170.00", iban=VALID_IBAN):
        meta = table(["Account holder", "Max Mustermann"], [["IBAN", iban], ["Statement period", "March 2026"]])
        tx = table(["Date", "Description", "Debit", "Credit", "Balance"], [
            ["", "Opening balance", "", "", "1,000.00"],
            ["01.03.2026", "Salary", "", "2,500.00", "3,500.00"],
            ["02.03.2026", "Rent", "1,200.00", "", "2,300.00"],
            ["05.03.2026", "Supermarket", "1,130.00", "", balance_3],
            ["", "Closing balance", "", "", closing],
        ], table_id="d:t2")
        return [meta, tx]

    def test_fields_and_transactions(self):
        record = extract(self.schema(), self.statement())
        f = record["fields"]
        assert (f["account_holder"], f["iban"], f["statement_period"]) == ("Max Mustermann", VALID_IBAN, "March 2026")
        assert (f["opening_balance"], f["closing_balance"]) == (1000.0, 1170.0)
        assert [(t["date"], t["debit"], t["credit"]) for t in record["line_items"]] == [
            ("01.03.2026", None, 2500.0), ("02.03.2026", 1200.0, None), ("05.03.2026", 1130.0, None)]
        assert record["status"] == "ok" and record["needs_review"] is False

    def test_wrong_closing_balance(self):
        record = extract(self.schema(), self.statement(closing="1,270.00"))
        assert record["status"] == "mismatch"
        assert "opening + credits - debits = closing" in record["review_reasons"][0]

    def test_broken_running_balance_names_the_row(self):
        record = extract(self.schema(), self.statement(balance_3="1,180.00"))
        failed = [c["name"] for c in record["checks"] if not c["ok"]]
        assert any("Supermarket" in name for name in failed)

    def test_invalid_iban_goes_to_review(self):
        record = extract(self.schema(), self.statement(iban="DE00 3704 0044 0532 0130 00"))
        assert record["status"] == "ok"
        assert any("checksum" in r for r in record["review_reasons"])
        assert record["confidence"] <= 0.5

    def test_signed_amount_column_german(self):
        tx = table(["Datum", "Buchungstext", "Betrag", "Kontostand"], [
            ["01.03.2026", "Gehalt", "2.500,00", "3.500,00"],
            ["02.03.2026", "Miete", "-1.200,00", "2.300,00"],
        ])
        summary = table(["Anfangssaldo", "1.000,00"], [["Endsaldo", "2.300,00"]], table_id="d:t2")
        record = extract(self.schema(), [tx, summary])
        assert [(t["credit"], t["debit"]) for t in record["line_items"]] == [(2500.0, None), (None, 1200.0)]
        assert record["status"] == "ok"

    def test_missing_balances(self):
        record = extract(self.schema(), [table(["Date", "Description", "Amount"], [["1.1.", "x", "5"]])])
        assert "missing required field(s): opening_balance, closing_balance" in record["review_reasons"]

    def test_iban_from_text(self):
        record = extract(self.schema(), [], text=f"Kontoauszug IBAN: {VALID_IBAN} Anfangssaldo: 10,00")
        assert record["fields"]["iban"].replace(" ", "") == VALID_IBAN.replace(" ", "")
        assert record["fields"]["opening_balance"] == 10.0


class TestCorrections:
    def test_corrections_rerun_checks_and_close_review(self):
        schema = get_schema("bank_statement")
        tx = table(["Date", "Description", "Debit", "Credit", "Balance"], [
            ["", "Opening balance", "", "", "1,000.00"],
            ["01.03.2026", "Rent", "100.00", "", "900.00"],
            ["", "Closing balance", "", "", "800.00"],
        ])
        record = extract(schema, [tx])
        fixed = apply_corrections(schema, record, {"closing_balance": "900.00"})
        assert fixed["fields"]["closing_balance"] == 900.0
        assert fixed["status"] == "ok" and fixed["needs_review"] is False
        assert fixed["field_sources"]["closing_balance"] == {"method": "human"}


@pytest.mark.parametrize("label,field", [
    ("Opening balance", "opening_balance"), ("Neuer Saldo", "closing_balance"), ("Summe Haben", "total_credits"),
    ("Invoice No", "invoice_id"), ("Zahlbar bis", "due_date"),
])
def test_label_rules(label, field):
    schemas = load_schemas()
    assert any(match_label(s, label) == field for s in schemas.values())
