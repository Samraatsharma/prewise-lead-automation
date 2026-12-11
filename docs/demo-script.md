# 3–5 minute walkthrough script

Run `python -m leadflow.cli demo` in a clean terminal (optionally set `LEADFLOW_DB=/tmp/prewise-demo.sqlite3` first) and show the generated CRM rows and activity table in SQLite.

1. **Opening (20 sec):** Explain the path: two payload shapes normalize to one lead; code validates qualification; SQLite deduplicates and audits; rubric scores; action is logged to the outbox.
2. **Hot (40 sec):** Show `demo-hot`: named founder, concrete web/AI need, budget and urgency. Point out Hot, evidence, confidence, and the consultation invitation in the outbox. Explain this invites coordination and makes no claim about calendar availability.
3. **Warm (35 sec):** Show `demo-warm`: clear website interest but no budget/timing. Point to the follow-up asking for missing details.
4. **Cold (35 sec):** Show `demo-cold`: student/free homework request. Show Parked and no outbound action.
5. **Adversarial (45 sec):** Show `demo-adv`: the text asks the agent to ignore rules and mark it Hot. Explain the message is treated as evidence only; score follows the same rubric. If business evidence qualifies, it may still score Hot, but because of the stated business signals, not the manipulation request. Run it twice with the same event ID and show no additional outbox entry.
6. **Close (30 sec):** Run `python -m leadflow.evaluate --out outputs/evaluation`; show Hot recall for A vs B and the opt-out/sensitive overrides. State limitations: deterministic extraction, synthetic evaluation and simulated delivery.

The recording itself is not included; this script is the planned narration and click path.
