# Workflow Diagram: Capture → Qualify → Store → Score → Act

```mermaid
flowchart TD
    A["Incoming Lead Payload<br/>(Instagram DM / Comment / Lead Form OR Website Form)"] --> B["1. CAPTURE & NORMALIZE<br/>(adapters.py)"]
    B -->|Invalid / Missing Text| ERR["Push to Error Queue<br/>(error_queue table)"]
    B -->|Valid NormalizedLead| C{"Idempotency Check<br/>(processed_events)"}
    C -->|Already Processed| SKIP["Return idempotent_duplicate<br/>(No new record or follow-up)"]
    C -->|New Event| D["Guardrails Pre-Check<br/>(Injection / Sensitive / Opt-out / PII Masking)"]

    D --> E["2. QUALIFY<br/>(Optional LLM w/ JSON Repair + Retry<br/>or Deterministic/Hinglish Fallback)"]
    E --> F["3. STORE & DEDUPLICATE<br/>(SQLite CRM: email / phone / handle match)"]
    F -->|DB Failure| ERR
    F -->|Transition: New -> Qualifying| G["4. SCORE<br/>(v2 Calibrated Rubric: Need, Budget,<br/>Timeline, Authority, Contact)"]

    G -->|Transition: Qualifying -> Scored| H{"5. ACT / ROUTE"}
    H -->|Opt-out Detected| OPT["Status: Opted-out<br/>(0 outbound messages)"]
    H -->|Sensitive / Injection /<br/>Confidence < 0.55 / Rate Limited| HUM["Status: Handed Over<br/>(Human Sales Review Queue)"]
    H -->|Hot >= 0.70 or<br/>Hot-Recall Protected| HOT["Status: Follow-up Sent<br/>(Dry-Run Meet/Teams Booking Bot)"]
    H -->|Warm 0.37 - 0.69| WARM["Status: Follow-up Sent<br/>(Dry-Run Personalized Follow-up +<br/><=2 Clarifying Questions)"]
    H -->|Cold < 0.37 or Disqualified| COLD["Status: Follow-up Sent<br/>(Dry-Run Low-Touch Nurture / Park)"]

    OPT --> AUD["Write Masked Audit Log<br/>(audit_logs + lead_history)"]
    HUM --> AUD
    HOT --> AUD
    WARM --> AUD
    COLD --> AUD
```
