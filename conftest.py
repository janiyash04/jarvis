"""Test-session guarantees: no hardware, no network, no API key required.

Two problems this solves.

**Import-time side effects.** ``config.py`` raises at import when
``GEMINI_API_KEY`` is absent, so any test that transitively imported it
failed on a clean checkout for a reason unrelated to the code under test.
A placeholder key is installed here before collection so the suite exercises
logic rather than the developer's environment.

**Accidental hardware use.** ``pytest.ini`` keeps the manual audio scripts
out of discovery; this file adds a belt-and-braces guard so a future test
that imports them fails loudly instead of opening the microphone.
"""

import os
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# Installed before any test module is imported. A real key in the developer's
# environment is left untouched.
os.environ.setdefault("GEMINI_API_KEY", "test-key-not-a-real-credential")
os.environ.setdefault("JARVIS_TEST_MODE", "1")


_HARDWARE_MODULES = {"mic_test", "test_voice"}


def pytest_collectstart(collector):
    name = getattr(collector, "name", "")
    stem = Path(str(name)).stem
    if stem in _HARDWARE_MODULES:
        pytest.fail(
            f"{stem} is a manual hardware script and must not be collected. "
            "It performs real microphone/speaker I/O on import. "
            "Run it directly with `python "
            f"{stem}.py` instead.",
            pytrace=False,
        )


@pytest.fixture
def execution_ledger():
    """A fresh ledger for tests that assert on recorded executions."""
    from agent.ledger import ExecutionLedger

    return ExecutionLedger()


@pytest.fixture
def permissive_gateway():
    """A gateway whose tools always succeed and always verify."""
    from agent.gateway import AuthorizationDecision, ToolGateway

    return ToolGateway(
        resolver=lambda spec: (lambda **kwargs: "ok"),
        authorizer=lambda spec, args: AuthorizationDecision(True),
        verifier=lambda spec, args, raw: (True, {"verified": True}),
    )


@pytest.fixture(autouse=True)
def _no_real_telegram(monkeypatch):
    """2026-11-23: an AgentOS test announced through the REAL Telegram bot
    (token from .env) -- running the suite on the PC would have messaged the
    owner. Tests never reach Telegram or the relay; a test that needs the
    HTTP layer patches telegram_channel._http / _post itself."""
    try:
        import telegram_channel
    except Exception:
        return

    class _Blocked:
        def __getattr__(self, name):
            def refuse(*a, **k):
                raise RuntimeError("network disabled in tests")
            return refuse
    monkeypatch.setattr(telegram_channel, "_http", _Blocked(), raising=False)
