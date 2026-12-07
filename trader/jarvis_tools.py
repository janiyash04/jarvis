"""Adapter so JARVIS can use the trader as tools.

JARVIS does NOT analyze anything here. Each tool runs the Claude-powered engine
and returns Claude's findings as plain data for JARVIS to relay.

Usage inside JARVIS:
    from trader.jarvis_tools import TOOL_SCHEMAS, call_tool
    # register TOOL_SCHEMAS with your orchestrator, then on a tool call:
    result = call_tool(name, args)
"""
from __future__ import annotations

from functools import lru_cache

from .engine import TraderEngine


@lru_cache(maxsize=1)
def _engine() -> TraderEngine:
    return TraderEngine()


TOOL_SCHEMAS = [
    {
        "name": "trader_scan_movers",
        "description": "List watchlist stocks moving unusually right now (big % move on high volume). Fast, no AI.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "trader_analyze_stock",
        "description": "Have Claude analyze one stock: chart levels, news, verdict, entry/stop/target. Relay the result as-is.",
        "parameters": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "Ticker, e.g. NVDA"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "trader_recent_alerts",
        "description": "Recent trade alerts Claude sent, with outcomes when graded.",
        "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}}},
    },
    {
        "name": "trader_performance",
        "description": "Paper-trading track record of the alerts (win rate, average return).",
        "parameters": {"type": "object", "properties": {}},
    },
]


def call_tool(name: str, args: dict | None = None, engine: TraderEngine | None = None) -> dict:
    eng = engine or _engine()
    args = args or {}
    if name == "trader_scan_movers":
        return {"movers": eng.movers()}
    if name == "trader_analyze_stock":
        a, move, tech = eng.analyze(str(args["symbol"]))
        return {"analysis": a.to_dict(), "move": move, "technicals": tech,
                "note": "Analysis by Claude. Paper trade only; not financial advice."}
    if name == "trader_recent_alerts":
        return {"alerts": eng.journal.recent(int(args.get("limit", 10)))}
    if name == "trader_performance":
        eng.grade_open_alerts()
        return eng.journal.stats()
    raise ValueError(f"Unknown trader tool: {name}")
