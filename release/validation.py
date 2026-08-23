"""Release-source and archive health validation."""

from dataclasses import dataclass
from pathlib import Path
import sys

from .manifest import FORBIDDEN_NAMES, REQUIRED_ASSETS, ReleaseManifestBuilder
from .package import ReleasePackage


@dataclass(frozen=True)
class ReleaseValidation:
    valid: bool
    checks: tuple[str, ...]
    errors: tuple[str, ...]


class ReleaseValidator:
    def validate_source(self, root: str | Path, version: str) -> ReleaseValidation:
        checks = []
        errors = []
        try:
            manifest = ReleaseManifestBuilder(root).build(version)
            checks.append(f"manifest:{len(manifest.files)} files")
            names = {item.path for item in manifest.files}
            leaked = sorted(name for name in names if Path(name).name in FORBIDDEN_NAMES)
            if leaked:
                errors.append(f"forbidden files: {leaked}")
            else:
                checks.append("secret/data exclusions")
            categories = {item.category for item in manifest.files}
            if "voice_model" not in categories:
                errors.append("voice model is not packaged")
            else:
                checks.append("voice model")
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
        if sys.version_info < (3, 10):
            errors.append("Python 3.10 or newer is required")
        else:
            checks.append("python version")
        return ReleaseValidation(not errors, tuple(checks), tuple(errors))

    def validate_package(self, path: str | Path) -> ReleaseValidation:
        try:
            manifest = ReleasePackage(path).inspect()
            return ReleaseValidation(True, (f"package:{manifest.version}", "hashes", "safe paths"), ())
        except Exception as exc:
            return ReleaseValidation(False, (), (f"{type(exc).__name__}: {exc}",))
