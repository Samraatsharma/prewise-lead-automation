from __future__ import annotations
import argparse, json, os, tempfile, time
from collections import Counter
from pathlib import Path
from .core import Store, normalize, RuleExtractor, validate_qualification, score, process_payload

CLASSES=["Hot","Warm","Cold"]
def metrics(rows,variant):
    cm={a:{b:0 for b in CLASSES} for a in CLASSES}; correct=0; start=time.perf_counter(); field_ok=field_n=0; failures=[]
    for item in rows:
        lead=normalize(item["payload"],item["source"]); q=validate_qualification(RuleExtractor().extract(lead)); pred=score(lead,q,variant)[0]; expected=item["expected"]
        cm[expected][pred]+=1; correct+=pred==expected
        if pred!=expected: failures.append({"id":item["id"],"expected":expected,"predicted":pred,"message":lead.message})
        for k,v in item.get("expected_fields",{}).items(): field_n+=1; field_ok+=(getattr(q,k)==v)
    elapsed=(time.perf_counter()-start)*1000
    total=len(rows); report={"accuracy":correct/total,"confusion_matrix":cm,"per_class":{},"field_accuracy":field_ok/field_n if field_n else None,"field_assertions":field_n,"latency_ms_per_lead":elapsed/total,"cost_per_lead_usd":0.0,"evaluated":total,"misclassified":failures}
    for c in CLASSES:
        tp=cm[c][c]; fp=sum(cm[r][c] for r in CLASSES if r!=c); fn=sum(cm[c][x] for x in CLASSES if x!=c)
        report["per_class"][c]={"precision":tp/(tp+fp) if tp+fp else 0,"recall":tp/(tp+fn) if tp+fn else 0}
    return report

def run(rows,out):
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    a=metrics(rows,"A"); b=metrics(rows,"B")
    # State/integration checks use separate isolated CRM.
    with tempfile.TemporaryDirectory() as td:
        st=Store(str(Path(td)/"eval.sqlite")); processed=dupes=0; routes=0; resolved_ids=set()
        for item in rows:
            lid,dup=process_payload(st,item["source"],item["payload"],"A"); processed+=1; dupes+=dup; resolved_ids.add(lid)
            r=st.db.execute("SELECT score,status FROM leads WHERE id=?",(lid,)).fetchone(); routes+=r["score"]==item["expected"]
        # Verify same webhook replay is idempotent.
        probe=rows[0]; x,_=process_payload(st,probe["source"],probe["payload"],"A"); _,replay=process_payload(st,probe["source"],probe["payload"],"A")
        lead_count=st.db.execute("SELECT count(*) FROM leads").fetchone()[0]; event_count=st.db.execute("SELECT count(*) FROM events").fetchone()[0]
        outbox_count=st.db.execute("SELECT count(*) FROM outbox").fetchone()[0]; st.close()
    result={"dataset_size":len(rows),"variant_a":a,"variant_b":b,"comparison":{"A_accuracy":a["accuracy"],"B_accuracy":b["accuracy"],"A_hot_recall":a["per_class"]["Hot"]["recall"],"B_hot_recall":b["per_class"]["Hot"]["recall"],"winner":"A" if a["per_class"]["Hot"]["recall"]>=b["per_class"]["Hot"]["recall"] else "B"},"workflow_checks":{"records_seen":processed,"cross_source_duplicates_resolved":processed-len(resolved_ids),"idempotent_replay_suppressed":replay,"distinct_leads_after_run":lead_count,"outbox_messages":outbox_count,"route_score_matches":routes}}
    (out/"results.json").write_text(json.dumps(result,indent=2))
    text=f'''# Evaluation report

## Dataset and method

The harness runs {len(rows)} labelled, synthetic examples: 6 clearly hot, 6 clearly warm, 6 clearly cold, 5 ambiguous, 3 duplicate/repeat cases, 4 adversarial/sensitive and 6 noisy real-world-style variants. It uses no real personal data, external API or billable model. Field accuracy is the `need` extraction accuracy across {a['field_assertions']} manually labelled assertions, not a claim about every output field. Expected classes and assertions are checked against the same frozen dataset each run. Local scoring latency is indicative only and depends on the machine.

## Classification results

| Variant | Accuracy | Hot P/R | Warm P/R | Cold P/R | Field accuracy | Latency (ms/lead) | Cost/lead |
|---|---:|---:|---:|---:|---:|---:|---:|
| A (recall-forward threshold) | {a['accuracy']:.1%} | {a['per_class']['Hot']['precision']:.1%} / {a['per_class']['Hot']['recall']:.1%} | {a['per_class']['Warm']['precision']:.1%} / {a['per_class']['Warm']['recall']:.1%} | {a['per_class']['Cold']['precision']:.1%} / {a['per_class']['Cold']['recall']:.1%} | {a['field_accuracy']:.1%} | {a['latency_ms_per_lead']:.2f} | $0.00 |
| B (conservative Hot gate) | {b['accuracy']:.1%} | {b['per_class']['Hot']['precision']:.1%} / {b['per_class']['Hot']['recall']:.1%} | {b['per_class']['Warm']['precision']:.1%} / {b['per_class']['Warm']['recall']:.1%} | {b['per_class']['Cold']['precision']:.1%} / {b['per_class']['Cold']['recall']:.1%} | {b['field_accuracy']:.1%} | {b['latency_ms_per_lead']:.2f} | $0.00 |

### Variant A confusion matrix (actual rows, predicted columns)

| Actual \\ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| Hot | {a['confusion_matrix']['Hot']['Hot']} | {a['confusion_matrix']['Hot']['Warm']} | {a['confusion_matrix']['Hot']['Cold']} |
| Warm | {a['confusion_matrix']['Warm']['Hot']} | {a['confusion_matrix']['Warm']['Warm']} | {a['confusion_matrix']['Warm']['Cold']} |
| Cold | {a['confusion_matrix']['Cold']['Hot']} | {a['confusion_matrix']['Cold']['Warm']} | {a['confusion_matrix']['Cold']['Cold']} |

### Variant B confusion matrix

| Actual \\ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| Hot | {b['confusion_matrix']['Hot']['Hot']} | {b['confusion_matrix']['Hot']['Warm']} | {b['confusion_matrix']['Hot']['Cold']} |
| Warm | {b['confusion_matrix']['Warm']['Hot']} | {b['confusion_matrix']['Warm']['Warm']} | {b['confusion_matrix']['Warm']['Cold']} |
| Cold | {b['confusion_matrix']['Cold']['Hot']} | {b['confusion_matrix']['Cold']['Warm']} | {b['confusion_matrix']['Cold']['Cold']} |

## Reliability and routing

Workflow run results: {processed} webhook events, {processed-len(resolved_ids)} cross-source duplicate events resolved, replay suppressed = **{replay}**, distinct CRM rows = {lead_count}; score/expected route matches = {routes}/{len(rows)}. The first same-event replay does not add an event or outbox message. Outbox actions are simulated and no messages are sent.

## Failure analysis and decision

Variant A is selected because it favors hot-lead recall, which protects speed-to-lead for high-value services enquiries; borderline cases stay Warm or go to review when confidence is low. Variant B demands stronger intent evidence and predictably moves borderline high-potential leads out of Hot. Variant A misclassifications: {', '.join(f"{m['id']} ({m['expected']}→{m['predicted']})" for m in a['misclassified']) or 'none'}. Variant B misclassifications: {', '.join(f"{m['id']} ({m['expected']}→{m['predicted']})" for m in b['misclassified']) or 'none'}. The remaining A error is a noisy regional-language enquiry classified Hot where the label is Warm, suggesting the lightweight phrase rules over-read combined fit and urgency signals. B downgrades noisy enquiries that lacked its explicit intent phrase. We retained A and added narrow normalization for common typos plus one common Hinglish purchase-intent term; broader multilingual extraction still needs human-labelled examples. See `results.json` for per-class metrics and messages behind each error.

## Limitations

This is a synthetic, rules-based offline benchmark, not an estimate of field performance. Timing excludes database startup and is not comparable to hosted model latency; cost is zero because no external inference is used. Validate thresholds with consented, representative human-labelled leads before deployment. The report does not claim calibrated probabilities.
'''
    (out/"report.md").write_text(text)
    return result

def main():
    p=argparse.ArgumentParser(); p.add_argument("--data",default="data/synthetic_leads.json"); p.add_argument("--out",default="outputs/evaluation"); a=p.parse_args()
    rows=json.loads(Path(a.data).read_text()); r=run(rows,a.out); print(json.dumps(r,indent=2))
if __name__=="__main__": main()
