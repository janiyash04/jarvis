"""
Live dashboard feeds -- 2026-07-11 ("the feeds on my dashboard were not
loading correctly fix that").

The bug: the dashboard's WORLD // NEWS list and the chart never showed real
data on their own. news.py only pushed headlines into a pop-up info widget
(never the news list), so the list sat on its "Ask what's the news" placeholder
forever; the chart was hard-coded demo numbers in shell.html. The ticker was
already live (sysinfo.start_ticker), so it's left alone.

This module mirrors sysinfo.start_ticker: one daemon thread that fills the
news list and the chart as soon as the dashboard loads, then refreshes them
on an interval. All failures are swallowed -- a feed that can't load should
never take anything else down, and the dashboard just keeps its last good
state (or the ambient demo chart) rather than erroring.

HONESTY NOTE: the BBC RSS feed is the same keyless endpoint news.py already
uses (reachable, verified there). The chart pulls from stooq's daily-history
CSV, which -- as noted in stocks.py -- couldn't be reached from the research
tool's network, so the chart path specifically is written-against-docs, not
live-verified; on failure the chart simply keeps its animated demo line
instead of going blank.
"""

import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

import dashboard_bridge
import news as _news

_started = False

# Which market series to draw on the dashboard chart. stooq daily-history CSV;
# btcusd trades 24/7 so it (almost) always has a recent series to show.
_CHART_SYMBOL = "btcusd"
_CHART_LABEL = "BTC / USD // 1M"
_CHART_HISTORY = "https://stooq.com/q/d/l/?s={symbol}&i=d"
_UA = {"User-Agent": "Mozilla/5.0"}


def _fetch_headlines(limit: int = 6):
    """Pulls top BBC headlines directly (no info-widget side effect, unlike
    news.get_news) so the background refresh only touches the news list."""
    url = _news._pick_feed("")
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    items = root.findall("./channel/item")[:limit]
    return [it.findtext("title", "").strip() for it in items if it.findtext("title")]


def _refresh_news():
    try:
        headlines = _fetch_headlines()
        if headlines:
            dashboard_bridge.push_news(
                [{"title": h, "meta": "BBC NEWS · LIVE"} for h in headlines]
            )
    except Exception:
        pass  # keep whatever's already shown


def _fetch_series(symbol: str, points: int = 42):
    """Returns the last `points` closing prices from stooq's daily CSV."""
    req = urllib.request.Request(_CHART_HISTORY.format(symbol=symbol), headers=_UA)
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
    lines = [ln for ln in raw.strip().splitlines() if ln.strip()]
    if len(lines) < 3:
        return []
    header = [h.strip().lower() for h in lines[0].split(",")]
    try:
        close_idx = header.index("close")
    except ValueError:
        return []
    closes = []
    for ln in lines[1:]:
        parts = ln.split(",")
        if len(parts) > close_idx:
            try:
                closes.append(float(parts[close_idx]))
            except ValueError:
                continue
    return closes[-points:]


def _refresh_chart():
    try:
        series = _fetch_series(_CHART_SYMBOL)
        if len(series) >= 2:
            first, last = series[0], series[-1]
            pct = ((last - first) / first * 100) if first else 0.0
            delta = f"{pct:+.2f}%"
            dashboard_bridge.push_chart(series, _CHART_LABEL, delta, up=(pct >= 0))
    except Exception:
        pass  # chart keeps its ambient demo line


def start_feeds(ui, interval: float = 600.0) -> None:
    """Loads the news list and chart with live data as soon as the dashboard
    is up, then refreshes every `interval` seconds (default 10 min -- news and
    a daily chart don't need to churn faster) on a daemon thread. `ui` is
    accepted for symmetry with sysinfo.start_ticker; the actual pushes go
    through dashboard_bridge, so it works as long as dashboard_bridge.set_ui
    has been called (main.py does this before starting feeds)."""
    global _started
    if _started:
        return
    _started = True

    def _loop():
        # A short initial delay lets the WebView2 page finish loading before
        # the very first push (the bridge queues behind the loaded event
        # anyway, but this avoids a burst of dropped-then-retried calls).
        time.sleep(2)
        while True:
            _refresh_news()
            _refresh_chart()
            time.sleep(interval)

    threading.Thread(target=_loop, daemon=True).start()
