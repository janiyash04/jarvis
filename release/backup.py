"""Secret-excluding user-data backup and hash-verified restore."""

from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import sqlite3
import tempfile
import zipfile


BACKUP_PATHS = (
    "jarvis_memory.db", "jarvis_tasks.db", "jarvis_automation.db",
    "jarvis_ui_settings.json", "storage",
)
EXCLUDED_SECRETS = {".env", "token.json", "credentials.json"}
BACKUP_MANIFEST = "backup-manifest.json"


class BackupManager:
    @staticmethod
    def _database_bytes(path: Path) -> bytes:
        with tempfile.TemporaryDirectory() as temporary:
            snapshot = Path(temporary) / path.name
            source = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
            target = sqlite3.connect(snapshot)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            return snapshot.read_bytes()

    def create(self, source_root: str | Path, destination: str | Path) -> Path:
        root = Path(source_root).resolve()
        destination = Path(destination).resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        files: dict[str, bytes] = {}
        for configured in BACKUP_PATHS:
            path = root / configured
            candidates = (path,) if path.is_file() else tuple(item for item in path.rglob("*") if item.is_file() and not item.is_symlink()) if path.is_dir() else ()
            for candidate in candidates:
                relative = candidate.relative_to(root).as_posix()
                if candidate.name in EXCLUDED_SECRETS or "__pycache__" in candidate.parts:
                    continue
                files[relative] = self._database_bytes(candidate) if candidate.suffix == ".db" else candidate.read_bytes()
        manifest = {
            "schema_version": 1,
            "files": {
                name: {"sha256": sha256(payload).hexdigest(), "size": len(payload)}
                for name, payload in sorted(files.items())
            },
            "excluded": sorted(EXCLUDED_SECRETS),
        }
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, payload in sorted(files.items()):
                archive.writestr(name, payload)
            archive.writestr(BACKUP_MANIFEST, json.dumps(manifest, indent=2, sort_keys=True))
        temporary.replace(destination)
        return destination

    def restore(self, backup_path: str | Path, destination_root: str | Path, *, overwrite: bool = False) -> tuple[str, ...]:
        root = Path(destination_root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        restored = []
        with zipfile.ZipFile(backup_path, "r") as archive:
            manifest = json.loads(archive.read(BACKUP_MANIFEST))
            if int(manifest.get("schema_version", 0)) != 1:
                raise ValueError("Unsupported backup schema")
            for name, metadata in manifest["files"].items():
                pure = PurePosixPath(name)
                if pure.is_absolute() or ".." in pure.parts or Path(name).name in EXCLUDED_SECRETS:
                    raise ValueError(f"Unsafe backup member: {name}")
                payload = archive.read(name)
                if len(payload) != int(metadata["size"]) or sha256(payload).hexdigest() != metadata["sha256"]:
                    raise ValueError(f"Backup hash mismatch: {name}")
                destination = (root / name).resolve()
                if root not in destination.parents:
                    raise ValueError("Backup path escaped destination")
                if destination.exists() and not overwrite:
                    raise FileExistsError(f"Restore target already exists: {name}")
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(payload)
                temporary.replace(destination)
                restored.append(name)
        return tuple(restored)
