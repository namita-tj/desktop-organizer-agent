"""Builds small invoice PDFs with ruled tables (reportlab ships with table-rag)."""

from __future__ import annotations

from pathlib import Path


def make_invoice_pdf(path: Path, total: str = "1,428.00", vendor: str = "Nordlicht GmbH",
                     invoice_no: str = "INV-2026-001") -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
    meta = Table([["Invoice No", invoice_no], ["Due Date", "31/01/2027"], ["Vendor", vendor]])
    meta.setStyle(grid)
    items = Table([
        ["Description", "Qty", "Unit Price", "Amount"],
        ["Consulting hours", "8", "100.00", "800.00"],
        ["Software licence", "2", "200.00", "400.00"],
        ["Subtotal", "", "", "1,200.00"],
        ["VAT 19%", "", "", "228.00"],
        ["Total Due", "", "", total],
    ])
    items.setStyle(grid)
    SimpleDocTemplate(str(path), pagesize=A4).build([
        Paragraph("Invoice", styles["Title"]),
        Paragraph(f"{vendor}, Stuttgart", styles["Normal"]),
        Spacer(1, 12), meta, Spacer(1, 12), items, Spacer(1, 12),
        Paragraph("Please pay within 30 days. Currency: EUR", styles["Normal"]),
    ])
    return path
