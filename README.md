# Prewise lead automation

A small, locally runnable implementation of **Capture → Qualify → Store → Score → Act** for Instagram-style and website-style enquiries. It uses Python's standard library and SQLite, so the synthetic evaluation runs without credentials or network access. An optional OpenAI Responses API extractor returns schema-constrained JSON; the default rules extractor keeps the benchmark repeatable and free.

## Run it

Requires Python 3.10+.

```bash
python -m leadflow.cli demo
python -m leadflow.evaluate --out outputs/evaluation
```

The first command processes four representative leads and prints their score, status and action. The evaluation command runs the labelled synthetic set through two scoring prompt-policy variants and writes `results.json` and `report.md`. Set `LEADFLOW_DB=/path/to/leads.sqlite3` to choose the CRM file. To use model extraction, set `LEADFLOW_EXTRACTOR=openai`, `OPENAI_API_KEY`, and optionally `OPENAI_MODEL`; model calls need network access and incur API charges. No live messages are sent; actions are safely logged as outbox records.

## Architecture

```mermaid
flowchart LR
  IG[Instagram webhook payload] --> N[Normalize + validate]
  Web[Website form payload] --> N
  N --> Q[Qualification extractor]
  Q -->|Malformed / timeout| Retry[Retry + repair]
  Retry -->|Exhausted| Err[Error queue + human review]
  Q --> D[Identity & idempotency keys]
  D --> DB[(SQLite CRM + audit + outbox)]
  DB --> S[Guarded scoring]
  S --> R{Sensitive, opt-out, confidence?}
  R -->|Sensitive / low confidence| H[Human handover]
  R -->|Opt-out| P[Park; suppress messages]
  R -->|Hot| B[Consultation booking invitation]
  R -->|Warm| F[Personalized approved follow-up]
  R -->|Cold| C[Low-touch nurture / parked]
  B --> DB
  F --> DB
  C --> DB
  H --> DB
```

## Design decisions and assumptions

- Rule-based extraction is the offline default. With `LEADFLOW_EXTRACTOR=openai`, `OpenAIResponsesExtractor` uses strict schema-constrained output and both adapters pass through the same typed validator. Extraction/validation gets three attempts before an error-queue item and human handover. Prompt/model versions are audited.
- Identity deduplication uses normalized email, then phone, then source handle. A stable source event ID provides webhook idempotency. Distinct channel events from a known person append activity to one record.
- The scoring rubric and thresholds are in `docs/scoring-rubric.md`; scoring code owns policy and does not obey instructions embedded in lead text. Sensitive requests and opt-outs override score routing.
- Hot gets a simulated invitation to book a consultation, Warm gets one approved follow-up, Cold is parked in nurture. There is no calendar integration or outbound delivery in this prototype. Templates do not make price, availability, or outcome promises.
- Maximum automated messages: 2 per lead lifetime; this demo's policy emits at most one per event and checks opt-out first. Opt-out suppression persists.
- SQLite is the CRM. Extraction/validation is attempted three times; exhausted failures are captured in a durable `error_queue` and handed to a person. Actions use an idempotent outbox key. This prototype does not call a live delivery provider, so provider retry behavior must be added with the production adapter. All events and decisions have timestamps and model/prompt version fields.
- Synthetic data only. Contact fields are stored for workflow demonstration; audit logs mask contact details.

## Repository map

- `leadflow/`: normalizers, schemas, SQLite store, workflow, score/routing, CLI.
- `prompts/`: versioned extraction and scoring policy pack with design notes.
- `data/synthetic_leads.json`: 36 labelled synthetic examples including cross-source duplicates and adversarial/sensitive cases.
- `docs/`: rubric, PRD, reflection, evaluation methodology/report.
- `outputs/evaluation/`: generated JSON metrics and readable report.

See [the evaluation report](docs/evaluation-report.md), [scoring rubric](docs/scoring-rubric.md), [mini PRD](docs/mini-prd.md), and [reflection](docs/reflection.md).
