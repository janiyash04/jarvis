"""Workspace jail for file access and a time/output-limited command runner."""
from __future__ import annotations

import asyncio
import os
import shutil
import signal
import sys
from pathlib import Path
from typing import Any


class Workspace:
    """All agent file access goes through here and cannot escape `root`."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise PermissionError(f"path '{rel}' is outside the workspace")
        return p

    def read(self, rel: str, max_chars: int = 50_000) -> str:
        p = self.resolve(rel)
        if not p.is_file():
            raise FileNotFoundError(rel)
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > max_chars:
            return text[:max_chars] + f"\n...[truncated, {len(text) - max_chars} more chars]"
        return text

    def write(self, rel: str, content: str, append: bool = False) -> int:
        p = self.resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a" if append else "w", encoding="utf-8") as f:
            f.write(content)
        return len(content)

    def list(self, rel: str = ".", max_entries: int = 500) -> list[str]:
        base = self.resolve(rel)
        if not base.exists():
            raise FileNotFoundError(rel)
        out: list[str] = []
        for p in sorted(base.rglob("*")):
            if any(part.startswith(".") for part in p.relative_to(self.root).parts):
                continue
            out.append(str(p.relative_to(self.root)) + ("/" if p.is_dir() else ""))
            if len(out) >= max_entries:
                out.append("...[more entries truncated]")
                break
        return out


def _clean_env(cwd: Path) -> dict[str, str]:
    keep = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "HOME")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["AGENTOS_WORKSPACE"] = str(cwd)
    return env  # API keys and tokens are deliberately NOT passed through


async def run_command(
    command: str,
    cwd: Path,
    timeout: float = 60,
    max_output: int = 12_000,
    docker_image: str = "",
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run a shell command in the workspace, killing the whole process tree on timeout."""
    if docker_image:
        if not shutil.which("docker"):
            # Never silently fall back to the host: the command may have been auto-approved for Docker only.
            return {"exit_code": None, "stdout": "", "timed_out": False,
                    "stderr": "error: AGENTOS_DOCKER_IMAGE is set but Docker is not installed or not running"}
        argv = [
            "docker", "run", "--rm", "--network", "none", "--memory", "1g", "--cpus", "1",
            "-v", f"{cwd}:/work", "-w", "/work", docker_image, "sh", "-c", command,
        ]
        create = asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    else:
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x00000200  # CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        create = asyncio.create_subprocess_shell(
            command,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env if env is not None else _clean_env(cwd),
            **kwargs,
        )
    proc = await create
    timed_out = False
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        _kill_tree(proc)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=5)
        except asyncio.TimeoutError:
            out, err = b"", b""

    def clip(b: bytes) -> str:
        s = b.decode("utf-8", errors="replace")
        return s if len(s) <= max_output else s[:max_output] + f"\n...[truncated {len(s) - max_output} chars]"

    return {
        "exit_code": proc.returncode,
        "stdout": clip(out or b""),
        "stderr": clip(err or b""),
        "timed_out": timed_out,
    }


def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    try:
        if sys.platform == "win32":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass
