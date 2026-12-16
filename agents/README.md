# Repair agent

The repair agent is defined by [`repair.md`](repair.md). Its front matter is the
runtime-enforced contract; the body contains its instructions.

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

The runtime (`src/agents/runtime.py`) enforces the contract regardless of what the model says: a tool outside the list is refused, a tool that writes more than `writes` allows makes the file fail to load, and the loop stops at `max_steps`. **No tool writes to memory** — memory only learns from verified documents and human confirmations. Every run is logged to `logs/agents.jsonl`.

It runs on a local model through [Ollama](https://ollama.com) (`ollama pull llama3.2`).
Without Ollama, the repair step is skipped and deterministic extraction continues.
