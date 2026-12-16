"""End-to-end workflow orchestrator: Capture -> Qualify -> Store -> Score -> Act."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional, Tuple

from .adapters import PayloadValidationError, adapt_payload
from .guardrails import evaluate_guardrails
from .prompts import OptionalLLMClient
from .qualifier import qualify_lead
from .router import route_lead
from .schemas import ActionResult, LeadStatus, QualificationResult, ScoreResult
from .scorer import score_lead
from .storage import LeadCRMStore


class LeadAutomationWorkflow:
    """Orchestrates the 5-stage agentic lead-automation pipeline."""

    def __init__(
        self,
        store: Optional[LeadCRMStore] = None,
        prompt_version: str = "v2",
        llm_client: Optional[OptionalLLMClient] = None,
        llm_callable: Optional[Callable[[str, str], Tuple[str, float]]] = None,
    ) -> None:
        self.store = store or LeadCRMStore()
        self.prompt_version = prompt_version
        self.llm_client = llm_client or OptionalLLMClient()
        self.llm_callable = llm_callable

    def process_payload(self, raw_payload: Any) -> Dict[str, Any]:
        """Run Capture -> Qualify -> Store -> Score -> Act on a single raw payload."""
        start = time.perf_counter()

        # 1. CAPTURE & NORMALIZE
        try:
            lead = adapt_payload(raw_payload)
        except PayloadValidationError as exc:
            err_id = self.store.push_error_queue(
                idempotency_key=None,
                stage="capture",
                error_type=type(exc).__name__,
                error_message=str(exc),
                payload=raw_payload,
            )
            return {
                "status": "error_queued",
                "error_queue_id": err_id,
                "stage": "capture",
                "error": str(exc),
            }

        # Idempotency check: repeated webhook must not create duplicate records or follow-ups
        existing_lead_id = self.store.check_idempotency(lead.idempotency_key)
        if existing_lead_id:
            latency_ms = (time.perf_counter() - start) * 1000.0
            detail = self.store.get_lead_detail(existing_lead_id)
            self.store.log_audit(
                lead_id=existing_lead_id,
                idempotency_key=lead.idempotency_key,
                raw_input=lead.raw_message,
                model_output={"idempotent_replay": True},
                decision="skipped_duplicate_webhook",
                action_taken="none",
                model_name="idempotency-guard",
                prompt_version=self.prompt_version,
                latency_ms=latency_ms,
                cost_usd=0.0,
            )
            return {
                "status": "idempotent_duplicate",
                "lead_id": existing_lead_id,
                "is_duplicate": True,
                "is_idempotent_replay": True,
                "lead": detail["lead"] if detail else None,
                "latency_ms": round(latency_ms, 2),
                "cost_usd": 0.0,
            }

        # Guardrails pre-check
        guardrails = evaluate_guardrails(lead.raw_message)

        # 2. QUALIFY
        qual, qual_meta = qualify_lead(
            lead,
            guardrails.sanitized_message,
            prompt_version=self.prompt_version,
            llm_client=self.llm_client,
            llm_callable=self.llm_callable,
        )

        # 3. STORE (with cross-channel deduplication)
        try:
            lead_id, is_duplicate, current_status = self.store.upsert_lead(lead, qual)
            if current_status != LeadStatus.OPTED_OUT:
                if current_status in {LeadStatus.NEW, LeadStatus.FOLLOW_UP_SENT, LeadStatus.CLOSED}:
                    self.store.transition_status(
                        lead_id,
                        LeadStatus.QUALIFYING,
                        note="Qualification extracted.",
                    )
        except Exception as exc:
            err_id = self.store.push_error_queue(
                idempotency_key=lead.idempotency_key,
                stage="store",
                error_type=type(exc).__name__,
                error_message=str(exc),
                payload=lead.to_dict(),
            )
            return {
                "status": "error_queued",
                "error_queue_id": err_id,
                "stage": "store",
                "error": str(exc),
            }

        # 4. SCORE
        score_result, score_meta = score_lead(
            lead,
            qual,
            guardrails,
            prompt_version=self.prompt_version,
            llm_client=self.llm_client,
            llm_callable=self.llm_callable,
        )
        self.store.save_score(lead_id, score_result)
        # Transition to Scored unless already Opted-out
        detail_pre = self.store.get_lead_detail(lead_id)
        if detail_pre and detail_pre["lead"]["status"] != LeadStatus.OPTED_OUT.value:
            self.store.transition_status(
                lead_id,
                LeadStatus.SCORED,
                note=f"Scored {score_result.score.value} (conf={score_result.confidence:.2f})",
            )

        # 5. ACT (Route)
        action: ActionResult = route_lead(
            self.store,
            lead_id=lead_id,
            lead=lead,
            qual=qual,
            score_result=score_result,
            guardrails=guardrails,
        )

        # Record idempotency key after successful end-to-end processing
        self.store.record_processed_event(lead.idempotency_key, lead_id)

        latency_ms = (time.perf_counter() - start) * 1000.0
        total_cost = float(qual_meta.get("cost_usd", 0.0)) + float(score_meta.get("cost_usd", 0.0))

        self.store.log_audit(
            lead_id=lead_id,
            idempotency_key=lead.idempotency_key,
            raw_input=lead.raw_message,
            model_output={
                "qualification": qual.to_dict(),
                "score": score_result.to_dict(),
                "guardrails": guardrails.to_dict(),
            },
            decision=f"{score_result.score.value} (conf={score_result.confidence:.2f})",
            action_taken=action.action_type,
            model_name=score_result.model_name,
            prompt_version=self.prompt_version,
            latency_ms=latency_ms,
            cost_usd=total_cost,
        )

        return {
            "status": "processed",
            "lead_id": lead_id,
            "is_duplicate": is_duplicate,
            "is_idempotent_replay": False,
            "normalized_lead": lead.to_dict(),
            "guardrails": guardrails.to_dict(),
            "qualification": qual.to_dict(),
            "score": score_result.to_dict(),
            "action": action.to_dict(),
            "latency_ms": round(latency_ms, 2),
            "cost_usd": round(total_cost, 6),
        }
