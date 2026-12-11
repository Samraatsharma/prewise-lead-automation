# Mini PRD: Prewise lead automation

## Users and problem

Prewise sales staff currently read Instagram and website enquiries, copy details into a sheet, and decide whom to contact. Delayed response, inconsistent qualification, and missed hot enquiries are the main problems. The first release supports a small sales queue and a sales owner reviewing exceptions.

## Product outcome

Normalize enquiries, capture a minimum useful qualification, persist an auditable CRM record, prioritize it, and take a safe next step. The system should reduce time from receipt to first action while keeping high-risk and uncertain cases visible to a person.

## Scope and workflow

Accept Instagram-style and website-style webhook payloads; normalize identity and contact; extract need, budget, timeline, decision authority, company/location, contact preference, missing fields, sensitivity, and opt-out; deduplicate by contact identity; score Hot/Warm/Cold; and create a simulated message or handover. Status transitions are enforced in code. Repeated source event IDs are idempotent.

Hot leads receive an invitation to coordinate a consultation; no calendar availability is claimed. Warm leads receive a short request for missing context. Cold leads are parked for low-touch nurture. Sensitive requests, opt-outs, low confidence, malformed model output after retries, and CRM/delivery failures enter human review or an error queue. A human can correct qualification/score, accept a handover, close a lead, or record an outcome for later threshold tuning.

## Success measures

- Median speed-to-first-action under 5 minutes during supported operating hours.
- Hot-lead recall at least 90% on a representative, human-labelled holdout set, with precision monitored to control sales noise.
- At least 95% cross-source duplicate resolution and 99% webhook replay suppression.
- 100% opt-out suppression and sensitive-case handover in reviewed scenarios.
- Handover acceptance rate, field completion rate, message delivery success and human override rate reviewed weekly.

## Risks and mitigations

Noisy or multilingual text may hide intent: retain missing fields, permit clarification, and hand uncertain cases to sales. Prompt injection may manipulate labels: treat message text as data, apply safety and score rules in code, and constrain outputs. Duplicate contacts may share an address or change channel: preserve source events in activity history and allow human merges. Follow-ups can annoy: enforce a cap, durable opt-out, idempotent outbox and approved templates. Personal data exposure is limited by data minimization, masked audit fields, access control, retention policy and synthetic evaluation data.

## Release boundary and next steps

This take-home implementation uses local SQLite, deterministic extraction by default, an optional schema-constrained model adapter, and a simulated outbox. Before production: add authenticated webhooks, hosted CRM, a managed delivery provider, calendar integration with explicit availability checks, monitoring, retention/deletion controls, and human feedback capture. A/B test copy and tune thresholds against consented outcomes before enabling unattended outbound messages.
