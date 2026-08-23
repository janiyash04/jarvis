"""Transactional fresh install, upgrade, uninstall, and rollback engine."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4
import zipfile

from .models import InstallRecord, ReleaseManifest, parse_version
from .package import MANIFEST_NAME, ReleasePackage


RECORD_PATH = Path(".release/install-record.json")
ROLLBACK_DIRECTORY = Path(".release/rollbacks")
PERSISTENT_PATHS = (
    ".env", "token.json", "credentials.json", "jarvis_memory.db", "jarvis_tasks.db",
    "jarvis_automation.db", "jarvis_ui_settings.json", "storage", "backups",
    "diagnostic_exports",
)
CRASH_STATE_PATH = Path(".release/crash-state.json")


@dataclass(frozen=True)
class InstallResult:
    action: str
    version: str
    previous_version: str | None = None
    rollback_available: bool = False
    preserved_paths: tuple[str, ...] = ()


class ReleaseInstaller:
    @staticmethod
    def _inside(root: Path, relative: str | Path) -> Path:
        destination = (root / relative).resolve()
        if root != destination and root not in destination.parents:
            raise ValueError(f"Path escaped install root: {relative}")
        return destination

    @staticmethod
    def _load_record(root: Path) -> InstallRecord:
        path = root / RECORD_PATH
        if not path.is_file():
            raise FileNotFoundError("Installation record is missing; refusing to modify an unknown folder")
        return InstallRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))

    @staticmethod
    def _write_record(root: Path, record: InstallRecord) -> None:
        path = root / RECORD_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record.as_dict(), indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, path)

    def _stage_package(self, package: ReleasePackage, parent: Path) -> tuple[Path, ReleaseManifest]:
        manifest = package.inspect()
        stage = Path(tempfile.mkdtemp(prefix=".jarvis-stage-", dir=parent)).resolve()
        try:
            for item in manifest.files:
                destination = self._inside(stage, item.path)
                destination.parent.mkdir(parents=True, exist_ok=True)
                payload = package.read(item.path)
                if len(payload) != item.size or sha256(payload).hexdigest() != item.sha256:
                    raise ValueError(f"Package changed during extraction: {item.path}")
                destination.write_bytes(payload)
            return stage, manifest
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise

    def _create_rollback(self, root: Path, record: InstallRecord, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".tmp")
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative in record.files:
                path = self._inside(root, relative)
                if path.is_file():
                    archive.write(path, relative)
            record_path = root / RECORD_PATH
            archive.write(record_path, RECORD_PATH.as_posix())
        os.replace(temporary, destination)

    def _copy_unowned(self, source: Path, destination: Path, owned: set[str]) -> tuple[str, ...]:
        preserved = []
        for path in sorted(source.rglob("*"), key=lambda item: len(item.parts)):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(source).as_posix()
            if relative in owned or relative == RECORD_PATH.as_posix():
                continue
            target = self._inside(destination, relative)
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            preserved.append(relative)
        return tuple(preserved)

    def install(self, package_path: str | Path, install_root: str | Path) -> InstallResult:
        package = ReleasePackage(package_path)
        root = Path(install_root).resolve()
        root.parent.mkdir(parents=True, exist_ok=True)
        stage, manifest = self._stage_package(package, root.parent)
        if not root.exists():
            record = InstallRecord(
                manifest.version,
                tuple(item.path for item in manifest.files),
                {item.path: item.sha256 for item in manifest.files},
            )
            self._write_record(stage, record)
            os.replace(stage, root)
            return InstallResult("fresh_install", manifest.version)
        external_rollback: Path | None = None
        try:
            current = self._load_record(root)
            if parse_version(manifest.version) <= parse_version(current.version):
                raise ValueError("Upgrade version must be newer than the installed version")
            if parse_version(current.version) < parse_version(manifest.minimum_upgrade_version):
                raise ValueError("Installed version is older than this package's supported upgrade path")
            rollback_name = f"rollback-{current.version}-{uuid4().hex[:8]}.zip"
            external_rollback = root.parent / f".{root.name}-{rollback_name}"
            self._create_rollback(root, current, external_rollback)
            preserved = self._copy_unowned(root, stage, set(current.files))
            rollback_target = stage / ROLLBACK_DIRECTORY / rollback_name
            rollback_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(external_rollback, rollback_target)
            new_record = InstallRecord(
                manifest.version, tuple(item.path for item in manifest.files),
                {item.path: item.sha256 for item in manifest.files},
                previous_version=current.version,
            )
            self._write_record(stage, new_record)
            old_root = root.parent / f".{root.name}-old-{uuid4().hex[:8]}"
            os.replace(root, old_root)
            try:
                os.replace(stage, root)
            except Exception:
                os.replace(old_root, root)
                raise
            shutil.rmtree(old_root)
            external_rollback.unlink(missing_ok=True)
            return InstallResult("upgrade", manifest.version, current.version, True, preserved)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            if external_rollback is not None:
                external_rollback.unlink(missing_ok=True)
            raise

    def rollback(self, install_root: str | Path) -> InstallResult:
        root = Path(install_root).resolve()
        current = self._load_record(root)
        archives = sorted((root / ROLLBACK_DIRECTORY).glob("rollback-*.zip"), key=lambda path: path.stat().st_mtime_ns)
        if not archives:
            raise FileNotFoundError("No rollback package is available")
        selected = archives[-1]
        stage = Path(tempfile.mkdtemp(prefix=".jarvis-rollback-", dir=root.parent)).resolve()
        try:
            with zipfile.ZipFile(selected, "r") as archive:
                for name in archive.namelist():
                    destination = self._inside(stage, name)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(archive.read(name))
            restored = self._load_record(stage)
            if not restored.hashes:
                raise ValueError("Rollback record has no file hashes")
            for relative, expected in restored.hashes.items():
                path = self._inside(stage, relative)
                if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
                    raise ValueError(f"Rollback integrity check failed: {relative}")
            self._copy_unowned(root, stage, set(current.files))
            old_root = root.parent / f".{root.name}-failed-{uuid4().hex[:8]}"
            os.replace(root, old_root)
            try:
                os.replace(stage, root)
            except Exception:
                os.replace(old_root, root)
                raise
            shutil.rmtree(old_root)
            return InstallResult("rollback", restored.version, current.version, bool(tuple((root / ROLLBACK_DIRECTORY).glob("rollback-*.zip"))))
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise

    def uninstall(self, install_root: str | Path, *, purge_user_data: bool = False) -> InstallResult:
        root = Path(install_root).resolve()
        record = self._load_record(root)
        for relative in record.files:
            path = self._inside(root, relative)
            if path.is_file() or path.is_symlink():
                path.unlink()
        record_path = root / RECORD_PATH
        record_path.unlink(missing_ok=True)
        for rollback_archive in (root / ROLLBACK_DIRECTORY).glob("rollback-*.zip"):
            if rollback_archive.is_file() and not rollback_archive.is_symlink():
                rollback_archive.unlink()
        (root / CRASH_STATE_PATH).unlink(missing_ok=True)
        if purge_user_data:
            for relative in PERSISTENT_PATHS:
                path = self._inside(root, relative)
                if path.is_dir():
                    shutil.rmtree(path)
                elif path.exists():
                    path.unlink()
        for directory in sorted((item for item in root.rglob("*") if item.is_dir()), key=lambda item: len(item.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        try:
            root.rmdir()
        except OSError:
            pass
        return InstallResult("uninstall", record.version)
