"""Explicitly enable or disable the owned Windows Startup launcher."""

import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from release import StartupManager


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-root", type=Path, default=ROOT)
    parser.add_argument("--disable", action="store_true")
    args = parser.parse_args()
    manager = StartupManager()
    status = manager.disable() if args.disable else manager.enable(args.install_root)
    print(f"Start with Windows: {'enabled' if status.enabled else 'disabled'} ({status.launcher})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
