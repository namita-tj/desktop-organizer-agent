"""Recognize invoice and bank-statement documents for payment exception processing."""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from src.logger import get_logger
from src.extractor import extract_text
from src.entities import extract_entities
from src.tables import extract_tables, table_signals

log = get_logger(__name__)
PAYMENT_DOCUMENT_TYPES = ("invoice", "bank_statement")
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".csv", ".txt"}
PAYMENT_TERMS = (
    "invoice", "rechnung", "due date", "total due", "bill to", "supplier", "vendor",
    "bank statement", "kontoauszug", "iban", "opening balance", "closing balance",
    "account holder", "debit", "credit", "payment",
)


class ClassificationOutput(BaseModel):
    doc_type: Literal["invoice", "bank_statement", "unknown"]
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    reasoning: str = ""


def _rule_based_classify(file_obs: dict) -> dict:
    name = file_obs["name"].lower()
    table_hint = (file_obs.get("table_signals") or {}).get("doc_type_hint")
    entity_hint = (file_obs.get("entities") or {}).get("document_type")
    if entity_hint in PAYMENT_DOCUMENT_TYPES:
        doc_type, confidence, signal = entity_hint, 0.85, f"content:{entity_hint}"
    elif table_hint in PAYMENT_DOCUMENT_TYPES:
        doc_type, confidence, signal = table_hint, 0.95, f"table:{table_hint}"
    elif any(word in name for word in ("invoice", "rechnung", "rechnungs")):
        doc_type, confidence, signal = "invoice", 0.65, "filename:invoice"
    elif any(word in name for word in ("bank_statement", "bank-statement", "kontoauszug", "statement")):
        doc_type, confidence, signal = "bank_statement", 0.65, "filename:bank_statement"
    else:
        doc_type, confidence, signal = "unknown", 0.0, None

    return {
        "name": file_obs["name"],
        "doc_type": doc_type,
        "confidence": confidence,
        "signals": [signal] if signal else [],
        "reasoning": f"Recognized from {signal}" if signal else "",
        "method": "rules",
    }


OLLAMA_URL = "http://localhost:11434"
OLLAMA_MODEL = "llama3.2"

PROMPT_TEMPLATE = """You are a payment-document classifier.
Identify whether this is an invoice, a bank statement, or neither.

Allowed document types: invoice, bank_statement, unknown.

Document metadata:
Filename:   {name}
Extension:  {extension}
Size:       {size_kb} KB

Content preview (first 2000 chars):
{content}

Extracted entities:
{entities}

Table structure:
{tables}

Respond ONLY with valid JSON:
{{
  "doc_type": "<invoice, bank_statement, or unknown>",
  "confidence": <0.0-1.0>,
  "reasoning": "<one sentence>"
}}"""


def _escape_prompt_template(template: str) -> str:
    escaped = template.replace("{", "{{").replace("}", "}}")
    for variable in ("name", "extension", "size_kb", "content", "entities", "tables",
                     "format_instructions"):
        escaped = escaped.replace("{{" + variable + "}}", "{" + variable + "}")
    return escaped


def _call_llm(file_obs: dict) -> dict | None:
    try:
        from langchain_core.output_parsers import PydanticOutputParser
        from langchain_core.prompts import PromptTemplate
        from langchain_ollama import ChatOllama

        parser = PydanticOutputParser(pydantic_object=ClassificationOutput)
        size_kb = round(file_obs.get("size_bytes", 0) / 1024, 1)
        prompt = PromptTemplate(
            template=_escape_prompt_template(PROMPT_TEMPLATE + "\n\n{format_instructions}"),
            input_variables=["name", "extension", "size_kb", "content", "entities", "tables",
                             "format_instructions"],
        )
        llm = ChatOllama(model=OLLAMA_MODEL, base_url=OLLAMA_URL, temperature=0.1,
                         format="json", client_kwargs={"timeout": 30})
        chain = prompt | llm | parser
        parsed_output = chain.invoke({
            "name": file_obs["name"],
            "extension": file_obs["extension"],
            "size_kb": size_kb,
            "content": file_obs.get("content", ""),
            "entities": json.dumps(file_obs.get("entities", {}), indent=2),
            "tables": describe_tables(file_obs.get("table_signals") or {}),
            "format_instructions": parser.get_format_instructions(),
        })
        parsed = parsed_output.model_dump()
        log.debug("LLM: %s -> %s (%.2f)", file_obs["name"], parsed["doc_type"], parsed.get("confidence", 0))
        return parsed
    except Exception as exc:
        log.warning("Ollama LangChain call failed for %s: %s", file_obs["name"], exc)
        return None


def describe_tables(signals: dict) -> str:
    """One short paragraph about the document's tables for the LLM prompt."""
    if not signals.get("table_count"):
        return "No tables found."
    lines = [f"{signals['table_count']} table(s)."]
    if signals.get("headers"):
        lines.append("Column headers: " + ", ".join(signals["headers"][:20]))
    if signals.get("titles"):
        lines.append("Table titles: " + ", ".join(signals["titles"][:5]))
    if signals.get("doc_type_hint"):
        lines.append(f"The table layout looks like a {signals['doc_type_hint']} "
                     f"({', '.join(signals['hint_evidence'])}).")
    return "\n".join(lines)


def classify_file(file_obs: dict) -> dict:
    print(f"  Classifying: {file_obs['name']}")

    extension = str(file_obs.get("extension") or "").lower()
    if not extension:
        extension = Path(file_obs["name"]).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        return {
            "name": file_obs["name"],
            "doc_type": "unknown",
            "confidence": 0.0,
            "signals": [],
            "reasoning": f"Unsupported file type: {extension or 'no extension'}",
            "method": "rules",
        }

    content = ""
    entities = {}
    tables_info = table_signals([])
    if "path" in file_obs:
        content = extract_text(file_obs)
        entities = extract_entities(content) if content else {}
        tables_info = table_signals(extract_tables(file_obs["path"]))
        # Table headers such as Qty / Unit price / Amount are stronger evidence of the
        # document type than keywords, so they fill in what the text could not tell.
        hint = tables_info.get("doc_type_hint")
        if hint and entities.get("document_type", "unknown") == "unknown":
            entities["document_type"] = hint

    enriched_obs = dict(file_obs)
    enriched_obs["content"] = content
    enriched_obs["entities"] = entities
    enriched_obs["table_signals"] = tables_info

    rule_result = _rule_based_classify(enriched_obs)
    if rule_result["doc_type"] in PAYMENT_DOCUMENT_TYPES:
        rule_result.update(entities=entities, is_sensitive=entities.get("is_sensitive", False),
                           table_signals=tables_info)
        return rule_result

    search_text = " ".join((file_obs["name"], content, *tables_info.get("headers", []))).casefold()
    if not any(term in search_text for term in PAYMENT_TERMS):
        rule_result.update(entities=entities, is_sensitive=entities.get("is_sensitive", False),
                           table_signals=tables_info)
        return rule_result

    llm_result = _call_llm(enriched_obs)
    if llm_result:
        doc_type = llm_result.get("doc_type")
        if doc_type not in (*PAYMENT_DOCUMENT_TYPES, "unknown"):
            log.warning("LLM returned unsupported document type %r for %s", doc_type, file_obs["name"])
            doc_type = "unknown"
        try:
            confidence = round(float(llm_result.get("confidence", 0.8)), 2)
            confidence = max(0.0, min(1.0, confidence))
        except (TypeError, ValueError):
            confidence = 0.8
        return {
            "name": file_obs["name"],
            "doc_type": doc_type,
            "confidence": confidence,
            "reasoning": llm_result.get("reasoning", ""),
            "entities": entities,
            "is_sensitive": entities.get("is_sensitive", False),
            "method": "llm",
            "table_signals": tables_info,
        }

    rule_result.update(entities=entities, is_sensitive=entities.get("is_sensitive", False),
                       table_signals=tables_info)
    return rule_result


if __name__ == "__main__":
    samples = [
        {"name": "invoice_4521.pdf", "extension": ".pdf", "size_bytes": 204800},
        {"name": "kontoauszug_march.csv", "extension": ".csv", "size_bytes": 512000},
        {"name": "random_thing_xyz123.blob", "extension": ".blob", "size_bytes": 1024},
    ]
    for sample in samples:
        result = classify_file(sample)
        print(f"  -> {result['doc_type']} ({result['confidence']}) [{result['method']}]")
        if result.get("reasoning"):
            print(f"     Reason: {result['reasoning']}")
