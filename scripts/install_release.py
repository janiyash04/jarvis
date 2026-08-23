"""Explicit local install, upgrade, rollback, or uninstall entry point."""

import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from release import ReleaseInstaller, ReleasePackage


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "rollback", "uninstall"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--purge-user-data", action="store_true")
    args = parser.parse_args()
    installer = ReleaseInstaller()
    if args.action == "install":
        if args.package is None:
            parser.error("--package is required for install")
        manifest = ReleasePackage(args.package).inspect()
        print(f"Verified package: JARVIS {manifest.version}")
        print(f"Permission changes: none; files will be written only under {args.root.resolve()}")
        result = installer.install(args.package, args.root)
    elif args.action == "rollback":
        result = installer.rollback(args.root)
    else:
        result = installer.uninstall(args.root, purge_user_data=args.purge_user_data)
    print(f"{result.action}: JARVIS {result.version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
