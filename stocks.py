"""
Real stock/market quotes -- keyless, free stooq.com CSV endpoint (no API
key, no signup). 2026-07-10 addition, matching the "news + stock ticker"
dashboard skill from the reference clips.

HONESTY NOTE: stooq's endpoint is blocked/unreachable from the fetch tool
used to research this feature (likely bot-detection on that tool's end,
not a real problem for a normal Python HTTP request), so this hasn't been
live-verified end-to-end. It's a widely-used, well-documented endpoint for
exactly this kind of lightweight programmatic quote lookup -- if it
doesn't work on first try, check the actual error message this prints;
the CSV column order or a symbol-suffix quirk (stooq wants e.g. "aapl.us"
for US tickers) is the most likely culprit, not a fundamentally broken
approach.
"""

import urllib.request

import dashboard_bridge

_ENDPOINT = "https://stooq.com/q/l/?s={symbol}&f=sd2t2c&h&e=csv"


def get_stock_quote(symbol: str) -> str:
    """Gets a real current (or last-close) stock/market quote and shows it
    as a widget on the dashboard.

    Args:
        symbol: A ticker symbol, e.g. "AAPL", "TSLA", "MSFT". US tickers
            work as-is; Jarvis will format the exchange suffix itself.
    """
    clean = symbol.strip().lower()
    if "." not in clean:
        clean += ".us"  # stooq needs an exchange suffix -- assume US unless one's given

    url = _ENDPOINT.format(symbol=clean)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        return f"Couldn't reach the quote service: {e}"

    lines = [line for line in raw.strip().splitlines() if line.strip()]
    if len(lines) < 2:
        return f"No quote data came back for '{symbol}'."

    header = [h.strip() for h in lines[0].split(",")]
    values = [v.strip() for v in lines[1].split(",")]
    row = dict(zip(header, values))

    price = row.get("Close", "N/A")
    date = row.get("Date", "")
    time_ = row.get("Time", "")

    if price in ("N/A", "", None):
        return f"Couldn't find a quote for '{symbol}' -- check the ticker symbol."

    text = f"{symbol.upper()}\n\n${price}\n\nas of {date} {time_}"
    dashboard_bridge.show_text_stage("Market", "LIVE QUOTE", text)
    return f"{symbol.upper()}: ${price} (as of {date} {time_})"
