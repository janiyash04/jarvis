"""Loads and selects focused prompt policy layers."""

from pathlib import Path
import re
import threading


class PromptComposer:
    ALWAYS = (
        "identity.md",
        "conversation.md",
        "security_policy.md",
        "tool_policy.md",
        "voice_style.md",
        "response_format.md",
    )

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._cache: dict[str, str] = {}
        self._lock = threading.RLock()

    def _load(self, name: str) -> str:
        with self._lock:
            if name not in self._cache:
                self._cache[name] = (self._directory / name).read_text(
                    encoding="utf-8"
                ).strip()
            return self._cache[name]

    def select(self, request: str = "") -> tuple[str, ...]:
        lowered = request.lower()
        selected = list(self.ALWAYS)
        if re.search(
            r"\b(open|close|show|hide|run|write|send|delete|move|click|type|control)\b",
            lowered,
        ):
            selected.append("planner.md")
        if re.search(r"\b(remember|recall|forget|project|preference|procedure)\b", lowered):
            selected.append("memory_policy.md")
        if re.search(r"\b(screen|screenshot|camera|see|look|vision|image)\b", lowered):
            selected.append("vision_policy.md")
        return tuple(dict.fromkeys(selected))

    def compose(self, request: str = "") -> str:
        layers = self.select(request)
        return "\n\n".join(
            f"## {name.removesuffix('.md')}\n{self._load(name)}"
            for name in layers
        )
