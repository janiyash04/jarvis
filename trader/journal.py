"""SQLite log of every alert, graded later against what the price actually did."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    symbol TEXT NOT NULL,
    verdict TEXT NOT NULL,
    confidence INTEGER,
    price REAL,
    entry REAL, stop REAL, target REAL,
    reward_risk REAL, shares INTEGER,
    summary TEXT,
    outcome TEXT,          -- target_hit | stopped_out | expired | not_triggered
    outcome_return_pct REAL,
    evaluated_at TEXT
);
"""


class Journal:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def log(self, analysis, price: float, ts: datetime | None = None) -> int:
        ts = (ts or datetime.now(timezone.utc)).isoformat()
        cur = self.db.execute(
            "INSERT INTO alerts (ts, symbol, verdict, confidence, price, entry, stop, target, reward_risk, shares, summary)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ts, analysis.symbol, analysis.verdict, analysis.confidence, price, analysis.entry, analysis.stop,
             analysis.target, analysis.reward_risk, analysis.shares, analysis.summary),
        )
        self.db.commit()
        return cur.lastrowid

    def last_alert_time(self, symbol: str) -> datetime | None:
        row = self.db.execute("SELECT ts FROM alerts WHERE symbol=? ORDER BY ts DESC LIMIT 1", (symbol,)).fetchone()
        return datetime.fromisoformat(row["ts"]) if row else None

    def recent(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM alerts ORDER BY ts DESC LIMIT ?", (limit,))]

    def open_alerts(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM alerts WHERE outcome IS NULL")]

    def set_outcome(self, alert_id: int, outcome: str, ret: float | None) -> None:
        self.db.execute(
            "UPDATE alerts SET outcome=?, outcome_return_pct=?, evaluated_at=? WHERE id=?",
            (outcome, ret, datetime.now(timezone.utc).isoformat(), alert_id),
        )
        self.db.commit()

    def stats(self) -> dict:
        rows = [dict(r) for r in self.db.execute("SELECT outcome, outcome_return_pct FROM alerts WHERE outcome IS NOT NULL")]
        traded = [r for r in rows if r["outcome"] in ("target_hit", "stopped_out", "expired")]
        wins = [r for r in traded if (r["outcome_return_pct"] or 0) > 0]
        total = self.db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
        return {
            "total_alerts": total,
            "graded": len(rows),
            "triggered": len(traded),
            "win_rate_pct": round(len(wins) / len(traded) * 100, 1) if traded else None,
            "avg_return_pct": round(sum(r["outcome_return_pct"] or 0 for r in traded) / len(traded), 2) if traded else None,
        }


def grade(alert: dict, bars: pd.DataFrame, max_days: int) -> tuple[str, float | None] | None:
    """Walk daily bars after the alert. Returns (outcome, return %) or None if still open.

    Conservative: if stop and target are both inside one bar, count it as stopped out.
    """
    long = alert["verdict"] == "long_setup"
    entry, stop, target = alert["entry"], alert["stop"], alert["target"]
    after = bars[bars.index > pd.Timestamp(alert["ts"]).normalize()]
    if after.empty:
        return None
    triggered = False
    for i, (_, b) in enumerate(after.iterrows()):
        if i >= max_days:
            break
        if not triggered:
            triggered = b["low"] <= entry <= b["high"]
            if not triggered:
                continue
        hit_stop = b["low"] <= stop if long else b["high"] >= stop
        hit_target = b["high"] >= target if long else b["low"] <= target
        if hit_stop:
            return "stopped_out", round((stop / entry - 1) * 100 * (1 if long else -1), 2)
        if hit_target:
            return "target_hit", round((target / entry - 1) * 100 * (1 if long else -1), 2)
    if len(after) < max_days:
        return None
    if not triggered:
        return "not_triggered", None
    last = float(after.iloc[min(max_days, len(after)) - 1]["close"])
    return "expired", round((last / entry - 1) * 100 * (1 if long else -1), 2)
