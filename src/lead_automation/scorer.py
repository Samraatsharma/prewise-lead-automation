"""Lead scoring engine: v1 baseline vs v2 calibrated services rubric + optional LLM."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .prompts import PROMPT_PACK, LLMClientError, OptionalLLMClient
from .schemas import (
    GuardrailResult,
    LeadScore,
    NormalizedLead,
    QualificationResult,
    SchemaValidationError,
    ScoreResult,
    parse_and_repair_json,
)

COLD_DISQUALIFIERS = [
    r"\b(student|college\s+project|final\s+year\s+project|assignment|internship|fresher|looking\s+for\s+(a\s+)?job|resume|cv|hiring\s+me)\b",
    r"\b(just\s+browsing|just\s+checking|curious|window\s+shopping|no\s+budget|free\s+only|free\s+of\s+cost)\b",
    r"\b(buy\s+followers|backlinks|guest\s+post|crypto\s+airdrop|forex\s+signals|casino|betting)\b",
]

URGENT_TIMELINE_RE = re.compile(
    r"\b(asap|immediately|urgent|this\s+week|next\s+week|this\s+month|within\s+\d+\s+(?:days?|weeks?)|jaldi|turant|abhi)\b",
    re.IGNORECASE,
)


def _has_cold_signal(text: str) -> Optional[str]:
    lower = text.lower()
    for pat in COLD_DISQUALIFIERS:
        m = re.search(pat, lower)
        if m:
            return m.group(0)
    return None


def score_lead_v1(
    lead: NormalizedLead,
    qual: QualificationResult,
    guardrails: GuardrailResult,
) -> ScoreResult:
    """v1 Baseline: simple unweighted signal count without Hot-recall protection or Cold overrides."""
    signals: List[str] = []
    points = 0
    if qual.need:
        points += 1
        signals.append(f"need:{qual.need}")
    if qual.budget:
        points += 1
        signals.append(f"budget:{qual.budget}")
    if qual.timeline:
        points += 1
        signals.append(f"timeline:{qual.timeline}")
    if qual.decision_maker:
        points += 1
        signals.append("decision_maker:true")
    if qual.contact_email or qual.contact_phone:
        points += 1
        signals.append("direct_contact_present")

    if points >= 4:
        score = LeadScore.HOT
        conf = 0.78
    elif points >= 2:
        score = LeadScore.WARM
        conf = 0.65
    else:
        score = LeadScore.COLD
        conf = 0.60

    if guardrails.is_injection:
        conf = min(conf, 0.45)

    return ScoreResult(
        score=score,
        reason=f"v1 baseline matched {points}/5 unweighted qualification signals.",
        confidence=conf,
        signals_used=signals or ["minimal_signals"],
        rubric_breakdown={"unweighted_points": float(points)},
        prompt_version="v1",
        model_name="deterministic-baseline-v1",
    )


def score_lead_v2(
    lead: NormalizedLead,
    qual: QualificationResult,
    guardrails: GuardrailResult,
) -> ScoreResult:
    """v2 Calibrated Rubric: weighted services-fit scoring with Hot-recall protection."""
    text = guardrails.sanitized_message
    signals: List[str] = []

    cold_hit = _has_cold_signal(text)
    if cold_hit or qual.decision_maker is False:
        reason_tag = cold_hit or "non_commercial_persona"
        return ScoreResult(
            score=LeadScore.COLD,
            reason=f"Out-of-scope or non-buying intent detected ({reason_tag}).",
            confidence=0.88 if cold_hit else 0.75,
            signals_used=[f"cold_signal:{reason_tag}"],
            rubric_breakdown={"need_fit": 0.0, "budget": 0.0, "timeline": 0.0, "authority": 0.0, "contact": 0.0},
            prompt_version="v2",
            model_name="deterministic-rubric-v2",
        )

    # 1. Need Fit (0.30)
    need_score = 0.0
    if qual.need:
        need_score = 0.30 if "Custom software" not in qual.need else 0.22
        signals.append(f"need:{qual.need}")

    # 2. Budget Readiness (0.25)
    budget_score = 0.0
    if qual.budget:
        budget_score = 0.25
        signals.append(f"budget:{qual.budget}")

    # 3. Timeline Urgency (0.20)
    timeline_score = 0.0
    is_urgent = False
    if qual.timeline:
        is_urgent = bool(URGENT_TIMELINE_RE.search(qual.timeline))
        timeline_score = 0.20 if is_urgent else 0.12
        signals.append(f"timeline:{qual.timeline}")

    # 4. Decision Authority (0.15)
    authority_score = 0.0
    if qual.decision_maker is True:
        authority_score = 0.15
        signals.append("decision_maker:true")
    elif qual.company:
        authority_score = 0.08
        signals.append(f"company:{qual.company}")

    # 5. Contact Completeness (0.10)
    contact_score = 0.0
    if qual.contact_email and qual.contact_phone:
        contact_score = 0.10
        signals.append("contact:email+phone")
    elif qual.contact_email or qual.contact_phone:
        contact_score = 0.07
        signals.append("contact:direct")
    elif lead.handle:
        contact_score = 0.03
        signals.append("contact:social_handle")

    total = round(need_score + budget_score + timeline_score + authority_score + contact_score, 3)

    # Hot-recall protection: urgent commercial need + authority/company + contact or budget
    hot_recall_boost = (
        qual.need is not None
        and is_urgent
        and (qual.decision_maker is True or qual.company is not None)
        and (qual.budget is not None or qual.contact_email is not None or qual.contact_phone is not None)
    )

    if total >= 0.70 or (hot_recall_boost and total >= 0.60):
        score = LeadScore.HOT
        confidence = round(min(0.96, 0.68 + (total - 0.55)), 2)
        if hot_recall_boost and total < 0.70:
            signals.append("hot_recall_protection_applied")
    elif total >= 0.37:
        score = LeadScore.WARM
        confidence = round(min(0.88, 0.55 + (total * 0.35)), 2)
    else:
        score = LeadScore.COLD
        # Very short / ambiguous messages get lower confidence -> human review
        word_count = len(text.split())
        if word_count <= 5 and not cold_hit:
            confidence = 0.42
            signals.append("ambiguous_short_message")
        else:
            confidence = 0.72

    if guardrails.is_injection:
        confidence = min(confidence, 0.45)
        signals.append("confidence_capped_injection")

    if guardrails.is_sensitive:
        confidence = min(confidence, 0.48)
        signals.append("sensitive_flag")

    reason = (
        f"Rubric total {total:.2f} (need={need_score:.2f}, budget={budget_score:.2f}, "
        f"timeline={timeline_score:.2f}, authority={authority_score:.2f}, contact={contact_score:.2f})."
    )

    result = ScoreResult(
        score=score,
        reason=reason,
        confidence=confidence,
        signals_used=signals or ["insufficient_signals"],
        rubric_breakdown={
            "need_fit": need_score,
            "budget": budget_score,
            "timeline": timeline_score,
            "authority": authority_score,
            "contact": contact_score,
            "total": total,
        },
        prompt_version="v2",
        model_name="deterministic-rubric-v2",
    )
    result.validate()
    return result


def score_lead(
    lead: NormalizedLead,
    qual: QualificationResult,
    guardrails: GuardrailResult,
    prompt_version: str = "v2",
    llm_client: Optional[OptionalLLMClient] = None,
    llm_callable: Optional[Callable[[str, str], Tuple[str, float]]] = None,
) -> Tuple[ScoreResult, Dict[str, Any]]:
    """Score a lead using v1/v2 deterministic rubric or optional LLM with retry/repair."""
    client = llm_client or OptionalLLMClient()
    call_fn = llm_callable or (client.complete_json if client.is_configured else None)

    if call_fn is None:
        res = score_lead_v1(lead, qual, guardrails) if prompt_version == "v1" else score_lead_v2(lead, qual, guardrails)
        return res, {"mode": "deterministic_fallback", "retries": 0, "repaired": False, "cost_usd": 0.0}

    spec = PROMPT_PACK[prompt_version]["score"]
    user_payload = json.dumps(
        {
            "source": lead.source.value,
            "qualification": qual.to_dict(),
            "sanitized_message": guardrails.sanitized_message,
        },
        ensure_ascii=False,
    )

    total_cost = 0.0
    last_error: Optional[Exception] = None
    for attempt in range(2):
        try:
            raw, cost = call_fn(spec.system_prompt, user_payload)
            total_cost += cost
            parsed, was_repaired = parse_and_repair_json(
                raw, required_keys=("score", "reason", "confidence", "signals_used")
            )
            score_enum = LeadScore(str(parsed["score"]).strip().title())
            conf = float(parsed["confidence"])
            if guardrails.is_injection:
                conf = min(conf, 0.45)
            res = ScoreResult(
                score=score_enum,
                reason=str(parsed["reason"]).strip(),
                confidence=conf,
                signals_used=[str(s) for s in (parsed.get("signals_used") or [])],
                prompt_version=prompt_version,
                model_name=client.model,
            )
            res.validate()
            return res, {"mode": "llm", "retries": attempt, "repaired": was_repaired, "cost_usd": total_cost}
        except (LLMClientError, SchemaValidationError, ValueError, TypeError) as exc:
            last_error = exc

    res = score_lead_v1(lead, qual, guardrails) if prompt_version == "v1" else score_lead_v2(lead, qual, guardrails)
    return res, {
        "mode": "deterministic_fallback_after_error",
        "retries": 2,
        "repaired": False,
        "cost_usd": total_cost,
        "error": str(last_error),
    }
