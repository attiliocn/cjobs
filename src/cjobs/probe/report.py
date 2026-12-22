"""Infer ClusterProfile and format human-readable Markdown + TOML probe reports."""

from __future__ import annotations

import re

import tomli_w

from cjobs.config.models import (
    CjobsConfig,
    ClusterProfile,
    ContainerConfig,
    ContainerRuntime,
    SchedulerType,
    ScratchConfig,
    ScratchTopology,
    SoftwareStoreConfig,
)
from cjobs.config.store import _strip_none

from .models import SHARED_FS_TYPES, ClusterProbeReport, ComputeProbeInfo, LoginNodeInfo

_SAFE_PROFILE_RE = re.compile(r"[^A-Za-z0-9_-]+")


def sanitize_profile_name(hostname: str) -> str:
    """Turn a cluster hostname into a clean default profile slug."""
    short = hostname.split(".", 1)[0].strip().lower()
    cleaned = _SAFE_PROFILE_RE.sub("-", short).strip("-")
    return cleaned or "default"


def _fmt_gb(kb: int | None) -> str:
    if kb is None:
        return "-"
    return f"{kb / (1024 * 1024):.1f} GB"


def build_probe_report(
    login: LoginNodeInfo,
    compute: ComputeProbeInfo | None = None,
    *,
    compute_partitions: list[ComputeProbeInfo] | None = None,
    scratch_base: str = "/scratch/$USER",
) -> ClusterProbeReport:
    """Combine login-node and optional compute-node probes into a complete ClusterProbeReport."""
    notes: list[str] = []

    all_compute: list[ComputeProbeInfo] = []
    if compute_partitions:
        all_compute = list(compute_partitions)
    elif compute is not None:
        all_compute = [compute]

    primary_compute: ComputeProbeInfo | None = compute
    if primary_compute is None and all_compute:
        default_part_names = {p.name for p in login.partitions if p.is_default}
        primary_compute = next(
            (c for c in all_compute if c.partition in default_part_names),
            all_compute[0],
        )
    compute = primary_compute

    scheduler: SchedulerType = "pbs-pro" if login.scheduler == "pbs-pro" else "slurm"
    if login.scheduler == "unknown":
        notes.append(
            "No Slurm/PBS binaries found on this host; defaulting inferred scheduler to 'slurm'."
        )

    if compute is not None:
        container_runtime: ContainerRuntime = compute.container_runtime
    elif login.tools.get("singularity"):
        container_runtime = "singularity"
    elif login.tools.get("apptainer"):
        container_runtime = "apptainer"
    else:
        container_runtime = "none"
        notes.append(
            "Neither singularity nor apptainer was found in PATH; set containers.module_load if provided via modules."
        )

    login_scratch = next(
        (
            fs
            for fs in login.filesystems
            if fs.target in (scratch_base, "/scratch/$USER", "/scratch") and fs.exists
        ),
        None,
    )
    direct_access = bool(login_scratch and login_scratch.writable)

    topology: ScratchTopology = "node-local"
    if compute is not None:
        if compute.sentinel_visible_from_login is True:
            topology = "shared"
            direct_access = True
            notes.append(
                "Compute sentinel was visible from login node -> confirmed shared scratch with direct access."
            )
        elif compute.scratch_fs_type in SHARED_FS_TYPES:
            topology = "shared"
            notes.append(
                f"Compute scratch uses network filesystem '{compute.scratch_fs_type}' -> inferred shared scratch."
            )
        elif compute.sentinel_visible_from_login is False:
            topology = "node-local"
            notes.append(
                "Compute sentinel was NOT visible from login node -> confirmed node-local scratch."
            )
    elif login_scratch is not None:
        if login_scratch.is_shared_fs:
            topology = "shared"
            notes.append(
                f"Login-node scratch uses '{login_scratch.fs_type}'; run 'cjobs probe start --compute' to verify from a compute node."
            )
        else:
            topology = "node-local"
            notes.append(
                "Inferred node-local scratch from login node; run 'cjobs probe start --compute' to verify on compute nodes."
            )
    else:
        direct_access = False
        notes.append(
            f"Scratch path '{scratch_base}' not visible on login node (direct_access=false); "
            "run 'cjobs probe start --compute' to inspect compute-node scratch."
        )

    scfg = login.scheduler_config
    task_plugin = scfg.get("TaskPlugin", "")
    proctrack = scfg.get("ProctrackType", "")
    if "cgroup" in task_plugin.lower() or "affinity" in task_plugin.lower() or "cgroup" in proctrack.lower():
        notes.append(
            f"Slurm CPU binding/cgroups detected (TaskPlugin={task_plugin or 'n/a'}, "
            f"ProctrackType={proctrack or 'n/a'}); OpenMP jobs (Gaussian/xTB/CREST) may benefit from "
            "--ntasks=1 --cpus-per-task=N."
        )
    if scfg.get("DefMemPerCPU") or scfg.get("MaxMemPerCPU"):
        notes.append(
            f"Slurm reports per-CPU memory policy (DefMemPerCPU={scfg.get('DefMemPerCPU', 'n/a')}, "
            f"MaxMemPerCPU={scfg.get('MaxMemPerCPU', 'n/a')}); verify --mem vs --mem-per-cpu if a job is rejected."
        )

    for c_res in all_compute:
        part_label = f"partition '{c_res.partition}'" if c_res.partition else "compute node"
        if (
            c_res.whoami_ok is False
            or c_res.getent_passwd_ok is False
            or c_res.getent_group_ok is False
        ):
            notes.append(
                f"NSS/SSSD identity lookup failed on {part_label} ({c_res.hostname}) "
                f"(uid={c_res.uid or '?'}, whoami_ok={c_res.whoami_ok}, "
                f"getent_passwd_ok={c_res.getent_passwd_ok}, getent_group_ok={c_res.getent_group_ok}); "
                "Singularity/Apptainer will fail with 'unknown userid'. Escalate to cluster admins."
            )
        if c_res.container_error:
            notes.append(
                f"Container runtime '{c_res.container_runtime}' failed '--version' on {part_label} ({c_res.hostname}): "
                f"{c_res.container_error}"
            )
        if c_res.gpu_error:
            notes.append(
                f"nvidia-smi failed on {part_label} ({c_res.hostname}): {c_res.gpu_error}"
            )
        if c_res.home_writable is False:
            notes.append(f"HOME was not writable on {part_label} ({c_res.hostname}).")
        if c_res.submit_dir_writable is False:
            notes.append(
                f"Submit directory ($SLURM_SUBMIT_DIR/$PBS_O_WORKDIR) was not writable on {part_label} ({c_res.hostname})."
            )

    return ClusterProbeReport(
        login=login,
        compute=compute,
        compute_partitions=all_compute,
        inferred_scheduler=scheduler,
        inferred_scratch_base=scratch_base,
        inferred_scratch_topology=topology,
        inferred_direct_access=direct_access,
        inferred_container_runtime=container_runtime,
        notes=notes,
    )


def infer_cluster_profile(
    report: ClusterProbeReport,
    *,
    default_partition: str | None = None,
) -> ClusterProfile:
    """Convert a ClusterProbeReport into a validated ClusterProfile ready for config.toml."""
    part = default_partition
    if part is None and report.login.partitions:
        default_parts = [p.name for p in report.login.partitions if p.is_default]
        part = default_parts[0] if default_parts else report.login.partitions[0].name

    return ClusterProfile(
        scheduler=report.inferred_scheduler,
        scratch=ScratchConfig(
            base_dir=report.inferred_scratch_base,
            topology=report.inferred_scratch_topology,
            direct_access=report.inferred_direct_access,
        ),
        containers=ContainerConfig(runtime=report.inferred_container_runtime),
        software_store=SoftwareStoreConfig(),
        default_partition=part,
        multinode_supported=False,
    )


def render_suggested_toml(
    report: ClusterProbeReport,
    *,
    profile_name: str | None = None,
    default_partition: str | None = None,
) -> str:
    """Render a ready-to-use config.toml snippet for ~/.config/cjobs/config.toml."""
    prof_name = profile_name or sanitize_profile_name(report.login.hostname)
    profile = infer_cluster_profile(report, default_partition=default_partition)
    cfg = CjobsConfig(active_profile=prof_name, profiles={prof_name: profile})
    payload = _strip_none(cfg.model_dump(mode="python"))
    return tomli_w.dumps(payload).strip()


def render_markdown_report(
    report: ClusterProbeReport,
    *,
    profile_name: str | None = None,
    default_partition: str | None = None,
) -> str:
    """Render a ClusterProbeReport as a complete diagnostic logfile and config guide."""
    prof_name = profile_name or sanitize_profile_name(report.login.hostname)
    toml_snippet = render_suggested_toml(
        report,
        profile_name=prof_name,
        default_partition=default_partition,
    )

    lines: list[str] = [
        f"# cjobs Cluster Probe Log (`{report.login.hostname}`)",
        "",
        f"- **Probed at:** `{report.probed_at}`",
        f"- **User:** `{report.login.user or 'unknown'}`",
        f"- **OS / Arch:** {report.login.os_release or 'unknown'} (`{report.login.architecture or 'unknown'}`)",
        f"- **Scheduler:** `{report.login.scheduler}` ({report.login.scheduler_version or 'n/a'})",
        f"- **Environment Modules:** `{'yes' if report.login.has_environment_modules else 'no'}`",
        "",
        "## Suggested `~/.config/cjobs/config.toml`",
        "",
        "Apply automatically with:",
        "",
        "```bash",
        f"cjobs probe start --save-profile {prof_name}",
        "```",
        "",
        "Or copy/adjust this TOML snippet directly into `~/.config/cjobs/config.toml`:",
        "",
        "```toml",
        toml_snippet,
        "```",
        "",
    ]

    if report.compute is None:
        part_hint = ""
        if report.login.partitions:
            default_parts = [p.name for p in report.login.partitions if p.is_default]
            chosen = default_parts[0] if default_parts else report.login.partitions[0].name
            part_hint = f" --partition {chosen}"
        lines.extend(
            [
                "> **Tip:** Run a compute-node probe to confirm scratch topology (`shared` vs `node-local`), "
                "container runtime on compute nodes, and outbound internet access:",
                ">",
                f"> `cjobs probe start --compute{part_hint} --save-profile {prof_name}`",
                "",
            ]
        )

    if report.login.partitions:
        lines.extend(
            [
                "## Partitions / Queues",
                "",
                "| Name | Default | Nodes | CPUs/Node | Mem (MB) | TmpDisk (MB) | MaxTime | GRES |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )
        for p in report.login.partitions:
            lines.append(
                f"| `{p.name}` | {'yes' if p.is_default else 'no'} | {p.nodes} | {p.cpus_per_node} | "
                f"{p.mem_mb} | {p.tmp_disk_mb} | {p.max_time} | {p.gres} |"
            )
        lines.append("")

    if report.login.filesystems:
        lines.extend(
            [
                "## Login-Node Filesystems",
                "",
                "| Target | Exists | Writable | Type | Size | Avail | Mount | Shared FS |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )
        for fs in report.login.filesystems:
            shared = "n/a" if fs.is_shared_fs is None else ("yes" if fs.is_shared_fs else "no")
            lines.append(
                f"| `{fs.target}` | {'yes' if fs.exists else 'no'} | {'yes' if fs.writable else 'no'} | "
                f"`{fs.fs_type or '-'}` | {_fmt_gb(fs.size_kb)} | {_fmt_gb(fs.avail_kb)} | "
                f"`{fs.mount_point or '-'}` | {shared} |"
            )
        lines.append("")

    if report.login.tools:
        lines.extend(
            [
                "## Login-Node Tools",
                "",
                "| Tool | Status | Path |",
                "|---|---|---|",
            ]
        )
        for tool_name, tool_path in sorted(report.login.tools.items()):
            status = "found" if tool_path else "missing"
            lines.append(f"| `{tool_name}` | {status} | `{tool_path or '-'}` |")
        lines.append("")

    if report.login.rclone_remotes:
        lines.extend(["## Configured `rclone` Remotes", ""])
        for remote in report.login.rclone_remotes:
            lines.append(f"- `{remote}`")
        lines.append("")

    if report.login.scheduler_config:
        lines.extend(
            [
                "## Scheduler Policy (`scontrol show config`)",
                "",
                "| Key | Value |",
                "|---|---|",
            ]
        )
        for key, val in sorted(report.login.scheduler_config.items()):
            lines.append(f"| `{key}` | `{val}` |")
        lines.append("")

    compute_list = report.compute_partitions or ([report.compute] if report.compute else [])
    if compute_list:
        lines.extend(["## Compute-Node Probe", ""])
        for c in compute_list:
            if len(compute_list) > 1 or c.partition:
                lines.extend([f"### Partition `{c.partition or 'default'}`", ""])
            lines.extend(
                [
                    f"- **Hostname:** `{c.hostname}`",
                    f"- **CPUs:** `{c.cpus}` | **RAM:** `{c.mem_total_mb} MB` | **`/dev/shm`:** `{c.shm_size_mb} MB`",
                    f"- **Scratch:** `{c.scratch_path}` (`{c.scratch_fs_type or 'unknown'}`, writable=`{c.scratch_writable}`)",
                    f"- **Writable checks:** `$HOME`=`{c.home_writable}` | submit_dir=`{c.submit_dir_writable}`",
                    f"- **Identity (NSS/SSSD):** uid=`{c.uid or '?'}` gid=`{c.gid or '?'}` "
                    f"USER=`{c.env_user or 'unset'}` HOME=`{c.env_home or 'unset'}` "
                    f"whoami_ok=`{c.whoami_ok}` getent_passwd_ok=`{c.getent_passwd_ok}` getent_group_ok=`{c.getent_group_ok}`",
                    f"- **Sentinel visible from login node:** `{c.sentinel_visible_from_login}`",
                    f"- **Container runtime:** `{c.container_runtime}` ({c.container_version or 'n/a'})",
                    f"- **Outbound internet:** `{c.outbound_internet}`",
                    f"- **`$TMPDIR`:** `{c.tmpdir or 'unset'}` | **`ulimit -s`:** `{c.ulimit_stack}`",
                ]
            )
            if c.gpus:
                lines.append(f"- **GPUs (`nvidia-smi`):** `{c.gpus}`")
            if c.gpu_error:
                lines.append(f"- **GPU check error:** `{c.gpu_error}`")
            if c.container_error:
                lines.append(f"- **Container runtime error:** `{c.container_error}`")
            lines.append("")

    if report.notes:
        lines.extend(["## Diagnostic Notes", ""])
        for note in report.notes:
            lines.append(f"- {note}")
        lines.append("")

    return "\n".join(lines)
