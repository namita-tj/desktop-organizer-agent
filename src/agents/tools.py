"""
tools.py — The tools agents can call. Each is a small, deterministic function.

Tools read through the run's ``AgentContext``. None of them writes to memory. Proposed
field values are never trusted:
``propose_fix`` accepts a fix only if every new value is printed in the document and the
document's checks then pass.
"""

from __future__ import annotations

import json
import re

from src.agents.runtime import tool


# ── helpers ────────────────────────────────────────────────────────────────────

def _doc(ctx) -> dict:
    if not ctx.document:
        raise ValueError("this agent was started without a document")
    return ctx.document


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "").casefold()).strip(" .:,;")


def printed_numbers(document: dict) -> set[float]:
    """Every amount printed anywhere in the document (table cells and text)."""
    from extractors.engine import parse_money

    values: set[float] = set()
    cells = [str(v) for t in document.get("tables", []) for v in t["headers"]]
    cells += [str(v) for t in document.get("tables", []) for r in t["rows"] for v in r["cells"].values()]
    tokens = re.findall(r"[-−]?\(?\d[\d.,' ]*\d\)?|\d", document.get("text", ""))
    for raw in cells + tokens:
        value = parse_money(raw)
        if value is not None:
            values.add(round(abs(value), 2))
    return values


def is_printed(document: dict, kind: str, value) -> bool:
    """A value counts as grounded only if the document actually shows it."""
    if value is None:
        return True
    if kind == "money":
        return round(abs(float(value)), 2) in printed_numbers(document)
    if kind == "percent":
        shown = re.findall(r"(\d{1,2}(?:[.,]\d+)?)\s*%", document.get("text", "") + " " + " ".join(
            str(v) for t in document.get("tables", []) for r in t["rows"] for v in r["cells"].values()))
        return any(abs(float(s.replace(",", ".")) / 100 - float(value)) < 1e-6 for s in shown)
    haystack = _norm(document.get("text", "")) + " " + " ".join(
        _norm(v) for t in document.get("tables", []) for r in t["rows"] for v in r["cells"].values())
    return _norm(value) in haystack


def evaluate_values(document: dict, values: dict) -> dict:
    """What the document's checks say if ``values`` replaced the current fields (nothing is saved)."""
    from extractors import engine

    schema = document["schema"]
    record = document["record"]
    fields = dict(record["fields"])
    parsed, ungrounded, unknown = {}, [], []
    for name, raw in (values or {}).items():
        if name not in schema.fields:
            unknown.append(name)
            continue
        kind = schema.fields[name].type
        value = engine.parse_value(kind, raw) if isinstance(raw, str) else raw
        if value is None:
            ungrounded.append(f"{name}: could not read {raw!r}")
            continue
        if not is_printed(document, kind, value):
            ungrounded.append(f"{name}: {raw!r} is not printed in the document")
        parsed[name] = value
        fields[name] = value
    checks = engine.run_checks(schema, fields, record.get("line_items", []))
    failing = [c["name"] for c in checks if not c["ok"]]
    missing = [name for name in schema.required if fields.get(name) is None]
    status = engine._status(checks)
    # when the goal is to verify an unchecked document, the checks must actually run and pass
    unverified = document.get("goal") == "verify" and status != "ok"
    return {"values": parsed, "status": status, "failing_checks": failing,
            "missing_required": missing, "not_grounded": ungrounded, "unknown_fields": unknown,
            "checks_did_not_run": unverified,
            "accepted": (not ungrounded and not unknown and not failing and not missing and bool(parsed)
                         and not unverified)}


# ── repair-agent tools ─────────────────────────────────────────────────────────

@tool("show_problem", "Show why this document needs review: its fields, failing checks and reasons.")
def show_problem(ctx) -> str:
    document = _doc(ctx)
    record = document["record"]
    return json.dumps({
        "document": document.get("name"),
        "doc_type": document.get("doc_type"),
        "fields": record.get("fields"),
        "failing_checks": [c for c in record.get("checks", []) if not c.get("ok")],
        "review_reasons": record.get("review_reasons", []),
        "line_items": len(record.get("line_items", [])),
    }, ensure_ascii=False, default=str)


@tool("list_tables", "List the document's tables with their id, headers and number of rows.")
def list_tables(ctx) -> str:
    tables = _doc(ctx).get("tables", [])
    if not tables:
        return "No tables were found in this document. Use search_text to read its text."
    return "\n".join(f"{t['table_id']}: {len(t['rows'])} rows; headers: {' | '.join(t['headers'])}" for t in tables)


@tool("show_table", "Show the rows of one table (by table_id), each with its row id and page.")
def show_table(ctx, table_id: str) -> str:
    for t in _doc(ctx).get("tables", []):
        if t["table_id"] == table_id:
            lines = [" | ".join(t["headers"])]
            for row in t["rows"][:60]:
                lines.append(f"[{row['row_id']}, p{row.get('page')}] " + " | ".join(str(v) for v in row["cells"].values()))
            return "\n".join(lines)
    return f"No table {table_id!r}. Call list_tables to see the ids."


@tool("search_text", "Find lines of the document text containing a word or phrase (case-insensitive).")
def search_text(ctx, query: str) -> str:
    text = _doc(ctx).get("text", "")
    lines = [line.strip() for line in text.splitlines() if query.casefold() in line.casefold()]
    if not lines:  # text may be on one long line
        hits = [m.start() for m in re.finditer(re.escape(query), text, re.IGNORECASE)][:10]
        lines = [text[max(0, i - 80): i + 120].strip() for i in hits]
    return "\n".join(lines[:15]) or f"{query!r} does not appear in the document."


@tool("try_values", "Check candidate field values against the document without saving anything. "
      "values maps field names to values exactly as printed, e.g. {\"total_amount\": \"1,428.00\"}.")
def try_values(ctx, values: dict) -> str:
    return json.dumps(evaluate_values(_doc(ctx), values), ensure_ascii=False, default=str)


@tool("propose_fix", "Propose the corrected field values with a short explanation. The fix is accepted only "
      "if every value is printed in the document and all checks then pass.")
def propose_fix(ctx, values: dict, explanation: str) -> str:
    result = evaluate_values(_doc(ctx), values)
    if result["accepted"]:
        ctx.data["fix"] = {"values": result["values"], "explanation": explanation}
        return "accepted: the checks pass and every value is printed in the document."
    ctx.data.setdefault("rejected", []).append(result)
    return "rejected: " + json.dumps({k: result[k] for k in ("failing_checks", "missing_required", "not_grounded",
                                                                 "unknown_fields", "checks_did_not_run")},
                                     ensure_ascii=False)
