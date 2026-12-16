"""Command-line interface for Prewise Lead Automation."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .demo_cases import DEMO_CASES
from .schemas import LeadScore
from .storage import LeadCRMStore
from .workflow import LeadAutomationWorkflow


def _default_db_path() -> str:
    return os.getenv("LEAD_AUTO_DB_PATH", "data/crm.db")


def cmd_demo(args: argparse.Namespace) -> int:
    store = LeadCRMStore(args.db)
    wf = LeadAutomationWorkflow(store=store, prompt_version=args.prompt_version)
    cases = list(DEMO_CASES.keys()) if args.case == "all" else [args.case]

    results = {}
    for name in cases:
        res = wf.process_payload(DEMO_CASES[name])
        results[name] = res
        if not args.json:
            score_info = res.get("score") or {}
            action_info = res.get("action") or {}
            qual_info = res.get("qualification") or {}
            print(f"\n=== DEMO CASE: {name.upper()} ===")
            print(f"Lead ID       : {res.get('lead_id')} (duplicate={res.get('is_duplicate')})")
            print(f"Source        : {(res.get('normalized_lead') or {}).get('source')}")
            print(f"Need / Budget : {qual_info.get('need')} | {qual_info.get('budget')}")
            print(f"Score         : {score_info.get('score')} (conf={score_info.get('confidence')})")
            print(f"Reason        : {score_info.get('reason')}")
            print(f"Action        : {action_info.get('action_type')} -> status={action_info.get('status_after')}")
            print(f"Message       : {action_info.get('message_preview')}")
    if args.json:
        print(json.dumps(results, indent=2))
    store.close()
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    payload_text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    payload = json.loads(payload_text)
    store = LeadCRMStore(args.db)
    wf = LeadAutomationWorkflow(store=store, prompt_version=args.prompt_version)
    res = wf.process_payload(payload)
    print(json.dumps(res, indent=2))
    store.close()
    return 0


def cmd_leads(args: argparse.Namespace) -> int:
    store = LeadCRMStore(args.db)
    rows = store.list_leads(limit=args.limit)
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"Total leads returned: {len(rows)}")
        for r in rows:
            print(
                f"- {r['lead_id']} | {r['source']:18s} | {str(r['score'] or '-'):4s} "
                f"({r['confidence'] or 0:.2f}) | {r['status']:14s} | {r['name'] or r['handle'] or r['email'] or 'anon'}"
            )
    store.close()
    return 0


def cmd_lead_detail(args: argparse.Namespace) -> int:
    store = LeadCRMStore(args.db)
    detail = store.get_lead_detail(args.lead_id)
    store.close()
    if not detail:
        print(f"Lead not found: {args.lead_id}", file=sys.stderr)
        return 1
    print(json.dumps(detail, indent=2))
    return 0


def cmd_audits(args: argparse.Namespace) -> int:
    store = LeadCRMStore(args.db)
    rows = store.list_audit_logs(limit=args.limit)
    store.close()
    print(json.dumps(rows, indent=2))
    return 0


def cmd_errors(args: argparse.Namespace) -> int:
    store = LeadCRMStore(args.db)
    rows = store.list_error_queue(unresolved_only=args.unresolved)
    store.close()
    print(json.dumps(rows, indent=2))
    return 0


def cmd_feedback(args: argparse.Namespace) -> int:
    store = LeadCRMStore(args.db)
    store.record_human_feedback(args.lead_id, LeadScore(args.score), args.notes)
    store.close()
    print(f"Recorded human feedback for {args.lead_id}: {args.score}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lead-auto", description="Prewise Lead Automation CLI")
    parser.add_argument("--db", default=_default_db_path(), help="SQLite DB path")
    parser.add_argument("--prompt-version", default="v2", choices=["v1", "v2"])

    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Run the 4 required demo cases")
    p_demo.add_argument("case", nargs="?", default="all", choices=["all", "hot", "warm", "cold", "adversarial"])
    p_demo.add_argument("--json", action="store_true")
    p_demo.set_defaults(func=cmd_demo)

    p_proc = sub.add_parser("process", help="Process a JSON payload file or stdin")
    p_proc.add_argument("--file", "-f", help="Path to JSON payload")
    p_proc.set_defaults(func=cmd_process)

    p_leads = sub.add_parser("leads", help="List stored CRM leads")
    p_leads.add_argument("--limit", type=int, default=50)
    p_leads.add_argument("--json", action="store_true")
    p_leads.set_defaults(func=cmd_leads)

    p_lead = sub.add_parser("lead", help="Inspect a single lead with history & followups")
    p_lead.add_argument("lead_id")
    p_lead.set_defaults(func=cmd_lead_detail)

    p_audits = sub.add_parser("audits", help="Inspect audit logs")
    p_audits.add_argument("--limit", type=int, default=20)
    p_audits.set_defaults(func=cmd_audits)

    p_errors = sub.add_parser("errors", help="Inspect error queue")
    p_errors.add_argument("--unresolved", action="store_true")
    p_errors.set_defaults(func=cmd_errors)

    p_fb = sub.add_parser("feedback", help="Record human score feedback for a lead")
    p_fb.add_argument("lead_id")
    p_fb.add_argument("score", choices=["Hot", "Warm", "Cold"])
    p_fb.add_argument("--notes", default="")
    p_fb.set_defaults(func=cmd_feedback)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
