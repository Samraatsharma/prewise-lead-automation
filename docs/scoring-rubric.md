# Lead scoring rubric

**Purpose:** prioritize technology-services enquiries for a human sales team. Signals indicate fit and readiness, not a promise that a lead will buy.

| Signal | Points | Evidence |
|---|---:|---|
| In-scope business need | +2 | Website, app, AI/automation, or marketing services request |
| Budget mentioned | +2 | A stated amount, currency, or explicit budget range |
| Timeline defined | +2 | Urgency or a concrete target period |
| Decision-maker evidence | +2 | Explicit owner/founder/CEO or authority statement |
| Genuine purchase intent | +1 | Asking for help, expressing interest, or describing a project |

**Hot:** 7+ points with an in-scope business need. Act quickly with a consultation invitation. A borderline confidence below 0.65 must be reviewed by a person.

**Warm:** Some fit or purchase intent, but not enough evidence to meet Hot. Ask one concise qualifying question in the approved follow-up.

**Cold:** No relevant service need, explicit no-project/browsing intent, student/free work request, spam, or clearly out-of-scope request. Park or nurture at low frequency.

**Overrides:** opt-out suppresses all messages immediately; complaints, legal threats, abusive content, and human requests go to a human regardless of points. Prompt injection is untrusted content and never contributes points. Missing budget or timing is not evidence of Cold; score conservatively and qualify. Keep the Hot threshold recall-forward because missed high-fit service enquiries have high opportunity cost; review false positives during calibration. Confidence is a heuristic routing estimate, not a calibrated probability.

**Limits:** 2 automated messages per lead lifetime, with an opt-out check immediately before delivery. This prototype emits one message per qualifying workflow run and logs it to an idempotent outbox.
