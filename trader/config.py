"""Settings, loaded from environment variables (or a .env file next to the project)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")

DEFAULT_WATCHLIST = (
    "NVDA,AAPL,MSFT,AMZN,GOOGL,META,TSLA,AMD,AVGO,NFLX,PLTR,COIN,"
    "JPM,BAC,XOM,LLY,UNH,WMT,COST,DIS,SPY,QQQ"
)


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass
class Settings:
    # Alpaca (free paper account): https://alpaca.markets
    alpaca_key: str = field(default_factory=lambda: os.getenv("ALPACA_API_KEY", ""))
    alpaca_secret: str = field(default_factory=lambda: os.getenv("ALPACA_SECRET_KEY", ""))
    alpaca_feed: str = field(default_factory=lambda: os.getenv("ALPACA_FEED", "iex"))

    # Claude: "cli" uses Claude Code on this PC (your subscription), "api" uses an Anthropic API key
    claude_mode: str = field(default_factory=lambda: os.getenv("CLAUDE_MODE", "cli"))
    claude_model: str = field(default_factory=lambda: os.getenv("CLAUDE_MODEL", "sonnet"))
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))

    # Alerts
    telegram_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", "") or os.getenv("TELEGRAM_OWNER_ID", ""))
    twilio_sid: str = field(default_factory=lambda: os.getenv("TWILIO_ACCOUNT_SID", ""))
    twilio_token: str = field(default_factory=lambda: os.getenv("TWILIO_AUTH_TOKEN", ""))
    twilio_from: str = field(default_factory=lambda: os.getenv("TWILIO_FROM", ""))
    twilio_to: str = field(default_factory=lambda: os.getenv("TWILIO_TO", ""))
    call_min_confidence: int = field(default_factory=lambda: _i("CALL_MIN_CONFIDENCE", 85))

    # Scanner / signal rules
    watchlist: list[str] = field(
        default_factory=lambda: [s.strip().upper() for s in os.getenv("WATCHLIST", DEFAULT_WATCHLIST).split(",") if s.strip()]
    )
    scan_interval_min: int = field(default_factory=lambda: _i("SCAN_INTERVAL_MIN", 5))
    max_analyses_per_scan: int = field(default_factory=lambda: _i("MAX_ANALYSES_PER_SCAN", 8))
    min_move_pct: float = field(default_factory=lambda: _f("MIN_MOVE_PCT", 3.0))
    min_rel_volume: float = field(default_factory=lambda: _f("MIN_REL_VOLUME", 1.5))
    alert_min_confidence: int = field(default_factory=lambda: _i("ALERT_MIN_CONFIDENCE", 65))
    min_reward_risk: float = field(default_factory=lambda: _f("MIN_REWARD_RISK", 1.5))
    cooldown_hours: float = field(default_factory=lambda: _f("COOLDOWN_HOURS", 4))

    # Paper account sizing
    paper_account: float = field(default_factory=lambda: _f("PAPER_ACCOUNT", 10000))
    risk_per_trade_pct: float = field(default_factory=lambda: _f("RISK_PER_TRADE_PCT", 1.0))
    eval_days: int = field(default_factory=lambda: _i("EVAL_DAYS", 10))

    db_path: str = field(
        default_factory=lambda: os.getenv(
            "TRADER_DB", str(Path(__file__).resolve().parent.parent / "trader_journal.db")
        )
    )


def get_settings() -> Settings:
    return Settings()
