"""python -m trader run | scan | analyze NVDA | test-alert | summary | sheets-connect | sheets-sync"""
from __future__ import annotations

import json
import logging
import sys

from .alerts import Notifier
from .engine import TraderEngine
from .config import get_settings


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cmd = argv[0] if argv else "run"
    if cmd == "test-alert":
        ok = Notifier(get_settings()).send("✅ Trader is connected. Alerts will arrive here.")
        return 0 if ok else 1
    from . import sheets
    from .journal import Journal

    if cmd in ("sheets-connect", "sheets-sync"):  # only the journal is needed, not Alpaca
        journal = Journal(get_settings().db_path)
        if cmd == "sheets-connect":
            print("Opening Google sign-in (only files JARVIS creates)...")
            print(f"Trade sheet ready: {sheets.connect(journal)}")
        else:
            sheets.sync(journal)
            print(f"Synced: {sheets.sheet_url()}")
        return 0
    eng = TraderEngine(on_journal_change=sheets.safe_sync)
    if cmd == "run":
        eng.run_forever()
    elif cmd == "scan":
        print(json.dumps(eng.movers(), indent=2))
    elif cmd == "analyze" and len(argv) > 1:
        a, move, tech = eng.analyze(argv[1])
        print(json.dumps({"analysis": a.to_dict(), "move": move, "technicals": tech}, indent=2))
    elif cmd == "summary":
        print(eng.daily_summary())
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
