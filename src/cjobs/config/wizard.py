"""Interactive onboarding wizard (`cjobs init`) with login-node auto-detection."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.prompt import Confirm, FloatPrompt, Prompt

from .models import (
    CjobsConfig,
    ClusterProfile,
    ContainerConfig,
    ContainerRuntime,
    SchedulerType,
    ScratchConfig,
    SoftwareStoreConfig,
)
from .store import get_config_path, load_config, save_config


@dataclass(frozen=True)
class DetectedEnvironment:
    scheduler: SchedulerType | None
    container_runtime: ContainerRuntime | None
    rclone_available: bool
    partitions: list[str]


def detect_environment() -> DetectedEnvironment:
    """Probe the current login node for scheduler, container runtime, rclone, and partitions.

    Returns ``None`` for a scheduler or container runtime that was not found in
    PATH; never guesses a tool that is not installed.
    """
    if shutil.which("sbatch"):
        scheduler: SchedulerType | None = "slurm"
    elif shutil.which("qsub"):
        scheduler = "pbs-pro"
    else:
        scheduler = None

    if shutil.which("apptainer"):
        runtime: ContainerRuntime | None = "apptainer"
    elif shutil.which("singularity"):
        runtime = "singularity"
    else:
        runtime = None

    rclone_available = shutil.which("rclone") is not None
    partitions: list[str] = []
    if scheduler == "slurm" and shutil.which("sinfo"):
        try:
            proc = subprocess.run(
                ["sinfo", "-h", "-o", "%P"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                partitions = sorted(
                    {line.strip().rstrip("*") for line in proc.stdout.splitlines() if line.strip()}
                )
        except OSError:
            pass

    return DetectedEnvironment(
        scheduler=scheduler,
        container_runtime=runtime,
        rclone_available=rclone_available,
        partitions=partitions,
    )


def run_init_wizard(
    *,
    config_path: Path | None = None,
    profile_name: str = "default",
    non_interactive: bool = False,
    console: Console | None = None,
) -> tuple[Path, CjobsConfig]:
    """Create or update a cluster profile in config.toml."""
    out = console or Console()
    target_path = get_config_path(config_path)
    detected = detect_environment()

    existing: CjobsConfig | None = None
    if target_path.is_file():
        try:
            existing = load_config(target_path)
        except Exception:
            existing = None

    if non_interactive:
        if detected.scheduler is None:
            raise RuntimeError(
                "No scheduler detected on this host (neither 'sbatch' nor 'qsub' found in PATH). "
                "Run 'cjobs init' interactively to choose one."
            )
        profile = ClusterProfile(
            scheduler=detected.scheduler,
            scratch=ScratchConfig(),
            containers=ContainerConfig(runtime=detected.container_runtime or "none"),
            software_store=SoftwareStoreConfig(),
            default_partition=detected.partitions[0] if detected.partitions else None,
        )
    else:
        out.print("[bold]cjobs configuration wizard[/bold]")
        out.print(
            f"Detected login-node tools: scheduler=[cyan]{detected.scheduler or 'not found'}[/cyan], "
            f"container=[cyan]{detected.container_runtime or 'not found'}[/cyan], "
            f"rclone=[cyan]{'yes' if detected.rclone_available else 'no'}[/cyan]"
        )
        if detected.partitions:
            out.print(f"Detected Slurm partitions: [cyan]{', '.join(detected.partitions)}[/cyan]")

        profile_name = Prompt.ask("Cluster profile name", default=profile_name).strip() or "default"
        if detected.scheduler:
            scheduler = Prompt.ask(
                "Scheduler",
                choices=["slurm", "pbs-pro"],
                default=detected.scheduler,
            )
        else:
            scheduler = Prompt.ask("Scheduler", choices=["slurm", "pbs-pro"])
        scratch_base = Prompt.ask(
            "Per-user scratch base directory on compute nodes",
            default="/scratch/$USER",
        )
        scratch_topology = Prompt.ask(
            "Scratch topology",
            choices=["node-local", "shared"],
            default="node-local",
        )
        direct_access = Confirm.ask(
            "Is scratch directly accessible from the login node?",
            default=True,
        )
        if detected.container_runtime:
            container_runtime = Prompt.ask(
                "Container runtime on compute nodes",
                choices=["apptainer", "singularity", "none"],
                default=detected.container_runtime,
            )
        else:
            container_runtime = Prompt.ask(
                "Container runtime on compute nodes",
                choices=["apptainer", "singularity", "none"],
            )
        modules_raw = Prompt.ask(
            "Environment modules to load before running jobs (comma-separated, blank for none)",
            default="",
        )
        modules = [m.strip() for m in modules_raw.split(",") if m.strip()]

        software_dir = Prompt.ask(
            "Persistent software/container directory in $HOME (never /scratch)",
            default="~/cjobs-software",
        )
        rclone_remote = (
            Prompt.ask(
                "Optional rclone remote for containers/software (e.g. gdrive:containers, blank to skip)",
                default="",
            ).strip()
            or None
        )

        default_part_hint = detected.partitions[0] if detected.partitions else ""
        default_partition = (
            Prompt.ask(
                "Default partition/queue (optional, blank to specify at submit time)",
                default=default_part_hint,
            ).strip()
            or None
        )
        default_walltime = FloatPrompt.ask("Default walltime (hours)", default=168.0)

        multinode = False
        if scratch_topology == "shared":
            multinode = Confirm.ask("Allow multi-node jobs on this cluster?", default=False)

        profile = ClusterProfile(
            scheduler=scheduler,  # type: ignore[arg-type]
            scratch=ScratchConfig(
                base_dir=scratch_base,
                topology=scratch_topology,  # type: ignore[arg-type]
                direct_access=direct_access,
            ),
            containers=ContainerConfig(
                runtime=container_runtime,  # type: ignore[arg-type]
                module_load=modules,
            ),
            software_store=SoftwareStoreConfig(
                local_dir=software_dir,
                rclone_remote=rclone_remote,
            ),
            default_partition=default_partition,
            default_walltime_hours=default_walltime,
            multinode_supported=multinode,
        )

    if existing is not None:
        profiles = dict(existing.profiles)
        profiles[profile_name] = profile
        config = CjobsConfig(
            schema_version=existing.schema_version,
            active_profile=profile_name,
            profiles=profiles,
            software=dict(existing.software),
        )
    else:
        config = CjobsConfig(
            active_profile=profile_name,
            profiles={profile_name: profile},
        )

    saved_path = save_config(config, target_path)
    Path(profile.software_store.local_dir).expanduser().mkdir(parents=True, exist_ok=True)
    return saved_path, config
