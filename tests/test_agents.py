"""The repair agent runtime, its payment-document repair flow, and payment matching."""

import json

import pytest
from langchain_core.messages import AIMessage

from src.agents import pipeline as agents
from src.agents.runtime import (
    AgentContext,
    AgentError,
    AgentSpec,
    ScriptedModel,
    call,
    get_agent,
    load_agents,
    parse_agent,
    run,
    tool,
)
from src.idp_store import append_extraction


def say(text):
    return AIMessage(content=text)


def act(*calls):
    return AIMessage(content="", tool_calls=list(calls))


def tool_results(model) -> list[str]:
    return [message.content for message in model.seen[-1] if message.__class__.__name__ == "ToolMessage"]


@pytest.fixture(autouse=True)
def logs(tmp_path, monkeypatch):
    monkeypatch.setattr("src.idp_store.LOG_DIR", tmp_path / "logs")
    return tmp_path / "logs"


class TestDefinitions:
    def test_only_repair_agent_is_loaded(self):
        found = load_agents()
        assert set(found) == {"repair"}
        assert found["repair"].role and found["repair"].trigger and found["repair"].instructions

    def test_missing_front_matter(self):
        with pytest.raises(AgentError, match="front matter"):
            parse_agent("just text")

    def test_missing_role(self):
        with pytest.raises(AgentError, match="role"):
            parse_agent("---\nname: x\ntrigger: t\ntools: [show_problem]\n---\nhi")

    def test_unknown_tool(self):
        with pytest.raises(AgentError, match="unknown tools"):
            parse_agent("---\nname: x\nrole: r\ntrigger: t\ntools: [not_a_tool]\n---\nhi")


class TestRuntime:
    def test_tools_outside_the_agent_contract_are_refused(self):
        model = ScriptedModel([act(call("draft_email", to="x", subject="s", body="b")), say("ok")])
        result = run(get_agent("repair"), "repair", AgentContext(document={"name": "x"}), model=model)
        assert "may not use 'draft_email'" in result.steps[0]["result"]

    def test_writes_need_approval(self):
        @tool("test_write", "test-only write", writes="outbox")
        def test_write(ctx):
            ctx.data["written"] = True
            return "written"

        spec = AgentSpec("test", "test", "test", ["test_write"], "outbox", True, 2, "test")
        model = ScriptedModel([act(call("test_write")), say("done")])
        result = run(spec, "task", AgentContext(approve=lambda *_: False), model=model)
        assert result.steps[0]["result"].startswith("declined")
        assert "written" not in result.data

    def test_step_limit(self):
        model = ScriptedModel([act(call("show_problem"))] * 20)
        result = run(get_agent("repair"), "loop forever", AgentContext(), model=model)
        assert result.status == "max_steps" and len(result.steps) == get_agent("repair").max_steps

    def test_unreachable_model(self):
        class Down:
            def bind_tools(self, tools):
                return self

            def invoke(self, messages):
                raise ConnectionError("refused")

        result = run(get_agent("repair"), "q", AgentContext(), model=Down())
        assert result.status == "unavailable"
        with pytest.raises(agents.AgentsUnavailable):
            agents._check(result)

    def test_bad_arguments_are_reported_not_raised(self):
        model = ScriptedModel([act(call("show_table")), say("sorry")])
        result = run(get_agent("repair"), "q", AgentContext(document={"tables": []}), model=model)
        assert result.steps[0]["result"].startswith("error: wrong arguments")

    def test_runs_are_logged(self, logs):
        run(get_agent("repair"), "q", AgentContext(), model=ScriptedModel([say("answer")]))
        entry = json.loads((logs / "agents.jsonl").read_text().splitlines()[-1])
        assert entry["agent"] == "repair" and entry["status"] == "done"

    def test_no_tool_writes_memory(self):
        from src.agents.runtime import TOOLS

        assert not any("memory" in name for name in TOOLS)


def invoice_document(total="1,428.00", tables=True):
    from src.tables import tables_from_ingest
    from tests.helpers.fake_tablerag import invoice_ingest

    tables_ = tables_from_ingest(invoice_ingest(total=total)) if tables else []
    text = ("Invoice No: INV-2026-001\nSubtotal 1,200.00\nVAT 19% 228.00\n"
            f"Total Due {total}\nVendor: Nordlicht GmbH")
    return tables_, text


def repair_case(total="1,428.00", tables=True):
    from extractors.invoice import extract_invoice_fields
    from extractors.invoice_tables import build_invoice_record

    tables_, text = invoice_document(total, tables)
    regex = {**extract_invoice_fields(""), "invoice_id": "INV-2026-001"}
    classification = {"invoice_extraction": build_invoice_record(regex, tables_), "invoice_fields": regex}
    return classification, tables_, text


class TestRepairAgent:
    def test_fixes_misread_values_only_when_checks_pass(self):
        classification, tables, text = repair_case(tables=False)
        assert agents.needs_repair(classification["invoice_extraction"])
        model = ScriptedModel([
            act(call("show_problem")),
            act(call("search_text", query="total")),
            act(call("try_values", values={"total_amount": "1,428.00", "net_amount": "1,200.00",
                                           "vat_amount": "228.00"})),
            act(call("propose_fix", values={"total_amount": "1,428.00", "net_amount": "1,200.00",
                                            "vat_amount": "228.00"},
                     explanation="The totals are printed as text lines.")),
            say("Fixed: totals read from the text."),
        ])
        outcome = agents.repair_document({"name": "inv.pdf"}, classification, tables, text, model=model)
        record = classification["invoice_extraction"]
        assert outcome["fixed"] and not record["needs_review"]
        assert record["fields"]["total_amount"] == 1428.0
        assert record["reconciliation"]["status"] == "ok"
        assert record["field_sources"]["total_amount"] == {"method": "agent", "agent": "repair"}
        assert classification["invoice_fields"]["total_amount"] == 1428.0
        assert '"accepted": true' in tool_results(model)[2]

    def test_rejects_values_not_printed(self):
        classification, tables, text = repair_case(tables=False)
        model = ScriptedModel([
            act(call("propose_fix", values={"total_amount": "1,500.00"}, explanation="looks right")),
            say("I could not fix it."),
        ])
        outcome = agents.repair_document({"name": "inv.pdf"}, classification, tables, text, model=model)
        assert not outcome["fixed"] and classification["invoice_extraction"]["needs_review"]
        assert "not printed in the document" in tool_results(model)[0]

    def test_does_not_paper_over_a_genuinely_wrong_invoice(self):
        classification, tables, text = repair_case(total="1,482.00")
        model = ScriptedModel([
            act(call("propose_fix", values={"total_amount": "1,428.00"}, explanation="sum of net and VAT")),
            say("The printed total 1,482.00 disagrees with net + VAT (1,428.00)."),
        ])
        outcome = agents.repair_document({"name": "inv.pdf"}, classification, tables,
                                         text.replace("1,428.00", "1,482.00"), model=model)
        record = classification["invoice_extraction"]
        assert not outcome["fixed"] and record["needs_review"]
        assert "1,482.00 disagrees" in record["agent"]["explanation"]

    def test_unknown_fields_are_rejected(self):
        classification, tables, text = repair_case(tables=False)
        model = ScriptedModel([act(call("try_values", values={"discount": "5"})), say("no")])
        agents.repair_document({"name": "inv.pdf"}, classification, tables, text, model=model)
        assert "discount" in tool_results(model)[0]

    def test_verify_goal_requires_checks_to_run(self):
        classification, tables, text = repair_case(tables=False)
        record = classification["invoice_extraction"]
        record["fields"]["total_amount"] = 1428.0
        record.update(needs_review=False, review_reasons=[])
        assert agents.repair_goal(record) == "verify"
        model = ScriptedModel([
            act(call("propose_fix", values={"vendor": "Nordlicht GmbH"}, explanation="vendor")),
            act(call("propose_fix", values={"net_amount": "1,200.00", "vat_amount": "228.00"},
                     explanation="totals")),
            say("Verified."),
        ])
        outcome = agents.repair_document({"name": "inv.pdf"}, classification, tables, text, model=model)
        assert '"checks_did_not_run": true' in tool_results(model)[0]
        assert outcome["fixed"] and record["reconciliation"]["status"] == "ok"

    def test_documents_that_are_fine_are_left_alone(self):
        classification, tables, text = repair_case()
        assert agents.repair_document({"name": "inv.pdf"}, classification, tables, text,
                                      model=ScriptedModel([])) is None

    def test_duplicates_alone_are_not_repaired(self):
        classification, tables, text = repair_case()
        record = classification["invoice_extraction"]
        record.update(needs_review=True, review_reasons=["possible duplicate of a.pdf (identical file)"])
        assert not agents.needs_repair(record)

    def test_repairs_bank_statement_balance(self):
        from extractors.engine import extract, get_schema

        headers = ["Date", "Description", "Debit", "Credit", "Balance"]
        rows = [["", "Opening balance", "", "", "1,000.00"],
                ["01.03.2026", "Rent", "100.00", "", "900.00"],
                ["", "Closing balance", "", "", "800.00"]]
        table = {"table_id": "statement:t1", "title": "", "context": "", "headers": headers,
                 "pages": [1], "source": "csv",
                 "rows": [{"row_id": f"statement:t1:r{i}", "page": 1, "label": row[0],
                           "cells": dict(zip(headers, row, strict=True))}
                          for i, row in enumerate(rows, 1)]}
        record = extract(get_schema("bank_statement"), [table])
        classification = {"document_extraction": record}
        model = ScriptedModel([
            act(call("propose_fix", values={"closing_balance": "900.00"},
                     explanation="The printed closing balance matches the running balance.")),
            say("Corrected the closing balance."),
        ])

        outcome = agents.repair_document({"name": "statement.csv"}, classification, [table], "", model=model)

        assert outcome["fixed"]
        assert record["fields"]["closing_balance"] == 900.0
        assert record["status"] == "ok" and not record["needs_review"]


def seed_documents():
    append_extraction({"name": "nordlicht.pdf", "doc_type": "invoice", "line_items": [], "needs_review": False,
                       "fields": {"vendor": "Nordlicht GmbH", "invoice_id": "INV-1", "total_amount": 1428.0,
                                  "currency": "EUR", "due_date": "20.12.2026"}})
    append_extraction({"name": "acme.pdf", "doc_type": "invoice", "line_items": [], "needs_review": True,
                       "review_reasons": ["numbers do not add up: net + VAT = total"],
                       "fields": {"vendor": "Acme Tools AG", "invoice_id": "INV-2", "total_amount": 99.0,
                                  "currency": "EUR", "due_date": "18.12.2026"}})
    append_extraction({"name": "helix.pdf", "doc_type": "invoice", "line_items": [], "needs_review": False,
                       "fields": {"vendor": "Helix Software GmbH", "invoice_id": "INV-3", "total_amount": 50.0,
                                  "currency": "EUR", "due_date": "01.03.2027"}})
    append_extraction({"name": "statement.csv", "doc_type": "bank_statement", "fields": {}, "line_items": [
        {"date": "05.12.2026", "description": "Ueberweisung Nordlicht GmbH INV-1", "debit": 1428.0, "credit": None},
        {"date": "06.12.2026", "description": "Kartenzahlung", "debit": 50.0, "credit": None},
        {"date": "07.12.2026", "description": "Gehalt", "debit": None, "credit": 3000.0}]})


class TestMatching:
    def test_paid_possible_and_unpaid(self):
        from src.matching import match_payments

        seed_documents()
        rows = {row["invoice"]: row for row in match_payments()}
        assert rows["nordlicht.pdf"]["status"] == "paid"
        assert rows["nordlicht.pdf"]["payment_date"] == "05.12.2026"
        assert rows["helix.pdf"]["status"] == "possible"
        assert rows["acme.pdf"]["status"] == "unpaid"

    def test_each_payment_settles_one_invoice(self):
        from src.matching import match_payments

        seed_documents()
        append_extraction({"name": "nordlicht_copy.pdf", "doc_type": "invoice", "line_items": [],
                           "fields": {"vendor": "Nordlicht GmbH", "invoice_id": "INV-9", "total_amount": 1428.0}})
        rows = {row["invoice"]: row["status"] for row in match_payments()}
        assert sorted(rows[name] for name in ("nordlicht.pdf", "nordlicht_copy.pdf")) == ["paid", "unpaid"]

    def test_payments_report(self):
        from src.reports import build_report

        seed_documents()
        assert len(build_report("payments")) == 3
