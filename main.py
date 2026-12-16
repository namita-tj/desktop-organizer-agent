import argparse

from src.observer import observe_files
from src.classifier import classify_file
from src.logger import get_logger
from src.extractor import extract_full_text, extract_text
from src.duplicates import file_sha256, find_duplicates
from src.idp_store import all_extractions, append_extraction, append_review
from src.reports import REPORTS, build_report, export_rows, print_report
from src.tables import extract_tables
from extractors.invoice import InvoiceOutput, extract_invoice_fields
from extractors.invoice_tables import apply_corrections, build_invoice_record
from extractors import engine
from src.agents import pipeline as agents
from src.idp_memory import Memory, learn_labels_from_corrections

log = get_logger(__name__)
PAYMENT_DOCUMENT_TYPES = {"invoice", "bank_statement"}


def _is_invoice(classification: dict) -> bool:
    return document_type(classification) == "invoice"


def document_type(classification: dict) -> str | None:
    """Return a supported schema-backed payment document type."""
    candidate = str(classification.get("doc_type") or "").strip().casefold().replace(" ", "_")
    if candidate not in PAYMENT_DOCUMENT_TYPES:
        candidate = str((classification.get("entities") or {}).get("document_type") or "")
        candidate = candidate.strip().casefold().replace(" ", "_")
    return candidate if candidate in PAYMENT_DOCUMENT_TYPES and engine.get_schema(candidate) else None


def _attach_document_fields(file_obs: dict, classification: dict) -> None:
    """Extract non-invoice payment documents with their active schema."""
    doc_type = document_type(classification)
    if doc_type != "bank_statement":
        return
    schema = engine.get_schema(doc_type)
    text = extract_full_text(file_obs) if file_obs.get("path") else ""
    tables = extract_tables(file_obs["path"]) if file_obs.get("path") else []
    classification["document_extraction"] = engine.extract(schema, tables, text=text)
    if schema.sensitive:
        classification["is_sensitive"] = True


def _attach_duplicates(file_obs: dict, classification: dict, history: list[dict] | None = None) -> None:
    """Flag an identical document or a repeated invoice."""
    record = classification.get("invoice_extraction") or classification.get("document_extraction")
    if not record or not file_obs.get("path"):
        return
    sha = file_sha256(file_obs["path"])
    classification["file_sha256"] = sha
    schema = engine.get_schema(record.get("doc_type", "invoice"))
    matches = find_duplicates(record.get("doc_type", "invoice"), record["fields"], sha, file_obs["path"],
                              all_extractions() if history is None else history,
                              schema.duplicate_keys if schema else [])
    if not matches:
        return
    record["duplicates"] = matches
    record["needs_review"] = True
    for match in matches[:3]:
        record["review_reasons"].append(f"possible duplicate of {match['name']} ({match['reason']})")


def _record_of(classification: dict) -> dict | None:
    return classification.get("invoice_extraction") or classification.get("document_extraction")


def _apply_memory(classification: dict, memory: Memory) -> None:
    """Flag vendor details that conflict with previously verified documents."""
    record = _record_of(classification)
    if not record:
        return
    alerts = memory.check(record.get("doc_type", "invoice"), record["fields"])
    if not alerts:
        return
    record["memory_alerts"] = alerts
    for alert in alerts:
        if alert["severity"] == "review":
            record["review_reasons"].append(f"vendor memory: {alert['message']}")
            record["needs_review"] = True


def _learn(file_obs: dict, classification: dict, memory: Memory) -> None:
    """Only verified documents or human corrections teach vendor memory."""
    record = _record_of(classification)
    if not record:
        return
    status = record.get("status") or (record.get("reconciliation") or {}).get("status")
    human = record.get("reviewed_by") == "human"
    verified = not record.get("needs_review") and status == "ok" and not (record.get("agent") or {}).get("fixed")
    if human or verified:
        if memory.learn_document(record.get("doc_type", "invoice"), record["fields"], file_obs["name"],
                                 classification.get("file_sha256"), "human" if human else "verified"):
            memory.save()


def _run_agents(file_obs: dict, classification: dict, model=None) -> bool:
    """Run the repair agent when a payment document's checks need attention."""
    record = _record_of(classification)
    if not file_obs.get("path") or not agents.needs_repair(record):
        return True
    try:
        agents.repair_document(file_obs, classification, extract_tables(file_obs["path"]),
                               extract_full_text(file_obs), model=model)
    except agents.AgentsUnavailable as exc:
        print(f"    Repair agent skipped: the local model is not reachable ({str(exc)[:80]})")
        return False
    return True


def _print_agent(record: dict) -> None:
    outcome = record.get("agent")
    if not outcome:
        return
    if outcome.get("fixed"):
        values = ", ".join(f"{key}={value}" for key, value in outcome.get("values", {}).items())
        print(f"    Repair agent fixed it ({values}): {outcome['explanation']}")
    elif outcome.get("explanation"):
        print(f"    Repair agent: {outcome['explanation']}")


def _merge_invoice_fields(regex_fields: dict, record_fields: dict) -> dict:
    """Merge table-derived values into the public invoice fields and validate them."""
    changed = {key: value for key, value in record_fields.items()
               if value is not None and regex_fields.get(key) != value}
    if not changed:
        return regex_fields
    merged = {**InvoiceOutput().model_dump(), **regex_fields, **changed}
    try:
        return InvoiceOutput.model_validate(merged).model_dump()
    except Exception:
        return regex_fields


def _attach_invoice_fields(file_obs: dict, classification: dict) -> None:
    """Extract invoice fields, line items and reconciliation checks."""
    if not _is_invoice(classification):
        return
    invoice_text = extract_text(file_obs, max_chars=20000, ascii_only=False)
    if str(file_obs.get("path", "")).lower().endswith(".pdf"):
        invoice_text = extract_full_text(file_obs)
    regex_fields = extract_invoice_fields(invoice_text)
    classification["invoice_fields"] = regex_fields

    schema = engine.get_schema("invoice")
    extra = {key: value for key, value in engine.scan_text(schema, invoice_text).items()
             if key not in InvoiceOutput.model_fields}
    tables = extract_tables(file_obs["path"]) if file_obs.get("path") else []
    record = build_invoice_record({**regex_fields, **extra}, tables)
    classification["invoice_extraction"] = record
    classification["invoice_fields"] = _merge_invoice_fields(regex_fields, record["fields"])


def _print_invoice(record: dict) -> None:
    fields = record["fields"]
    status = record["reconciliation"]["status"]
    marks = {"ok": "✓ numbers add up", "mismatch": "✗ numbers do NOT add up",
             "insufficient_data": "· not enough table data to check"}
    total = fields.get("total_amount")
    print(f"    Invoice:    {fields.get('invoice_id') or '?'} from {fields.get('vendor') or '?'}, "
          f"total {total if total is not None else '?'} {fields.get('currency') or ''}".rstrip())
    print(f"    Line items: {len(record['line_items'])}   Check: {marks.get(status, status)}   "
          f"Confidence: {record['confidence']}")
    if record["needs_review"]:
        print("    NEEDS REVIEW:")
        for reason in record["review_reasons"]:
            print(f"       - {reason}")
    for alert in record.get("memory_alerts", []):
        if alert["severity"] == "note":
            print(f"    Vendor note: {alert['message']}")
    _print_agent(record)


def _print_document(record: dict) -> None:
    schema = engine.get_schema(record["doc_type"])
    marks = {"ok": "✓ numbers add up", "mismatch": "✗ numbers do NOT add up",
             "insufficient_data": "· not enough table data to check"}
    shown = [f"{name}={value}" for name, value in record["fields"].items()
             if value is not None and schema.fields[name].required]
    print(f"    {schema.title}: " + (", ".join(shown) or "no required fields found"))
    print(f"    Line items: {len(record['line_items'])}   Check: {marks.get(record['status'], record['status'])}   "
          f"Confidence: {record['confidence']}")
    if record["needs_review"]:
        print("    NEEDS REVIEW:")
        for reason in record["review_reasons"]:
            print(f"       - {reason}")
    for alert in record.get("memory_alerts", []):
        if alert["severity"] == "note":
            print(f"    Vendor note: {alert['message']}")
    _print_agent(record)


def review_document(file_obs: dict, classification: dict, memory: Memory | None = None) -> None:
    """Accept or correct an extracted bank statement."""
    record = classification["document_extraction"]
    schema = engine.get_schema(record["doc_type"])
    print(f"\n  Review {schema.title.lower()} fields for {file_obs['name']}")
    for name, value in record["fields"].items():
        source = record["field_sources"].get(name, {}).get("method", "-")
        print(f"     {name:17s} {str(value):30s} ({source})")
    print("     [a] Accept as is  [e] Edit fields  [s] Skip (keep in review queue)")
    answer = input("     Your choice: ").strip().lower()
    if answer not in {"a", "e"}:
        return
    corrections = {}
    if answer == "e":
        print("     Press Enter to keep a value.")
        for name in record["fields"]:
            typed = input(f"     {name} [{record['fields'].get(name)}]: ").strip()
            if typed:
                corrections[name] = typed
    updated = engine.apply_corrections(schema, record, corrections)
    _learn_labels(file_obs, record["doc_type"], corrections, memory)
    classification["document_extraction"] = updated
    append_review({"name": file_obs["name"], "path": file_obs.get("path"), "doc_type": record["doc_type"],
                   "status": "corrected" if corrections else "accepted", "corrections": corrections,
                   "reasons": updated["resolved_reasons"]})
    print("     Saved — marked as human-verified")


def _learn_labels(file_obs: dict, doc_type: str, corrections: dict, memory: Memory | None) -> None:
    if not corrections or not file_obs.get("path"):
        return
    memory = memory or Memory()
    learned = learn_labels_from_corrections(memory, doc_type, extract_tables(file_obs["path"]), corrections,
                                            file_obs["name"])
    if learned:
        memory.save()
        for label, field in learned:
            print(f"     Noted: '{label}' was printed next to the {field.replace('_', ' ')}")


def review_invoice(file_obs: dict, classification: dict, memory: Memory | None = None) -> None:
    """Accept or correct an invoice the extraction checks flagged for review."""
    record = classification["invoice_extraction"]
    print(f"\n  Review invoice fields for {file_obs['name']}")
    for field, value in record["fields"].items():
        source = record["field_sources"].get(field, {}).get("method", "-")
        print(f"     {field:13s} {str(value):30s} ({source})")
    print("     [a] Accept as is  [e] Edit fields  [s] Skip (keep in review queue)")
    answer = input("     Your choice: ").strip().lower()
    if answer not in {"a", "e"}:
        return
    corrections = {}
    if answer == "e":
        print("     Press Enter to keep a value.")
        for field in ("invoice_id", "vendor", "total_amount", "vat_rate", "due_date", "currency"):
            typed = input(f"     {field} [{record['fields'].get(field)}]: ").strip()
            if typed:
                corrections[field] = typed
    updated = apply_corrections(record, corrections)
    _learn_labels(file_obs, "invoice", corrections, memory)
    classification["invoice_extraction"] = updated
    classification["invoice_fields"] = _merge_invoice_fields(classification["invoice_fields"], updated["fields"])
    append_review({"name": file_obs["name"], "path": file_obs.get("path"),
                   "status": "corrected" if corrections else "accepted",
                   "corrections": corrections, "reasons": updated["resolved_reasons"]})
    print("     Saved — marked as human-verified")


def _record_extraction(file_obs: dict, classification: dict) -> None:
    """Persist extraction and enqueue documents whose checks need human review."""
    record = _record_of(classification)
    if not record:
        return
    path = file_obs.get("path")
    append_extraction({"name": file_obs["name"], "path": path, "sha256": classification.get("file_sha256"),
                       "is_sensitive": classification.get("is_sensitive", False), **record})
    if record.get("needs_review"):
        append_review({"name": file_obs["name"], "path": path, "doc_type": record.get("doc_type", "invoice"),
                       "status": "pending", "reasons": record.get("review_reasons", [])})


def run_agent(scan_path=None, collect_feedback: bool = False, use_agents: bool = False, agent_model=None) -> None:
    memory = Memory()
    engine.LEARNED_LABELS = memory.learned_labels()
    log.info("=== Payment Exception Agent starting ===")
    print("\n── Payment Exception Agent ──────────────")
    print(f"  Review: {'interactive' if collect_feedback else 'queued for later'}")
    print(f"  Path:   {scan_path or '~/Desktop (default)'}")
    print("─────────────────────────────────────────\n")

    observations = observe_files(path=scan_path)
    if not observations:
        print("No files found.")
        return
    print(f"Found {len(observations)} file(s).\n")

    processed = 0
    for file_obs in observations:
        result = classify_file(file_obs)
        doc_type = document_type(result)
        if doc_type is None:
            print(f"  Skipping {file_obs['name']}: not recognized as an invoice or bank statement.\n")
            continue
        result["doc_type"] = doc_type
        _attach_invoice_fields(file_obs, result)
        _attach_document_fields(file_obs, result)
        _attach_duplicates(file_obs, result)
        _apply_memory(result, memory)
        if use_agents:
            use_agents = _run_agents(file_obs, result, agent_model)

        print(f"  [{result.get('method', 'rules').upper()}] {file_obs['name']} — {doc_type.replace('_', ' ')}")
        print(f"    Confidence: {result.get('confidence', 0.0)}")
        if result.get("is_sensitive"):
            print("    Sensitive payment document")
        if "invoice_extraction" in result:
            _print_invoice(result["invoice_extraction"])
            if result["invoice_extraction"]["needs_review"] and collect_feedback:
                review_invoice(file_obs, result, memory)
        if "document_extraction" in result:
            _print_document(result["document_extraction"])
            if result["document_extraction"]["needs_review"] and collect_feedback:
                review_document(file_obs, result, memory)
        _record_extraction(file_obs, result)
        _learn(file_obs, result, memory)
        processed += 1
        print()
    print(f"Processed {processed} payment document(s). Use --report payments to review invoice matches.")
    log.info("=== Payment Exception Agent finished ===")


def run_report(name: str, export_path: str | None = None) -> int:
    rows = build_report(name)
    print_report(name, rows)
    if export_path:
        try:
            written = export_rows(rows, export_path)
        except ValueError as exc:
            print(f"  ✗ {exc}")
            return 1
        print(f"  ✓ Exported {len(rows)} row(s) to {written}\n")
    return 0


def run_memory(forget: str | None = None) -> int:
    memory = Memory()
    if forget:
        removed = memory.forget_vendor(forget)
        print(f"  {'Forgot ' + ', '.join(removed) if removed else 'No vendor named ' + repr(forget)}")
        memory.save()
    print(memory.summary())
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Extract and check invoices and bank statements for payment exceptions")
    parser.add_argument("--path", type=str, default=None,
                        help="Folder containing payment documents (default: ~/Desktop)")
    parser.add_argument("--feedback", action="store_true",
                        help="Review documents needing attention interactively")
    parser.add_argument("--report", choices=REPORTS,
                        help="Show a document, invoice, payment-match, vendor, VAT or review report")
    parser.add_argument("--export", metavar="FILE", help="With --report: export rows to .csv or .json")
    parser.add_argument("--agents", action="store_true",
                        help="Let the repair agent check payment documents that need attention")
    parser.add_argument("--agent-model", help="Ollama model for the repair agent")
    parser.add_argument("--memory", action="store_true", help="Show learned vendor profiles")
    parser.add_argument("--forget", metavar="VENDOR", help="Delete a vendor profile from memory")
    parser.add_argument("--review", action="store_true", help="List documents waiting for human review")
    args = parser.parse_args()

    if args.export and not args.report:
        parser.error("--export requires --report")
    if args.agent_model:
        from src.agents import runtime as agent_runtime

        agent_runtime.DEFAULT_MODEL = args.agent_model
    if args.memory or args.forget:
        raise SystemExit(run_memory(args.forget))
    if args.report:
        raise SystemExit(run_report(args.report, args.export))
    if args.review:
        raise SystemExit(run_report("review"))
    run_agent(scan_path=args.path, collect_feedback=args.feedback, use_agents=args.agents)
