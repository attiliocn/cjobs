"""Load, validate, and save cjobs TOML configuration files."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import tomli_w
from pydantic import ValidationError

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from .models import CjobsConfig

CONFIG_ENV_VAR = "CJOBS_CONFIG"


class ConfigError(RuntimeError):
    """Raised when configuration cannot be loaded or fails validation."""


def get_config_path(override: Path | None = None) -> Path:
    """Resolve the cjobs config file path (CLI override > $CJOBS_CONFIG > XDG default)."""
    if override is not None:
        return override.expanduser()
    env_path = os.environ.get(CONFIG_ENV_VAR)
    if env_path:
        return Path(env_path).expanduser()
    xdg_home = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_home).expanduser() if xdg_home else Path.home() / ".config"
    return base / "cjobs" / "config.toml"


def _strip_none(obj: Any) -> Any:
    """Recursively omit None values so TOML serialization stays valid and clean."""
    if isinstance(obj, dict):
        return {k: _strip_none(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_strip_none(item) for item in obj if item is not None]
    return obj


def _format_validation_error(exc: ValidationError) -> str:
    lines = ["Invalid cjobs configuration:"]
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ())) or "<root>"
        msg = err.get("msg", "invalid value")
        lines.append(f"  - {loc}: {msg}")
    return "\n".join(lines)


def load_config(path: Path | None = None) -> CjobsConfig:
    """Load and validate a cjobs TOML configuration file."""
    config_path = get_config_path(path)
    if not config_path.is_file():
        raise ConfigError(
            f"Configuration file not found: {config_path}\n"
            "Run 'cjobs init' to create and validate your configuration."
        )
    try:
        raw_bytes = config_path.read_bytes()
        raw_data = tomllib.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ConfigError(f"Failed to parse TOML in {config_path}: {exc}") from exc

    try:
        return CjobsConfig.model_validate(raw_data)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from exc


def save_config(config: CjobsConfig, path: Path | None = None) -> Path:
    """Validate and atomically write a cjobs TOML configuration file."""
    config_path = get_config_path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _strip_none(config.model_dump(mode="python"))
    serialized = tomli_w.dumps(payload)
    tmp_path = config_path.with_suffix(".toml.tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    tmp_path.replace(config_path)
    return config_path
