"""Login-node software and container registry + optional rclone sync."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cjobs.config.models import CjobsConfig, ClusterProfile, SoftwareEntry, SoftwareKind
from cjobs.config.store import save_config


class SoftwareError(RuntimeError):
    """Raised when a software artifact cannot be resolved or synced."""


@dataclass(frozen=True)
class ResolvedArtifact:
    alias: str | None
    software: str
    kind: SoftwareKind
    path: Path


def get_software_dir(profile: ClusterProfile) -> Path:
    return Path(profile.software_store.local_dir).expanduser()


def list_local_artifacts(profile: ClusterProfile) -> list[Path]:
    """List container (.sif) and executable files stored in the persistent software directory."""
    software_dir = get_software_dir(profile)
    if not software_dir.is_dir():
        return []
    artifacts: list[Path] = []
    for item in sorted(software_dir.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file():
            continue
        if item.suffix == ".sif" or os.access(item, os.X_OK):
            artifacts.append(item)
    return artifacts


def resolve_artifact(
    config: CjobsConfig,
    profile: ClusterProfile,
    target: str,
    *,
    expected_software: str | None = None,
    require_exists: bool = True,
) -> ResolvedArtifact:
    """Resolve an alias, local filename, or explicit persistent path to a software artifact."""
    software_dir = get_software_dir(profile)

    if target in config.software:
        entry = config.software[target]
        if expected_software and entry.software != expected_software:
            raise SoftwareError(
                f"Software alias '{target}' is registered for '{entry.software}', "
                f"not '{expected_software}'."
            )
        candidate = Path(entry.path).expanduser()
        resolved = candidate if candidate.is_absolute() else software_dir / candidate
        kind = entry.kind
        software_name = entry.software
        alias: str | None = target
    else:
        raw_path = Path(target).expanduser()
        if raw_path.is_absolute() or raw_path.parent != Path("."):
            resolved = raw_path.resolve()
        else:
            resolved = software_dir / raw_path
        kind = "container" if resolved.suffix == ".sif" else "binary"
        software_name = expected_software or "orca"
        alias = None

    resolved_str = str(resolved)
    if resolved_str == "/scratch" or resolved_str.startswith("/scratch/"):
        raise SoftwareError(
            f"Software artifact must live in $HOME or persistent storage, never in /scratch: {resolved}"
        )

    if require_exists and not resolved.is_file():
        raise SoftwareError(
            f"Software artifact not found: {resolved}\n"
            "Verify the path or run 'cjobs software sync' / 'cjobs software list'."
        )

    return ResolvedArtifact(
        alias=alias,
        software=software_name,
        kind=kind,
        path=resolved,
    )


def register_software(
    config: CjobsConfig,
    *,
    alias: str,
    software: str,
    path: str,
    kind: SoftwareKind | None = None,
    description: str = "",
    config_path: Path | None = None,
) -> tuple[Path, SoftwareEntry]:
    """Register or update a software/container alias in config.toml."""
    inferred_kind: SoftwareKind = kind or ("container" if path.endswith(".sif") else "binary")
    entry = SoftwareEntry(
        software=software,  # type: ignore[arg-type]
        kind=inferred_kind,
        path=path,
        description=description,
    )
    updated = config.model_copy(
        update={"software": {**config.software, alias: entry}},
    )
    saved = save_config(updated, config_path)
    return saved, entry


def sync_from_remote(
    profile: ClusterProfile,
    *,
    dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Sync containers/binaries from the configured rclone remote into persistent $HOME storage."""
    remote = profile.software_store.rclone_remote
    if not remote:
        raise SoftwareError(
            "No rclone_remote configured in the active cluster profile.\n"
            "Set software_store.rclone_remote in config.toml or run 'cjobs init'."
        )

    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        raise SoftwareError("'rclone' is not installed or not in PATH on this login node.")

    local_dir = get_software_dir(profile)
    local_dir.mkdir(parents=True, exist_ok=True)

    cmd = [rclone_bin, "copy", "--progress", remote, str(local_dir)]
    if dry_run:
        cmd.append("--dry-run")

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise SoftwareError(f"rclone sync failed: {err}")
    return proc
