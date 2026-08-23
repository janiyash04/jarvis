"""Create or restore a secret-free, hash-verified JARVIS data backup."""

import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from release import BackupManager


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("create", "restore"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    manager = BackupManager()
    if args.action == "create":
        destination = manager.create(args.root, args.archive)
        print(f"Created verified backup: {destination}")
        print("Secrets excluded: .env, token.json, credentials.json")
    else:
        restored = manager.restore(args.archive, args.root, overwrite=args.overwrite)
        print(f"Restored {len(restored)} verified data files into {args.root.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
