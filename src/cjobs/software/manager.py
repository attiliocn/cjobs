"""Login-node multi-source software/container manager, rclone sync, and module avail."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cjobs.config.models import (
    CjobsConfig,
    ClusterProfile,
    InvokeMode,
    SoftwareEntry,
    SoftwareKind,
    SoftwareSource,
    SoftwareSourceKind,
)
from cjobs.config.store import save_config

from .metadata import ContainerMetadata, load_metadata


class SoftwareError(RuntimeError):
    """Raised when a software artifact or source cannot be resolved or synced."""


@dataclass(frozen=True)
class ArtifactListing:
    source_name: str
    source_kind: SoftwareSourceKind
    path: Path
    kind: SoftwareKind
    readonly: bool = False
    metadata: ContainerMetadata | None = None
    metadata_error: str | None = None
    invoke_mode: InvokeMode = "run"

    @property
    def display_id(self) -> str:
        if self.metadata is not None:
            return self.metadata.id
        return self.path.name


@dataclass(frozen=True)
class ResolvedArtifact:
    alias: str | None
    software: str
    kind: SoftwareKind
    path: Path
    source_name: str | None = None
    invoke_mode: InvokeMode = "run"
    metadata: ContainerMetadata | None = None
    metadata_error: str | None = None


def get_software_dirs(profile: ClusterProfile) -> list[tuple[SoftwareSource, Path]]:
    """Return all configured software sources with their expanded persistent directories."""
    return [(src, Path(src.path).expanduser()) for src in profile.software_store.resolved_sources()]


def list_source_artifacts(profile: ClusterProfile) -> list[ArtifactListing]:
    """Scan all configured software sources in priority order for .sif containers and executables."""
    listings: list[ArtifactListing] = []
    for src, src_dir in get_software_dirs(profile):
        if not src_dir.is_dir():
            continue
        try:
            items = sorted(src_dir.iterdir(), key=lambda p: p.name.lower())
        except PermissionError:
            continue
        for item in items:
            if not item.is_file():
                continue
            if item.suffix == ".sif":
                meta, meta_err = load_metadata(item)
                mode: InvokeMode = meta.invoke_mode if meta is not None else "run"
                listings.append(
                    ArtifactListing(
                        source_name=src.name,
                        source_kind=src.kind,
                        path=item,
                        kind="container",
                        readonly=src.readonly,
                        metadata=meta,
                        metadata_error=meta_err,
                        invoke_mode=mode,
                    )
                )
            elif os.access(item, os.X_OK):
                meta, meta_err = load_metadata(item)
                listings.append(
                    ArtifactListing(
                        source_name=src.name,
                        source_kind=src.kind,
                        path=item,
                        kind="binary",
                        readonly=src.readonly,
                        metadata=meta,
                        metadata_error=meta_err,
                        invoke_mode="exec",
                    )
                )
    return listings


def list_local_artifacts(profile: ClusterProfile) -> list[Path]:
    """Return flat list of artifact Paths across all configured sources (backward-compatible helper)."""
    return [entry.path for entry in list_source_artifacts(profile)]


def _find_in_sources(profile: ClusterProfile, rel_path: Path) -> tuple[Path, str | None]:
    sources = get_software_dirs(profile)
    for src, src_dir in sources:
        candidate = src_dir / rel_path
        if candidate.is_file():
            return candidate, src.name
    # Not found: return first source path for clear error reporting
    if sources:
        return sources[0][1] / rel_path, sources[0][0].name
    return rel_path, None


def _find_by_metadata_id(profile: ClusterProfile, target_id: str) -> ArtifactListing | None:
    """Resolve a short metadata `id` across sources in priority order; newest build_date wins within a source."""
    sources = profile.software_store.resolved_sources()
    source_rank = {src.name: idx for idx, src in enumerate(sources)}

    matches = [
        item
        for item in list_source_artifacts(profile)
        if item.metadata is not None and item.metadata.id == target_id
    ]
    if not matches:
        return None

    # Lowest source_rank wins first; within the same source, newest build_date (then filename) wins
    matches.sort(
        key=lambda item: (
            -source_rank.get(item.source_name, 999),
            item.metadata.build_date if item.metadata else "",
            item.path.name,
        ),
        reverse=True,
    )
    return matches[0]


def resolve_artifact(
    config: CjobsConfig,
    profile: ClusterProfile,
    target: str,
    *,
    expected_software: str | None = None,
    require_exists: bool = True,
) -> ResolvedArtifact:
    """Resolve an alias, metadata ID, filename across configured sources, or explicit persistent path."""
    source_name: str | None = None
    explicit_invoke_mode: InvokeMode | None = None
    meta: ContainerMetadata | None = None
    meta_err: str | None = None

    if target in config.software:
        entry = config.software[target]
        if expected_software and entry.software != expected_software:
            raise SoftwareError(
                f"Software alias '{target}' is registered for '{entry.software}', "
                f"not '{expected_software}'."
            )
        candidate = Path(entry.path).expanduser()
        if candidate.is_absolute():
            resolved = candidate
        else:
            resolved, source_name = _find_in_sources(profile, candidate)
        kind = entry.kind
        software_name = entry.software
        alias: str | None = target
        explicit_invoke_mode = entry.invoke_mode
        if resolved.is_file():
            meta, meta_err = load_metadata(resolved)
    else:
        raw_path = Path(target).expanduser()
        if raw_path.is_absolute() or raw_path.parent != Path("."):
            resolved = raw_path.resolve()
            kind = "container" if resolved.suffix == ".sif" else "binary"
            if resolved.is_file():
                meta, meta_err = load_metadata(resolved)
        else:
            id_match = _find_by_metadata_id(profile, target)
            if id_match is not None:
                resolved = id_match.path
                source_name = id_match.source_name
                kind = id_match.kind
                meta = id_match.metadata
                meta_err = id_match.metadata_error
            else:
                resolved, source_name = _find_in_sources(profile, raw_path)
                kind = "container" if resolved.suffix == ".sif" else "binary"
                if resolved.is_file():
                    meta, meta_err = load_metadata(resolved)
        software_name = expected_software or "orca"
        alias = None

    resolved_str = str(resolved)
    if resolved_str == "/scratch" or resolved_str.startswith("/scratch/"):
        raise SoftwareError(
            f"Software artifact must live in $HOME or persistent storage, never in /scratch: {resolved}"
        )

    if require_exists and not resolved.is_file():
        checked = ", ".join(str(d) for _, d in get_software_dirs(profile))
        raise SoftwareError(
            f"Software artifact not found: {resolved}\n"
            f"Searched sources: {checked}\n"
            "Verify the path or run 'cjobs software sync' / 'cjobs software list'."
        )

    if explicit_invoke_mode is not None:
        invoke_mode = explicit_invoke_mode
    elif kind == "binary":
        invoke_mode = "exec"
    elif meta is not None:
        invoke_mode = meta.invoke_mode
    else:
        invoke_mode = "run"

    return ResolvedArtifact(
        alias=alias,
        software=software_name,
        kind=kind,
        path=resolved,
        source_name=source_name,
        invoke_mode=invoke_mode,
        metadata=meta,
        metadata_error=meta_err,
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


def remove_software(
    config: CjobsConfig,
    *,
    alias: str,
    config_path: Path | None = None,
) -> tuple[Path, bool]:
    """Remove a registered software alias from config.toml (idempotent)."""
    if alias not in config.software:
        return save_config(config, config_path), False
    remaining = {k: v for k, v in config.software.items() if k != alias}
    updated = config.model_copy(update={"software": remaining})
    saved = save_config(updated, config_path)
    return saved, True


def remove_software_source(
    config: CjobsConfig,
    *,
    profile_name: str | None = None,
    name: str,
    config_path: Path | None = None,
) -> tuple[Path, bool]:
    """Remove a named software source from a cluster profile (idempotent)."""
    target_profile_name, prof = config.get_profile(profile_name)
    existing_sources = list(prof.software_store.resolved_sources())
    updated_sources = [s for s in existing_sources if s.name != name]
    if len(updated_sources) == len(existing_sources):
        return save_config(config, config_path), False

    new_store = prof.software_store.model_copy(update={"sources": updated_sources})
    new_prof = prof.model_copy(update={"software_store": new_store})
    new_cfg = config.model_copy(
        update={"profiles": {**config.profiles, target_profile_name: new_prof}}
    )
    saved = save_config(new_cfg, config_path)
    return saved, True


def add_software_source(
    config: CjobsConfig,
    *,
    profile_name: str | None = None,
    name: str,
    path: str,
    remote: str | None = None,
    readonly: bool = False,
    config_path: Path | None = None,
) -> tuple[Path, SoftwareSource]:
    """Add or update a named software source on a cluster profile."""
    target_profile_name, prof = config.get_profile(profile_name)
    kind: SoftwareSourceKind = "rclone" if remote else "local"
    new_source = SoftwareSource(
        name=name,
        kind=kind,
        path=path,
        remote=remote,
        readonly=readonly,
    )
    existing_sources = list(prof.software_store.resolved_sources())
    updated_sources = [s for s in existing_sources if s.name != name]
    updated_sources.append(new_source)

    new_store = prof.software_store.model_copy(update={"sources": updated_sources})
    new_prof = prof.model_copy(update={"software_store": new_store})
    new_cfg = config.model_copy(
        update={"profiles": {**config.profiles, target_profile_name: new_prof}}
    )
    saved = save_config(new_cfg, config_path)
    return saved, new_source


def sync_from_remote(
    profile: ClusterProfile,
    *,
    source_name: str | None = None,
    dry_run: bool = False,
) -> list[tuple[SoftwareSource, subprocess.CompletedProcess[str]]]:
    """Sync all configured rclone sources (or a single named source) into persistent $HOME storage."""
    rclone_sources = [
        s for s in profile.software_store.resolved_sources() if s.kind == "rclone" and s.remote
    ]
    if source_name is not None:
        rclone_sources = [s for s in rclone_sources if s.name == source_name]
        if not rclone_sources:
            raise SoftwareError(
                f"No rclone software source named '{source_name}' found in the active profile."
            )

    if not rclone_sources:
        raise SoftwareError(
            "No rclone software sources configured in the active cluster profile.\n"
            "Add one with 'cjobs sources add gdrive ~/cjobs-software/gdrive --remote gdrive:containers'."
        )

    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        raise SoftwareError("'rclone' is not installed or not in PATH on this login node.")

    results: list[tuple[SoftwareSource, subprocess.CompletedProcess[str]]] = []
    for src in rclone_sources:
        assert src.remote is not None
        local_dir = Path(src.path).expanduser()
        local_dir.mkdir(parents=True, exist_ok=True)
        cmd = [rclone_bin, "copy", "--progress", src.remote, str(local_dir)]
        if dry_run:
            cmd.append("--dry-run")
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise SoftwareError(f"rclone sync failed for source '{src.name}' ({src.remote}): {err}")
        results.append((src, proc))

    return results


def parse_module_avail_output(raw_output: str, *, filter_text: str | None = None) -> list[str]:
    """Parse terse `module -t avail` output (Lmod or Tcl Environment Modules) into module names."""
    modules: list[str] = []
    needle = filter_text.lower().strip() if filter_text else None

    for raw_line in raw_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Skip section headers (e.g. '/opt/modulefiles:' or '--- /usr/share/modules ---')
        if line.endswith(":") or line.startswith("-") or line.startswith("Where:"):
            continue
        # Skip Lmod legend lines like 'D: Default Module'
        if ":" in line and " " in line:
            continue
        # Skip bare category directories ending in '/' (Lmod terse output emits 'orca/' before 'orca/6.1.1')
        if line.endswith("/"):
            continue
        if needle and needle not in line.lower():
            continue
        if line not in modules:
            modules.append(line)

    modules.sort(key=str.lower)
    return modules


def list_available_modules(
    *, filter_text: str | None = None, timeout: int = 10
) -> tuple[bool, list[str]]:
    """Query `module -t avail` via a login shell. Returns (modules_supported, module_names)."""
    # Note: both Lmod and Tcl Modules write `module avail` output to stderr.
    shell_cmd = "if type module >/dev/null 2>&1; then module -t avail; else exit 127; fi"
    try:
        proc = subprocess.run(
            ["bash", "-lc", shell_cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, []

    if proc.returncode == 127:
        return False, []

    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    return True, parse_module_avail_output(combined, filter_text=filter_text)
