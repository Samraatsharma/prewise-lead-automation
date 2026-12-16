# Engineering Reflection

## Design Choices & Trade-offs
The central design choice was **hybrid determinism**: using code for state-machine transitions, deduplication, idempotency, PII masking, and template-constrained outbound messages, while keeping LLM qualification/scoring modular and optional behind a strict JSON-repair and fallback boundary. This guarantees that the system runs reproducibly from a clean checkout with zero API keys, never hallucinates prices or meeting slots, and never breaks state invariants even if a model emits malformed JSON.

## Cost & Latency
In default deterministic mode, mean latency is **0.312 ms per lead** at **\$0.00 cost**. When optional LLM hybrid mode (`gpt-4o-mini`) is enabled, two short JSON calls (~250 input + ~120 output tokens each) keep cost around **\$0.0001–\$0.0003 per lead** with ~1 second latency—well within real-time webhook budgets.

## Limitations
1. **Keyword/Regex Boundaries in Fallback Mode**: As seen in failure `L23` (`"for business"`), deterministic rules can miss subtle phrasing that an LLM handles naturally.
2. **Simulated Integrations**: Instagram webhooks, Teams/Meet calendar booking, and email/DM delivery are simulated via dry-run logs rather than live Meta Graph or Google Calendar APIs.
3. **Synthetic Evaluation**: The 36-lead dataset is synthetic; production traffic will introduce new regional slang and edge cases.

## What I Would Do Next
1. Connect live **Supabase** (Postgres) + **Meta Instagram Webhooks** + **Google Calendar** scheduling links behind a feature flag.
2. Expand `v2.1` commercial-context patterns (`"for business"`) and run side-by-side LLM vs. deterministic evaluation on real anonymized historical leads.
3. Turn the `human_feedback` table into an active calibration loop that surfaces disagreements in the dashboard for weekly prompt/rubric tuning.
