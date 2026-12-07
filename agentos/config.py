"""Runtime configuration, read from environment variables with sane defaults."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Config:
    home: Path = field(default_factory=lambda: Path(os.environ.get("AGENTOS_HOME", Path.home() / ".agentos")))
    model: str = field(default_factory=lambda: os.environ.get("AGENTOS_MODEL", "gemini/gemini-2.5-flash"))
    max_concurrent: int = field(default_factory=lambda: _env_int("AGENTOS_MAX_CONCURRENT", 3))
    requests_per_minute: int = field(default_factory=lambda: _env_int("AGENTOS_RPM", 10))
    max_steps: int = field(default_factory=lambda: _env_int("AGENTOS_MAX_STEPS", 25))
    max_processes: int = field(default_factory=lambda: _env_int("AGENTOS_MAX_PROCESSES", 50))
    max_depth: int = field(default_factory=lambda: _env_int("AGENTOS_MAX_DEPTH", 3))
    shell_timeout: float = field(default_factory=lambda: _env_float("AGENTOS_SHELL_TIMEOUT", 60))
    tool_timeout: float = field(default_factory=lambda: _env_float("AGENTOS_TOOL_TIMEOUT", 300))
    approval_timeout: float = field(default_factory=lambda: _env_float("AGENTOS_APPROVAL_TIMEOUT", 3600))
    context_char_limit: int = field(default_factory=lambda: _env_int("AGENTOS_CONTEXT_CHARS", 120_000))
    tool_output_limit: int = field(default_factory=lambda: _env_int("AGENTOS_TOOL_OUTPUT_CHARS", 12_000))
    # Comma-separated tool names that never need approval, or "all".
    auto_approve: set[str] = field(
        default_factory=lambda: {t.strip() for t in os.environ.get("AGENTOS_AUTO_APPROVE", "").split(",") if t.strip()}
    )
    # Bearer token for the HTTP API. Empty = no auth (only safe on 127.0.0.1).
    api_token: str = field(default_factory=lambda: os.environ.get("AGENTOS_TOKEN", ""))
    # If set, run_shell runs inside this Docker image with no network.
    docker_image: str = field(default_factory=lambda: os.environ.get("AGENTOS_DOCKER_IMAGE", ""))
    # When the Docker sandbox is active, sandbox-safe tools (run_shell) skip approval.
    trust_docker: bool = field(default_factory=lambda: os.environ.get("AGENTOS_TRUST_DOCKER", "1") != "0")
    # How many times a reviewer can send an agent's changes back before giving up on merging.
    max_review_rounds: int = field(default_factory=lambda: _env_int("AGENTOS_REVIEW_ROUNDS", 3))

    @property
    def db_path(self) -> Path:
        return self.home / "agentos.db"

    @property
    def workspace(self) -> Path:
        return self.home / "workspace"

    @property
    def sandboxes(self) -> Path:
        return self.home / "sandboxes"

    def ensure_dirs(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.workspace.mkdir(parents=True, exist_ok=True)
