# Mini PRD: Agentic Lead Automation (Prewise Digital)

## 1. Problem Statement
Prewise Digital receives inbound service enquiries across Instagram (DMs, comments, lead forms) and its website contact forms. Currently, staff manually read each message, judge intent inconsistently, copy details into spreadsheets, and decide whom to chase. This causes slow response times, inconsistent qualification, duplicate entries across channels, and lost Hot leads.

## 2. Target Users
- **Inbound Sales / Account Managers**: Receive qualified Hot consultation bookings and human-review escalations with full extracted context.
- **Operations / Marketing Lead**: Monitors lead volume, channel conversion, audit logs, and opt-out compliance.
- **Prospective Clients (End Leads)**: Receive fast, relevant, non-spammy responses or consultation booking prompts.

## 3. Goals & Scope (Automated vs. Human Handover)

| Stage | Automated by Workflow | Handed Over to Human |
|---|---|---|
| **Capture & Store** | Normalize IG/Website payloads, deduplicate by email/phone/handle, enforce idempotency. | Invalid/unparseable payloads pushed to `error_queue` for ops inspection. |
| **Qualify & Score** | Extract need, budget, timeline, authority, contact; ask ≤2 clarifying questions; score `Hot`/`Warm`/`Cold`. | Any lead with `confidence < 0.55` or ambiguous 1-line text. |
| **Act & Follow Up** | Dry-run Meet/Teams booking (`Hot`), template-constrained follow-up (`Warm`), nurture/park (`Cold`), suppress (`Opted-out`). | Prompt-injection attempts, legal threats, complaints, abuse, explicit human requests, or rate-limited leads (`>3` messages). |

## 4. Functional & Non-Functional Requirements
- **Schema & State Machine**: Enforce valid `LeadStatus` transitions (`New → Qualifying → Scored → Follow-up Sent / Handed Over / Opted-out`) in application code, never in prompts.
- **Reliability**: Idempotent webhook handling, cross-channel deduplication, LLM JSON repair + 2 retries + deterministic fallback, and persistent `error_queue`.
- **Guardrails & Privacy**: Prompt-injection isolation, template-constrained messaging (no fabricated prices/dates/ROI), PII masking in audit logs, and strict opt-out enforcement.

## 5. Risks & Mitigations
- **Risk: Missed Hot Lead (False Negative)** → *Mitigation*: Hot-recall protection rule for urgent commercial inquiries + human review for low-confidence leads.
- **Risk: Prompt Injection / Hallucinated Commitments** → *Mitigation*: Strip injection patterns, cap confidence to force human handover, and use approved templates validated against claim regexes.
- **Risk: Spamming / Duplicate Follow-ups** → *Mitigation*: Webhook idempotency keys + max 3 messages per lead + immediate opt-out suppression.

## 6. Success Metrics
- **Speed-to-Lead**: < 5 seconds end-to-end (measured: 0.31 ms deterministic; ~1.2 s with LLM).
- **Hot-Lead Recall**: ≥ 95% (measured: 100% on 36-lead eval set).
- **Duplicate & Idempotency Accuracy**: 100% (no duplicate CRM records or double follow-ups).
- **Handover Acceptance Rate**: ≥ 90% of `Handed Over` leads are genuinely ambiguous, sensitive, or injection-flagged.
