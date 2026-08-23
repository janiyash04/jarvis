"""Versioned, hash-addressed release and install records."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re


_SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:[-+][A-Za-z0-9.-]+)?$")


def parse_version(value: str) -> tuple[int, int, int]:
    match = _SEMVER.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Invalid release version: {value}")
    return tuple(int(match.group(index)) for index in range(1, 4))


@dataclass(frozen=True)
class ReleaseFile:
    path: str
    sha256: str
    size: int
    category: str

    def __post_init__(self) -> None:
        if not self.path or self.path.startswith(("/", "\\")) or ".." in self.path.replace("\\", "/").split("/"):
            raise ValueError(f"Unsafe release path: {self.path}")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("sha256 must be lowercase hexadecimal")
        if self.size < 0:
            raise ValueError("file size cannot be negative")


@dataclass(frozen=True)
class ReleaseManifest:
    product: str
    version: str
    minimum_upgrade_version: str
    files: tuple[ReleaseFile, ...]
    schema_version: int = 1
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        parse_version(self.version)
        parse_version(self.minimum_upgrade_version)
        if len({item.path.casefold() for item in self.files}) != len(self.files):
            raise ValueError("release contains duplicate case-insensitive paths")

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "product": self.product,
            "version": self.version,
            "minimum_upgrade_version": self.minimum_upgrade_version,
            "created_at": self.created_at.isoformat(),
            "files": [item.__dict__ for item in self.files],
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ReleaseManifest":
        if int(data.get("schema_version", 0)) != 1:
            raise ValueError("Unsupported release manifest schema")
        files = tuple(ReleaseFile(**item) for item in data.get("files", []))
        created = datetime.fromisoformat(str(data["created_at"]))
        return cls(
            str(data["product"]), str(data["version"]),
            str(data["minimum_upgrade_version"]), files, 1, created,
        )


@dataclass(frozen=True)
class InstallRecord:
    version: str
    files: tuple[str, ...]
    hashes: dict[str, str] = field(default_factory=dict)
    installed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    previous_version: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "files": list(self.files),
            "hashes": self.hashes,
            "installed_at": self.installed_at.isoformat(),
            "previous_version": self.previous_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "InstallRecord":
        return cls(
            version=str(data["version"]),
            files=tuple(str(item) for item in data["files"]),
            hashes={str(key): str(value) for key, value in dict(data.get("hashes", {})).items()},
            installed_at=datetime.fromisoformat(str(data["installed_at"])),
            previous_version=str(data["previous_version"]) if data.get("previous_version") else None,
        )
