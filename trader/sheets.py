"""Mirror the trade journal to a Google Sheet so other assistants (Claude Duet) can read it.

Separate Google sign-in from JARVIS's Calendar/Gmail one, with the narrowest
scope Google offers: drive.file = only files this app created. JARVIS creates
the sheet itself, so it never needs access to the rest of your Drive.

One-time: launchers\\CONNECT_TRADE_SHEET (opens a Google sign-in page).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("trader.sheets")

ROOT = Path(__file__).resolve().parent.parent
CREDENTIALS_FILE = ROOT / "credentials.json"
TOKEN_FILE = ROOT / "trader_sheets_token.json"
STATE_FILE = ROOT / "trader_sheet.json"
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
TITLE = "JARVIS Trade Journal"

ALERT_COLUMNS = ["id", "ts", "symbol", "verdict", "confidence", "price", "entry", "stop", "target",
                 "reward_risk", "shares", "summary", "outcome", "outcome_return_pct", "evaluated_at"]
HEADERS = ["ID", "Time (UTC)", "Symbol", "Verdict", "Confidence %", "Price at alert", "Entry", "Stop",
           "Target", "Reward/risk", "Paper shares", "Claude's summary", "Outcome", "Return %", "Graded at"]


def connected() -> bool:
    return TOKEN_FILE.exists()


def _credentials(interactive: bool = False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES) if TOKEN_FILE.exists() else None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as exc:
            if not interactive:
                raise RuntimeError(f"Trade sheet sign-in expired ({exc}). Run launchers\\CONNECT_TRADE_SHEET.") from exc
    if not interactive:
        raise RuntimeError("Trade sheet isn't connected. Run launchers\\CONNECT_TRADE_SHEET once.")
    if not CREDENTIALS_FILE.exists():
        raise RuntimeError("credentials.json is missing from the JARVIS folder.")
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES).run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


def _service(interactive: bool = False):
    from googleapiclient.discovery import build

    return build("sheets", "v4", credentials=_credentials(interactive), cache_discovery=False)


def sheet_id() -> str | None:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8")).get("spreadsheet_id")
    except (OSError, ValueError):
        return None


def sheet_url() -> str | None:
    sid = sheet_id()
    return f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid else None


def ensure_sheet(service=None) -> str:
    sid = sheet_id()
    if sid:
        return sid
    service = service or _service()
    body = {"properties": {"title": TITLE},
            "sheets": [{"properties": {"title": "Alerts", "gridProperties": {"frozenRowCount": 1}}},
                       {"properties": {"title": "Summary"}},
                       {"properties": {"title": "About"}}]}
    created = service.spreadsheets().create(body=body, fields="spreadsheetId").execute()
    sid = created["spreadsheetId"]
    STATE_FILE.write_text(json.dumps({"spreadsheet_id": sid}), encoding="utf-8")
    about = [
        ["JARVIS Trade Journal"],
        ["Every trade alert Claude sent through JARVIS, graded against what the price did next."],
        ["Alerts tab: one row per alert. Outcome: target_hit / stopped_out / expired / not_triggered; blank = still open."],
        ["Summary tab: running win rate and average return per triggered alert."],
        ["Paper trading only. Research, not financial advice. Rewritten automatically; edits here are overwritten."],
    ]
    service.spreadsheets().values().update(spreadsheetId=sid, range="About!A1", valueInputOption="RAW",
                                           body={"values": about}).execute()
    return sid


def build_rows(alerts: list[dict]) -> list[list]:
    rows = [HEADERS]
    for a in sorted(alerts, key=lambda r: r.get("id") or 0):
        rows.append(["" if a.get(c) is None else a.get(c) for c in ALERT_COLUMNS])
    return rows


def build_summary(stats: dict, updated: str) -> list[list]:
    def v(x):
        return "n/a" if x is None else x
    return [
        ["Metric", "Value"],
        ["Total alerts", stats.get("total_alerts", 0)],
        ["Graded", stats.get("graded", 0)],
        ["Triggered (entry hit)", stats.get("triggered", 0)],
        ["Win rate %", v(stats.get("win_rate_pct"))],
        ["Avg return per triggered alert %", v(stats.get("avg_return_pct"))],
        ["Last updated (UTC)", updated],
        ["Note", "Needs 30+ graded alerts before these numbers mean much."],
    ]


def sync(journal, service=None) -> str:
    """Rewrite the sheet from the journal (small, so a full rewrite keeps it exact)."""
    from datetime import datetime, timezone

    service = service or _service()
    sid = ensure_sheet(service)
    rows = build_rows([dict(r) for r in journal.db.execute("SELECT * FROM alerts")])
    values = service.spreadsheets().values()
    values.clear(spreadsheetId=sid, range="Alerts").execute()
    values.update(spreadsheetId=sid, range="Alerts!A1", valueInputOption="RAW", body={"values": rows}).execute()
    values.clear(spreadsheetId=sid, range="Summary").execute()
    values.update(spreadsheetId=sid, range="Summary!A1", valueInputOption="RAW",
                  body={"values": build_summary(journal.stats(), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))}).execute()
    return sid


def safe_sync(journal) -> None:
    """Best effort: a Sheets problem must never stop alerts."""
    if not connected():
        return
    try:
        sync(journal)
    except Exception as exc:
        log.warning("Trade sheet sync failed: %s", exc)


def connect(journal) -> str:
    """Interactive one-time setup: sign in, create the sheet, fill it."""
    service = _service(interactive=True)
    sync(journal, service)
    return sheet_url()
