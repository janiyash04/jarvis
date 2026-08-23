"""Headless configuration wizard with atomic, secret-safe writes."""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class ConfigurationResult:
    configured: bool
    path: str
    settings_written: tuple[str, ...]


class ConfigurationWizard:
    ALLOWED_SETTINGS = {
        "GEMINI_STRONG_MODEL", "GEMINI_RPM_LIMIT", "GEMINI_TPM_LIMIT",
        "GEMINI_RPD_LIMIT", "ASSIGNMENTS_FOLDER",
    }

    @staticmethod
    def validate_api_key(api_key: str) -> str:
        value = api_key.strip()
        if not value or value == "paste_your_key_here" or len(value) < 16:
            raise ValueError("A non-placeholder Gemini API key is required")
        if any(character.isspace() for character in value) or "\n" in value or "\r" in value:
            raise ValueError("API key cannot contain whitespace")
        return value

    def configure(
        self,
        install_root: str | Path,
        api_key: str,
        *,
        settings: dict[str, str] | None = None,
        overwrite: bool = False,
    ) -> ConfigurationResult:
        root = Path(install_root).resolve()
        if not root.is_dir():
            raise FileNotFoundError("Installation directory does not exist")
        destination = root / ".env"
        if destination.exists() and not overwrite:
            raise FileExistsError("Configuration already exists; explicit overwrite is required")
        values = {"GEMINI_API_KEY": self.validate_api_key(api_key)}
        for key, raw in (settings or {}).items():
            if key not in self.ALLOWED_SETTINGS:
                raise KeyError(f"Unsupported configuration setting: {key}")
            value = str(raw).strip()
            if "\n" in value or "\r" in value:
                raise ValueError(f"Invalid newline in {key}")
            values[key] = value
        encoded = "\n".join(f"{key}={value}" for key, value in values.items()) + "\n"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(encoded, encoding="utf-8")
        os.replace(temporary, destination)
        return ConfigurationResult(True, destination.name, tuple(values))
