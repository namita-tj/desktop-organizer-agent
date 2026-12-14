# Extraction benchmark

107 documents · LLM off · 2.93 s

| Metric | Result |
|---|---|
| Document type recognised | 100.0% |
| Field accuracy (table-grounded pipeline) | **94.1%** |
| Field accuracy (text-only regex baseline) | 45.2% |
| Field precision (pipeline) | 100.0% |
| Documents with every field correct | 88.8% |
| Line-item count correct | 88.8% |
| Clean documents arithmetically verified | 92.2% |
| Injected errors caught (sent to review) | 93.3% |
| Duplicates caught / false duplicate flags | 100.0% / 0 |
| Review precision / recall | 96.5% / 93.3% |

## By document type

| Slice | Docs | Type ok | Fields (pipeline) | Fields (text only) | Verified | Errors caught | False reviews |
|---|---|---|---|---|---|---|---|
| bank_statement | 26 | 100.0% | 96.0% | 53.7% | 85.7% | 100.0% | 0 |
| invoice | 31 | 100.0% | 95.0% | 49.4% | 93.3% | 93.8% | 1 |
| payslip | 25 | 100.0% | 94.7% | 55.6% | 100.0% | 100.0% | 0 |
| receipt | 25 | 100.0% | 91.0% | 25.0% | 90.5% | 75.0% | 0 |

## By file format

| Slice | Docs | Type ok | Fields (pipeline) | Fields (text only) | Verified | Errors caught | False reviews |
|---|---|---|---|---|---|---|---|
| csv | 3 | 100.0% | 100.0% | 0.0% | 100.0% | – | 0 |
| docx | 3 | 100.0% | 100.0% | 25.0% | 100.0% | 100.0% | 0 |
| pdf | 86 | 100.0% | 100.0% | 47.1% | 100.0% | 100.0% | 0 |
| pdf_borderless | 12 | 100.0% | 47.7% | 47.7% | 25.0% | 50.0% | 1 |
| xlsx | 3 | 100.0% | 100.0% | 0.0% | 100.0% | 100.0% | 0 |

## By language

| Slice | Docs | Type ok | Fields (pipeline) | Fields (text only) | Verified | Errors caught | False reviews |
|---|---|---|---|---|---|---|---|
| de | 52 | 100.0% | 87.7% | 43.6% | 85.4% | 81.8% | 1 |
| en | 55 | 100.0% | 100.0% | 46.7% | 100.0% | 100.0% | 0 |

## Per field

| Field | Accuracy | Correct | Wrong | Missed | Spurious |
|---|---|---|---|---|---|
| bank_statement.account_holder | 87.0% | 20 | 0 | 3 | 0 |
| bank_statement.closing_balance | 100.0% | 26 | 0 | 0 | 0 |
| bank_statement.currency | 100.0% | 20 | 0 | 0 | 0 |
| bank_statement.iban | 100.0% | 23 | 0 | 0 | 0 |
| bank_statement.opening_balance | 100.0% | 26 | 0 | 0 | 0 |
| bank_statement.statement_period | 87.0% | 20 | 0 | 3 | 0 |
| bank_statement.total_credits | 100.0% | 4 | 0 | 0 | 0 |
| bank_statement.total_debits | 100.0% | 4 | 0 | 0 | 0 |
| invoice.currency | 100.0% | 31 | 0 | 0 | 0 |
| invoice.due_date | 96.8% | 30 | 0 | 1 | 0 |
| invoice.invoice_id | 95.8% | 23 | 0 | 1 | 0 |
| invoice.net_amount | 90.3% | 28 | 0 | 3 | 0 |
| invoice.total_amount | 100.0% | 31 | 0 | 0 | 0 |
| invoice.vat_amount | 90.3% | 28 | 0 | 3 | 0 |
| invoice.vat_rate | 90.3% | 28 | 0 | 3 | 0 |
| invoice.vendor | 96.8% | 30 | 0 | 1 | 0 |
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
