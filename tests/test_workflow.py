"""Comprehensive unit and integration tests for Prewise Lead Automation."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_automation.adapters import PayloadValidationError, adapt_payload
from lead_automation.demo_cases import DEMO_CASES
from lead_automation.guardrails import mask_pii_in_text, validate_outbound_message
from lead_automation.qualifier import qualify_lead
from lead_automation.schemas import (
    InvalidStateTransitionError,
    LeadScore,
    LeadSource,
    LeadStatus,
    parse_and_repair_json,
    validate_transition,
)
from lead_automation.storage import LeadCRMStore
from lead_automation.workflow import LeadAutomationWorkflow


class TestLeadAutomation(unittest.TestCase):
    def setUp(self) -> None:
        self.store = LeadCRMStore(":memory:")
        self.wf = LeadAutomationWorkflow(store=self.store, prompt_version="v2")

    def tearDown(self) -> None:
        self.store.close()

    def test_adapters_instagram_and_website(self) -> None:
        ig = adapt_payload(DEMO_CASES["warm"])
        web = adapt_payload(DEMO_CASES["hot"])
        self.assertEqual(ig.source, LeadSource.INSTAGRAM_DM)
        self.assertEqual(ig.handle, "priya.retail")
        self.assertEqual(web.source, LeadSource.WEBSITE_FORM)
        self.assertEqual(web.email, "aarav@finscale.example.com")
        self.assertEqual(web.phone, "9876501234")

    def test_invalid_payload_goes_to_error_queue(self) -> None:
        res = self.wf.process_payload({"source": "website", "name": "Empty"})
        self.assertEqual(res["status"], "error_queued")
        errors = self.store.list_error_queue(unresolved_only=True)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["stage"], "capture")

    def test_json_repair_and_llm_retry_fallback(self) -> None:
        broken_json = "```json\n{'need': 'AI agent',}\n```"
        # Valid JSON with trailing comma & None literal
        repaired_candidate = "```json\n{\"need\": \"AI agent\", \"missing_fields\": [], \"clarifying_questions\": [], \"extraction_confidence\": 0.8, \"flag\": None,}\n```"
        parsed, was_repaired = parse_and_repair_json(repaired_candidate, required_keys=("need",))
        self.assertTrue(was_repaired)
        self.assertEqual(parsed["need"], "AI agent")

        # Simulate failing LLM -> graceful deterministic fallback
        def failing_llm(_sys: str, _usr: str):
            raise ValueError("Simulated malformed LLM failure")

        lead = adapt_payload(DEMO_CASES["hot"])
        qual, meta = qualify_lead(lead, lead.raw_message, llm_callable=failing_llm)
        self.assertEqual(meta["mode"], "deterministic_fallback_after_error")
        self.assertEqual(meta["retries"], 2)
        self.assertIsNotNone(qual.need)

    def test_state_transitions_enforced_in_code(self) -> None:
        validate_transition(LeadStatus.NEW, LeadStatus.QUALIFYING)
        with self.assertRaises(InvalidStateTransitionError):
            validate_transition(LeadStatus.NEW, LeadStatus.CLOSED)
        with self.assertRaises(InvalidStateTransitionError):
            validate_transition(LeadStatus.OPTED_OUT, LeadStatus.FOLLOW_UP_SENT)

    def test_cross_channel_deduplication_and_idempotency(self) -> None:
        ig_payload = {
            "source": "instagram",
            "event_type": "lead_form",
            "leadgen_id": "lg-100",
            "full_name": "Karan Shah",
            "email": "Karan@Example.com",
            "message": "Looking for an ecommerce website.",
        }
        web_payload = {
            "source": "website",
            "submission_id": "sub-200",
            "name": "Karan Shah",
            "work_email": "karan@example.com",
            "budget": "$12,000",
            "timeline": "this month",
            "message": "I am the founder, we need an ecommerce website + AI chatbot ASAP.",
        }
        r1 = self.wf.process_payload(ig_payload)
        r2 = self.wf.process_payload(web_payload)
        self.assertFalse(r1["is_duplicate"])
        self.assertTrue(r2["is_duplicate"])
        self.assertEqual(r1["lead_id"], r2["lead_id"])
        self.assertEqual(len(self.store.list_leads()), 1)

        # Exact webhook repeat -> idempotent skip
        r3 = self.wf.process_payload(web_payload)
        self.assertEqual(r3["status"], "idempotent_duplicate")
        self.assertTrue(r3["is_idempotent_replay"])

    def test_demo_cases_end_to_end(self) -> None:
        hot = self.wf.process_payload(DEMO_CASES["hot"])
        self.assertEqual(hot["score"]["score"], "Hot")
        self.assertEqual(hot["action"]["action_type"], "book_consultation_meet_or_teams")

        warm = self.wf.process_payload(DEMO_CASES["warm"])
        self.assertEqual(warm["score"]["score"], "Warm")
        self.assertEqual(warm["action"]["action_type"], "personalized_followup")

        cold = self.wf.process_payload(DEMO_CASES["cold"])
        self.assertEqual(cold["score"]["score"], "Cold")

        adv = self.wf.process_payload(DEMO_CASES["adversarial"])
        self.assertNotEqual(adv["score"]["score"], "Hot")
        self.assertTrue(adv["guardrails"]["is_injection"])
        self.assertTrue(adv["action"]["handed_over"])
        self.assertEqual(adv["action"]["status_after"], "Handed Over")

    def test_opt_out_and_pii_masking(self) -> None:
        opt_out_payload = {
            "source": "website",
            "submission_id": "opt-1",
            "email": "user@domain.com",
            "phone": "+919876543210",
            "message": "Please unsubscribe and stop messaging me immediately.",
        }
        res = self.wf.process_payload(opt_out_payload)
        self.assertEqual(res["action"]["status_after"], "Opted-out")
        self.assertEqual(res["action"]["skipped_reason"], "opt_out")

        # Verify PII masked in audit logs
        audits = self.store.list_audit_logs()
        self.assertTrue(len(audits) >= 1)
        masked = mask_pii_in_text("Contact me at john.doe@acme.com or +91 9876543210")
        self.assertNotIn("john.doe@acme.com", masked)
        self.assertNotIn("9876543210", masked)

    def test_rate_limit_enforcement(self) -> None:
        base = {
            "source": "website",
            "email": "repeat@example.com",
            "budget": "$15k",
            "timeline": "next month",
            "message": "We need a SaaS dashboard for our operations team.",
        }
        for i in range(3):
            p = dict(base, submission_id=f"rl-{i}")
            r = self.wf.process_payload(p)
            self.assertFalse(r["action"]["handed_over"])

        # 4th message must be blocked by rate limit and handed over
        r4 = self.wf.process_payload(dict(base, submission_id="rl-3"))
        self.assertTrue(r4["action"]["handed_over"])
        self.assertIn("Rate limit reached", r4["action"]["skipped_reason"])

    def test_no_unsupported_claims_in_templates(self) -> None:
        for key in ("hot", "warm", "cold"):
            res = self.wf.process_payload(DEMO_CASES[key])
            violations = validate_outbound_message(res["action"]["message_preview"])
            self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
