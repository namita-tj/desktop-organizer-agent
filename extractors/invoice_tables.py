"""
invoice_tables.py — Table-grounded invoice extraction (the IDP layer).

Regex over flattened text is fragile: "Subtotal" also contains "Total", and table-rag
keeps table content out of the page text. This module reads invoices the way a person
does, from the tables:

1. **Line items** come from the table with description / quantity / price / amount
   columns, each with its page, table and row id.
2. **Totals** (net, VAT, total) and header fields (invoice number, due date, vendor)
   come from labelled table rows, such as "Subtotal | 1,200.00" or
   "Invoice No | INV-2026-001".
3. **Reconciliation** checks that the numbers add up: every line's quantity x unit price
   equals its amount, the line items add up to the net amount, and net + VAT equals the
   total. A mismatch sends the invoice to human review.
4. **Provenance**: every field records where it came from (table row, table-rag answer,
   regex or derived) and how confident the pipeline is. A field the regex and the
   tables disagree on is recorded as a conflict; the table value wins.
5. **Fallback**: fields that neither regex nor table rows found can be asked of the
   document through table-rag (``ask_fn``), keeping table-rag's source as evidence.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from extractors.invoice import _parse_amount, extract_currency
from src.tables import provenance

# How much each kind of evidence is trusted (used for routing to review).
CONFIDENCE = {"table": 0.95, "table-rag": 0.85, "derived": 0.8, "regex": 0.7, "llm": 0.6, "human": 1.0}
REQUIRED_FIELDS = ("invoice_id", "total_amount")
REVIEW_CONFIDENCE = 0.65

ASK_QUESTIONS = {
    "total_amount": "What is the total amount due?",
    "invoice_id": "What is the invoice number?",
    "due_date": "What is the payment due date?",
    "vendor": "Who is the vendor or supplier?",
}

AskFn = Callable[[str, str], Optional[dict]]


class LineItem(BaseModel):
    description: str = ""
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None
    page: Optional[int] = None
    row: Optional[str] = None


class ReconciliationCheck(BaseModel):
    name: str
    ok: bool
    expected: float
    actual: float
    difference: float


class Reconciliation(BaseModel):
    status: str = "insufficient_data"  # ok | mismatch | insufficient_data
    line_items_sum: Optional[float] = None
    net_amount: Optional[float] = None
    vat_amount: Optional[float] = None
    total_amount: Optional[float] = None
    checks: list[ReconciliationCheck] = Field(default_factory=list)


class InvoiceRecord(BaseModel):
    """Everything the IDP layer knows about one invoice."""

    fields: dict[str, Any]
    net_amount: Optional[float] = None
    vat_amount: Optional[float] = None
    line_items: list[LineItem] = Field(default_factory=list)
    reconciliation: Reconciliation = Field(default_factory=Reconciliation)
    field_sources: dict[str, dict] = Field(default_factory=dict)
    field_confidence: dict[str, float] = Field(default_factory=dict)
    conflicts: list[dict] = Field(default_factory=list)
    confidence: float = 0.0
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)


# ── parsing helpers ────────────────────────────────────────────────────────────

_NUMBER_TOKEN = re.compile(r"\(?[-−]?\s?\d[\d.,' ]*\d\)?|\(?[-−]?\d\)?")


def parse_money(cell: Any) -> Optional[float]:
    """'1.428,00 €' -> 1428.0, 'EUR 1,428.00' -> 1428.0, '(50.00)' -> -50.0; None for '19%'."""
    if cell is None:
        return None
    text = str(cell).strip()
    if not text or "%" in text:
        return None
    tokens = _NUMBER_TOKEN.findall(text)
    if not tokens:
        return None
    token = tokens[-1].strip()
    negative = token.startswith(("-", "−", "(")) or text.startswith(("-", "−"))
    token = token.strip("()-− ").replace("'", "").replace(" ", "")
    value = _parse_amount(token)
    if value is None:
        return None
    return round(-value if negative else value, 2)


def parse_percent(text: Any) -> Optional[float]:
    match = re.search(r"(\d{1,2}(?:[.,]\d+)?)\s*%", str(text or ""))
    if not match:
        return None
    return round(float(match.group(1).replace(",", ".")) / 100, 4)


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").casefold()).strip(" :.-#")


# ── recognising rows and columns ───────────────────────────────────────────────

_VAT_WORDS = r"\b(vat|tax|sales tax|mwst|mwst\.|ust|umsatzsteuer|mehrwertsteuer)\b"
_LABELS = {
    "net": re.compile(r"^(sub ?total|net( amount| total)?|netto(betrag|summe)?|zwischensumme|summe netto|"
                      r"gesamt netto|total net|nettobetrag)\b"),
    "total": re.compile(r"^(grand total|total due|amount due|balance due|amount payable|invoice total|"
                        r"total( amount)?|gesamt(betrag|summe)?|rechnungsbetrag|brutto(betrag)?|endbetrag|"
                        r"summe|zu zahlen|total gross|gesamt brutto)\b"),
    "invoice_id": re.compile(r"^(invoice ?(no|number|nr|#|id)|inv\.? ?no|rechnungs ?(nr|nummer)|"
                             r"rechnung ?(nr|nummer)|bill (no|number)|belegnummer)\b"),
    "due_date": re.compile(r"^(due date|due|payment due|payable by|f[äa]llig(keit|keitsdatum)?|zahlbar bis|"
                           r"zahlungsziel)\b"),
    "vendor": re.compile(r"^(vendor|supplier|seller|bill from|lieferant|verk[äa]ufer|rechnungssteller)\b"),
    "vat_rate": re.compile(r"^(vat|tax|mwst|ust) ?(rate|satz)\b"),
}


def label_kind(label: str) -> Optional[str]:
    """What a row label is about: net, vat, total, vat_rate, invoice_id, due_date or vendor."""
    text = _norm(label)
    if not text:
        return None
    if _LABELS["vat_rate"].search(text):
        return "vat_rate"
    for kind in ("invoice_id", "due_date", "vendor"):
        if _LABELS[kind].search(text):
            return kind
    if re.search(r"\b(incl|inkl)\b", text):
        return "total"
    if re.search(r"\b(excl|exkl|ohne)\b", text):
        return "net"
    if _LABELS["net"].search(text):
        return "net"
    if re.search(_VAT_WORDS, text):
        return "vat"
    if _LABELS["total"].search(text):
        return "total"
    return None


_COLUMNS = {
    "description": ("description", "item", "items", "product", "service", "services", "bezeichnung",
                    "beschreibung", "artikel", "leistung", "position", "details"),
    "quantity": ("qty", "quantity", "menge", "anzahl", "units", "hours", "stunden", "std"),
    "unit_price": ("unit price", "price", "rate", "einzelpreis", "preis", "stückpreis", "e-preis", "unit cost"),
    "amount": ("amount", "line total", "total", "betrag", "gesamt", "gesamtpreis", "summe", "net amount",
               "gesamtbetrag"),
}


def _column(headers: list[str], role: str, exclude: set[str]) -> Optional[str]:
    matches = []
    for header in headers:
        if header in exclude:
            continue
        text = _norm(header)
        if any(re.search(rf"\b{re.escape(word)}\b", text) for word in _COLUMNS[role]):
            matches.append(header)
    if not matches:
        return None
    # the amount is usually the rightmost money column; the others are the first match
    return matches[-1] if role == "amount" else matches[0]


def line_item_columns(table: dict) -> Optional[dict]:
    headers = table["headers"]
    used: set[str] = set()
    roles: dict[str, Optional[str]] = {}
    for role in ("unit_price", "quantity", "description", "amount"):
        roles[role] = _column(headers, role, used)
        if roles[role]:
            used.add(roles[role])
    if not roles["amount"]:
        return None
    if not (roles["quantity"] or roles["unit_price"] or roles["description"]):
        return None
    if not roles["description"]:
        roles["description"] = next((h for h in headers if h not in used), headers[0])
    return roles


def _is_key_value_table(table: dict) -> bool:
    """Two-column tables like 'Invoice No | INV-1' (table-rag reads the first row as headers)."""
    if len(table["headers"]) != 2:
        return False
    labels = [table["headers"][0]] + [row["cells"].get(table["headers"][0], "") for row in table["rows"]]
    return any(label_kind(label) for label in labels)


def _rows_with_header_row(table: dict) -> list[dict]:
    rows = list(table["rows"])
    if _is_key_value_table(table):
        first, second = table["headers"]
        rows.insert(0, {
            "row_id": f"{table['table_id']}:header",
            "page": (table.get("pages") or [None])[0],
            "label": first,
            "cells": {first: first, second: second},
        })
    return rows


# ── extraction ─────────────────────────────────────────────────────────────────

def extract_from_tables(tables: list[dict]) -> dict:
    """Line items, totals and header fields found in the tables, each with provenance."""
    found: dict[str, tuple[Any, dict]] = {}
    line_items: list[LineItem] = []

    def keep(kind: str, value: Any, table: dict, row: dict | None) -> None:
        if value is None or value == "" or kind in found:
            return
        found[kind] = (value, provenance(table, row, "table"))

    for table in tables:
        columns = line_item_columns(table)
        for row in _rows_with_header_row(table):
            cells = row["cells"]
            values = [v for v in cells.values() if str(v).strip()]
            if not values:
                continue
            label = values[0]
            kind = label_kind(label)
            others = values[1:]

            if kind in ("net", "vat", "total"):
                money = next((parse_money(v) for v in reversed(others) if parse_money(v) is not None), None)
                if kind == "vat":
                    rate = parse_percent(label) or next((parse_percent(v) for v in others if parse_percent(v)), None)
                    if rate is not None:
                        keep("vat_rate", rate, table, row)
                keep({"net": "net_amount", "vat": "vat_amount", "total": "total_amount"}[kind], money, table, row)
                continue
            if kind == "vat_rate":
                keep("vat_rate", next((parse_percent(v) for v in others if parse_percent(v)), None), table, row)
                continue
            if kind in ("invoice_id", "due_date", "vendor"):
                keep(kind, others[0].strip() if others else None, table, row)
                continue

            if columns:
                amount = parse_money(cells.get(columns["amount"]))
                if amount is None:
                    continue
                line_items.append(LineItem(
                    description=str(cells.get(columns["description"], "")).strip(),
                    quantity=parse_money(cells.get(columns["quantity"])) if columns["quantity"] else None,
                    unit_price=parse_money(cells.get(columns["unit_price"])) if columns["unit_price"] else None,
                    amount=amount,
                    page=row.get("page"),
                    row=row.get("row_id"),
                ))

        # header-style tables: | Invoice No | Date | Due Date | over one value row
        if not _is_key_value_table(table) and table["rows"]:
            first_row = table["rows"][0]
            for header in table["headers"]:
                kind = label_kind(header)
                if kind in ("invoice_id", "due_date", "vendor"):
                    keep(kind, str(first_row["cells"].get(header, "")).strip() or None, table, first_row)

    currency = None
    for table in tables:
        blob = " ".join(table["headers"]) + " " + " ".join(
            str(v) for row in table["rows"] for v in row["cells"].values()
        )
        currency = extract_currency(blob)
        if currency:
            break

    return {"found": found, "line_items": line_items, "currency": currency}


def reconcile(line_items: list[LineItem], net: Optional[float], vat: Optional[float],
              vat_rate: Optional[float], total: Optional[float]) -> Reconciliation:
    checks: list[ReconciliationCheck] = []

    def check(name: str, expected: float, actual: float, tolerance: float) -> None:
        difference = round(actual - expected, 2)
        checks.append(ReconciliationCheck(name=name, ok=abs(difference) <= tolerance,
                                          expected=round(expected, 2), actual=round(actual, 2),
                                          difference=difference))

    for item in line_items:
        if item.quantity is not None and item.unit_price is not None and item.amount is not None:
            check(f"line '{item.description[:40]}' qty x unit price", item.quantity * item.unit_price,
                  item.amount, 0.01)

    items_sum = round(sum(item.amount for item in line_items if item.amount is not None), 2) if line_items else None
    tolerance = max(0.02, 0.01 * len(line_items))
    if items_sum is not None and net is not None:
        check("line items = net amount", items_sum, net, tolerance)

    base = net if net is not None else items_sum
    if total is not None and base is not None:
        vat_value = vat if vat is not None else (round(base * vat_rate, 2) if vat_rate is not None else None)
        if vat_value is not None:
            check("net + VAT = total", base + vat_value, total, tolerance)
        elif abs(total - base) <= tolerance:
            check("net = total (no VAT)", base, total, tolerance)

    if any(not c.ok for c in checks):
        status = "mismatch"
    elif checks:
        status = "ok"
    else:
        status = "insufficient_data"
    return Reconciliation(status=status, line_items_sum=items_sum, net_amount=net, vat_amount=vat,
                          total_amount=total, checks=checks)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) <= 0.01
        except (TypeError, ValueError):
            return False
    return _norm(a) == _norm(b)


def _parse_answer(field: str, answer: str) -> Any:
    if not answer or answer.strip().upper() == "NOT FOUND":
        return None
    if field == "total_amount":
        return parse_money(answer)
    return answer.strip()


def build_invoice_record(regex_fields: dict, tables: list[dict], ask_fn: AskFn | None = None) -> dict:
    """Merge regex fields with table evidence, reconcile, and decide whether a human must review."""
    fields = dict(regex_fields)
    sources: dict[str, dict] = {k: {"method": "regex"} for k, v in fields.items() if v is not None}
    conflicts: list[dict] = []

    table_data = extract_from_tables(tables)
    found = table_data["found"]

    for field in ("invoice_id", "total_amount", "vat_rate", "due_date", "vendor"):
        if field not in found:
            continue
        table_value, source = found[field]
        current = fields.get(field)
        if current is not None and not _same(current, table_value):
            # a regex hit that is a cut-off piece of the table value is a regex error, not a dispute
            truncated = isinstance(current, str) and _norm(current) in _norm(table_value)
            conflicts.append({"field": field, "regex": current, "table": table_value, "chosen": "table",
                              "resolved": truncated})
        fields[field] = table_value
        sources[field] = source

    if fields.get("currency") is None and table_data["currency"]:
        fields["currency"] = table_data["currency"]
        sources["currency"] = {"method": "table"}

    net = found.get("net_amount", (None,))[0]
    vat = found.get("vat_amount", (None,))[0]
    extra_sources = {k: found[k][1] for k in ("net_amount", "vat_amount") if k in found}

    if fields.get("vat_rate") is None and net and vat is not None:
        fields["vat_rate"] = round(vat / net, 4)
        sources["vat_rate"] = {"method": "derived", "from": ["net_amount", "vat_amount"]}

    # table-rag fallback for whatever is still missing
    if ask_fn is not None:
        for field, question in ASK_QUESTIONS.items():
            if fields.get(field) is not None:
                continue
            try:
                result = ask_fn(field, question)
            except Exception:
                result = None
            value = _parse_answer(field, (result or {}).get("answer", ""))
            if value is not None and (result or {}).get("source"):
                fields[field] = value
                sources[field] = {"method": "table-rag", "question": question,
                                  "how": result.get("how"), "source": result.get("source")}

    reconciliation = reconcile(table_data["line_items"], net, vat, fields.get("vat_rate"), fields.get("total_amount"))

    field_confidence = {
        field: CONFIDENCE.get(source.get("method", "regex"), 0.5) for field, source in sources.items()
        if fields.get(field) is not None
    }
    open_conflicts = [c for c in conflicts if not c["resolved"]]
    for conflict in open_conflicts:
        field_confidence[conflict["field"]] = min(field_confidence.get(conflict["field"], 1.0), 0.6)

    reasons: list[str] = []
    if reconciliation.status == "mismatch":
        failed = [c.name for c in reconciliation.checks if not c.ok]
        reasons.append("numbers do not add up: " + "; ".join(failed))
    for conflict in open_conflicts:
        reasons.append(f"{conflict['field']}: text says {conflict['regex']!r}, table says {conflict['table']!r}")
    missing = [field for field in REQUIRED_FIELDS if fields.get(field) is None]
    if missing:
        reasons.append("missing required field(s): " + ", ".join(missing))

    required_conf = [field_confidence.get(field, 0.0) for field in REQUIRED_FIELDS]
    confidence = round(min(required_conf), 2) if required_conf else 0.0
    if reconciliation.status == "ok":
        confidence = round(min(1.0, confidence + 0.05), 2)
    elif reconciliation.status == "mismatch":
        confidence = min(confidence, 0.5)  # every field may be right, but the document disagrees with itself
    if confidence < REVIEW_CONFIDENCE and not missing:
        reasons.append(f"low extraction confidence ({confidence})")

    record = InvoiceRecord(
        fields=fields,
        net_amount=net,
        vat_amount=vat,
        line_items=table_data["line_items"],
        reconciliation=reconciliation,
        field_sources={**sources, **extra_sources},
        field_confidence=field_confidence,
        conflicts=conflicts,
        confidence=confidence,
        needs_review=bool(reasons),
        review_reasons=reasons,
    )
    return record.model_dump()


def apply_corrections(record: dict, corrections: dict, reviewer: str = "human") -> dict:
    """Apply a reviewer's answers: corrected fields become 'human' evidence and the review closes.

    The reconciliation is recalculated with the corrected values, so the record still says
    honestly whether the printed numbers add up.
    """
    record = dict(record)
    fields = dict(record["fields"])
    sources = dict(record.get("field_sources", {}))
    confidence = dict(record.get("field_confidence", {}))

    for field, value in corrections.items():
        if field == "total_amount" and value is not None and not isinstance(value, (int, float)):
            value = parse_money(value)
        if field == "vat_rate" and isinstance(value, str):
            value = parse_percent(value if "%" in value else value + "%")
        fields[field] = value
        sources[field] = {"method": reviewer}
        confidence[field] = CONFIDENCE["human"]

    line_items = [LineItem(**item) for item in record.get("line_items", [])]
    record["reconciliation"] = reconcile(line_items, record.get("net_amount"), record.get("vat_amount"),
                                         fields.get("vat_rate"), fields.get("total_amount")).model_dump()
    record.update(fields=fields, field_sources=sources, field_confidence=confidence,
                  needs_review=False, reviewed_by=reviewer,
                  review_reasons=[], resolved_reasons=record.get("review_reasons", []))
    return record
