"""Build a hash-verified, secret-free JARVIS Windows release ZIP."""

import argparse
from hashlib import sha256
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from release import ReleasePackageBuilder, ReleaseValidator


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--version", default=(ROOT / "VERSION").read_text(encoding="utf-8").strip())
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    validation = ReleaseValidator().validate_source(args.source, args.version)
    if not validation.valid:
        print("Release validation failed:", *validation.errors, sep="\n- ")
        return 1
    destination = args.output or args.source / "dist" / f"JARVIS-{args.version}-windows.zip"
    path, manifest = ReleasePackageBuilder(args.source).build(destination, args.version)
    print(f"Built {path} with {len(manifest.files)} hash-verified files.")
    print(f"SHA-256: {file_sha256(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
