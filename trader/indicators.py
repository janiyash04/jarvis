"""Chart math done in code (not guessed by an AI)."""
from __future__ import annotations

import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = gain / loss
    out = 100 - 100 / (1 + rs)
    return out.where(loss != 0, 100.0)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series]:
    line = ema(close, 12) - ema(close, 26)
    return line, ema(line, 9)


def support_resistance(df: pd.DataFrame, price: float, lookback: int = 60, window: int = 3) -> dict:
    """Nearest swing low below and swing high above the current price."""
    d = df.tail(lookback)
    highs, lows = d["high"], d["low"]
    swing_hi = highs[(highs == highs.rolling(2 * window + 1, center=True).max())]
    swing_lo = lows[(lows == lows.rolling(2 * window + 1, center=True).min())]
    above = sorted(v for v in swing_hi.tolist() if v > price)
    below = sorted((v for v in swing_lo.tolist() if v < price), reverse=True)
    return {
        "resistance": round(above[0], 2) if above else round(float(highs.max()), 2),
        "support": round(below[0], 2) if below else round(float(lows.min()), 2),
        "high_60d": round(float(highs.max()), 2),
        "low_60d": round(float(lows.min()), 2),
    }


def technical_summary(df: pd.DataFrame, price: float | None = None) -> dict:
    """2026-12-03 (live log): asked about ANT -- listed on Nov 19, so fewer than
    30 daily bars -- every analysis failed outright ("Need at least 30 daily
    bars") and Jarvis told the owner it was an invalid ticker. A new listing
    gets whatever indicators its history supports, plus a note saying so."""
    n = len(df)
    if n < 5:
        raise ValueError(f"Only {n} day(s) of trading history -- too new to analyze the chart yet.")
    close = df["close"]
    price = float(price if price is not None else close.iloc[-1])
    nan = float("nan")
    macd_line, signal = macd(close) if n >= 26 else (pd.Series([nan]), pd.Series([nan]))
    s20 = sma(close, 20).iloc[-1] if n >= 20 else nan
    s50 = sma(close, 50).iloc[-1] if n >= 50 else nan
    s200 = sma(close, 200).iloc[-1] if n >= 200 else nan
    a = atr(df).iloc[-1] if n >= 15 else (df["high"] - df["low"]).mean()

    def r(x):
        return None if pd.isna(x) else round(float(x), 2)

    if not pd.isna(s20):
        trend = ("up" if price > s20 > (s50 if not pd.isna(s50) else s20 - 1)
                 else "down" if price < s20 < (s50 if not pd.isna(s50) else s20 + 1) else "mixed")
    else:  # short history: direction since listing
        first = float(close.iloc[0])
        trend = "up" if price > first * 1.03 else "down" if price < first * 0.97 else "mixed"
    out = {
        "price": round(price, 2),
        "history_days": n,
        "sma20": r(s20),
        "sma50": r(s50),
        "sma200": r(s200),
        "rsi14": r(rsi(close).iloc[-1]) if n >= 15 else None,
        "atr14": r(a),
        "atr_pct": round(float(a) / price * 100, 2) if price and not pd.isna(a) else None,
        "macd": r(macd_line.iloc[-1]),
        "macd_signal": r(signal.iloc[-1]),
        "trend": trend,
        "avg_volume20": int(df["volume"].tail(20).mean()),
        "change_5d_pct": round((price / float(close.iloc[-6]) - 1) * 100, 2) if n > 6 else None,
        "change_20d_pct": round((price / float(close.iloc[-21]) - 1) * 100, 2) if n > 21 else None,
        "change_since_listing_pct": round((price / float(close.iloc[0]) - 1) * 100, 2) if n < 60 else None,
        **support_resistance(df, price),
    }
    if n < 30:
        out["note"] = (f"Only {n} trading days of history (new listing): long-term indicators "
                       "aren't available yet, so weigh news and fundamentals more than the chart.")
    return out
