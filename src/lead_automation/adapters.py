"""Source adapters for Instagram-style and Website-style lead payloads."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional

from .schemas import LeadSource, NormalizedLead, SchemaValidationError, utc_now_iso


class PayloadValidationError(SchemaValidationError):
    """Raised when an incoming raw payload cannot be normalized."""


def normalize_email(value: Optional[str]) -> Optional[str]:
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if re.match(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$", cleaned):
        return cleaned
    return None


def normalize_phone(value: Optional[str]) -> Optional[str]:
    if not value or not isinstance(value, str):
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits) < 7:
        return None
    # Keep last 10 digits for cross-channel matching (handles +91 / 0 prefixes)
    return digits[-10:] if len(digits) >= 10 else digits


def normalize_handle(value: Optional[str]) -> Optional[str]:
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip().lstrip("@").lower()
    return cleaned or None


def compute_dedupe_tokens(lead: NormalizedLead) -> List[str]:
    """Return ordered deduplication tokens for cross-channel entity resolution."""
    tokens: List[str] = []
    if lead.email:
        tokens.append(f"email:{lead.email}")
    if lead.phone:
        tokens.append(f"phone:{lead.phone}")
    if lead.handle:
        tokens.append(f"handle:{lead.handle}")
    return tokens


def _make_idempotency_key(source: LeadSource, payload: Dict[str, Any], raw_message: str) -> str:
    explicit = (
        payload.get("idempotency_key")
        or payload.get("webhook_id")
        or payload.get("event_id")
        or payload.get("submission_id")
        or payload.get("message_id")
    )
    if explicit:
        return f"{source.value}:{str(explicit).strip()}"
    fingerprint = "|".join(
        [
            source.value,
            str(payload.get("sender_id") or payload.get("email") or payload.get("handle") or ""),
            raw_message.strip(),
            str(payload.get("timestamp") or payload.get("submitted_at") or ""),
        ]
    )
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:24]
    return f"{source.value}:{digest}"


class InstagramAdapter:
    """Adapter for Instagram DM, Comment, and Lead Form payloads."""

    SUPPORTED_EVENTS = {
        "dm": LeadSource.INSTAGRAM_DM,
        "instagram_dm": LeadSource.INSTAGRAM_DM,
        "comment": LeadSource.INSTAGRAM_COMMENT,
        "instagram_comment": LeadSource.INSTAGRAM_COMMENT,
        "lead_form": LeadSource.INSTAGRAM_LEAD_FORM,
        "instagram_lead_form": LeadSource.INSTAGRAM_LEAD_FORM,
    }

    @classmethod
    def adapt(cls, payload: Dict[str, Any]) -> NormalizedLead:
        event_type = str(payload.get("event_type") or payload.get("channel") or "instagram_dm").lower()
        source = cls.SUPPORTED_EVENTS.get(event_type, LeadSource.INSTAGRAM_DM)

        sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
        form_data = payload.get("form_data") if isinstance(payload.get("form_data"), dict) else {}

        raw_message = (
            payload.get("message")
            or payload.get("text")
            or payload.get("comment_text")
            or form_data.get("notes")
            or form_data.get("requirement")
            or ""
        )
        if not isinstance(raw_message, str) or not raw_message.strip():
            raise PayloadValidationError("Instagram payload missing non-empty message/text")

        handle = normalize_handle(
            payload.get("username")
            or payload.get("ig_handle")
            or sender.get("username")
            or payload.get("handle")
        )
        name = (
            payload.get("full_name")
            or payload.get("name")
            or sender.get("name")
            or form_data.get("full_name")
        )
        email = normalize_email(payload.get("email") or form_data.get("email"))
        phone = normalize_phone(payload.get("phone") or form_data.get("phone"))
        external_id = str(
            payload.get("message_id")
            or payload.get("comment_id")
            or payload.get("leadgen_id")
            or payload.get("sender_id")
            or sender.get("id")
            or handle
            or "ig-unknown"
        )

        return NormalizedLead(
            source=source,
            external_id=external_id,
            idempotency_key=_make_idempotency_key(source, payload, raw_message),
            raw_message=raw_message.strip(),
            received_at=str(payload.get("timestamp") or utc_now_iso()),
            name=name.strip() if isinstance(name, str) and name.strip() else None,
            email=email,
            phone=phone,
            handle=handle,
            company=form_data.get("company") or payload.get("company"),
            location=form_data.get("location") or payload.get("location"),
            budget_hint=form_data.get("budget") or payload.get("budget"),
            timeline_hint=form_data.get("timeline") or payload.get("timeline"),
            metadata={
                "post_id": payload.get("post_id"),
                "campaign": payload.get("campaign"),
                "channel_raw": event_type,
            },
        )


class WebsiteAdapter:
    """Adapter for Website contact, quote, and consultation form payloads."""

    @classmethod
    def adapt(cls, payload: Dict[str, Any]) -> NormalizedLead:
        source = LeadSource.WEBSITE_FORM
        raw_message = (
            payload.get("message")
            or payload.get("project_details")
            or payload.get("inquiry")
            or payload.get("notes")
            or ""
        )
        if not isinstance(raw_message, str) or not raw_message.strip():
            raise PayloadValidationError("Website payload missing non-empty message/project_details")

        email = normalize_email(payload.get("email") or payload.get("work_email"))
        phone = normalize_phone(payload.get("phone") or payload.get("mobile"))
        name = payload.get("name") or payload.get("full_name")
        handle = normalize_handle(payload.get("ig_handle") or payload.get("instagram"))
        external_id = str(
            payload.get("submission_id")
            or payload.get("form_id")
            or email
            or phone
            or "web-unknown"
        )

        return NormalizedLead(
            source=source,
            external_id=external_id,
            idempotency_key=_make_idempotency_key(source, payload, raw_message),
            raw_message=raw_message.strip(),
            received_at=str(payload.get("submitted_at") or payload.get("timestamp") or utc_now_iso()),
            name=name.strip() if isinstance(name, str) and name.strip() else None,
            email=email,
            phone=phone,
            handle=handle,
            company=payload.get("company") or payload.get("organization"),
            location=payload.get("location") or payload.get("city") or payload.get("country"),
            budget_hint=payload.get("budget"),
            timeline_hint=payload.get("timeline"),
            metadata={
                "page_url": payload.get("page_url"),
                "utm_source": payload.get("utm_source"),
                "form_name": payload.get("form_name", "contact_form"),
            },
        )


def adapt_payload(payload: Any) -> NormalizedLead:
    """Auto-detect source channel and normalize payload into NormalizedLead."""
    if not isinstance(payload, dict):
        raise PayloadValidationError(f"Expected dict payload, got {type(payload).__name__}")

    channel_hint = str(
        payload.get("source") or payload.get("channel") or payload.get("platform") or ""
    ).lower()

    if "instagram" in channel_hint or channel_hint in {"ig", "dm", "comment", "lead_form"}:
        return InstagramAdapter.adapt(payload)
    if "website" in channel_hint or "web" in channel_hint or "form_name" in payload or "page_url" in payload:
        return WebsiteAdapter.adapt(payload)
    if any(k in payload for k in ("username", "ig_handle", "sender", "comment_text", "leadgen_id")):
        return InstagramAdapter.adapt(payload)
    if any(k in payload for k in ("work_email", "project_details", "submitted_at", "submission_id")):
        return WebsiteAdapter.adapt(payload)

    raise PayloadValidationError(
        "Unable to determine source channel (expected Instagram-style or Website-style payload)"
    )
