"""Deterministic, hash-verified ZIP release construction and inspection."""

from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import zipfile

from .manifest import ReleaseManifestBuilder
from .models import ReleaseManifest


MANIFEST_NAME = "release-manifest.json"


def _safe_member(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name


class ReleasePackageBuilder:
    def __init__(self, source_root: str | Path):
        self.source_root = Path(source_root).resolve()

    def build(self, destination: str | Path, version: str) -> tuple[Path, ReleaseManifest]:
        manifest = ReleaseManifestBuilder(self.source_root).build(version)
        destination = Path(destination).resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for item in manifest.files:
                info = zipfile.ZipInfo(item.path, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                archive.writestr(info, (self.source_root / item.path).read_bytes())
            info = zipfile.ZipInfo(MANIFEST_NAME, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, json.dumps(manifest.as_dict(), indent=2, sort_keys=True).encode("utf-8"))
        temporary.replace(destination)
        return destination, manifest


class ReleasePackage:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()

    def inspect(self) -> ReleaseManifest:
        with zipfile.ZipFile(self.path, "r") as archive:
            names = archive.namelist()
            if len(names) != len(set(name.casefold() for name in names)):
                raise ValueError("Package contains duplicate paths")
            if not all(_safe_member(name) for name in names):
                raise ValueError("Package contains an unsafe path")
            if MANIFEST_NAME not in names:
                raise ValueError("Package manifest is missing")
            manifest = ReleaseManifest.from_dict(json.loads(archive.read(MANIFEST_NAME)))
            expected = {item.path for item in manifest.files}
            actual = set(names) - {MANIFEST_NAME}
            if actual != expected:
                raise ValueError("Package contents do not match the manifest")
            for item in manifest.files:
                payload = archive.read(item.path)
                if len(payload) != item.size or sha256(payload).hexdigest() != item.sha256:
                    raise ValueError(f"Package hash mismatch: {item.path}")
            return manifest

    def read(self, relative: str) -> bytes:
        if not _safe_member(relative):
            raise ValueError("Unsafe package member")
        with zipfile.ZipFile(self.path, "r") as archive:
            return archive.read(relative)
