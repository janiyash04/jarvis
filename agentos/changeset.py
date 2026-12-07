"""Private workspaces: copy the shared workspace, track what an agent changed, merge back safely.

Works like a tiny git branch per agent:
  create_sandbox()  -> copy shared files + remember their hashes (the "base")
  compute_changes() -> what the agent added / modified / deleted vs the base
  merge()           -> apply each change only if the shared file still matches the base;
                       otherwise it's a conflict (someone else changed it meanwhile) and is skipped.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

IGNORE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"}


def _iter_files(root: Path):
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if any(part in IGNORE_DIRS for part in rel.parts):
            continue
        if p.is_file() and not p.is_symlink():
            yield rel.as_posix(), p


def _hash(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(root: Path) -> dict[str, str]:
    return {rel: _hash(p) for rel, p in _iter_files(root)} if root.exists() else {}


@dataclass
class Changes:
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.added or self.modified or self.deleted)

    def summary(self) -> str:
        parts = []
        for label, items in (("added", self.added), ("modified", self.modified), ("deleted", self.deleted)):
            if items:
                parts.append(f"{label}: {', '.join(items)}")
        return "; ".join(parts) or "no changes"


def create_sandbox(shared: Path, sandbox: Path, base_file: Path) -> None:
    if sandbox.exists():
        return  # already created (e.g. resuming after a restart)
    sandbox.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(shared, sandbox, ignore=shutil.ignore_patterns(*IGNORE_DIRS), symlinks=False)
    base_file.write_text(json.dumps(snapshot(sandbox)), encoding="utf-8")


def load_base(base_file: Path) -> dict[str, str]:
    return json.loads(base_file.read_text(encoding="utf-8")) if base_file.exists() else {}


def compute_changes(base: dict[str, str], sandbox: Path) -> Changes:
    now = snapshot(sandbox)
    return Changes(
        added=sorted(set(now) - set(base)),
        modified=sorted(k for k in now.keys() & base.keys() if now[k] != base[k]),
        deleted=sorted(set(base) - set(now)),
    )


def _read_lines(p: Path) -> list[str] | None:
    if not p.exists():
        return []
    data = p.read_bytes()
    if b"\0" in data[:8192]:
        return None  # binary
    return data.decode("utf-8", errors="replace").splitlines(keepends=True)


def unified_diff(shared: Path, sandbox: Path, changes: Changes, limit: int = 30_000) -> str:
    out: list[str] = []
    for rel in changes.added + changes.modified + changes.deleted:
        old = _read_lines(shared / rel) if rel not in changes.added else []
        new = _read_lines(sandbox / rel) if rel not in changes.deleted else []
        if old is None or new is None:
            out.append(f"--- {rel}\n(binary file {'deleted' if rel in changes.deleted else 'changed'})\n")
            continue
        out.extend(difflib.unified_diff(old, new, fromfile=f"a/{rel}", tofile=f"b/{rel}"))
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
    text = "".join(out)
    if len(text) > limit:
        text = text[:limit] + f"\n...[diff truncated, {len(text) - limit} more chars]\n"
    return text


def merge(shared: Path, sandbox: Path, base: dict[str, str], changes: Changes) -> tuple[list[str], list[str]]:
    """Apply changes to the shared workspace. Returns (applied, conflicts)."""
    applied: list[str] = []
    conflicts: list[str] = []
    for rel in changes.added + changes.modified + changes.deleted:
        target = shared / rel
        current = _hash(target) if target.is_file() else None
        expected = base.get(rel)  # None for files the agent added
        if current != expected:
            conflicts.append(rel)
            continue
        if rel in changes.deleted:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sandbox / rel, target)
        applied.append(rel)
    return applied, conflicts
