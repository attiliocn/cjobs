"""Sidecar metadata (.meta.toml) schema and loader for container artifacts."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from cjobs.config.models import InvokeMode


class ToolMetadata(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    version: str = ""
    notes: str = ""

    def format_short(self) -> str:
        return f"{self.name} {self.version}".strip()


class ContainerMetadata(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: int = Field(default=1, ge=1)
    id: str = Field(description="Short CLI identifier (e.g. 'orca611', 'g16', 'crest3').")
    invoke_mode: InvokeMode = Field(
        default="exec",
        description="Container invocation mode: 'exec' (recommended) or 'run' (legacy).",
    )
    build_date: str = Field(default="", description="ISO build date YYYY-MM-DD.")
    base_image: str = Field(default="")
    mpi: str = Field(default="")
    sha256: str = Field(default="")
    notes: str = Field(default="")
    tools: list[ToolMetadata] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _non_empty_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("metadata id must not be empty")
        return stripped

    def summary_tools(self) -> str:
        if not self.tools:
            return "-"
        return ", ".join(t.format_short() for t in self.tools)

    def has_tool(self, software_name: str) -> bool:
        target = software_name.lower().strip()
        return any(t.name.lower().strip() == target for t in self.tools)

    def tool_versions(self, software_name: str) -> list[str]:
        """Return declared version strings for `software_name` from `[[tools]]`."""
        target = software_name.lower().strip()
        return [
            t.version.strip()
            for t in self.tools
            if t.name.lower().strip() == target and t.version.strip()
        ]


def sidecar_path_for(artifact_path: Path) -> Path:
    """Return the expected sidecar metadata path (`<stem>.meta.toml`) for an artifact."""
    return artifact_path.with_suffix(".meta.toml")


def load_metadata(artifact_path: Path) -> tuple[ContainerMetadata | None, str | None]:
    """Load and validate `<stem>.meta.toml` if present. Returns (metadata, error_message)."""
    meta_path = sidecar_path_for(artifact_path)
    if not meta_path.is_file():
        return None, None

    try:
        raw = tomllib.loads(meta_path.read_text(encoding="utf-8"))
        return ContainerMetadata.model_validate(raw), None
    except (OSError, ValueError, ValidationError) as exc:
        return None, f"Invalid metadata in {meta_path.name}: {exc}"
