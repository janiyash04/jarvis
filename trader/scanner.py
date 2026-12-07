"""Find stocks moving unusually: big % move on above-normal volume."""
from __future__ import annotations

from datetime import datetime, timezone

SESSION_MIN = 390  # 9:30-16:00 ET


def session_fraction(now: datetime, next_close: datetime | None) -> float:
    """Fraction of the regular session elapsed (0.05..1)."""
    if next_close is None:
        return 1.0
    mins_left = (next_close - now).total_seconds() / 60
    if mins_left < 0 or mins_left > SESSION_MIN:
        return 1.0
    return max(0.05, (SESSION_MIN - mins_left) / SESSION_MIN)


def evaluate_snapshot(symbol: str, snap: dict, avg_volume: float | None, frac: float) -> dict | None:
    daily, prev = snap.get("dailyBar") or {}, snap.get("prevDailyBar") or {}
    price = (snap.get("latestTrade") or {}).get("p") or daily.get("c")
    prev_close = prev.get("c")
    if not price or not prev_close:
        return None
    change = (price / prev_close - 1) * 100
    vol = daily.get("v") or 0
    rel_vol = round(vol / (avg_volume * frac), 2) if avg_volume else None
    gap = round((daily.get("o", prev_close) / prev_close - 1) * 100, 2)
    return {
        "symbol": symbol,
        "price": round(float(price), 2),
        "prev_close": round(float(prev_close), 2),
        "change_pct": round(change, 2),
        "gap_pct": gap,
        "day_high": daily.get("h"),
        "day_low": daily.get("l"),
        "volume": int(vol),
        "rel_volume": rel_vol,
    }


def is_mover(m: dict, min_move_pct: float, min_rel_volume: float) -> bool:
    if abs(m["change_pct"]) < min_move_pct:
        return False
    return m["rel_volume"] is None or m["rel_volume"] >= min_rel_volume


def scan(client, settings, avg_volumes: dict[str, float], now: datetime | None = None, next_close: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    frac = session_fraction(now, next_close)
    snaps = client.snapshots(settings.watchlist)
    rows = [evaluate_snapshot(sym, snaps[sym], avg_volumes.get(sym), frac) for sym in settings.watchlist if sym in snaps]
    movers = [m for m in rows if m and is_mover(m, settings.min_move_pct, settings.min_rel_volume)]
    return sorted(movers, key=lambda m: abs(m["change_pct"]), reverse=True)
