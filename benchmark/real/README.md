# Your real documents

Put 15–20 **anonymised** documents here (invoices, receipts, bank statements, payslips; PDF, DOCX, XLSX or CSV). Everything in this folder except this README is ignored by git, so the documents and their labels stay on your machine.

```bash
python -m benchmark.label benchmark/real      # drafts labels.draft.json from the pipeline's guesses
# check every entry against its document, fix values, set "verified": true, save as labels.json
python -m benchmark.run --corpus benchmark/real
```

Results are written to `benchmark/real/results/` (also ignored). Publish the summary table, not the documents.

Good coverage: a mix of types, both languages, a few scans or photos-as-PDF, a document with a mistake, and one invoice you received twice.
