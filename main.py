import argparse
from uuid import uuid4
from src.observer import observe_desktop
from src.classifier import classify_file
from src.actor import act, summarise_actions, undo_last_run, show_audit_log
from src.memory import save_correction, show_stats, clear_memory, get_all_categories, add_custom_category
from src.logger import get_logger
from pathlib import Path

from src.extractor import extract_full_text, extract_text
from src.duplicates import file_sha256, find_duplicates
from src.idp_store import all_extractions, append_extraction, append_review
from src.reports import REPORTS, build_report, export_rows, print_report
from src.table_rag import (
    DEFAULT_DB,
    TableRagError,
    ask_tables,
    index_document,
    index_pdfs,
    make_document_asker,
    print_table_rag_result,
    write_table_rag_audit,
)
from src.tables import extract_tables, table_rag_available
from extractors.invoice import InvoiceOutput, extract_invoice_fields
from extractors.invoice_tables import apply_corrections, build_invoice_record
from extractors import engine
from src.agents import pipeline as agents
from src.idp_memory import Memory, learn_labels_from_corrections

log = get_logger(__name__)


def _is_invoice(classification: dict) -> bool:
    category = str(classification.get("category", "")).strip().casefold()
    subcategory = str(classification.get("subcategory", "")).strip().casefold()
    entities = classification.get("entities") or {}
    document_type = str(entities.get("document_type", "")).strip().casefold()
    return category in {"invoice", "invoices"} or "invoice" in subcategory or (
        not subcategory and document_type == "invoice"
    )


_TYPE_ALIASES = {"bank statement": "bank_statement", "statement": "bank_statement", "kontoauszug": "bank_statement",
                 "pay slip": "payslip", "salary slip": "payslip", "lohnabrechnung": "payslip",
                 "gehaltsabrechnung": "payslip", "kassenbon": "receipt"}


def document_type(classification: dict) -> str | None:
    """The schema-backed document type of a classification (invoice, bank_statement, payslip, receipt)."""
    if _is_invoice(classification):
        return "invoice"
    entities = classification.get("entities") or {}
    for raw in (classification.get("subcategory"), entities.get("document_type")):
        text = str(raw or "").strip().casefold()
        if not text or text == "unknown":
            continue
        text = _TYPE_ALIASES.get(text.replace("_", " ").replace("-", " "), text)
        candidate = text.replace(" ", "_").replace("-", "_")
        if engine.get_schema(candidate):
            return candidate
    return None


def _attach_document_fields(file_obs: dict, classification: dict, ask_fn=None) -> None:
    """Schema-driven extraction for every supported type other than invoices."""
    doc_type = document_type(classification)
    if doc_type in (None, "invoice"):
        return
    schema = engine.get_schema(doc_type)
    text = extract_full_text(file_obs) if file_obs.get("path") else ""
    tables = extract_tables(file_obs["path"]) if file_obs.get("path") else []
    classification["document_extraction"] = engine.extract(schema, tables, text=text, ask_fn=ask_fn)
    if schema.sensitive:
        classification["is_sensitive"] = True


def _attach_duplicates(file_obs: dict, classification: dict, history: list[dict] | None = None) -> None:
    """Flag a document already processed: an identical file elsewhere, or the same invoice re-sent."""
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
    """Compare the document with what is remembered about its vendor; a changed IBAN means review."""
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
    """Only a verified document or a person teaches the memory; agent fixes wait for a person."""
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
    """Repair a document that failed its checks, or draft a schema for an unknown one.

    Returns False when the local model is unreachable, so the run continues without agents.
    """
    if not file_obs.get("path"):
        return True
    tables = extract_tables(file_obs["path"])
    try:
        if agents.needs_repair(classification.get("invoice_extraction") or classification.get("document_extraction")):
            agents.repair_document(file_obs, classification, tables, extract_full_text(file_obs), model=model)
        elif (document_type(classification) is None and tables
              and classification.get("category") in ("Documents", "Unknown")):
            classification["schema_draft"] = agents.draft_schema(file_obs, tables, extract_full_text(file_obs),
                                                                 model=model)
    except agents.AgentsUnavailable as exc:
        print(f"    🤖 Agents skipped for this run: the local model is not reachable ({str(exc)[:80]})")
        return False
    return True


def _print_agent(record: dict) -> None:
    outcome = record.get("agent")
    if not outcome:
        return
    if outcome.get("fixed"):
        values = ", ".join(f"{k}={v}" for k, v in outcome.get("values", {}).items())
        print(f"    🤖 Repair agent fixed it ({values}), verified by the checks: {outcome['explanation']}")
    elif outcome.get("explanation"):
        print(f"    🤖 Repair agent: {outcome['explanation']}")


def _merge_invoice_fields(regex_fields: dict, record_fields: dict) -> dict:
    """The six public invoice fields, improved by table evidence and still schema-validated."""
    changed = {k: v for k, v in record_fields.items() if v is not None and regex_fields.get(k) != v}
    if not changed:
        return regex_fields
    merged = {**InvoiceOutput().model_dump(), **regex_fields, **changed}
    try:
        return InvoiceOutput.model_validate(merged).model_dump()
    except Exception:
        return regex_fields


def _attach_invoice_fields(file_obs: dict, classification: dict, ask_fn=None) -> None:
    """Regex fields first, then table evidence, reconciliation and (optionally) table-rag answers.

    ``invoice_fields`` keeps the six-field schema used by the audit log; the full record
    (line items, reconciliation, provenance, review decision) is ``invoice_extraction``.
    """
    if not _is_invoice(classification):
        return
    invoice_text = extract_text(file_obs, max_chars=20000, ascii_only=False)
    if str(file_obs.get("path", "")).lower().endswith(".pdf"):
        invoice_text = extract_full_text(file_obs)
    regex_fields = extract_invoice_fields(invoice_text)
    classification["invoice_fields"] = regex_fields

    # schema text patterns cover fields the invoice regex does not have (e.g. the IBAN)
    extra = {k: v for k, v in engine.scan_text(engine.get_schema("invoice"), invoice_text).items()
             if k not in InvoiceOutput.model_fields}
    tables = extract_tables(file_obs["path"]) if file_obs.get("path") else []
    record = build_invoice_record({**regex_fields, **extra}, tables, ask_fn=ask_fn)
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
        print("    ⚠  NEEDS REVIEW:")
        for reason in record["review_reasons"]:
            print(f"       - {reason}")
    for alert in record.get("memory_alerts", []):
        if alert["severity"] == "note":
            print(f"    🧠 Note: {alert['message']}")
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
        print("    ⚠  NEEDS REVIEW:")
        for reason in record["review_reasons"]:
            print(f"       - {reason}")
    for alert in record.get("memory_alerts", []):
        if alert["severity"] == "note":
            print(f"    🧠 Note: {alert['message']}")
    _print_agent(record)


def review_document(file_obs: dict, classification: dict, memory: Memory | None = None) -> None:
    """Accept or correct a non-invoice document the pipeline is unsure about."""
    record = classification["document_extraction"]
    schema = engine.get_schema(record["doc_type"])
    print(f"\n  🧾 Review {schema.title.lower()} fields for {file_obs['name']}")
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
    print("     ✓ Saved — marked as human-verified")


def _learn_labels(file_obs: dict, doc_type: str, corrections: dict, memory: Memory | None) -> None:
    if not corrections or not file_obs.get("path"):
        return
    memory = memory or Memory()
    learned = learn_labels_from_corrections(memory, doc_type, extract_tables(file_obs["path"]), corrections,
                                            file_obs["name"])
    if learned:
        memory.save()
        for label, field in learned:
            print(f"     🧠 Noted: '{label}' was printed next to the {field.replace('_', ' ')}")


def review_invoice(file_obs: dict, classification: dict, memory: Memory | None = None) -> None:
    """Ask a human to accept or correct an invoice the pipeline is unsure about."""
    record = classification["invoice_extraction"]
    print(f"\n  🧾 Review invoice fields for {file_obs['name']}")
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
    print("     ✓ Saved — marked as human-verified")


def _index_after_move(path: Path, classification: dict, db: str, index_sensitive: bool) -> None:
    """Keep the table-rag index in step with where the PDF now lives."""
    if path.suffix.lower() != ".pdf" or not table_rag_available():
        return
    if classification.get("is_sensitive") and not index_sensitive:
        print("    🔒 Not indexed (sensitive document; use --index-sensitive to include)")
        write_table_rag_audit({"action": "index", "status": "skipped", "reason": "sensitive",
                               "path": str(path), "db": str(db)})
        return
    try:
        result = index_document(path, db)
        print(f"    🔎 Indexed for table-rag questions ({result['tables']} table(s), {result['rows']} row(s))")
        write_table_rag_audit({"action": "index", "trigger": "auto", **result})
    except TableRagError as exc:
        print(f"    [table-rag] Could not index: {exc}")
        write_table_rag_audit({"action": "index", "trigger": "auto", "status": "error",
                               "error": str(exc), "path": str(path), "db": str(db)})


def ask_for_feedback(file_obs: dict, result: dict) -> None:
    print(f"\n  ❓ Was this correct?  {file_obs['name']} → {result['category']}")
    print("     [y] Yes  [n] No, correct it  [s] Skip")
    answer = input("     Your choice: ").strip().lower()

    if answer == "n":
        all_categories = get_all_categories()
        print(f"     Categories: {', '.join(all_categories)}")
        print("     (You can type a new category to create it)")
        correct = input("     Correct category: ").strip().capitalize()

        if not correct:
            print("     Empty input — skipping")
            return

        if correct in all_categories:
            save_correction(file_obs, correct)
            print(f"     ✓ Saved — next time I'll classify {file_obs['extension']} as {correct}")
        else:
            confirm = input(f"     '{correct}' doesn't exist yet. Create it? [y/N]: ").strip().lower()
            if confirm == "y":
                add_custom_category(correct)
                save_correction(file_obs, correct)
                print(f"     ✓ Created '{correct}' and saved correction")
            else:
                print("     Cancelled")

    elif answer == "y":
        print("     ✓ Got it")


def run_agent(
    scan_path=None,
    dry_run: bool = True,
    confidence_threshold: float = 0.6,
    collect_feedback: bool = False,
    table_rag_db: str = str(DEFAULT_DB),
    auto_index: bool = True,
    index_sensitive: bool = False,
    table_rag_reader: str | None = None,
    use_agents: bool = False,
    agent_model=None,
) -> None:

    run_id = str(uuid4())
    memory = Memory()
    engine.LEARNED_LABELS = memory.learned_labels()
    log.info("=== Local IDP Agent starting ===")
    log.info("Mode:      %s", "DRY RUN" if dry_run else "LIVE — files will be moved")
    log.info("Threshold: %.2f", confidence_threshold)
    log.info("Path:      %s", scan_path or "~/Desktop (default)")

    print("\n── Local IDP Agent ──────────────────────")
    print(f"  Mode:      {'DRY RUN' if dry_run else '⚠  LIVE — files will be moved'}")
    print(f"  Threshold: {confidence_threshold} confidence minimum")
    print(f"  Feedback:  {'on' if collect_feedback else 'off'}")
    if scan_path:
        print(f"  Path:      {scan_path}")
    print("─────────────────────────────────────────\n")

    observations = observe_desktop(path=scan_path)
    if not observations:
        log.info("No files found — exiting")
        print("No files found.")
        return

    print(f"Found {len(observations)} file(s).\n")
    action_log = []
    organised_root = Path(scan_path) / "Organised" if scan_path else None

    for file_obs in observations:
        result = classify_file(file_obs)
        ask_fn = _make_asker(file_obs, result, table_rag_db, table_rag_reader, index_sensitive)
        _attach_invoice_fields(file_obs, result, ask_fn=ask_fn)
        _attach_document_fields(file_obs, result, ask_fn=ask_fn)
        _attach_duplicates(file_obs, result)
        _apply_memory(result, memory)
        if use_agents:
            use_agents = _run_agents(file_obs, result, agent_model)
        category = result["category"]
        confidence = result["confidence"]
        method = result["method"]
        reasoning = result.get("reasoning", "")

        method_tag = {
            "memory": "🧠 MEMORY",
            "llm": "🤖 LLM",
            "rule-based": "📐 RULES"
        }.get(method, method.upper())

        print(f"  [{method_tag}] {file_obs['name']}")
        print(f"    Category:   {category}")
        print(f"    Confidence: {confidence}")
        if reasoning:
            print(f"    Reason:     {reasoning}")
        if result.get("subcategory"):
            print(f"    Subcategory: {result['subcategory']}")
        if result.get("suggested_filename"):
            print(f"    Suggested:  {result['suggested_filename']}")
        if result.get("is_sensitive"):
            print("    ⚠  SENSITIVE document")
        if "invoice_extraction" in result:
            _print_invoice(result["invoice_extraction"])
            if result["invoice_extraction"]["needs_review"] and collect_feedback:
                review_invoice(file_obs, result, memory)
        if result.get("schema_draft", {}).get("draft"):
            print(f"    🤖 Schema agent drafted {result['schema_draft']['draft']} "
                  "— review it, then run --approve-schema to use it")
        if "document_extraction" in result:
            _print_document(result["document_extraction"])
            if result["document_extraction"]["needs_review"] and collect_feedback:
                review_document(file_obs, result, memory)

        if confidence < confidence_threshold:
            log.info("Skipping %s — low confidence (%.2f)", file_obs["name"], confidence)
            print(f"    ⚠ Skipping — below threshold ({confidence_threshold})\n")
            action_log.append({"name": file_obs["name"], "action": "skipped",
                               "message": f"Low confidence: {confidence}"})
            _record_extraction(file_obs, result, action_log[-1])
            _learn(file_obs, result, memory)
            if collect_feedback:
                ask_for_feedback(file_obs, result)
            continue

        if category == "Unknown":
            log.info("Skipping %s — unknown category", file_obs["name"])
            print("    ⚠ Skipping — unknown category\n")
            action_log.append({"name": file_obs["name"], "action": "skipped",
                               "message": "Unknown category"})
            _record_extraction(file_obs, result, action_log[-1])
            _learn(file_obs, result, memory)
            if collect_feedback:
                ask_for_feedback(file_obs, result)
            continue

        action_result = act(file_obs, category, dry_run=dry_run, classification=result,
                            organised_root=organised_root, run_id=run_id)
        action_log.append(action_result)
        _record_extraction(file_obs, result, action_result)
        _learn(file_obs, result, memory)
        if action_result.get("action") == "moved" and auto_index:
            _index_after_move(Path(action_result["destination"]), result, table_rag_db, index_sensitive)

        if collect_feedback:
            ask_for_feedback(file_obs, result)

        print()

    summarise_actions(action_log)
    log.info("=== Agent finished ===")

    if not dry_run:
        print("  💡 Run 'python main.py --audit' to see the full audit trail.")
        print("  💡 Run 'python main.py --undo' to reverse this run.\n")

    if collect_feedback:
        print("  💡 Run 'python main.py --stats' to see what the agent has learned.\n")


def _make_asker(file_obs: dict, classification: dict, db: str, reader: str | None, index_sensitive: bool):
    """table-rag fallback for missing fields: only with a reader model, which can answer free questions."""
    path = Path(file_obs.get("path", ""))
    if not reader or path.suffix.lower() != ".pdf" or document_type(classification) is None:
        return None
    if not table_rag_available() or (classification.get("is_sensitive") and not index_sensitive):
        return None
    try:
        index_document(path, db)  # the question needs the document in the index
    except TableRagError as exc:
        log.warning("Could not index %s for table-rag questions: %s", path.name, exc)
        return None
    return make_document_asker(path, db=db, reader=reader)


def _record_extraction(file_obs: dict, classification: dict, action_result: dict) -> None:
    """Save the extraction record for reports, and queue it for review when needed."""
    record = classification.get("invoice_extraction") or classification.get("document_extraction")
    if not record:
        return
    moved = action_result.get("action") == "moved"
    path = action_result.get("destination") if moved else file_obs.get("path")
    append_extraction({"name": file_obs["name"], "path": path, "action": action_result.get("action"),
                       "category": classification.get("category"), "sha256": classification.get("file_sha256"),
                       **record})
    if record.get("needs_review"):
        append_review({"name": file_obs["name"], "path": path, "doc_type": record.get("doc_type", "invoice"),
                       "status": "pending", "reasons": record.get("review_reasons", [])})


def run_undo(table_rag_db: str = str(DEFAULT_DB), auto_index: bool = True) -> None:
    restored = undo_last_run()
    if not auto_index or not table_rag_available():
        return
    for entry in restored:
        path = Path(entry["destination"])
        if path.suffix.lower() != ".pdf":
            continue
        try:
            index_document(path, table_rag_db)
            write_table_rag_audit({"action": "index", "trigger": "undo", "path": str(path), "db": table_rag_db})
        except TableRagError as exc:
            print(f"  [table-rag] Could not update index for {path.name}: {exc}")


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


def run_memory(forget: str | None = None, forget_label: str | None = None) -> int:
    memory = Memory()
    if forget:
        removed = memory.forget_vendor(forget)
        print(f"  {'Forgot ' + ', '.join(removed) if removed else 'No vendor named ' + repr(forget)}")
    if forget_label:
        print(f"  {'Forgot' if memory.forget_label(forget_label) else 'No learned label'} {forget_label!r}")
    if forget or forget_label:
        memory.save()
    print(memory.summary())
    return 0


def run_ask(question: str, db: str | None = None, model=None) -> int:
    try:
        result = agents.ask(question, model=model, db=db)
    except agents.AgentsUnavailable as exc:
        print(f"  The corpus agent needs a local model (Ollama): {exc}")
        return 1
    print(f"\n🤖 {result.answer}\n")
    return 0 if result.status == "done" else 1


def _ask_approval(tool: str, args: dict) -> bool:
    print(f"\n  🤖 The action agent wants to {tool.replace('_', ' ')}:")
    for key, value in args.items():
        text = str(value)
        print(f"     {key}: {text if len(text) < 300 else text[:300] + '…'}")
    return input("     Allow? [y/N]: ").strip().lower() == "y"


def run_actions(outbox: str | None = None, auto_approve: bool = False, model=None) -> int:
    approve = (lambda tool, args: True) if auto_approve else _ask_approval
    try:
        result = agents.prepare_actions(approve, outbox=outbox, model=model)
    except agents.AgentsUnavailable as exc:
        print(f"  The action agent needs a local model (Ollama): {exc}")
        return 1
    written = result.data.get("written", [])
    print(f"\n🤖 {result.answer}")
    print(f"  {len(written)} file(s) written to the outbox{':' if written else '.'}")
    for path in written:
        print(f"     {path}")
    return 0 if result.status == "done" else 1


def approve_schema(doc_type: str) -> int:
    import shutil

    from src.agents.tools import SCHEMA_DRAFTS

    draft = SCHEMA_DRAFTS / f"{doc_type}.yaml"
    if not draft.exists():
        print(f"  No draft named {doc_type}.yaml in {SCHEMA_DRAFTS}")
        return 1
    print(draft.read_text(encoding="utf-8"))
    if input(f"  Use this schema for '{doc_type}' documents from now on? [y/N]: ").strip().lower() != "y":
        print("  Not activated.")
        return 1
    shutil.move(str(draft), str(engine.SCHEMA_DIR / draft.name))
    engine.load_schemas.cache_clear()
    engine.load_schemas()  # fails loudly if the schema is invalid
    print(f"  ✓ '{doc_type}' is now a supported document type.")
    return 0


def run_table_rag_index(paths: list[str], db: str, embed_model: str | None = None) -> int:
    try:
        result = index_pdfs(paths, db=db, embed_model=embed_model)
        print(result["output"])
        write_table_rag_audit({"action": "index", **result})
        return 0
    except TableRagError as exc:
        print(f"  [table-rag] Error: {exc}")
        write_table_rag_audit({"action": "index", "status": "error", "error": str(exc), "paths": paths, "db": db})
        return 1


def run_table_rag_ask(
    pdf: str | None,
    question: str,
    db: str,
    retriever: str = "bm25",
    reader: str | None = None,
    rerank: str | None = None,
    k: int = 30,
) -> int:
    try:
        result = ask_tables(
            question,
            pdf=pdf,
            db=db,
            retriever=retriever,
            reader=reader,
            rerank=rerank,
            k=k,
        )
        print_table_rag_result(result)
        write_table_rag_audit({"action": "ask", **result})
        return 0
    except TableRagError as exc:
        print(f"  [table-rag] Error: {exc}")
        write_table_rag_audit({
            "action": "ask",
            "status": "error",
            "error": str(exc),
            "document": pdf,
            "scope": "document" if pdf else "corpus",
            "question": question,
            "db": db,
            "retriever": retriever,
            "reader": reader,
            "rerank": rerank,
            "k": k,
        })
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local IDP agent: classify, extract, check and file documents")

    parser.add_argument("--move", action="store_true", help="Actually move files (default is dry run)")
    parser.add_argument("--feedback", action="store_true", help="Ask for corrections after each classification")
    parser.add_argument("--threshold", type=float, default=0.6,
                        help="Minimum confidence to act on (default: 0.6)")
    parser.add_argument("--path", type=str, default=None, help="Path to organise (default: ~/Desktop)")
    parser.add_argument("--stats", action="store_true", help="Show memory stats and learned patterns")
    parser.add_argument("--clear-memory", action="store_true", help="Wipe all learned patterns")
    parser.add_argument("--undo", action="store_true", help="Undo the last run")
    parser.add_argument("--audit", action="store_true", help="Show recent audit log entries")
    parser.add_argument("--audit-lines", type=int, default=20,
                        help="Number of audit log lines to show (default: 20)")

    parser.add_argument("--no-index", action="store_true",
                        help="Do not add moved PDFs to the table-rag index")
    parser.add_argument("--index-sensitive", action="store_true",
                        help="Also index documents flagged as sensitive")
    parser.add_argument("--report", choices=REPORTS,
                        help="Report across processed documents: documents, invoices, spend-by-vendor, vat-summary, review")
    parser.add_argument("--export", metavar="FILE",
                        help="With --report: write the rows to a .csv or .json file")
    parser.add_argument("--agents", action="store_true",
                        help="Let the repair and schema agents work on documents that need them (local model)")
    parser.add_argument("--agent-model", help="Ollama model for the agents (default: llama3.2 or $IDP_AGENT_MODEL)")
    parser.add_argument("--ask", metavar="QUESTION", help="Ask the corpus agent about your processed documents")
    parser.add_argument("--actions", action="store_true",
                        help="Let the action agent prepare reminders and email drafts (asks before each)")
    parser.add_argument("--yes", action="store_true", help="With --actions: approve every action without asking")
    parser.add_argument("--outbox", help="With --actions: folder for reminders and drafts (default: logs/outbox)")
    parser.add_argument("--approve-schema", metavar="DOC_TYPE",
                        help="Activate a schema the schema agent drafted, after showing it")
    parser.add_argument("--memory", action="store_true", help="Show what the agent remembers about vendors and labels")
    parser.add_argument("--forget", metavar="VENDOR", help="Delete a vendor's profile from memory")
    parser.add_argument("--forget-label", metavar="LABEL", help="Delete a learned label from memory")
    parser.add_argument("--review", action="store_true",
                        help="List documents waiting for human review")

    parser.add_argument("--table-rag-index", nargs="+", metavar="PATH",
                        help="Index PDF file(s) or folder with table-rag")
    parser.add_argument("--table-rag-ask", nargs=2, metavar=("PDF", "QUESTION"),
                        help="Ask one PDF a table-grounded question with table-rag")
    parser.add_argument("--table-rag-ask-corpus", metavar="QUESTION",
                        help="Ask a table-grounded question across the whole index")
    parser.add_argument("--table-rag-db", default=str(DEFAULT_DB),
                        help="table-rag SQLite index (default: table-rag-index.db)")
    parser.add_argument("--table-rag-embed-model",
                        help="Add embeddings while indexing, e.g. BAAI/bge-small-en-v1.5")
    parser.add_argument("--table-rag-retriever", choices=("bm25", "dense", "hybrid"), default="bm25",
                        help="Retrieval strategy for Table-RAG questions (default: bm25)")
    parser.add_argument("--table-rag-reader",
                        help="Optional Hugging Face reader model for flexible answers")
    parser.add_argument("--table-rag-rerank",
                        help="Optional cross-encoder model to rerank retrieved evidence")
    parser.add_argument("--table-rag-k", type=int, default=30,
                        help="Number of Table-RAG candidates to retrieve (default: 30)")

    args = parser.parse_args()

    table_rag_actions = [args.table_rag_index, args.table_rag_ask, args.table_rag_ask_corpus]
    if sum(action is not None for action in table_rag_actions) > 1:
        parser.error("choose only one Table-RAG action")
    if args.export and not args.report:
        parser.error("--export requires --report")
    if not any(action is not None for action in table_rag_actions) and (
        args.table_rag_embed_model
        or args.table_rag_rerank
        or args.table_rag_retriever != "bm25"
        or args.table_rag_k != 30
    ):
        parser.error("Table-RAG options require a Table-RAG index or ask command")
    if args.table_rag_index is not None and (
        args.table_rag_reader
        or args.table_rag_rerank
        or args.table_rag_retriever != "bm25"
        or args.table_rag_k != 30
    ):
        parser.error("retrieval and reader options require a Table-RAG ask command")
    if (args.table_rag_ask or args.table_rag_ask_corpus is not None) and args.table_rag_embed_model:
        parser.error("--table-rag-embed-model requires --table-rag-index")

    if args.table_rag_index:
        raise SystemExit(run_table_rag_index(
            args.table_rag_index, args.table_rag_db, embed_model=args.table_rag_embed_model
        ))

    if args.table_rag_ask:
        pdf, question = args.table_rag_ask
        raise SystemExit(run_table_rag_ask(
            pdf, question, args.table_rag_db, args.table_rag_retriever,
            args.table_rag_reader, args.table_rag_rerank, args.table_rag_k,
        ))

    if args.table_rag_ask_corpus is not None:
        raise SystemExit(run_table_rag_ask(
            None, args.table_rag_ask_corpus, args.table_rag_db, args.table_rag_retriever,
            args.table_rag_reader, args.table_rag_rerank, args.table_rag_k,
        ))

    if args.agent_model:
        from src.agents import runtime as agent_runtime

        agent_runtime.DEFAULT_MODEL = args.agent_model

    if args.memory or args.forget or args.forget_label:
        raise SystemExit(run_memory(args.forget, args.forget_label))

    if args.ask:
        raise SystemExit(run_ask(args.ask, args.table_rag_db))

    if args.actions:
        raise SystemExit(run_actions(args.outbox, auto_approve=args.yes))

    if args.approve_schema:
        raise SystemExit(approve_schema(args.approve_schema))

    if args.report:
        raise SystemExit(run_report(args.report, args.export))

    if args.review:
        raise SystemExit(run_report("review"))

    if args.stats:
        show_stats()

    elif args.clear_memory:
        confirm = input("Clear all learned patterns? [y/N]: ")
        if confirm.lower() == "y":
            clear_memory()
        else:
            print("Cancelled.")

    elif args.undo:
        run_undo(args.table_rag_db, auto_index=not args.no_index)

    elif args.audit:
        show_audit_log(last_n=args.audit_lines)

    else:
        run_agent(
            scan_path=args.path,
            dry_run=not args.move,
            confidence_threshold=args.threshold,
            collect_feedback=args.feedback,
            table_rag_db=args.table_rag_db,
            auto_index=not args.no_index,
            index_sensitive=args.index_sensitive,
            table_rag_reader=args.table_rag_reader,
            use_agents=args.agents,
        )
