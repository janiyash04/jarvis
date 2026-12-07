"""JARVIS-facing trading tools (2026-11-23): catalogue rows and the relay layer.

No pandas, network or Claude needed: the engine is replaced with a fake.
"""
import types

import pytest

import trading_tools
from agent import catalog


def test_trading_tools_are_in_the_catalogue():
    for name, attr in [("trading.scan", "scan_stock_movers"), ("trading.analyze", "analyze_stock"),
                       ("trading.alerts", "get_trade_alerts"), ("trading.performance", "get_trading_performance")]:
        spec = catalog.get(name)
        assert spec is not None, name
        assert spec.module == "trading_tools" and spec.attribute == attr
    assert catalog.get("trading.analyze").required == ("symbol",)


class _Analysis:
    symbol, verdict, confidence = "NVDA", "long_setup", 80
    entry, stop, target, reward_risk, shares = 100.0, 95.0, 110.0, 2.0, 20
    summary, news_type, news_surprise = "Strong reaction to news.", "CEO change", "positive"
    bull_case, bear_case, downgraded_reason = "bull", "bear", None
    actionable = True


class _Journal:
    def recent(self, limit):
        return [{"ts": "2026-11-23T15:00:00", "symbol": "NVDA", "verdict": "long_setup", "confidence": 80,
                 "entry": 100, "stop": 95, "target": 110, "outcome": None, "outcome_return_pct": None}]


@pytest.fixture
def fake_engine(monkeypatch):
    eng = types.SimpleNamespace(
        movers=lambda: [{"symbol": "NVDA", "price": 180.5, "change_pct": 30.2, "rel_volume": 4.1}],
        analyze=lambda s: (_Analysis(), {"price": 180.5, "change_pct": 30.2},
                           {"trend": "up", "rsi14": 81, "support": 150, "resistance": 190}),
        journal=_Journal(),
        daily_summary=lambda: "recap",
    )
    monkeypatch.setattr(trading_tools, "_get_engine", lambda: eng)
    return eng


def test_tools_relay_claudes_findings(fake_engine):
    assert "NVDA: $180.5 (+30.2%" in trading_tools.scan_stock_movers()
    text = trading_tools.analyze_stock("nvda")
    assert "Claude's verdict: long setup, 80%" in text and "stop $95.0" in text and "not financial advice" in text
    assert "-> open" in trading_tools.get_trade_alerts(5)
    assert trading_tools.get_trading_performance().startswith("recap")


def test_missing_setup_gives_a_plain_answer(monkeypatch):
    def boom():
        raise RuntimeError("Set ALPACA_API_KEY and ALPACA_SECRET_KEY")
    monkeypatch.setattr(trading_tools, "_get_engine", boom)
    assert "Trading isn't set up yet" in trading_tools.analyze_stock("NVDA")

    def no_pandas():
        raise ModuleNotFoundError("No module named 'pandas'", name="pandas")
    monkeypatch.setattr(trading_tools, "_get_engine", no_pandas)
    assert "UPDATE_JARVIS" in trading_tools.scan_stock_movers()


def test_service_stays_off_unless_enabled(monkeypatch):
    monkeypatch.delenv("TRADER_ENABLED", raising=False)
    assert trading_tools.start_trader_service() is False
    monkeypatch.setenv("TRADER_ENABLED", "true")
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    assert trading_tools.start_trader_service() is False
