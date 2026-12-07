"""Alpaca market data, news and market clock (free tier, IEX feed by default)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from .config import Settings

DATA_URL = "https://data.alpaca.markets"
TRADING_URL = "https://paper-api.alpaca.markets"


class AlpacaClient:
    def __init__(self, settings: Settings, session: requests.Session | None = None):
        if not settings.alpaca_key or not settings.alpaca_secret:
            raise RuntimeError("Set ALPACA_API_KEY and ALPACA_SECRET_KEY (free paper account at alpaca.markets).")
        self.s = settings
        self.http = session or requests.Session()
        self.http.headers.update(
            {"APCA-API-KEY-ID": settings.alpaca_key, "APCA-API-SECRET-KEY": settings.alpaca_secret}
        )

    def _get(self, url: str, params: dict | None = None) -> dict:
        r = self.http.get(url, params=params, timeout=20)
        r.raise_for_status()
        return r.json()

    def clock(self) -> dict:
        """{'is_open': bool, 'next_open': iso, 'next_close': iso, 'timestamp': iso}"""
        return self._get(f"{TRADING_URL}/v2/clock")

    def snapshots(self, symbols: list[str]) -> dict:
        out: dict = {}
        for i in range(0, len(symbols), 100):
            chunk = symbols[i : i + 100]
            out.update(
                self._get(
                    f"{DATA_URL}/v2/stocks/snapshots",
                    {"symbols": ",".join(chunk), "feed": self.s.alpaca_feed},
                )
            )
        return out

    def daily_bars(self, symbol: str, days: int = 120) -> pd.DataFrame:
        start = (datetime.now(timezone.utc) - timedelta(days=int(days * 1.6) + 5)).strftime("%Y-%m-%d")
        params = {"timeframe": "1Day", "start": start, "limit": 10000, "feed": self.s.alpaca_feed, "adjustment": "split"}
        bars: list[dict] = []
        while True:
            data = self._get(f"{DATA_URL}/v2/stocks/{symbol}/bars", params)
            bars.extend(data.get("bars") or [])
            token = data.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
        return bars_to_frame(bars).tail(days)

    def news(self, symbol: str, limit: int = 8) -> list[dict]:
        data = self._get(f"{DATA_URL}/v1beta1/news", {"symbols": symbol, "limit": limit, "sort": "desc"})
        return [
            {
                "headline": n.get("headline", ""),
                "summary": (n.get("summary") or "")[:400],
                "source": n.get("source", ""),
                "created_at": n.get("created_at", ""),
                "url": n.get("url", ""),
            }
            for n in data.get("news", [])
        ]


def bars_to_frame(bars: list[dict]) -> pd.DataFrame:
    if not bars:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(bars).rename(columns={"t": "time", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
    df["time"] = pd.to_datetime(df["time"], utc=True)
    return df.set_index("time")[["open", "high", "low", "close", "volume"]].astype(float)
