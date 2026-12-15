# Agents

Each agent is one Markdown file. The front matter is its contract; the body is its instructions.

| Agent | Role | Trigger | Writes | Asks first |
|---|---|---|---|---|
| [`repair`](repair.md) | Fix a document whose checks failed, using only values printed in it | `--agents`, document needs review | nothing (the pipeline applies a verified fix) | – |
| [`schema`](schema.md) | Draft a schema for an unknown document type | `--agents`, tables but no schema | a draft in `extractors/schemas/drafts/` | – (drafts are inactive until `--approve-schema`) |
| [`corpus`](corpus.md) | Answer questions across processed documents | `--ask "…"` | nothing (read-only) | – |
| [`action`](action.md) | Due-date reminders and vendor email drafts | `--actions` | `.ics` / email drafts in the outbox | every write |

## Format

```markdown
---
name: repair                      # unique name
role: one line, what it is for
trigger: when the pipeline runs it
tools: [show_problem, try_values]  # the only tools it may call (src/agents/tools.py)
writes: none                      # none | drafts | outbox — the most it may change
requires_approval: false          # true: every write is confirmed by the person
max_steps: 8                      # hard limit on model turns
model: llama3.2                   # optional; default $IDP_AGENT_MODEL or llama3.2
---
Instructions for the model…
```

The runtime (`src/agents/runtime.py`) enforces the contract regardless of what the model says: a tool outside the list is refused, a tool that writes more than `writes` allows makes the file fail to load, approvals are asked before writes, and the loop stops at `max_steps`. **No tool writes to memory** — memory only learns from verified documents and human confirmations. Every run is logged to `logs/agents.jsonl`.

Agents run on a local model through [Ollama](https://ollama.com) (`ollama pull llama3.2`). Without Ollama they are skipped and the pipeline works exactly as before.
