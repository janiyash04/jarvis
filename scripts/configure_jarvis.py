"""Interactive first-run configuration without echoing the API key."""

import argparse
from getpass import getpass
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from release import ConfigurationWizard


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-root", type=Path, default=ROOT)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    key = getpass("Gemini API key (hidden): ")
    result = ConfigurationWizard().configure(args.install_root, key, overwrite=args.overwrite)
    print(f"Configured {result.path}; secret value was not printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
