# Extraction benchmark

100 documents · LLM off · 2.37 s

| Metric | Result |
|---|---|
| Document type recognised | 100.0% |
| Field accuracy (table-grounded pipeline) | **93.6%** |
| Field accuracy (text-only regex baseline) | 44.8% |
| Field precision (pipeline) | 100.0% |
| Documents with every field correct | 88.0% |
| Line-item count correct | 88.0% |
| Clean documents arithmetically verified | 92.2% |
| Injected errors caught (sent to review) | 91.3% |
| Review precision / recall | 95.5% / 91.3% |

## By document type

| Slice | Docs | Type ok | Fields (pipeline) | Fields (text only) | Verified | Errors caught | False reviews |
|---|---|---|---|---|---|---|---|
| bank_statement | 25 | 100.0% | 95.8% | 53.1% | 85.7% | 100.0% | 0 |
| invoice | 25 | 100.0% | 93.8% | 49.7% | 93.3% | 90.0% | 1 |
| payslip | 25 | 100.0% | 94.7% | 55.6% | 100.0% | 100.0% | 0 |
| receipt | 25 | 100.0% | 91.0% | 25.0% | 90.5% | 75.0% | 0 |

## By file format

| Slice | Docs | Type ok | Fields (pipeline) | Fields (text only) | Verified | Errors caught | False reviews |
|---|---|---|---|---|---|---|---|
| csv | 3 | 100.0% | 100.0% | 0.0% | 100.0% | – | 0 |
| docx | 3 | 100.0% | 100.0% | 25.0% | 100.0% | 100.0% | 0 |
| pdf | 79 | 100.0% | 100.0% | 46.9% | 100.0% | 100.0% | 0 |
| pdf_borderless | 12 | 100.0% | 47.7% | 47.7% | 25.0% | 50.0% | 1 |
| xlsx | 3 | 100.0% | 100.0% | 0.0% | 100.0% | 100.0% | 0 |

## By language

| Slice | Docs | Type ok | Fields (pipeline) | Fields (text only) | Verified | Errors caught | False reviews |
|---|---|---|---|---|---|---|---|
| de | 48 | 100.0% | 86.5% | 43.4% | 85.4% | 71.4% | 1 |
| en | 52 | 100.0% | 100.0% | 46.1% | 100.0% | 100.0% | 0 |

## Per field

| Field | Accuracy | Correct | Wrong | Missed | Spurious |
|---|---|---|---|---|---|
| bank_statement.account_holder | 86.4% | 19 | 0 | 3 | 0 |
| bank_statement.closing_balance | 100.0% | 25 | 0 | 0 | 0 |
| bank_statement.currency | 100.0% | 19 | 0 | 0 | 0 |
| bank_statement.iban | 100.0% | 22 | 0 | 0 | 0 |
| bank_statement.opening_balance | 100.0% | 25 | 0 | 0 | 0 |
| bank_statement.statement_period | 86.4% | 19 | 0 | 3 | 0 |
| bank_statement.total_credits | 100.0% | 4 | 0 | 0 | 0 |
| bank_statement.total_debits | 100.0% | 4 | 0 | 0 | 0 |
| invoice.currency | 100.0% | 25 | 0 | 0 | 0 |
| invoice.due_date | 96.0% | 24 | 0 | 1 | 0 |
| invoice.invoice_id | 95.0% | 19 | 0 | 1 | 0 |
| invoice.net_amount | 88.0% | 22 | 0 | 3 | 0 |
| invoice.total_amount | 100.0% | 25 | 0 | 0 | 0 |
| invoice.vat_amount | 88.0% | 22 | 0 | 3 | 0 |
| invoice.vat_rate | 88.0% | 22 | 0 | 3 | 0 |
| invoice.vendor | 96.0% | 24 | 0 | 1 | 0 |
| payslip.currency | 100.0% | 25 | 0 | 0 | 0 |
| payslip.employee | 88.0% | 22 | 0 | 3 | 0 |
| payslip.employer | 88.0% | 22 | 0 | 3 | 0 |
| payslip.gross_pay | 100.0% | 25 | 0 | 0 | 0 |
| payslip.net_pay | 100.0% | 25 | 0 | 0 | 0 |
| payslip.pay_period | 88.0% | 22 | 0 | 3 | 0 |
| payslip.total_deductions | 100.0% | 19 | 0 | 0 | 0 |
| receipt.currency | 100.0% | 25 | 0 | 0 | 0 |
| receipt.date | 88.0% | 22 | 0 | 3 | 0 |
| receipt.merchant | 88.0% | 22 | 0 | 3 | 0 |
| receipt.payment_method | 88.0% | 22 | 0 | 3 | 0 |
| receipt.receipt_no | 88.0% | 22 | 0 | 3 | 0 |
| receipt.total_amount | 100.0% | 25 | 0 | 0 | 0 |
| receipt.vat_amount | 88.0% | 22 | 0 | 3 | 0 |
| receipt.vat_rate | 88.0% | 22 | 0 | 3 | 0 |

12 document(s) with at least one problem are listed in the JSON result.
