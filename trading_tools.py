"""Stock research tools (2026-11-23). Claude does the analysis; JARVIS relays it.

The analyst is Claude Code running headless on this PC (`claude -p`, no tools,
your Claude plan) -- Gemini never analyses stocks here. The code lives in the
`trader/` package; this module is the thin JARVIS-facing layer:

  * four catalogue tools (trading.scan / analyze / alerts / performance)
  * a background service that scans the watchlist during market hours and
    pushes Claude's alerts to the owner through telegram_channel.notify

Alerts only. Nothing here can place a trade.

Setup: free Alpaca paper account -> ALPACA_API_KEY / ALPACA_SECRET_KEY in .env,
TRADER_ENABLED=true, then run launchers\\UPDATE_JARVIS once (installs pandas).
"""
from __future__ import annotations

import os
import threading

_engine = None
_engine_lock = threading.Lock()
_service: threading.Thread | None = None

_DISCLAIMER = "Analysis by Claude. Paper trade only -- research, not financial advice."


def _get_engine():
    """Build the engine lazily so importing this module never needs pandas or keys."""
    global _engine
    with _engine_lock:
        if _engine is None:
            from trader import sheets
            from trader.alerts import Notifier
            from trader.config import get_settings
            from trader.engine import TraderEngine

            settings = get_settings()
            _engine = TraderEngine(settings, notifier=Notifier(settings, jarvis_hook=_notify_owner),
                                   on_journal_change=sheets.safe_sync)
        return _engine


def _notify_owner(text: str) -> None:
    import telegram_channel

    if not telegram_channel.notify(text):
        raise RuntimeError("Telegram isn't set up")


def _friendly(exc: Exception) -> str:
    msg = str(exc)
    if isinstance(exc, ModuleNotFoundError):
        return f"The trading module needs a package that isn't installed ({exc.name}). Run launchers\\UPDATE_JARVIS once."
    if "ALPACA" in msg:
        return "Trading isn't set up yet: add ALPACA_API_KEY and ALPACA_SECRET_KEY (free paper account at alpaca.markets) to .env."
    return f"The trading tool failed: {msg}"


def scan_stock_movers() -> str:
    """Lists watchlist stocks moving unusually right now (big % move on high
    volume). Fast price scan; no AI analysis."""
    try:
        movers = _get_engine().movers()
    except Exception as exc:
        return _friendly(exc)
    if not movers:
        return "No watchlist stocks are making unusual moves right now."
    lines = [f"{m['symbol']}: ${m['price']} ({m['change_pct']:+.1f}%, {m.get('rel_volume') or '?'}x volume)" for m in movers]
    return "Unusual movers right now:\n" + "\n".join(lines)


def analyze_stock(symbol: str) -> str:
    """Has Claude analyse one stock (chart levels, latest news, verdict with
    entry/stop/target). Relay Claude's answer as-is; don't add predictions.

    Args:
        symbol: Ticker, e.g. "NVDA".
    """
    try:
        a, move, tech = _get_engine().analyze(symbol)
    except Exception as exc:
        return _friendly(exc)
    verdict = a.verdict.replace("_", " ")
    parts = [
        f"{a.symbol} at ${move['price']} ({move['change_pct']:+.1f}% today). Claude's verdict: {verdict}, {a.confidence}% confidence.",
        a.summary,
        f"News: {a.news_type} ({a.news_surprise}). Trend {tech['trend']}, RSI {tech['rsi14'] if tech.get('rsi14') is not None else 'n/a'}, "
        f"support ${tech['support']}, resistance ${tech['resistance']}.",
        f"Bull case: {a.bull_case}",
        f"Bear case: {a.bear_case}",
    ]
    if a.actionable:
        parts.append(f"Levels: entry ~${a.entry}, stop ${a.stop}, target ${a.target} "
                     f"(reward/risk {a.reward_risk}, paper size {a.shares} shares).")
    elif a.downgraded_reason:
        parts.append(f"(Setup downgraded to watch: {a.downgraded_reason}.)")
    if tech.get("note"):
        parts.append(tech["note"])
    parts.append(_DISCLAIMER)
    return "\n".join(parts)


def get_trade_alerts(limit: int = 10) -> str:
    """Recent trade alerts Claude sent, with outcomes once graded.

    Args:
        limit: How many alerts to list (default 10).
    """
    try:
        rows = _get_engine().journal.recent(int(limit))
    except Exception as exc:
        return _friendly(exc)
    if not rows:
        return "No trade alerts yet."
    out = []
    for r in rows:
        outcome = r["outcome"] or "open"
        ret = f" ({r['outcome_return_pct']:+.1f}%)" if r["outcome_return_pct"] is not None else ""
        out.append(f"{r['ts'][:16]} {r['symbol']} {r['verdict'].replace('_', ' ')} {r['confidence']}%: "
                   f"entry {r['entry']} stop {r['stop']} target {r['target']} -> {outcome}{ret}")
    return "\n".join(out)


def get_trading_performance() -> str:
    """Paper-trading track record of Claude's alerts (win rate, average return)."""
    try:
        text = _get_engine().daily_summary()
    except Exception as exc:
        return _friendly(exc)
    from trader import sheets

    url = sheets.sheet_url()
    return text + (f"\nFull journal: {url}" if url else "")


def start_trader_service() -> bool:
    """Start the market-hours scanner in the background (called from main.py).
    Off unless TRADER_ENABLED=true and Alpaca keys are set."""
    global _service
    if os.getenv("TRADER_ENABLED", "false").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    if not (os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY")):
        print("[trader] TRADER_ENABLED but Alpaca keys are missing; scanner not started.")
        return False
    if _service and _service.is_alive():
        return True
    try:
        engine = _get_engine()
    except Exception as exc:
        print(f"[trader] Not started: {_friendly(exc)}")
        return False
    _service = threading.Thread(target=engine.run_forever, name="trader-scanner", daemon=True)
    _service.start()
    print("[trader] Market scanner started (Claude analyst, alerts to Telegram).")
    return True
