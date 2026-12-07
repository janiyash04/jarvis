"""The research loop: scan -> chart math -> Claude analysis -> journal -> alert."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from .alerts import Notifier, format_alert
from .brain import Analysis, ClaudeAnalyst
from .config import Settings, get_settings
from .indicators import technical_summary
from .journal import Journal, grade
from .market_data import AlpacaClient
from .scanner import scan

log = logging.getLogger("trader")


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


class TraderEngine:
    def __init__(self, settings: Settings | None = None, client=None, analyst=None, notifier=None, journal=None,
                 on_journal_change=None):
        self.s = settings or get_settings()
        self.on_journal_change = on_journal_change  # e.g. mirror to the Google Sheet
        self.client = client or AlpacaClient(self.s)
        self.analyst = analyst or ClaudeAnalyst(self.s)
        self.notifier = notifier or Notifier(self.s)
        self.journal = journal or Journal(self.s.db_path)
        self._avg_vol: dict[str, float] = {}
        self._avg_vol_day: str | None = None
        self._summary_sent_for: str | None = None

    # ---------- building blocks (also exposed to JARVIS) ----------
    def refresh_avg_volumes(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._avg_vol_day == today:
            return
        for sym in self.s.watchlist:
            try:
                bars = self.client.daily_bars(sym, 30)
                self._avg_vol[sym] = float(bars["volume"].iloc[:-1].tail(20).mean())
            except Exception:
                log.exception("avg volume failed for %s", sym)
        self._avg_vol_day = today

    def movers(self) -> list[dict]:
        self.refresh_avg_volumes()
        clock = self.client.clock()
        return scan(self.client, self.s, self._avg_vol, next_close=_dt(clock.get("next_close")) if clock.get("is_open") else None)

    def analyze(self, symbol: str, move: dict | None = None) -> tuple[Analysis, dict, dict]:
        symbol = symbol.upper()
        bars = self.client.daily_bars(symbol, 250)
        if move is None:
            snap = self.client.snapshots([symbol]).get(symbol, {})
            price = (snap.get("latestTrade") or {}).get("p") or float(bars["close"].iloc[-1])
            prev = (snap.get("prevDailyBar") or {}).get("c") or float(bars["close"].iloc[-2])
            move = {"symbol": symbol, "price": round(price, 2), "change_pct": round((price / prev - 1) * 100, 2)}
        tech = technical_summary(bars, move["price"])
        news = self.client.news(symbol)
        return self.analyst.analyze(symbol, move, tech, news), move, tech

    def _journal_changed(self) -> None:
        if self.on_journal_change:
            try:
                self.on_journal_change(self.journal)
            except Exception:
                log.exception("journal change hook failed")

    def in_cooldown(self, symbol: str, now: datetime) -> bool:
        last = self.journal.last_alert_time(symbol)
        return bool(last and now - last < timedelta(hours=self.s.cooldown_hours))

    # ---------- one scan cycle ----------
    def run_cycle(self, now: datetime | None = None) -> list[Analysis]:
        now = now or datetime.now(timezone.utc)
        sent: list[Analysis] = []
        for move in self.movers()[: self.s.max_analyses_per_scan]:  # cap Claude calls per cycle
            sym = move["symbol"]
            if self.in_cooldown(sym, now):
                continue
            try:
                a, move, _ = self.analyze(sym, move)
            except Exception:
                log.exception("analysis failed for %s", sym)
                continue
            log.info("%s -> %s (%s%%) %s", sym, a.verdict, a.confidence, a.downgraded_reason or "")
            if not (a.actionable and a.confidence >= self.s.alert_min_confidence):
                continue
            self.journal.log(a, move["price"], now)
            self.notifier.send(format_alert(a, move))
            if a.confidence >= self.s.call_min_confidence:
                self.notifier.call(f"Trading alert. {a.symbol}, {a.verdict.replace('_', ' ')}, "
                                   f"{a.confidence} percent confidence. Check your messages.")
            sent.append(a)
        if sent:
            self._journal_changed()
        return sent

    # ---------- grading + daily summary ----------
    def grade_open_alerts(self) -> int:
        n = 0
        for alert in self.journal.open_alerts():
            try:
                bars = self.client.daily_bars(alert["symbol"], self.s.eval_days + 30)
                result = grade(alert, bars, self.s.eval_days)
            except Exception:
                log.exception("grading failed for %s", alert["symbol"])
                continue
            if result:
                self.journal.set_outcome(alert["id"], *result)
                n += 1
        if n:
            self._journal_changed()
        return n

    def daily_summary(self) -> str:
        self.grade_open_alerts()
        st = self.journal.stats()
        wr = f"{st['win_rate_pct']}%" if st["win_rate_pct"] is not None else "n/a yet"
        return (
            "📊 Daily trading recap\n"
            f"Alerts so far: {st['total_alerts']} | graded: {st['graded']} | triggered: {st['triggered']}\n"
            f"Win rate: {wr} | Avg return per triggered alert: {st['avg_return_pct'] if st['avg_return_pct'] is not None else 'n/a'}%\n"
            "Need ~30+ graded alerts before trusting these numbers."
        )

    # ---------- forever loop ----------
    def run_forever(self) -> None:
        log.info("Trader started. Watchlist: %s | Claude mode: %s", ",".join(self.s.watchlist), self.s.claude_mode)
        while True:
            try:
                clock = self.client.clock()
                now = datetime.now(timezone.utc)
                if clock.get("is_open"):
                    self.run_cycle(now)
                    sleep_s = self.s.scan_interval_min * 60
                else:
                    today = now.strftime("%Y-%m-%d")
                    if self._summary_sent_for != today and now.weekday() < 5:
                        self.notifier.send(self.daily_summary())
                        self._summary_sent_for = today
                    nxt = _dt(clock.get("next_open"))
                    sleep_s = max(60, min(3600, (nxt - now).total_seconds() if nxt else 1800))
            except Exception:
                log.exception("cycle error")
                sleep_s = 120
            time.sleep(sleep_s)
