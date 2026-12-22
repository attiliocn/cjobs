"""Phase 1: Instant login-node cluster inspection (no queue submission)."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
from pathlib import Path

from .models import (
    SHARED_FS_TYPES,
    FilesystemInfo,
    LoginNodeInfo,
    PartitionInfo,
)

_PROBED_TOOLS = (
    "sbatch",
    "squeue",
    "sinfo",
    "scontrol",
    "srun",
    "qsub",
    "qstat",
    "pbsnodes",
    "apptainer",
    "singularity",
    "rclone",
    "mpirun",
    "tar",
    "gzip",
    "zstd",
)


def _run_cmd(args: list[str], *, timeout: int = 5) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, "", ""


def parse_slurm_sinfo(stdout: str) -> list[PartitionInfo]:
    """Parse `sinfo -h -o '%P|%D|%c|%m|%d|%l|%G'` output into PartitionInfo records."""
    partitions: list[PartitionInfo] = []
    seen: set[str] = set()
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 7:
            continue
        raw_name = parts[0]
        is_default = raw_name.endswith("*")
        name = raw_name.rstrip("*")
        if not name or name in seen:
            continue
        seen.add(name)
        partitions.append(
            PartitionInfo(
                name=name,
                is_default=is_default,
                nodes=parts[1],
                cpus_per_node=parts[2],
                mem_mb=parts[3],
                tmp_disk_mb=parts[4],
                max_time=parts[5],
                gres=parts[6],
            )
        )
    return partitions


_SCONTROL_CONFIG_KEYS = frozenset(
    {
        "TaskPlugin",
        "ProctrackType",
        "SelectType",
        "SelectTypeParameters",
        "DefMemPerCPU",
        "MaxMemPerCPU",
        "DefMemPerNode",
        "MaxMemPerNode",
        "MpiDefault",
        "SchedulerType",
    }
)


def parse_slurm_scontrol_config(stdout: str) -> dict[str, str]:
    """Extract relevant scheduling/policy keys from `scontrol show config` output."""
    result: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key in _SCONTROL_CONFIG_KEYS:
            result[key] = val.strip()
    return result


def parse_slurm_partition_idle_cpus(stdout: str) -> int:
    """Sum usable idle CPUs from `sinfo -h -p <part> -o '%T|%C'` output.

    `%C` reports `allocated/idle/other/total`. Offline states (`down*`, `drain*`,
    `inval*`) are ignored so unreachable nodes are not counted as available.
    """
    idle_total = 0
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or "|" not in line:
            continue
        state, counts = line.split("|", 1)
        state_l = state.strip().lower()
        if any(tok in state_l for tok in ("down", "drain", "inval", "fail")):
            continue
        parts = counts.strip().split("/")
        if len(parts) != 4:
            continue
        try:
            idle_total += int(parts[1])
        except ValueError:
            continue
    return idle_total


def get_slurm_partition_idle_cpus(partition: str) -> int | None:
    """Query Slurm for idle CPUs in `partition`; return None if unavailable."""
    if not shutil.which("sinfo"):
        return None
    rc, out, _ = _run_cmd(["sinfo", "-h", "-p", partition, "-o", "%T|%C"])
    if rc != 0:
        return None
    return parse_slurm_partition_idle_cpus(out)


def parse_pbs_queues(stdout: str) -> list[PartitionInfo]:
    """Parse `qstat -Qf` output into basic PartitionInfo records."""
    partitions: list[PartitionInfo] = []
    current_name: str | None = None
    max_time = ""

    def _flush() -> None:
        if current_name:
            partitions.append(PartitionInfo(name=current_name, max_time=max_time))

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if line.startswith("Queue:"):
            _flush()
            current_name = line.split(":", 1)[1].strip()
            max_time = ""
        elif "resources_max.walltime" in line and "=" in line:
            max_time = line.split("=", 1)[1].strip()
    _flush()
    return partitions


def inspect_filesystem(target: str) -> FilesystemInfo:
    """Inspect a candidate path using `df -PT` and writability checks."""
    expanded = os.path.expandvars(os.path.expanduser(target))
    path = Path(expanded)
    exists = path.exists()
    writable = bool(exists and os.access(path, os.W_OK))
    if not exists:
        return FilesystemInfo(target=target, exists=False, writable=False)

    rc, stdout, _ = _run_cmd(["df", "-PT", str(path)])
    if rc != 0:
        return FilesystemInfo(target=target, exists=True, writable=writable)

    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    if len(lines) < 2:
        return FilesystemInfo(target=target, exists=True, writable=writable)

    cols = lines[-1].split()
    if len(cols) < 7:
        return FilesystemInfo(target=target, exists=True, writable=writable)

    fs_type = cols[1].lower()
    try:
        size_kb = int(cols[2])
        avail_kb = int(cols[4])
    except ValueError:
        size_kb = None
        avail_kb = None
    mount_point = cols[6]
    is_shared = fs_type in SHARED_FS_TYPES

    return FilesystemInfo(
        target=target,
        mount_point=mount_point,
        fs_type=fs_type,
        size_kb=size_kb,
        avail_kb=avail_kb,
        exists=True,
        writable=writable,
        is_shared_fs=is_shared,
    )


def _detect_os_release() -> str:
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        for line in os_release.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    return platform.platform()


def probe_login_node(*, scratch_candidates: list[str] | None = None) -> LoginNodeInfo:
    """Collect scheduler, partition, filesystem, and tool information from the login node."""
    tools = {name: shutil.which(name) for name in _PROBED_TOOLS}

    scheduler = "unknown"
    scheduler_version = ""
    scheduler_config: dict[str, str] = {}
    partitions: list[PartitionInfo] = []

    if tools.get("sbatch"):
        scheduler = "slurm"
        rc, out, _ = _run_cmd(["sinfo", "--version"])
        if rc == 0:
            scheduler_version = out
        rc, out, _ = _run_cmd(["sinfo", "-h", "-o", "%P|%D|%c|%m|%d|%l|%G"])
        if rc == 0:
            partitions = parse_slurm_sinfo(out)
        if tools.get("scontrol"):
            rc, out, _ = _run_cmd(["scontrol", "show", "config"])
            if rc == 0:
                scheduler_config = parse_slurm_scontrol_config(out)
    elif tools.get("qsub"):
        scheduler = "pbs-pro"
        rc, out, _ = _run_cmd(["qstat", "--version"])
        if rc == 0:
            scheduler_version = out
        rc, out, _ = _run_cmd(["qstat", "-Qf"])
        if rc == 0:
            partitions = parse_pbs_queues(out)

    targets = [
        "$HOME",
        "/scratch/$USER",
        "/scratch",
        "/work",
        "/tmp",
    ]
    if scratch_candidates:
        for cand in scratch_candidates:
            if cand not in targets:
                targets.insert(1, cand)

    filesystems = [inspect_filesystem(t) for t in targets]

    has_modules = bool(
        os.environ.get("MODULESHOME") or os.environ.get("LMOD_CMD") or shutil.which("modulecmd")
    )

    rclone_remotes: list[str] = []
    if tools.get("rclone"):
        rc, out, _ = _run_cmd(["rclone", "listremotes"])
        if rc == 0:
            rclone_remotes = [line.strip() for line in out.splitlines() if line.strip()]

    return LoginNodeInfo(
        hostname=socket.gethostname(),
        user=os.environ.get("USER", ""),
        os_release=_detect_os_release(),
        architecture=platform.machine(),
        scheduler=scheduler,  # type: ignore[arg-type]
        scheduler_version=scheduler_version,
        partitions=partitions,
        filesystems=filesystems,
        tools=tools,
        rclone_remotes=rclone_remotes,
        has_environment_modules=has_modules,
        scheduler_config=scheduler_config,
    )
