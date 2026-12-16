"""Core data schemas, state machine transitions, and JSON validation/repair."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple


class LeadSource(str, Enum):
    INSTAGRAM_DM = "instagram_dm"
    INSTAGRAM_COMMENT = "instagram_comment"
    INSTAGRAM_LEAD_FORM = "instagram_lead_form"
    WEBSITE_FORM = "website_form"
    UNKNOWN = "unknown"


class LeadScore(str, Enum):
    HOT = "Hot"
    WARM = "Warm"
    COLD = "Cold"


class LeadStatus(str, Enum):
    NEW = "New"
    QUALIFYING = "Qualifying"
    SCORED = "Scored"
    FOLLOW_UP_SENT = "Follow-up Sent"
    HANDED_OVER = "Handed Over"
    CLOSED = "Closed"
    OPTED_OUT = "Opted-out"


# Enforced in code (never delegated to LLM prompts).
VALID_TRANSITIONS: Dict[LeadStatus, Set[LeadStatus]] = {
    LeadStatus.NEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.QUALIFYING: {
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.SCORED: {
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.FOLLOW_UP_SENT: {
        LeadStatus.QUALIFYING,  # Re-engagement / reply from lead
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.HANDED_OVER: {
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.CLOSED: {
        LeadStatus.QUALIFYING,  # Returning customer inquiry
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.OPTED_OUT: set(),  # Terminal unless explicit re-subscribe (out of scope)
}


class InvalidStateTransitionError(ValueError):
    """Raised when an invalid LeadStatus transition is attempted."""


class SchemaValidationError(ValueError):
    """Raised when structured output fails schema validation."""


def validate_transition(current: LeadStatus, target: LeadStatus) -> None:
    """Enforce valid lead status transitions in code."""
    if current == target:
        return
    allowed = VALID_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"Invalid transition from {current.value!r} to {target.value!r}. "
            f"Allowed: {sorted(s.value for s in allowed)}"
        )


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class NormalizedLead:
    """Canonical normalized lead payload across all ingestion channels."""

    source: LeadSource
    external_id: str
    idempotency_key: str
    raw_message: str
    received_at: str
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    handle: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    budget_hint: Optional[str] = None
    timeline_hint: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["source"] = self.source.value
        return data


@dataclass
class QualificationResult:
    """Structured qualification fields extracted from a lead."""

    need: Optional[str] = None
    budget: Optional[str] = None
    timeline: Optional[str] = None
    decision_maker: Optional[bool] = None
    company: Optional[str] = None
    location: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    language: str = "en"
    missing_fields: List[str] = field(default_factory=list)
    clarifying_questions: List[str] = field(default_factory=list)
    extraction_confidence: float = 0.0

    def validate(self) -> None:
        if not (0.0 <= self.extraction_confidence <= 1.0):
            raise SchemaValidationError(
                f"extraction_confidence must be in [0, 1], got {self.extraction_confidence}"
            )
        if len(self.clarifying_questions) > 2:
            raise SchemaValidationError(
                f"At most 2 clarifying questions allowed, got {len(self.clarifying_questions)}"
            )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ScoreResult:
    """Lead scoring output with explanation, confidence, and evidence."""

    score: LeadScore
    reason: str
    confidence: float
    signals_used: List[str] = field(default_factory=list)
    rubric_breakdown: Dict[str, float] = field(default_factory=dict)
    prompt_version: str = "v2"
    model_name: str = "deterministic-rubric-v2"

    def validate(self) -> None:
        if not isinstance(self.score, LeadScore):
            raise SchemaValidationError(f"Invalid score: {self.score}")
        if not (0.0 <= self.confidence <= 1.0):
            raise SchemaValidationError(
                f"confidence must be in [0, 1], got {self.confidence}"
            )
        if not self.reason.strip():
            raise SchemaValidationError("Score reason must be non-empty")

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["score"] = self.score.value
        return data


@dataclass
class GuardrailResult:
    """Outcome of safety, injection, sensitivity, and opt-out checks."""

    is_injection: bool = False
    is_sensitive: bool = False
    is_opt_out: bool = False
    flags: List[str] = field(default_factory=list)
    sanitized_message: str = ""
    requires_human_review: bool = False
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ActionResult:
    """Safe, observable routing outcome."""

    action_type: str
    channel: str
    message_preview: str
    status_after: LeadStatus
    handed_over: bool = False
    dry_run: bool = True
    skipped_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["status_after"] = self.status_after.value
        return data


def _extract_json_block(raw_text: str) -> str:
    """Extract JSON object from markdown code fences or surrounding text."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _repair_common_json_issues(candidate: str) -> str:
    """Attempt deterministic repair of common malformed LLM JSON issues."""
    repaired = candidate.strip()
    # Remove trailing commas before } or ]
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    # Replace Python literals if emitted
    repaired = re.sub(r"\bNone\b", "null", repaired)
    repaired = re.sub(r"\bTrue\b", "true", repaired)
    repaired = re.sub(r"\bFalse\b", "false", repaired)
    return repaired


def parse_and_repair_json(
    raw_text: str,
    required_keys: Tuple[str, ...] = (),
) -> Tuple[Dict[str, Any], bool]:
    """Parse JSON from model output with deterministic repair fallback.

    Returns:
        (parsed_dict, was_repaired)
    Raises:
        SchemaValidationError if parsing or required key check fails.
    """
    extracted = _extract_json_block(raw_text)
    was_repaired = extracted != raw_text.strip()
    try:
        parsed = json.loads(extracted)
    except json.JSONDecodeError:
        repaired = _repair_common_json_issues(extracted)
        was_repaired = True
        try:
            parsed = json.loads(repaired)
        except json.JSONDecodeError as exc:
            raise SchemaValidationError(f"Malformed JSON output after repair: {exc}") from exc

    if not isinstance(parsed, dict):
        raise SchemaValidationError(f"Expected JSON object, got {type(parsed).__name__}")

    missing = [k for k in required_keys if k not in parsed]
    if missing:
        raise SchemaValidationError(f"Missing required JSON keys: {missing}")

    return parsed, was_repaired
