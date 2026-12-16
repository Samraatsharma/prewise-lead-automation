"""Vercel serverless entrypoint serving the Prewise Lead Automation Dashboard & API."""

from __future__ import annotations

import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = str(ROOT / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from lead_automation.dashboard import make_handler  # noqa: E402

# Vercel serverless filesystem is read-only outside /tmp
DEFAULT_DB = "/tmp/prewise_crm.db" if os.getenv("VERCEL") else "data/crm.db"
DB_PATH = os.getenv("LEAD_AUTO_DB_PATH", DEFAULT_DB)
_Delegate = make_handler(DB_PATH)


class handler(BaseHTTPRequestHandler):
    """Explicit BaseHTTPRequestHandler subclass for Vercel Python runtime."""

    def do_GET(self) -> None:
        _Delegate.do_GET(self)

    def do_POST(self) -> None:
        _Delegate.do_POST(self)

    def _send_json(self, code: int, payload: object) -> None:
        _Delegate._send_json(self, code, payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return
