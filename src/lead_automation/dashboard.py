"""Zero-dependency local web dashboard for inspecting leads, audit logs, and running demos."""

from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

from .demo_cases import DEMO_CASES
from .schemas import LeadScore
from .storage import LeadCRMStore
from .workflow import LeadAutomationWorkflow

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Prewise Lead Automation Dashboard</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 24px; background: #0f172a; color: #e2e8f0; }
    h1 { margin-bottom: 4px; }
    .sub { color: #94a3b8; margin-bottom: 20px; }
    .bar { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 20px; }
    button { background: #2563eb; color: white; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; }
    button:hover { background: #1d4ed8; }
    button.sec { background: #334155; }
    table { width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 8px; overflow: hidden; margin-bottom: 24px; }
    th, td { padding: 10px 12px; border-bottom: 1px solid #334155; text-align: left; font-size: 13px; }
    th { background: #0b1220; color: #94a3b8; text-transform: uppercase; font-size: 11px; }
    .pill { padding: 2px 8px; border-radius: 999px; font-weight: 600; font-size: 11px; }
    .Hot { background: #991b1b; color: #fecaca; }
    .Warm { background: #92400e; color: #fde68a; }
    .Cold { background: #1e3a8a; color: #bfdbfe; }
    pre { background: #0b1220; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 12px; }
  </style>
</head>
<body>
  <h1>Prewise Digital — Agentic Lead Automation</h1>
  <div class="sub">Capture &rarr; Qualify &rarr; Store &rarr; Score &rarr; Act (Dry-Run Local CRM)</div>
  <div class="bar">
    <button onclick="runDemo('hot')">Run Hot Demo</button>
    <button onclick="runDemo('warm')">Run Warm Demo</button>
    <button onclick="runDemo('cold')">Run Cold Demo</button>
    <button onclick="runDemo('adversarial')">Run Adversarial Demo</button>
    <button class="sec" onclick="refresh()">Refresh CRM</button>
  </div>
  <h2>CRM Leads</h2>
  <table>
    <thead><tr><th>ID</th><th>Source</th><th>Contact</th><th>Need</th><th>Score</th><th>Conf</th><th>Status</th><th>Owner</th></tr></thead>
    <tbody id="leads"></tbody>
  </table>
  <h2>Recent Audit Logs (PII Masked)</h2>
  <pre id="audits">Loading...</pre>
  <script>
    async function runDemo(kind) {
      await fetch('/api/demo/' + kind, { method: 'POST' });
      await refresh();
    }
    async function refresh() {
      const leads = await (await fetch('/api/leads')).json();
      document.getElementById('leads').innerHTML = leads.map(l => `
        <tr>
          <td><code>${l.lead_id}</code></td>
          <td>${l.source}</td>
          <td>${l.name || l.handle || l.email || '-'}</td>
          <td>${l.need || '-'}</td>
          <td><span class="pill ${l.score}">${l.score || '-'}</span></td>
          <td>${l.confidence ? l.confidence.toFixed(2) : '-'}</td>
          <td>${l.status}</td>
          <td>${l.owner}</td>
        </tr>`).join('');
      const audits = await (await fetch('/api/audits')).json();
      document.getElementById('audits').textContent = JSON.stringify(audits.slice(0, 8), null, 2);
    }
    refresh();
  </script>
</body>
</html>
"""


def make_handler(db_path: str):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: object) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            store = LeadCRMStore(db_path)
            try:
                if path == "/":
                    body = DASHBOARD_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/leads":
                    self._send_json(200, store.list_leads(limit=100))
                elif path == "/api/audits":
                    self._send_json(200, store.list_audit_logs(limit=50))
                elif path == "/api/errors":
                    self._send_json(200, store.list_error_queue())
                else:
                    self._send_json(404, {"error": "Not found"})
            finally:
                store.close()

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            store = LeadCRMStore(db_path)
            wf = LeadAutomationWorkflow(store=store)
            try:
                if path.startswith("/api/demo/"):
                    kind = path.split("/")[-1]
                    if kind not in DEMO_CASES:
                        self._send_json(404, {"error": f"Unknown demo case: {kind}"})
                        return
                    self._send_json(200, wf.process_payload(DEMO_CASES[kind]))
                elif path == "/api/ingest":
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = json.loads(self.rfile.read(length).decode("utf-8"))
                    self._send_json(200, wf.process_payload(raw))
                elif path == "/api/feedback":
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = json.loads(self.rfile.read(length).decode("utf-8"))
                    store.record_human_feedback(raw["lead_id"], LeadScore(raw["human_score"]), raw.get("notes", ""))
                    self._send_json(200, {"status": "recorded"})
                else:
                    self._send_json(404, {"error": "Not found"})
            finally:
                store.close()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local Prewise Lead Automation Dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default=os.getenv("LEAD_AUTO_DB_PATH", "data/crm.db"))
    args = parser.parse_args()
    server = HTTPServer((args.host, args.port), make_handler(args.db))
    print(f"Dashboard running at http://{args.host}:{args.port} (DB: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down dashboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
