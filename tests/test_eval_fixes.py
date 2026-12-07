"""Regressions found by the eval suite (2026-10-11)."""
import json


def test_compound_question_skips_instant_tier():
    import router
    assert router.try_local("What time is it, and what's on my calendar tomorrow?") is None
    assert router.try_local("What time is it?") is not None


def test_word_problems_escalate():
    import gemini_client as gc
    assert gc._looks_hard("I have 3 apples, buy twice as many as I already have, then eat 2. How many apples do I have now?")
    assert not gc._looks_hard("What is the capital of Australia?")


def test_stock_quote_prefers_yahoo(monkeypatch):
    import stocks

    class Resp:
        def __init__(self, body): self.body = body
        def read(self): return self.body
        def __enter__(self): return self
        def __exit__(self, *a): return False

    payload = {"chart": {"result": [{"meta": {"regularMarketPrice": 231.456, "currency": "USD", "regularMarketTime": 1791777000}}]}}
    monkeypatch.setattr(stocks.urllib.request, "urlopen", lambda req, timeout=8: Resp(json.dumps(payload).encode()))
    monkeypatch.setattr(stocks.dashboard_bridge, "show_text_stage", lambda *a: None)
    assert stocks.get_stock_quote("aapl").startswith("AAPL: $231.46")
