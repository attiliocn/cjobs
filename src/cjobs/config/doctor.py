"""Environment and configuration diagnostics (`cjobs doctor`)."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .models import CjobsConfig
from .store import ConfigError, get_config_path, load_config


class CheckStatus(str, Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str


def _resolve_software_path(local_dir: Path, entry_path: str) -> Path:
    candidate = Path(entry_path).expanduser()
    if candidate.is_absolute():
        return candidate
    return local_dir / candidate


def run_doctor(
    *,
    config_path: Path | None = None,
    profile_name: str | None = None,
    check_remote: bool = False,
) -> list[CheckResult]:
    """Validate cjobs configuration and probe the login-node environment."""
    results: list[CheckResult] = []
    target = get_config_path(config_path)

    # 1. Configuration file & schema
    try:
        config: CjobsConfig = load_config(target)
        results.append(CheckResult("config", CheckStatus.OK, f"Valid config at {target}"))
    except ConfigError as exc:
        results.append(CheckResult("config", CheckStatus.FAIL, str(exc)))
        return results

    try:
        active_name, profile = config.get_profile(profile_name)
        results.append(
            CheckResult(
                "profile",
                CheckStatus.OK,
                f"Active profile '{active_name}' (scheduler={profile.scheduler}, "
                f"scratch={profile.scratch.topology}, direct_access={profile.scratch.direct_access})",
            )
        )
    except KeyError as exc:
        results.append(CheckResult("profile", CheckStatus.FAIL, str(exc)))
        return results

    # 2. Scheduler binaries
    sched_bin = "sbatch" if profile.scheduler == "slurm" else "qsub"
    found_sched = shutil.which(sched_bin)
    if found_sched:
        results.append(
            CheckResult("scheduler", CheckStatus.OK, f"Found {sched_bin} at {found_sched}")
        )
    else:
        results.append(
            CheckResult(
                "scheduler",
                CheckStatus.WARN,
                f"'{sched_bin}' not found in PATH (OK on local dev machine, required to submit on login node)",
            )
        )

    # 3. Container runtime
    if profile.containers.runtime == "none":
        results.append(
            CheckResult(
                "container-runtime",
                CheckStatus.OK,
                "Container runtime disabled (native binaries only)",
            )
        )
    else:
        rt_bin = profile.containers.runtime
        found_rt = shutil.which(rt_bin)
        if found_rt:
            results.append(
                CheckResult("container-runtime", CheckStatus.OK, f"Found {rt_bin} at {found_rt}")
            )
        elif profile.containers.module_load:
            mods = ", ".join(profile.containers.module_load)
            results.append(
                CheckResult(
                    "container-runtime",
                    CheckStatus.WARN,
                    f"'{rt_bin}' not in PATH on login node, will load module(s) at runtime: {mods}",
                )
            )
        else:
            results.append(
                CheckResult(
                    "container-runtime",
                    CheckStatus.WARN,
                    f"'{rt_bin}' not found in PATH on login node (ensure it is available on compute nodes or configure containers.module_load)",
                )
            )

    # 4. Core utilities required for job runtime/packaging
    for tool in ("bash", "tar", "gzip"):
        found = shutil.which(tool)
        if found:
            results.append(CheckResult(f"tool:{tool}", CheckStatus.OK, f"Found {found}"))
        else:
            results.append(
                CheckResult(f"tool:{tool}", CheckStatus.FAIL, f"Required tool '{tool}' not in PATH")
            )

    # 5. Persistent software directory in $HOME
    software_dir = Path(profile.software_store.local_dir).expanduser()
    if software_dir.is_dir() and os.access(software_dir, os.W_OK):
        results.append(
            CheckResult("software-dir", CheckStatus.OK, f"Writable directory: {software_dir}")
        )
    elif software_dir.exists():
        results.append(
            CheckResult(
                "software-dir", CheckStatus.FAIL, f"Not a writable directory: {software_dir}"
            )
        )
    else:
        results.append(
            CheckResult(
                "software-dir",
                CheckStatus.WARN,
                f"Directory does not exist yet: {software_dir} (will be created on 'cjobs init' or 'cjobs software sync')",
            )
        )

    # 6. Registered software artifacts
    for alias, entry in sorted(config.software.items()):
        artifact = _resolve_software_path(software_dir, entry.path)
        if artifact.is_file():
            results.append(
                CheckResult(
                    f"software:{alias}",
                    CheckStatus.OK,
                    f"{entry.software} ({entry.kind}) -> {artifact}",
                )
            )
        else:
            results.append(
                CheckResult(
                    f"software:{alias}",
                    CheckStatus.FAIL,
                    f"Missing artifact for '{alias}': {artifact}",
                )
            )

    # 7. Optional rclone remote
    remote = profile.software_store.rclone_remote
    if remote:
        rclone_bin = shutil.which("rclone")
        if not rclone_bin:
            results.append(
                CheckResult(
                    "rclone",
                    CheckStatus.FAIL,
                    f"rclone_remote='{remote}' configured, but 'rclone' is not installed in PATH",
                )
            )
        elif check_remote:
            proc = subprocess.run(
                [rclone_bin, "lsf", remote],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                results.append(CheckResult("rclone", CheckStatus.OK, f"Remote reachable: {remote}"))
            else:
                err = proc.stderr.strip() or f"exit code {proc.returncode}"
                results.append(
                    CheckResult("rclone", CheckStatus.FAIL, f"Remote '{remote}' failed: {err}")
                )
        else:
            results.append(
                CheckResult(
                    "rclone",
                    CheckStatus.OK,
                    f"Found rclone at {rclone_bin} (remote: {remote}; pass --check-remote to probe connectivity)",
                )
            )

    return results
