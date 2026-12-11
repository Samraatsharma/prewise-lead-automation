# Evaluation report

## Dataset and method

The harness runs 36 labelled, synthetic examples: 6 clearly hot, 6 clearly warm, 6 clearly cold, 5 ambiguous, 3 duplicate/repeat cases, 4 adversarial/sensitive and 6 noisy real-world-style variants. It uses no real personal data, external API or billable model. Field accuracy is the `need` extraction accuracy across 36 manually labelled assertions, not a claim about every output field. Expected classes and assertions are checked against the same frozen dataset each run. Local scoring latency is indicative only and depends on the machine.

## Classification results

| Variant | Accuracy | Hot P/R | Warm P/R | Cold P/R | Field accuracy | Latency (ms/lead) | Cost/lead |
|---|---:|---:|---:|---:|---:|---:|---:|
| A (recall-forward threshold) | 97.2% | 92.3% / 100.0% | 100.0% / 91.7% | 100.0% / 100.0% | 88.9% | 0.03 | $0.00 |
| B (conservative Hot gate) | 91.7% | 100.0% / 75.0% | 80.0% / 100.0% | 100.0% / 100.0% | 88.9% | 0.01 | $0.00 |

### Variant A confusion matrix (actual rows, predicted columns)

| Actual \ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| Hot | 12 | 0 | 0 |
| Warm | 1 | 11 | 0 |
| Cold | 0 | 0 | 12 |

### Variant B confusion matrix

| Actual \ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| Hot | 9 | 3 | 0 |
| Warm | 0 | 12 | 0 |
| Cold | 0 | 0 | 12 |

## Reliability and routing

Workflow run results: 36 webhook events, 1 cross-source duplicate events resolved, replay suppressed = **True**, distinct CRM rows = 35; score/expected route matches = 35/36. The first same-event replay does not add an event or outbox message. Outbox actions are simulated and no messages are sent.

## Failure analysis and decision

Variant A is selected because it favors hot-lead recall, which protects speed-to-lead for high-value services enquiries; borderline cases stay Warm or go to review when confidence is low. Variant B demands stronger intent evidence and predictably moves borderline high-potential leads out of Hot. Variant A misclassifications: noise-5 (Warm→Hot). Variant B misclassifications: noise-1 (Hot→Warm), noise-2 (Hot→Warm), noise-4 (Hot→Warm). The remaining A error is a noisy regional-language enquiry classified Hot where the label is Warm, suggesting the lightweight phrase rules over-read combined fit and urgency signals. B downgrades noisy enquiries that lacked its explicit intent phrase. We retained A and added narrow normalization for common typos plus one common Hinglish purchase-intent term; broader multilingual extraction still needs human-labelled examples. See `results.json` for per-class metrics and messages behind each error.

## Limitations

This is a synthetic, rules-based offline benchmark, not an estimate of field performance. Timing excludes database startup and is not comparable to hosted model latency; cost is zero because no external inference is used. Validate thresholds with consented, representative human-labelled leads before deployment. The report does not claim calibrated probabilities.
