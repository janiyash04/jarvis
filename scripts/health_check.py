"""Run release validation and the read-only JARVIS subsystem self-check."""

import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from diagnostics.runtime import get_diagnostic_service
from release import ReleaseValidator


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--package", type=Path)
    args = parser.parse_args()
    version = (args.source / "VERSION").read_text(encoding="utf-8").strip()
    validator = ReleaseValidator()
    release = validator.validate_package(args.package) if args.package else validator.validate_source(args.source, version)
    print("Release:", "healthy" if release.valid else "invalid")
    for item in release.checks:
        print(f"- {item}")
    for item in release.errors:
        print(f"- ERROR: {item}")
    service = get_diagnostic_service()
    print(service.explain(service.run_all()))
    return 0 if release.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
