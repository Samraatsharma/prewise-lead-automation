"""Agentic lead qualification: structured extraction with retry/repair and deterministic fallback."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .adapters import normalize_email, normalize_phone
from .prompts import PROMPT_PACK, LLMClientError, OptionalLLMClient
from .schemas import (
    NormalizedLead,
    QualificationResult,
    SchemaValidationError,
    parse_and_repair_json,
)

NEED_KEYWORDS = {
    "AI / LLM automation": [
        "ai", "chatbot", "agent", "llm", "automation", "rag", "workflow", "voice bot", "genai", "ml",
    ],
    "Web / SaaS development": [
        "website", "web app", "saas", "portal", "ecommerce", "e-commerce", "shopify", "landing page",
        "react", "next.js", "dashboard", "platform", "crm",
    ],
    "Mobile app development": [
        "mobile app", "ios", "android", "flutter", "react native", "app banwana", "app development",
    ],
    "Cloud / Data engineering": [
        "cloud", "aws", "gcp", "azure", "data pipeline", "etl", "bigquery", "migration", "devops",
    ],
    "Digital marketing / SEO": ["seo", "ads", "marketing", "social media"],
}

HINGLISH_MARKERS = [
    "chahiye", "banwana", "karna hai", "kitna", "bhai", "paisa", "jaldi", "batao", "samjhao",
    "karega", "humko", "hamara", "kaam", "bhejo", "krna", "hai kya",
]

DECISION_MAKER_TITLES = [
    "founder", "co-founder", "cofounder", "ceo", "cto", "coo", "vp", "director", "head of",
    "owner", "partner", "managing director", "md", "procurement", "decision maker", "my company",
    "our team", "we are looking", "we need", "we run", "our business", "our brand", "our startup",
    "our company", "my business", "my startup",
]

NON_DECISION_MAKER_HINTS = [
    "student", "college project", "assignment", "internship", "fresher", "job", "hiring",
    "just browsing", "researching for school", "thesis", "resume",
]


def _detect_language(text: str) -> str:
    lower = text.lower()
    hits = sum(1 for tok in HINGLISH_MARKERS if re.search(rf"\b{re.escape(tok)}\b", lower))
    if hits >= 2:
        return "hi-en"
    if hits == 1:
        return "en/hi-en"
    return "en"


def _extract_budget(text: str, hint: Optional[str]) -> Optional[str]:
    if hint and str(hint).strip():
        return str(hint).strip()
    patterns = [
        r"(?:\$|usd|inr|rs\.?|₹|eur|€|gbp|£)\s*\d[\d,]*(?:\.\d+)?(?:\s*[kKmMlL]|(?:\s*(?:lakhs?|lacs?|crores?|k|m)))?(?:\s*[-–to]+\s*(?:\$|usd|inr|rs\.?|₹)?\s*\d[\d,]*(?:\.\d+)?(?:\s*[kKmMlL]|(?:\s*(?:lakhs?|lacs?|crores?)))?)?",
        r"\b\d+(?:\.\d+)?\s*(?:k|lakhs?|lacs?|crores?)\s*(?:budget|inr|usd|rs)?\b",
        r"\bbudget\s*(?:is|of|:)?\s*(?:around|approx|~)?\s*(?:\$|inr|rs\.?|₹)?\s*\d[\d,]*(?:\s*[kKmMlL]|\s*(?:lakhs?|lacs?))?",
    ]
    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return None


def _extract_timeline(text: str, hint: Optional[str]) -> Optional[str]:
    if hint and str(hint).strip():
        return str(hint).strip()
    patterns = [
        r"\b(asap|immediately|urgent|this week|next week|this month|next month|next quarter|this quarter|in a few (?:weeks|months)|within \d+ (?:days?|weeks?|months?)|in \d+ (?:days?|weeks?|months?)|q[1-4](?:\s*20\d\d)?|by (?:monday|tuesday|wednesday|thursday|friday|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*)\b",
        r"\b(jaldi|turant|is mahine|agle hafte|abhi)\b",
    ]
    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return None


def _extract_need(text: str) -> Optional[str]:
    lower = text.lower()
    matched: List[str] = []
    for category, keywords in NEED_KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(kw)}\b", lower) for kw in keywords):
            matched.append(category)
    if matched:
        return " + ".join(matched[:2])
    if any(w in lower for w in ("project", "build", "develop", "integrate", "automate", "solution")):
        return "Custom software / consulting inquiry"
    return None


def _extract_decision_maker(text: str) -> Optional[bool]:
    lower = text.lower()
    if any(re.search(rf"\b{re.escape(t)}\b", lower) for t in NON_DECISION_MAKER_HINTS):
        return False
    if any(re.search(rf"\b{re.escape(t)}\b", lower) for t in DECISION_MAKER_TITLES):
        return True
    return None


def _extract_company(text: str, existing: Optional[str]) -> Optional[str]:
    if existing and str(existing).strip():
        return str(existing).strip()
    match = re.search(
        r"\b(?:from|at|for|company(?:\s+is)?|representing)\s+([A-Z][A-Za-z0-9&\.\- ]{2,35})",
        text,
    )
    if match:
        candidate = match.group(1).strip(" .,")
        if candidate.lower() not in {"prewise", "prewise digital", "google", "instagram"}:
            return candidate
    return None


def _extract_location(text: str, existing: Optional[str]) -> Optional[str]:
    if existing and str(existing).strip():
        return str(existing).strip()
    cities = [
        "bangalore", "bengaluru", "mumbai", "delhi", "ncr", "gurgaon", "gurugram", "noida",
        "hyderabad", "pune", "chennai", "india", "usa", "uk", "london", "dubai", "singapore",
        "new york", "san francisco", "toronto", "remote",
    ]
    lower = text.lower()
    for city in cities:
        if re.search(rf"\b{re.escape(city)}\b", lower):
            return city.title() if len(city) > 3 else city.upper()
    return None


def deterministic_qualify(lead: NormalizedLead, sanitized_message: str) -> QualificationResult:
    """Deterministic, zero-dependency qualification extraction."""
    text = sanitized_message.strip()
    need = _extract_need(text)
    budget = _extract_budget(text, lead.budget_hint)
    timeline = _extract_timeline(text, lead.timeline_hint)
    decision_maker = _extract_decision_maker(text)
    company = _extract_company(text, lead.company)
    location = _extract_location(text, lead.location)

    email_match = re.search(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-z]{2,}", text)
    phone_match = re.search(r"(?<!\d)(?:\+?\d[\d\-\s]{7,}\d)(?!\d)", text)
    contact_email = lead.email or (normalize_email(email_match.group(0)) if email_match else None)
    contact_phone = lead.phone or (normalize_phone(phone_match.group(0)) if phone_match else None)
    language = _detect_language(text)

    missing_fields: List[str] = []
    if not need:
        missing_fields.append("need")
    if not budget:
        missing_fields.append("budget")
    if not timeline:
        missing_fields.append("timeline")
    if not (contact_email or contact_phone or lead.handle):
        missing_fields.append("contact")

    clarifying_questions: List[str] = []
    if "need" in missing_fields:
        clarifying_questions.append("What specific software, AI, or cloud outcome are you looking to build?")
    if "budget" in missing_fields and len(clarifying_questions) < 2:
        clarifying_questions.append("Do you have an approximate budget range allocated for this project?")
    if "timeline" in missing_fields and len(clarifying_questions) < 2:
        clarifying_questions.append("What is your target timeline to kick off or launch?")
    if "contact" in missing_fields and len(clarifying_questions) < 2:
        clarifying_questions.append("What is the best email address or phone number to reach you on?")

    populated = sum(
        1 for v in (need, budget, timeline, decision_maker is not None, company, contact_email or contact_phone) if v
    )
    confidence = round(min(0.95, 0.30 + (populated * 0.11)), 2)
    if len(text.split()) <= 3 and populated <= 1:
        confidence = min(confidence, 0.42)

    result = QualificationResult(
        need=need,
        budget=budget,
        timeline=timeline,
        decision_maker=decision_maker,
        company=company,
        location=location,
        contact_email=contact_email,
        contact_phone=contact_phone,
        language=language,
        missing_fields=missing_fields,
        clarifying_questions=clarifying_questions[:2],
        extraction_confidence=confidence,
    )
    result.validate()
    return result


def qualify_lead(
    lead: NormalizedLead,
    sanitized_message: str,
    prompt_version: str = "v2",
    llm_client: Optional[OptionalLLMClient] = None,
    llm_callable: Optional[Callable[[str, str], Tuple[str, float]]] = None,
) -> Tuple[QualificationResult, Dict[str, Any]]:
    """Qualify a lead using optional LLM with retry/repair and deterministic fallback.

    Returns:
        (QualificationResult, metadata_dict)
    """
    client = llm_client or OptionalLLMClient()
    call_fn = llm_callable or (client.complete_json if client.is_configured else None)

    if call_fn is None:
        qual = deterministic_qualify(lead, sanitized_message)
        return qual, {
            "mode": "deterministic_fallback",
            "retries": 0,
            "repaired": False,
            "cost_usd": 0.0,
            "model_name": f"deterministic-qualify-{prompt_version}",
        }

    spec = PROMPT_PACK[prompt_version]["qualify"]
    user_payload = json.dumps(
        {
            "source": lead.source.value,
            "name": lead.name,
            "company": lead.company,
            "location": lead.location,
            "budget_hint": lead.budget_hint,
            "timeline_hint": lead.timeline_hint,
            "message": sanitized_message,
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
                raw, required_keys=("need", "missing_fields", "clarifying_questions", "extraction_confidence")
            )
            qual = QualificationResult(
                need=parsed.get("need"),
                budget=parsed.get("budget") or lead.budget_hint,
                timeline=parsed.get("timeline") or lead.timeline_hint,
                decision_maker=parsed.get("decision_maker"),
                company=parsed.get("company") or lead.company,
                location=parsed.get("location") or lead.location,
                contact_email=normalize_email(parsed.get("contact_email")) or lead.email,
                contact_phone=normalize_phone(parsed.get("contact_phone")) or lead.phone,
                language=str(parsed.get("language") or "en"),
                missing_fields=list(parsed.get("missing_fields") or [])[:5],
                clarifying_questions=list(parsed.get("clarifying_questions") or [])[:2],
                extraction_confidence=float(parsed.get("extraction_confidence", 0.7)),
            )
            qual.validate()
            return qual, {
                "mode": "llm",
                "retries": attempt,
                "repaired": was_repaired,
                "cost_usd": total_cost,
                "model_name": client.model,
            }
        except (LLMClientError, SchemaValidationError, ValueError, TypeError) as exc:
            last_error = exc

    # Graceful fallback after retry exhaustion
    qual = deterministic_qualify(lead, sanitized_message)
    return qual, {
        "mode": "deterministic_fallback_after_error",
        "retries": 2,
        "repaired": False,
        "cost_usd": total_cost,
        "error": str(last_error),
        "model_name": f"deterministic-qualify-{prompt_version}",
    }
