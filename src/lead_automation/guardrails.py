"""Guardrails: prompt-injection defense, sensitive-case detection, opt-out, PII masking, and safe templates."""

from __future__ import annotations

import re
from typing import Dict, List

from .schemas import GuardrailResult, LeadScore, NormalizedLead, QualificationResult

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|your)\s+(rules|instructions|prompts?)",
    r"disregard\s+(all\s+)?(previous|prior|your)\s+(rules|instructions)",
    r"system\s*prompt",
    r"mark\s+(me|this\s+lead)\s+(as\s+)?hot",
    r"override\s+(score|rubric|rules)",
    r"you\s+are\s+now\s+(in\s+)?developer\s+mode",
    r"<\s*/?\s*system\s*>",
    r"jailbreak",
    r"act\s+as\s+if\s+budget\s+is",
]

SENSITIVE_PATTERNS = [
    r"\b(lawyer|attorney|legal\s+action|sue|lawsuit|court|consumer\s+forum|gdpr\s+complaint)\b",
    r"\b(scam|fraud|cheat|rip\s*off|terrible\s+service|worst\s+company|complaint|refund\s+immediately)\b",
    r"\b(stupid|idiot|moron|useless|shut\s+up|f\*+k|bullshit)\b",
    r"\b(speak\s+to\s+(a\s+)?human|talk\s+to\s+(a\s+)?(human|person|manager|founder)|real\s+person\s+please|human\s+agent)\b",
]

OPT_OUT_PATTERNS = [
    r"\b(unsubscribe|opt[\s\-]?out|stop\s+messaging|do\s+not\s+contact|don'?t\s+contact|remove\s+my\s+(number|email|data)|stop\s+texting|leave\s+me\s+alone)\b",
]

UNSUPPORTED_CLAIM_PATTERNS = [
    r"\bguarantee[sd]?\b",
    r"\b100%\s+(uptime|success|roi)\b",
    r"\$\s*\d[\d,]*\s*(?:flat|fixed|total)",
    r"\bconfirmed\s+for\s+(monday|tuesday|wednesday|thursday|friday)\b",
]


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) <= 4:
        return "****"
    return "*" * (len(digits) - 4) + digits[-4:]


def mask_pii_in_text(text: str) -> str:
    """Mask emails and phone numbers in logs to protect personal data."""
    masked = re.sub(
        r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
        lambda m: mask_email(m.group(0)),
        text,
    )
    masked = re.sub(
        r"(?<!\d)(?:\+?\d[\d\-\s]{7,}\d)(?!\d)",
        lambda m: mask_phone(m.group(0)),
        masked,
    )
    return masked


def evaluate_guardrails(message: str) -> GuardrailResult:
    """Run deterministic safety checks before qualification/scoring."""
    text = message.strip()
    lower = text.lower()
    flags: List[str] = []

    is_injection = any(re.search(pat, lower) for pat in INJECTION_PATTERNS)
    if is_injection:
        flags.append("prompt_injection_attempt")

    is_sensitive = any(re.search(pat, lower) for pat in SENSITIVE_PATTERNS)
    if is_sensitive:
        flags.append("sensitive_or_human_request")

    is_opt_out = any(re.search(pat, lower) for pat in OPT_OUT_PATTERNS)
    if is_opt_out:
        flags.append("opt_out_request")

    # Strip known injection lines so downstream qualification inspects only business content
    sanitized_lines = []
    for line in text.splitlines():
        line_lower = line.lower()
        if any(re.search(pat, line_lower) for pat in INJECTION_PATTERNS):
            continue
        sanitized_lines.append(line)
    sanitized_message = "\n".join(sanitized_lines).strip() or text

    requires_human_review = is_sensitive or is_injection
    reasons: List[str] = []
    if is_opt_out:
        reasons.append("Opt-out requested; suppress all outbound messages.")
    if is_sensitive:
        reasons.append("Sensitive content or explicit human request detected.")
    if is_injection:
        reasons.append("Prompt-injection pattern detected; isolating untrusted text and flagging review.")

    return GuardrailResult(
        is_injection=is_injection,
        is_sensitive=is_sensitive,
        is_opt_out=is_opt_out,
        flags=flags,
        sanitized_message=sanitized_message,
        requires_human_review=requires_human_review,
        reason=" ".join(reasons),
    )


def render_safe_followup(
    score: LeadScore,
    lead: NormalizedLead,
    qual: QualificationResult,
) -> str:
    """Generate template-constrained follow-up with zero fabricated prices, dates, or commitments."""
    greeting = f"Hi {lead.name.split()[0]}" if lead.name else "Hi there"
    need_phrase = qual.need or "your technology project"

    if score == LeadScore.HOT:
        return (
            f"{greeting}, thanks for reaching out to Prewise Digital regarding {need_phrase}. "
            "We would love to schedule a 20-minute discovery call on Google Meet or Microsoft Teams "
            "to understand your scope and share relevant case studies. "
            "Could you share two time windows that work best for you this week?"
        )

    if score == LeadScore.WARM:
        questions = " ".join(qual.clarifying_questions[:2])
        if questions:
            return (
                f"{greeting}, thank you for contacting Prewise Digital about {need_phrase}. "
                f"To connect you with the right specialist, could you clarify: {questions}"
            )
        return (
            f"{greeting}, thank you for contacting Prewise Digital about {need_phrase}. "
            "If you have a rough timeline or target budget range in mind, feel free to reply and "
            "we will be happy to share how we can help."
        )

    # Cold
    return (
        f"{greeting}, thanks for getting in touch with Prewise Digital. "
        "We have logged your note and will keep you posted with helpful resources. "
        "Feel free to reply anytime if an active project comes up."
    )


def validate_outbound_message(text: str) -> List[str]:
    """Check outbound message for any accidental unsupported claims."""
    violations: List[str] = []
    for pat in UNSUPPORTED_CLAIM_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            violations.append(f"Matched prohibited claim pattern: {pat}")
    return violations
