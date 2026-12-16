# Local Payment Exception Agent

A local agent for extracting invoices and bank statements, checking their numbers, and
matching invoice payments to statement lines. Documents with extraction conflicts,
arithmetic errors, duplicate signals, or unexpected vendor details are queued for human
review.

The deterministic extraction and checks run locally. Structured PDF tables use
[`table-rag`](https://github.com/namita-tj/table-rag); DOCX, XLSX, and CSV tables are
normalized into the same representation. The optional invoice repair agent uses a local
Ollama model and only accepts values printed in the source document when the checks pass.

## Run

```bash
python main.py --path ~/Downloads
python main.py --path ~/Downloads --feedback
python main.py --path ~/Downloads --agents
python main.py --report payments
python main.py --review
```

`--path` defaults to `~/Desktop`. Processing does not move or rename files. Extractions
and review decisions are stored as JSONL under `logs/`; vendor profiles and learned
field labels are stored locally in `src/idp_memory.json`.

Useful options:

| Option | Purpose |
|---|---|
| `--feedback` | Interactively accept or correct documents needing review |
| `--agents` | Let the optional repair agent investigate an invoice check failure |
| `--report payments` | Match extracted invoices against bank-statement debits |
| `--report documents` / `--report invoices` | Review extracted document or invoice data |
| `--report review` or `--review` | List documents waiting for human review |
| `--report <name> --export FILE` | Export a report as CSV or JSON |
| `--memory` | Show learned vendor profiles and field labels |
| `--forget VENDOR` | Remove a vendor profile |

Payment matches are reported as **paid**, **possible** (amount matches, but identity is
uncertain), or **unpaid**. Matching is a review aid; it does not initiate or authorize
payments.

## Processing flow

1. Scan the selected folder and recognize invoices and bank statements.
2. Read text and structured tables; extract fields and transaction/line-item rows.
3. Run invoice arithmetic, statement balance, and IBAN checks.
4. Compare vendor details with verified memory and flag likely duplicates.
5. Persist extractions and send uncertain documents to the human review queue.
6. Match invoices to bank-statement lines in the payments report.

The generic YAML schema engine is retained for payment document extraction. Active
schemas are in `extractors/schemas/`. The agent runtime is in `src/agents/runtime.py`;
only the repair agent is enabled.

## Local model setup

Ollama is optional for deterministic extraction. To enable the repair agent:

```bash
ollama pull llama3.2
ollama serve
```

## Development

```bash
pip install -r requirements.txt
pytest
```
