"""
invoice.py — Extract structured invoice fields from raw document text.

Designed for real-world invoice text from PDFs, DOCX and OCR. Regex extraction
provides deterministic, offline results; the optional LangChain Ollama chain can
fill missing fields and all responses are validated with Pydantic.
"""

import re
from typing import Optional

from pydantic import BaseModel, Field


class InvoiceOutput(BaseModel):
    """Validated structured invoice fields returned by invoice extraction."""

    vendor: Optional[str] = None
    invoice_id: Optional[str] = None
    total_amount: Optional[float] = Field(default=None, ge=0)
    vat_rate: Optional[float] = Field(default=None, ge=0, le=1)
    due_date: Optional[str] = None
    currency: Optional[str] = None


# ── Helpers ────────────────────────────────────────────────────────────────


def _clean(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _first_match(patterns: list, text: str, flags: int = 0) -> Optional[str]:
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match.group(1).strip()
    return None


def _parse_amount(value: str) -> Optional[float]:
    if not value:
        return None

    value = value.strip().replace(" ", "")

    if re.match(r'^\d{1,3}(\.\d{3})+(,\d{1,2})?$', value):
        value = value.replace(".", "").replace(",", ".")
    elif re.match(r'^\d{1,3}(,\d{3})+(\.\d{1,2})?$', value):
        value = value.replace(",", "")
    elif re.match(r'^\d+,\d{1,2}$', value):
        value = value.replace(",", ".")
    else:
        value = value.replace(",", "")

    try:
        amount = float(value)
        return amount if amount >= 0 else None
    except ValueError:
        return None


def _empty_fields() -> dict:
    return {
        "vendor": None,
        "invoice_id": None,
        "total_amount": None,
        "vat_rate": None,
        "due_date": None,
        "currency": None,
    }


# ── Field extractors ───────────────────────────────────────────────────────


def extract_vendor(text: str) -> Optional[str]:
    patterns = [
        r'[Vv]endor[:\-\s]+([A-Za-z][\w\s&.,]+?)(?=\s{2,}|\d|Invoice|Total|VAT|Due|$)',
        r'[Ss]upplier[:\-\s]+([A-Za-z][\w\s&.,]+?)(?=\s{2,}|\d|Invoice|Total|VAT|Due|$)',
        r'[Ff]rom[:\-\s]+([A-Za-z][\w\s&.,]+?)(?=\s{2,}|\d|Invoice|Total|VAT|Due|$)',
        r'[Bb]ill\s+[Ff]rom[:\-\s]+([A-Za-z][\w\s&.,]+?)(?=\s{2,}|\d|Invoice|Total|VAT|Due|$)',
    ]
    result = _first_match(patterns, text, re.IGNORECASE)
    return result.strip() if result else None


def extract_invoice_id(text: str) -> Optional[str]:
    patterns = [
        r'\b(INV[-\s]?\d{3,})\b',
        r'[Ii]nvoice\s+[Nn]o\.?\s*[:\-]?\s*([A-Z0-9][\w\-]+)',
        r'[Ii]nvoice\s*#\s*([A-Z0-9][\w\-]+)',
        r'[Ii]nvoice[:\-]\s*([A-Z0-9][\w\-]+)',
    ]
    return _first_match(patterns, text, re.IGNORECASE)


def extract_total_amount(text: str) -> Optional[float]:
    label_patterns = [
        r'(?:Total\s+Due|Grand\s+Total|Amount\s+Due|Total\s+Amount|Total)[:\-\s]+[€$£]?\s*([\d.,\s]+)',
        r'[€$£]\s*([\d.,]+)',
    ]

    raw = _first_match(label_patterns, text, re.IGNORECASE)
    if raw:
        token = re.split(r'\s+[A-Za-z]', raw)[0].strip()
        return _parse_amount(token)
    return None


def extract_vat_rate(text: str) -> Optional[float]:
    match = re.search(r'VAT\s*[:\-]{0,2}\s*(\d{1,2})\s*%', text, re.IGNORECASE)
    if match:
        return round(float(match.group(1)) / 100, 4)
    return None


def extract_due_date(text: str) -> Optional[str]:
    patterns = [
        r'[Dd]ue\s+[Dd]ate[:\-\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
        r'[Pp]ayable\s+[Bb]y[:\-\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.\d{2,4})',
        r'[Pp]ayment\s+[Dd]ue[:\-\s]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.\d{2,4})',
    ]
    return _first_match(patterns, text, re.IGNORECASE)


def extract_currency(text: str) -> Optional[str]:
    if "€" in text:
        return "EUR"
    if "$" in text:
        return "USD"
    if "£" in text:
        return "GBP"
    if "¥" in text:
        return "JPY"

    match = re.search(r'\b(EUR|USD|GBP|CHF|JPY)\b', text)
    return match.group(1) if match else None


# ── Optional LangChain extraction ──────────────────────────────────────────

INVOICE_PROMPT_TEMPLATE = """Extract invoice fields from the text below.
Use null for a field that is not clearly present. Do not invent values.

Invoice text:
{text}

{format_instructions}"""


def extract_invoice_fields_llm(text: str, model: str = "llama3.2") -> dict:
    """Use LangChain Ollama and Pydantic parsing to extract missing invoice fields."""
    try:
        from langchain_core.output_parsers import PydanticOutputParser
        from langchain_core.prompts import PromptTemplate
        from langchain_ollama import ChatOllama

        parser = PydanticOutputParser(pydantic_object=InvoiceOutput)
        prompt = PromptTemplate(
            template=INVOICE_PROMPT_TEMPLATE,
            input_variables=["text", "format_instructions"],
        )
        llm = ChatOllama(
            model=model,
            base_url="http://localhost:11434",
            temperature=0.1,
            format="json",
            client_kwargs={"timeout": 30},
        )
        parsed = (prompt | llm | parser).invoke({
            "text": _clean(text)[:8000],
            "format_instructions": parser.get_format_instructions(),
        })
        return parsed.model_dump()
    except Exception:
        return _empty_fields()


# ── Public API ─────────────────────────────────────────────────────────────


def extract_invoice_fields(text: str, use_llm: bool = False) -> dict:
    """Extract validated invoice fields.

    Regex extraction is always run first and remains deterministic. When
    ``use_llm=True``, LangChain Ollama fills only fields that the regexes could
    not find. The result is always validated by ``InvoiceOutput``.
    """
    if not text or not text.strip():
        return InvoiceOutput().model_dump()

    cleaned = _clean(text)
    result = {
        "vendor": extract_vendor(cleaned),
        "invoice_id": extract_invoice_id(cleaned),
        "total_amount": extract_total_amount(cleaned),
        "vat_rate": extract_vat_rate(cleaned),
        "due_date": extract_due_date(cleaned),
        "currency": extract_currency(cleaned),
    }

    if use_llm:
        llm_result = extract_invoice_fields_llm(cleaned)
        for field, value in llm_result.items():
            if result.get(field) is None and value is not None:
                result[field] = value

    try:
        return InvoiceOutput.model_validate(result).model_dump()
    except Exception:
        # Keep the public API safe if malformed values somehow reach this point.
        return InvoiceOutput().model_dump()


# ── Quick test ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    sample = """
    Invoice No INV-4521
    Date: 12.04.2026
    Due Date: 30/04/2026

    Vendor: Siemens AG
    Munich, Germany

    Description: Software Development Services
    Subtotal: €24,500
    VAT: 19%
    Total Due: €29,155.00

    Payment Terms: Net 30
    """

    fields = extract_invoice_fields(sample)
    print("Extracted invoice fields:")
    for key, value in fields.items():
        print(f"  {key:15s}: {value}")
