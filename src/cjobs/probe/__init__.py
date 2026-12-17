"""Automated cluster structure mapping (`cjobs probe`)."""

from .compute import (
    ComputeProbeError,
    parse_compute_probe_output,
    render_compute_probe_script,
    run_compute_probe,
)
from .login import parse_slurm_sinfo, probe_login_node
from .models import (
    ClusterProbeReport,
    ComputeProbeInfo,
    FilesystemInfo,
    LoginNodeInfo,
    PartitionInfo,
)
from .report import (
    infer_cluster_profile,
    render_markdown_report,
    render_suggested_toml,
    sanitize_profile_name,
)

__all__ = [
    "ClusterProbeReport",
    "ComputeProbeError",
    "ComputeProbeInfo",
    "FilesystemInfo",
    "LoginNodeInfo",
    "PartitionInfo",
    "infer_cluster_profile",
    "parse_compute_probe_output",
    "parse_slurm_sinfo",
    "probe_login_node",
    "render_compute_probe_script",
    "render_markdown_report",
    "render_suggested_toml",
    "run_compute_probe",
    "sanitize_profile_name",
]
