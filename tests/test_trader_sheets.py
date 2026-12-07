"""Trade journal -> Google Sheet mirror (2026-11-24). No Google libraries or network needed."""
import pytest

pytest.importorskip("pandas")

from trader import sheets
from trader.brain import validate
from trader.config import Settings
from trader.journal import Journal


class FakeCall:
    def __init__(self, log, name, kw, result=None):
        self.log, self.name, self.kw, self.result = log, name, kw, result

    def execute(self):
        self.log.append((self.name, self.kw))
        return self.result or {}


class FakeValues:
    def __init__(self, log):
        self.log = log

    def clear(self, **kw):
        return FakeCall(self.log, "clear", kw)

    def update(self, **kw):
        return FakeCall(self.log, "update", kw)


class FakeSheets:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        return FakeCall(self.log, "create", kw, {"spreadsheetId": "SHEET123"})

    def values(self):
        return FakeValues(self.log)


class FakeService:
    def __init__(self):
        self.log = []

    def spreadsheets(self):
        return FakeSheets(self.log)


def _settings():
    s = Settings()
    s.min_reward_risk, s.paper_account, s.risk_per_trade_pct = 1.5, 10000, 1.0
    return s


def _journal_with_alert():
    j = Journal(":memory:")
    a = validate("NVDA", {"verdict": "long_setup", "confidence": 80, "entry": 100, "stop": 95,
                          "target": 110, "summary": "test"}, _settings())
    aid = j.log(a, 99.5)
    j.set_outcome(aid, "target_hit", 10.0)
    return j


def test_rows_have_headers_and_values():
    rows = sheets.build_rows([{"id": 2, "symbol": "B"}, {"id": 1, "symbol": "A", "outcome": None}])
    assert rows[0] == sheets.HEADERS
    assert [r[2] for r in rows[1:]] == ["A", "B"] and rows[1][12] == ""


def test_sync_creates_sheet_once_and_writes_tabs(tmp_path, monkeypatch):
    monkeypatch.setattr(sheets, "STATE_FILE", tmp_path / "trader_sheet.json")
    svc = FakeService()
    j = _journal_with_alert()
    assert sheets.sync(j, svc) == "SHEET123"
    names = [n for n, _ in svc.log]
    assert names.count("create") == 1
    alerts = [kw for n, kw in svc.log if n == "update" and kw["range"] == "Alerts!A1"][0]
    assert alerts["body"]["values"][1][2] == "NVDA" and alerts["body"]["values"][1][12] == "target_hit"
    summary = [kw for n, kw in svc.log if n == "update" and kw["range"] == "Summary!A1"][0]
    assert ["Win rate %", 100.0] in summary["body"]["values"]
    svc2 = FakeService()
    sheets.sync(j, svc2)
    assert "create" not in [n for n, _ in svc2.log]
    assert sheets.sheet_url() == "https://docs.google.com/spreadsheets/d/SHEET123/edit"


def test_safe_sync_is_quiet_when_not_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(sheets, "TOKEN_FILE", tmp_path / "missing.json")
    sheets.safe_sync(_journal_with_alert())  # no exception, no network


def test_engine_calls_hook_after_alerts():
    import importlib.util
    from pathlib import Path

    here = Path(__file__).parent
    path = next(p for p in (here / "test_trader_module.py", here / "test_trader.py") if p.exists())
    spec = importlib.util.spec_from_file_location("_trader_fakes", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    eng = mod.make_engine()
    seen = []
    eng.on_journal_change = lambda j: seen.append(j)
    eng.run_cycle()
    assert seen == [eng.journal]
