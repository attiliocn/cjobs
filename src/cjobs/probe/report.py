"""Infer ClusterProfile and format human-readable Markdown probe reports."""

from __future__ import annotations

from cjobs.config.models import (
    ClusterProfile,
    ContainerConfig,
    ContainerRuntime,
    SchedulerType,
    ScratchConfig,
    ScratchTopology,
    SoftwareStoreConfig,
)

from .models import SHARED_FS_TYPES, ClusterProbeReport, ComputeProbeInfo, LoginNodeInfo


def build_probe_report(
    login: LoginNodeInfo,
    compute: ComputeProbeInfo | None = None,
    *,
    scratch_base: str = "/scratch/$USER",
) -> ClusterProbeReport:
    """Combine login-node and optional compute-node probes into a complete ClusterProbeReport."""
    notes: list[str] = []

    scheduler: SchedulerType = "pbs-pro" if login.scheduler == "pbs-pro" else "slurm"
    if login.scheduler == "unknown":
        notes.append(
            "No Slurm/PBS binaries found on this host; defaulting inferred scheduler to 'slurm'."
        )

    # Container runtime inference: compute node takes precedence over login node
    if compute is not None:
        container_runtime: ContainerRuntime = compute.container_runtime
    elif login.tools.get("apptainer"):
        container_runtime = "apptainer"
    elif login.tools.get("singularity"):
        container_runtime = "singularity"
    else:
        container_runtime = "none"
        notes.append(
            "Neither apptainer nor singularity was found in PATH; set containers.module_load if provided via modules."
        )

    # Scratch direct access & topology inference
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
                f"Login-node scratch uses '{login_scratch.fs_type}'; run 'cjobs probe --compute' to verify from a compute node."
            )
        else:
            topology = "node-local"
            notes.append(
                "Inferred node-local scratch from login node; run 'cjobs probe --compute' to verify on compute nodes."
            )
    else:
        direct_access = False
        notes.append(
            f"Scratch path '{scratch_base}' not visible on login node (direct_access=false); run 'cjobs probe --compute' to inspect compute-node scratch."
        )

    return ClusterProbeReport(
        login=login,
        compute=compute,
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


def render_markdown_report(report: ClusterProbeReport) -> str:
    """Render a ClusterProbeReport as a clean Markdown summary."""
    lines: list[str] = [
        f"# Cluster Probe Report (`{report.login.hostname}`)",
        "",
        f"- **Probed at:** `{report.probed_at}`",
        f"- **OS:** {report.login.os_release or 'unknown'}",
        f"- **Scheduler:** `{report.login.scheduler}` ({report.login.scheduler_version or 'n/a'})",
        f"- **Environment Modules:** `{'yes' if report.login.has_environment_modules else 'no'}`",
        "",
        "## Inferred `cjobs` Profile",
        "",
        f"- `scheduler`: `{report.inferred_scheduler}`",
        f"- `scratch.base_dir`: `{report.inferred_scratch_base}`",
        f"- `scratch.topology`: `{report.inferred_scratch_topology}`",
        f"- `scratch.direct_access`: `{str(report.inferred_direct_access).lower()}`",
        f"- `containers.runtime`: `{report.inferred_container_runtime}`",
        "",
    ]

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
                "| Target | Exists | Writable | Type | Mount | Shared FS |",
                "|---|---|---|---|---|---|",
            ]
        )
        for fs in report.login.filesystems:
            shared = "n/a" if fs.is_shared_fs is None else ("yes" if fs.is_shared_fs else "no")
            lines.append(
                f"| `{fs.target}` | {'yes' if fs.exists else 'no'} | {'yes' if fs.writable else 'no'} | "
                f"`{fs.fs_type or '-'}` | `{fs.mount_point or '-'}` | {shared} |"
            )
        lines.append("")

    if report.compute is not None:
        c = report.compute
        lines.extend(
            [
                "## Compute-Node Probe",
                "",
                f"- **Hostname:** `{c.hostname}`",
                f"- **CPUs:** `{c.cpus}` | **RAM:** `{c.mem_total_mb} MB` | **`/dev/shm`:** `{c.shm_size_mb} MB`",
                f"- **Scratch:** `{c.scratch_path}` (`{c.scratch_fs_type or 'unknown'}`, writable=`{c.scratch_writable}`)",
                f"- **Sentinel visible from login node:** `{c.sentinel_visible_from_login}`",
                f"- **Container runtime:** `{c.container_runtime}` ({c.container_version or 'n/a'})",
                f"- **Outbound internet:** `{c.outbound_internet}`",
                f"- **`$TMPDIR`:** `{c.tmpdir or 'unset'}` | **`ulimit -s`:** `{c.ulimit_stack}`",
                "",
            ]
        )

    if report.notes:
        lines.extend(["## Notes", ""])
        for note in report.notes:
            lines.append(f"- {note}")
        lines.append("")

    return "\n".join(lines)
