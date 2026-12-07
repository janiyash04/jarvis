"""Delivery only. Claude decides; this just sends the message (Telegram by default, or a JARVIS hook)."""
from __future__ import annotations

import logging
from typing import Callable
from xml.sax.saxutils import escape

import requests

log = logging.getLogger("trader.alerts")


def format_alert(a, move: dict) -> str:
    arrow = "🟢 LONG" if a.verdict == "long_setup" else "🔴 SHORT"
    lines = [
        f"{arrow} setup: {a.symbol}  ({a.confidence}% confidence)",
        f"Now ${move['price']}  ({move['change_pct']:+.1f}% today, {move.get('rel_volume') or '?'}x volume)",
        f"News: {a.news_type} ({a.news_surprise})",
        "",
        a.summary,
        "",
        f"Entry ~${a.entry}  |  Stop ${a.stop}  |  Target ${a.target}",
        f"Reward/risk {a.reward_risk}  |  Paper size: {a.shares} shares",
        f"Timeframe: {a.timeframe}",
        f"👍 {a.bull_case}",
        f"👎 {a.bear_case}",
        "",
        "Paper trade only. Research, not financial advice.",
    ]
    return "\n".join(lines)


class Notifier:
    def __init__(self, settings, jarvis_hook: Callable[[str], None] | None = None, session=None):
        self.s = settings
        self.jarvis_hook = jarvis_hook
        self.http = session or requests.Session()

    def send(self, text: str) -> bool:
        if self.jarvis_hook:
            try:
                self.jarvis_hook(text)
                return True
            except Exception:  # fall through to Telegram
                log.exception("JARVIS hook failed; falling back to Telegram")
        if not (self.s.telegram_token and self.s.telegram_chat_id):
            log.warning("No Telegram configured; alert printed only:\n%s", text)
            print(text)
            return False
        r = self.http.post(
            f"https://api.telegram.org/bot{self.s.telegram_token}/sendMessage",
            json={"chat_id": self.s.telegram_chat_id, "text": text[:4000], "disable_web_page_preview": True},
            timeout=15,
        )
        if not r.ok:
            log.error("Telegram send failed: %s %s", r.status_code, r.text[:200])
        return r.ok

    def call(self, spoken: str) -> bool:
        s = self.s
        if not all([s.twilio_sid, s.twilio_token, s.twilio_from, s.twilio_to]):
            return False
        r = self.http.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_sid}/Calls.json",
            data={"To": s.twilio_to, "From": s.twilio_from, "Twiml": f"<Response><Say>{escape(spoken)}</Say></Response>"},
            auth=(s.twilio_sid, s.twilio_token),
            timeout=15,
        )
        return r.ok
