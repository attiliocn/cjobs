"""Pydantic models for automated cluster probing reports."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from cjobs.config.models import ContainerRuntime, SchedulerType, ScratchTopology

SHARED_FS_TYPES = frozenset(
    {
        "lustre",
        "gpfs",
        "mmfs",
        "beegfs",
        "nfs",
        "nfs4",
        "panfs",
        "ceph",
        "glusterfs",
        "cifs",
        "smb3",
        "weka",
        "wekafs",
    }
)


class PartitionInfo(BaseModel):
    name: str
    is_default: bool = False
    nodes: str = ""
    cpus_per_node: str = ""
    mem_mb: str = ""
    tmp_disk_mb: str = ""
    max_time: str = ""
    gres: str = ""


class FilesystemInfo(BaseModel):
    target: str
    mount_point: str = ""
    fs_type: str = ""
    size_kb: int | None = None
    avail_kb: int | None = None
    exists: bool = False
    writable: bool = False
    is_shared_fs: bool | None = None


class LoginNodeInfo(BaseModel):
    hostname: str
    user: str = ""
    os_release: str = ""
    architecture: str = ""
    scheduler: Literal["slurm", "pbs-pro", "unknown"] = "unknown"
    scheduler_version: str = ""
    partitions: list[PartitionInfo] = Field(default_factory=list)
    filesystems: list[FilesystemInfo] = Field(default_factory=list)
    tools: dict[str, str | None] = Field(default_factory=dict)
    rclone_remotes: list[str] = Field(default_factory=list)
    has_environment_modules: bool = False
    scheduler_config: dict[str, str] = Field(default_factory=dict)


class ComputeProbeInfo(BaseModel):
    partition: str = ""
    hostname: str = ""
    cpus: int | None = None
    mem_total_mb: int | None = None
    shm_size_mb: int | None = None
    tmpdir: str = ""
    scratch_path: str = ""
    scratch_fs_type: str = ""
    scratch_writable: bool = False
    sentinel_visible_from_login: bool | None = None
    container_runtime: ContainerRuntime = "none"
    container_version: str = ""
    container_error: str = ""
    gpus: str = ""
    gpu_error: str = ""
    outbound_internet: bool | None = None
    ulimit_stack: str = ""
    uid: str = ""
    gid: str = ""
    env_user: str = ""
    env_home: str = ""
    whoami_ok: bool | None = None
    getent_passwd_ok: bool | None = None
    getent_group_ok: bool | None = None
    home_writable: bool | None = None
    submit_dir_writable: bool | None = None


class ClusterProbeReport(BaseModel):
    probed_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    login: LoginNodeInfo
    compute: ComputeProbeInfo | None = None
    compute_partitions: list[ComputeProbeInfo] = Field(default_factory=list)
    inferred_scheduler: SchedulerType = "slurm"
    inferred_scratch_base: str = "/scratch/$USER"
    inferred_scratch_topology: ScratchTopology = "node-local"
    inferred_direct_access: bool = True
    inferred_container_runtime: ContainerRuntime = "apptainer"
    notes: list[str] = Field(default_factory=list)
