"""Vercel serverless entrypoint serving the Prewise Lead Automation Dashboard & API."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = str(ROOT / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from lead_automation.dashboard import make_handler  # noqa: E402

# Vercel serverless filesystem is read-only outside /tmp
DEFAULT_DB = "/tmp/prewise_crm.db" if os.getenv("VERCEL") else "data/crm.db"
DB_PATH = os.getenv("LEAD_AUTO_DB_PATH", DEFAULT_DB)

handler = make_handler(DB_PATH)
