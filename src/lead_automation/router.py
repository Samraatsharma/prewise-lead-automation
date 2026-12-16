"""Action router: safe dry-run routing, human handover, opt-out, and rate-limit enforcement."""

from __future__ import annotations

import os

from .guardrails import render_safe_followup, validate_outbound_message
from .schemas import (
    ActionResult,
    GuardrailResult,
    LeadScore,
    LeadStatus,
    NormalizedLead,
    QualificationResult,
    ScoreResult,
)
from .storage import LeadCRMStore


def route_lead(
    store: LeadCRMStore,
    lead_id: str,
    lead: NormalizedLead,
    qual: QualificationResult,
    score_result: ScoreResult,
    guardrails: GuardrailResult,
    confidence_threshold: float = 0.55,
    max_messages_per_lead: int = 3,
) -> ActionResult:
    """Route a scored lead to a safe, observable dry-run action or human handover."""
    conf_thresh = float(os.getenv("LEAD_AUTO_CONFIDENCE_THRESHOLD", str(confidence_threshold)))
    max_msgs = int(os.getenv("LEAD_AUTO_MAX_MESSAGES_PER_LEAD", str(max_messages_per_lead)))

    # 1. Opt-out is highest priority: suppress all messages immediately
    if guardrails.is_opt_out:
        store.transition_status(
            lead_id,
            LeadStatus.OPTED_OUT,
            note="Lead requested opt-out; all outbound communication suppressed.",
            owner="compliance-guardrail",
        )
        action = ActionResult(
            action_type="opt_out_recorded",
            channel="none",
            message_preview="[SUPPRESSED: Lead opted out]",
            status_after=LeadStatus.OPTED_OUT,
            handed_over=False,
            dry_run=True,
            skipped_reason="opt_out",
        )
        store.log_followup(lead_id, action)
        return action

    # 2. Sensitive cases, prompt injection, or low confidence -> Human Review
    if guardrails.requires_human_review or score_result.confidence < conf_thresh:
        reason = (
            guardrails.reason
            if guardrails.requires_human_review
            else f"Low confidence ({score_result.confidence:.2f} < {conf_thresh:.2f})"
        )
        store.transition_status(
            lead_id,
            LeadStatus.HANDED_OVER,
            note=f"Human review required: {reason}",
            owner="human-sales-queue",
        )
        action = ActionResult(
            action_type="human_handover",
            channel="internal_review_queue",
            message_preview=f"[HANDOVER TO HUMAN] {reason}",
            status_after=LeadStatus.HANDED_OVER,
            handed_over=True,
            dry_run=True,
        )
        store.log_followup(lead_id, action)
        return action

    # 3. Rate limit & opt-out DB check
    allowed, block_reason = store.can_send_message(lead_id, max_messages=max_msgs)
    if not allowed:
        store.transition_status(
            lead_id,
            LeadStatus.HANDED_OVER,
            note=f"Outbound blocked ({block_reason}); routed to human.",
            owner="human-sales-queue",
        )
        action = ActionResult(
            action_type="rate_limited_handover",
            channel="internal_review_queue",
            message_preview=f"[BLOCKED: {block_reason}]",
            status_after=LeadStatus.HANDED_OVER,
            handed_over=True,
            dry_run=True,
            skipped_reason=block_reason,
        )
        store.log_followup(lead_id, action)
        return action

    # 4. Template-constrained outbound message generation
    message_text = render_safe_followup(score_result.score, lead, qual)
    violations = validate_outbound_message(message_text)
    if violations:
        store.transition_status(
            lead_id,
            LeadStatus.HANDED_OVER,
            note=f"Outbound message failed claim check: {violations}",
            owner="human-sales-queue",
        )
        action = ActionResult(
            action_type="guardrail_blocked_handover",
            channel="internal_review_queue",
            message_preview="[BLOCKED: Outbound claim guardrail triggered]",
            status_after=LeadStatus.HANDED_OVER,
            handed_over=True,
            dry_run=True,
            skipped_reason="; ".join(violations),
        )
        store.log_followup(lead_id, action)
        return action

    # 5. Route by score (Dry-run observable actions)
    if score_result.score == LeadScore.HOT:
        action_type = "book_consultation_meet_or_teams"
        channel = "email_or_dm_booking_bot"
        target_status = LeadStatus.FOLLOW_UP_SENT
        note = "Hot lead: dry-run Google Meet / MS Teams booking conversation initiated."
    elif score_result.score == LeadScore.WARM:
        action_type = "personalized_followup"
        channel = lead.source.value
        target_status = LeadStatus.FOLLOW_UP_SENT
        note = "Warm lead: dry-run personalized follow-up with clarifying questions."
    else:
        action_type = "low_touch_nurture_park"
        channel = "nurture_queue"
        target_status = LeadStatus.FOLLOW_UP_SENT
        note = "Cold lead: dry-run low-touch nurture / parked."

    store.transition_status(lead_id, target_status, note=note)
    action = ActionResult(
        action_type=action_type,
        channel=channel,
        message_preview=message_text,
        status_after=target_status,
        handed_over=False,
        dry_run=True,
    )
    store.log_followup(lead_id, action)
    return action
