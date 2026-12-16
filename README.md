# Prewise Digital — Agentic Lead Automation Workflow

End-to-end agentic lead-automation system (**Capture → Qualify → Store → Score → Act**) built for Prewise Digital's AI Engineer (AI Workflows) take-home assignment.

It ingests Instagram-style (DM, comment, lead form) and Website-style (contact/consultation form) payloads, normalizes and validates them into a canonical schema, runs prompt-injection & sensitivity guardrails, extracts structured qualification fields, deduplicates and persists leads in SQLite, scores them (`Hot`, `Warm`, `Cold`) with calibrated confidence, and routes them to safe dry-run actions or human handover.

---

## Architecture & Stack Justification

- **Language & Runtime**: Python 3.9+ standard library only (`sqlite3`, `dataclasses`, `http.server`, `urllib.request`, `unittest`). Zero third-party dependencies are required to run the default workflow, dashboard, tests, and evaluation harness from a clean checkout.
- **Optional LLM Hybrid Mode**: Supports any OpenAI-compatible Chat Completions endpoint via environment variables (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, `LEAD_AUTO_MODE=llm_hybrid`), with automatic JSON repair, retry, and deterministic fallback on timeout or malformed output.
- **Database (CRM)**: Local SQLite (`data/crm.db`) with tables for `leads`, `lead_dedupe_keys`, `processed_events` (idempotency), `lead_history`, `audit_logs`, `followups_log`, `error_queue`, and `human_feedback`.

### Project Layout

```text
prewise-lead-automation/
├── data/
│   └── synthetic_leads.json        # 36 labelled synthetic leads across 7 categories
├── docs/
│   ├── workflow_diagram.md         # End-to-end Mermaid architecture & failure paths
│   ├── prompt_pack.md              # Versioned prompts (v1, v2) & JSON schemas
│   ├── scoring_rubric.md           # One-page Hot/Warm/Cold rubric & guardrails
│   ├── evaluation_report.md        # Reproducible metrics, confusion matrix & failure analysis
│   ├── mini_prd.md                 # 1–2 page product requirements document
│   ├── reflection.md               # Half-page engineering reflection
│   └── demo_runbook.md             # 3–5 minute video walkthrough script & commands
├── eval/
│   └── results.json                # Generated evaluation output (v1 vs v2)
├── src/lead_automation/
│   ├── schemas.py                  # Schemas, state machine transitions, JSON repair
│   ├── adapters.py                 # Instagram & Website payload adapters
│   ├── guardrails.py               # Injection, sensitivity, opt-out, PII masking, templates
│   ├── prompts.py                  # Versioned Prompt Pack & optional LLM client
│   ├── qualifier.py                # Structured qualification + clarifying questions
│   ├── scorer.py                   # v1 baseline vs v2 calibrated rubric scorer
│   ├── router.py                   # Safe dry-run routing, rate limits, human handover
│   ├── storage.py                  # SQLite CRM, deduplication, idempotency, error queue
│   ├── workflow.py                 # Capture -> Qualify -> Store -> Score -> Act orchestrator
│   ├── demo_cases.py               # 4 canonical demo cases (hot, warm, cold, adversarial)
│   ├── cli.py                      # CLI entrypoint
│   ├── dashboard.py                # Local web UI (http://127.0.0.1:8765)
│   └── eval_harness.py             # 36-lead evaluation harness
└── tests/
    └── test_workflow.py            # Unit & integration test suite
```

---

## Setup & Running Locally

No virtual environment or API keys are required for the default deterministic/offline mode.

```bash
cd prewise-lead-automation
cp .env.example .env   # Optional; defaults work out of the box
```

### 1. Run the 4 Demo Cases (Hot, Warm, Cold, Adversarial)

```bash
PYTHONPATH=src python3 -m lead_automation.cli demo all
```

### 2. Inspect Persisted CRM Records, Audit Logs & Error Queue

```bash
PYTHONPATH=src python3 -m lead_automation.cli leads
PYTHONPATH=src python3 -m lead_automation.cli lead <LEAD_ID>
PYTHONPATH=src python3 -m lead_automation.cli audits --limit 10
PYTHONPATH=src python3 -m lead_automation.cli errors
```

### 3. Run the Local Web Dashboard (Optional)

```bash
PYTHONPATH=src python3 -m lead_automation.dashboard --port 8765
# Open http://127.0.0.1:8765 in your browser
```

### 4. Run Tests & Evaluation Harness

```bash
# Unit & integration tests
python3 -m unittest discover -s tests -v

# Reproducible 36-lead evaluation (v1 vs v2)
PYTHONPATH=src python3 -m lead_automation.eval_harness
```

---

## Key Assumptions & Design Decisions

1. **Dry-Run Follow-ups**: Outbound actions are logged to `followups_log` with `dry_run=1` rather than sending real emails/DMs, preventing accidental external side effects during evaluation.
2. **Deduplication Key**: Cross-channel leads resolve to a single `lead_id` if any normalized `email`, `phone` (last 10 digits), or `handle` matches in `lead_dedupe_keys`.
3. **Idempotency**: Repeated webhooks with the same `idempotency_key` (from `submission_id`/`message_id`/payload hash) return `idempotent_duplicate` without creating duplicate records or follow-ups.
4. **Clarifying Questions**: At most 2 concise clarifying questions are generated when critical fields (`need`, `budget`, `timeline`, `contact`) are missing.
5. **Confidence & Rate Limits**: Leads with `confidence < 0.55`, prompt-injection flags, or sensitive content route to `Handed Over`. Automated outbound messages are capped at `3` per lead (`LEAD_AUTO_MAX_MESSAGES_PER_LEAD`), and `Opted-out` leads receive zero messages.
6. **AI Coding Assistant Disclosure**: Built with assistance from an AI coding assistant for scaffolding, test generation, and documentation formatting; all architecture, scoring weights, guardrails, and evaluation checks were verified directly by running the test suite and evaluation harness.
