"""SQLite CRM repository with deduplication, idempotency, state enforcement, and audit/error logs."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .adapters import compute_dedupe_tokens
from .guardrails import mask_pii_in_text
from .schemas import (
    ActionResult,
    LeadScore,
    LeadStatus,
    NormalizedLead,
    QualificationResult,
    ScoreResult,
    utc_now_iso,
    validate_transition,
)


class LeadCRMStore:
    """Persistent SQLite CRM store for leads, history, audit logs, and error queue."""

    def __init__(self, db_path: str = "data/crm.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        if db_path == ":memory:":
            self._conn = sqlite3.connect(":memory:")
            self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        if self._conn is not None:
            yield self._conn
            self._conn.commit()
            return
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _init_schema(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    lead_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    external_id TEXT,
                    name TEXT,
                    email TEXT,
                    phone TEXT,
                    handle TEXT,
                    company TEXT,
                    location TEXT,
                    need TEXT,
                    budget TEXT,
                    timeline TEXT,
                    decision_maker INTEGER,
                    score TEXT,
                    reason TEXT,
                    confidence REAL,
                    signals_used_json TEXT,
                    status TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    messages_sent INTEGER NOT NULL DEFAULT 0,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lead_dedupe_keys (
                    token TEXT PRIMARY KEY,
                    lead_id TEXT NOT NULL,
                    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
                );

                CREATE TABLE IF NOT EXISTS processed_events (
                    idempotency_key TEXT PRIMARY KEY,
                    lead_id TEXT NOT NULL,
                    processed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lead_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT,
                    idempotency_key TEXT,
                    masked_input TEXT,
                    model_output_json TEXT,
                    decision TEXT,
                    action_taken TEXT,
                    model_name TEXT,
                    prompt_version TEXT,
                    latency_ms REAL,
                    cost_usd REAL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS followups_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    message_preview TEXT NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
                );

                CREATE TABLE IF NOT EXISTS error_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT,
                    stage TEXT NOT NULL,
                    error_type TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    payload_json TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    resolved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS human_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    predicted_score TEXT,
                    human_score TEXT NOT NULL,
                    notes TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
                );
                """
            )

    def check_idempotency(self, idempotency_key: str) -> Optional[str]:
        """Return existing lead_id if this webhook/event was already processed."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT lead_id FROM processed_events WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            return str(row["lead_id"]) if row else None

    def record_processed_event(self, idempotency_key: str, lead_id: str) -> None:
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO processed_events (idempotency_key, lead_id, processed_at)
                VALUES (?, ?, ?)
                """,
                (idempotency_key, lead_id, utc_now_iso()),
            )

    def find_duplicate_lead_id(self, lead: NormalizedLead) -> Optional[str]:
        """Resolve cross-channel duplicates via normalized email, phone, or handle."""
        tokens = compute_dedupe_tokens(lead)
        if not tokens:
            return None
        placeholders = ",".join("?" for _ in tokens)
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT lead_id FROM lead_dedupe_keys WHERE token IN ({placeholders}) LIMIT 1",
                tokens,
            ).fetchone()
            return str(row["lead_id"]) if row else None

    def upsert_lead(
        self,
        lead: NormalizedLead,
        qual: QualificationResult,
    ) -> Tuple[str, bool, LeadStatus]:
        """Insert new lead or merge into existing deduplicated lead.

        Returns:
            (lead_id, is_duplicate, current_status)
        """
        now = utc_now_iso()
        existing_id = self.find_duplicate_lead_id(lead)
        tokens = compute_dedupe_tokens(lead)

        with self._connection() as conn:
            if existing_id:
                row = conn.execute(
                    "SELECT * FROM leads WHERE lead_id = ?", (existing_id,)
                ).fetchone()
                current_status = LeadStatus(row["status"])
                # Merge non-empty fields without erasing existing data
                conn.execute(
                    """
                    UPDATE leads SET
                        name = COALESCE(name, ?),
                        email = COALESCE(email, ?),
                        phone = COALESCE(phone, ?),
                        handle = COALESCE(handle, ?),
                        company = COALESCE(?, company),
                        location = COALESCE(?, location),
                        need = COALESCE(?, need),
                        budget = COALESCE(?, budget),
                        timeline = COALESCE(?, timeline),
                        decision_maker = COALESCE(?, decision_maker),
                        updated_at = ?
                    WHERE lead_id = ?
                    """,
                    (
                        lead.name,
                        lead.email or qual.contact_email,
                        lead.phone or qual.contact_phone,
                        lead.handle,
                        qual.company or lead.company,
                        qual.location or lead.location,
                        qual.need,
                        qual.budget or lead.budget_hint,
                        qual.timeline or lead.timeline_hint,
                        1 if qual.decision_maker is True else (0 if qual.decision_maker is False else None),
                        now,
                        existing_id,
                    ),
                )
                for tok in tokens:
                    conn.execute(
                        "INSERT OR IGNORE INTO lead_dedupe_keys (token, lead_id) VALUES (?, ?)",
                        (tok, existing_id),
                    )
                conn.execute(
                    """
                    INSERT INTO lead_history (lead_id, from_status, to_status, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        existing_id,
                        current_status.value,
                        current_status.value,
                        f"Merged duplicate/cross-channel submission from {lead.source.value}",
                        now,
                    ),
                )
                return existing_id, True, current_status

            lead_id = f"lead_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO leads (
                    lead_id, source, external_id, name, email, phone, handle,
                    company, location, need, budget, timeline, decision_maker,
                    status, owner, messages_sent, opted_out, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (
                    lead_id,
                    lead.source.value,
                    lead.external_id,
                    lead.name,
                    lead.email or qual.contact_email,
                    lead.phone or qual.contact_phone,
                    lead.handle,
                    qual.company or lead.company,
                    qual.location or lead.location,
                    qual.need,
                    qual.budget or lead.budget_hint,
                    qual.timeline or lead.timeline_hint,
                    1 if qual.decision_maker is True else (0 if qual.decision_maker is False else None),
                    LeadStatus.NEW.value,
                    "ai-agent",
                    now,
                    now,
                ),
            )
            for tok in tokens:
                conn.execute(
                    "INSERT OR IGNORE INTO lead_dedupe_keys (token, lead_id) VALUES (?, ?)",
                    (tok, lead_id),
                )
            conn.execute(
                """
                INSERT INTO lead_history (lead_id, from_status, to_status, note, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (lead_id, None, LeadStatus.NEW.value, f"Captured from {lead.source.value}", now),
            )
            return lead_id, False, LeadStatus.NEW

    def transition_status(
        self,
        lead_id: str,
        target: LeadStatus,
        note: str = "",
        owner: Optional[str] = None,
    ) -> LeadStatus:
        """Validate and persist a state machine transition."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT status, owner FROM leads WHERE lead_id = ?", (lead_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"Lead not found: {lead_id}")
            current = LeadStatus(row["status"])
            validate_transition(current, target)
            if current != target or owner is not None:
                now = utc_now_iso()
                new_owner = owner or row["owner"]
                opted_out = 1 if target == LeadStatus.OPTED_OUT else None
                if opted_out is not None:
                    conn.execute(
                        "UPDATE leads SET status = ?, owner = ?, opted_out = 1, updated_at = ? WHERE lead_id = ?",
                        (target.value, new_owner, now, lead_id),
                    )
                else:
                    conn.execute(
                        "UPDATE leads SET status = ?, owner = ?, updated_at = ? WHERE lead_id = ?",
                        (target.value, new_owner, now, lead_id),
                    )
                conn.execute(
                    """
                    INSERT INTO lead_history (lead_id, from_status, to_status, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (lead_id, current.value, target.value, note, now),
                )
            return target

    def save_score(self, lead_id: str, score_result: ScoreResult) -> None:
        with self._connection() as conn:
            conn.execute(
                """
                UPDATE leads
                SET score = ?, reason = ?, confidence = ?, signals_used_json = ?, updated_at = ?
                WHERE lead_id = ?
                """,
                (
                    score_result.score.value,
                    score_result.reason,
                    score_result.confidence,
                    json.dumps(score_result.signals_used),
                    utc_now_iso(),
                    lead_id,
                ),
            )

    def can_send_message(self, lead_id: str, max_messages: int = 3) -> Tuple[bool, str]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT messages_sent, opted_out, status FROM leads WHERE lead_id = ?",
                (lead_id,),
            ).fetchone()
            if not row:
                return False, "Lead not found"
            if row["opted_out"] or row["status"] == LeadStatus.OPTED_OUT.value:
                return False, "Lead has opted out"
            if int(row["messages_sent"]) >= max_messages:
                return False, f"Rate limit reached ({row['messages_sent']}/{max_messages} messages)"
            return True, "ok"

    def log_followup(self, lead_id: str, action: ActionResult) -> None:
        now = utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO followups_log (lead_id, channel, action_type, message_preview, dry_run, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    action.channel,
                    action.action_type,
                    action.message_preview,
                    1 if action.dry_run else 0,
                    now,
                ),
            )
            if not action.skipped_reason and not action.handed_over:
                conn.execute(
                    "UPDATE leads SET messages_sent = messages_sent + 1, updated_at = ? WHERE lead_id = ?",
                    (now, lead_id),
                )

    def log_audit(
        self,
        lead_id: Optional[str],
        idempotency_key: Optional[str],
        raw_input: str,
        model_output: Dict[str, Any],
        decision: str,
        action_taken: str,
        model_name: str,
        prompt_version: str,
        latency_ms: float,
        cost_usd: float,
    ) -> None:
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    lead_id, idempotency_key, masked_input, model_output_json,
                    decision, action_taken, model_name, prompt_version,
                    latency_ms, cost_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    idempotency_key,
                    mask_pii_in_text(raw_input),
                    json.dumps(model_output),
                    decision,
                    action_taken,
                    model_name,
                    prompt_version,
                    round(latency_ms, 2),
                    round(cost_usd, 6),
                    utc_now_iso(),
                ),
            )

    def push_error_queue(
        self,
        idempotency_key: Optional[str],
        stage: str,
        error_type: str,
        error_message: str,
        payload: Any,
    ) -> int:
        with self._connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO error_queue (
                    idempotency_key, stage, error_type, error_message, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    stage,
                    error_type,
                    error_message,
                    json.dumps(payload, default=str),
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def record_human_feedback(
        self, lead_id: str, human_score: LeadScore, notes: str = ""
    ) -> None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT score FROM leads WHERE lead_id = ?", (lead_id,)
            ).fetchone()
            predicted = row["score"] if row else None
            conn.execute(
                """
                INSERT INTO human_feedback (lead_id, predicted_score, human_score, notes, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (lead_id, predicted, human_score.value, notes, utc_now_iso()),
            )

    def list_leads(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM leads ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_lead_detail(self, lead_id: str) -> Optional[Dict[str, Any]]:
        with self._connection() as conn:
            lead = conn.execute(
                "SELECT * FROM leads WHERE lead_id = ?", (lead_id,)
            ).fetchone()
            if not lead:
                return None
            history = conn.execute(
                "SELECT * FROM lead_history WHERE lead_id = ? ORDER BY id ASC", (lead_id,)
            ).fetchall()
            followups = conn.execute(
                "SELECT * FROM followups_log WHERE lead_id = ? ORDER BY id ASC", (lead_id,)
            ).fetchall()
            audits = conn.execute(
                "SELECT * FROM audit_logs WHERE lead_id = ? ORDER BY id ASC", (lead_id,)
            ).fetchall()
            return {
                "lead": dict(lead),
                "history": [dict(h) for h in history],
                "followups": [dict(f) for f in followups],
                "audits": [dict(a) for a in audits],
            }

    def list_audit_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def list_error_queue(self, unresolved_only: bool = False) -> List[Dict[str, Any]]:
        with self._connection() as conn:
            query = "SELECT * FROM error_queue"
            if unresolved_only:
                query += " WHERE resolved = 0"
            query += " ORDER BY id DESC"
            rows = conn.execute(query).fetchall()
            return [dict(r) for r in rows]
