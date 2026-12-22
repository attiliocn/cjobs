"""Pydantic v2 schema for cjobs configuration and cluster profiles."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SchedulerType = Literal["slurm", "pbs-pro"]
ScratchTopology = Literal["shared", "node-local"]
ContainerRuntime = Literal["apptainer", "singularity", "none"]
SoftwareKind = Literal["container", "binary"]
SoftwareSourceKind = Literal["local", "rclone"]
InvokeMode = Literal["run", "exec"]


class ScratchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_dir: str = Field(
        default="/scratch/$USER",
        description="Per-user scratch root on compute nodes (may contain $USER).",
    )
    jobs_subdir: str = Field(
        default="jobs",
        description="Subdirectory inside base_dir where per-job exeDirs are created.",
    )
    topology: ScratchTopology = Field(
        default="shared",
        description="Whether compute nodes share scratch ('shared') or have local disks ('node-local').",
    )
    direct_access: bool = Field(
        default=True,
        description="Whether scratch is directly accessible from the login node.",
    )

    @field_validator("base_dir", "jobs_subdir")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped


class ContainerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runtime: ContainerRuntime = Field(
        default="singularity",
        description="Container runtime on compute nodes ('apptainer', 'singularity', or 'none').",
    )
    module_load: list[str] = Field(
        default_factory=list,
        description="Optional environment modules to load before running jobs.",
    )


class SoftwareSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Short source identifier (e.g. 'home', 'group', 'gdrive').")
    kind: SoftwareSourceKind = Field(
        default="local",
        description="'local' for persistent directories ($HOME, shared group folders) or 'rclone' for cloud remotes.",
    )
    path: str = Field(
        description="Persistent directory path (for 'rclone', the local cache directory in $HOME; never /scratch).",
    )
    remote: str | None = Field(
        default=None,
        description="rclone remote path (e.g. 'gdrive:containers'), required when kind='rclone'.",
    )
    readonly: bool = Field(
        default=False,
        description="Set true for read-only shared group directories.",
    )

    @field_validator("name", "path")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped

    @field_validator("path")
    @classmethod
    def _source_not_in_scratch(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if normalized == "/scratch" or normalized.startswith("/scratch/"):
            raise ValueError(
                "software source path must live in $HOME or persistent storage, never in /scratch"
            )
        return value.strip()

    @field_validator("remote")
    @classmethod
    def _normalize_source_remote(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @model_validator(mode="after")
    def _validate_rclone_fields(self) -> SoftwareSource:
        if self.kind == "rclone":
            if not self.remote:
                raise ValueError("kind='rclone' requires 'remote' to be set")
            if self.readonly:
                raise ValueError("kind='rclone' cache directory cannot be readonly=true")
        return self


class SoftwareStoreConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local_dir: str = Field(
        default="~/containers/local",
        description="Default persistent directory in $HOME storing containers/binaries (never in /scratch).",
    )
    rclone_remote: str | None = Field(
        default=None,
        description="Optional default rclone remote (e.g. 'gdrive:containers') synced on the login node.",
    )
    sources: list[SoftwareSource] = Field(
        default_factory=list,
        description="Ordered list of software sources (personal $HOME, shared group folders, rclone remotes).",
    )

    @field_validator("local_dir")
    @classmethod
    def _must_not_live_in_scratch(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("local_dir must not be empty")
        normalized = stripped.rstrip("/")
        if normalized == "/scratch" or normalized.startswith("/scratch/"):
            raise ValueError(
                "software_store.local_dir must live in $HOME or persistent storage, never in /scratch"
            )
        return stripped

    @field_validator("rclone_remote")
    @classmethod
    def _normalize_remote(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    def resolved_sources(self) -> list[SoftwareSource]:
        """Return configured sources in priority order, falling back to legacy local_dir/rclone_remote."""
        if self.sources:
            return list(self.sources)
        if self.rclone_remote:
            return [
                SoftwareSource(
                    name="default",
                    kind="rclone",
                    path=self.local_dir,
                    remote=self.rclone_remote,
                )
            ]
        return [
            SoftwareSource(
                name="default",
                kind="local",
                path=self.local_dir,
            )
        ]


class SoftwareEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    software: Literal["orca", "gaussian", "xtb", "crest", "gxtb"] = Field(
        description="Scientific software recipe associated with this entry.",
    )
    kind: SoftwareKind = Field(
        default="container",
        description="Whether the artifact is a 'container' (.sif) or a 'binary' executable.",
    )
    path: str = Field(
        description="Filename inside software_store.local_dir or absolute path in persistent storage.",
    )
    invoke_mode: InvokeMode | None = Field(
        default=None,
        description="Optional container invocation mode override ('exec' or 'run'). Defaults to sidecar metadata or 'run'.",
    )
    description: str = Field(default="")

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("software path must not be empty")
        if stripped == "/scratch" or stripped.startswith("/scratch/"):
            raise ValueError("software path must not point to /scratch")
        return stripped


class ClusterProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduler: SchedulerType = "slurm"
    scratch: ScratchConfig = Field(default_factory=ScratchConfig)
    containers: ContainerConfig = Field(default_factory=ContainerConfig)
    software_store: SoftwareStoreConfig = Field(default_factory=SoftwareStoreConfig)
    default_partition: str | None = Field(
        default=None,
        description="Optional default Slurm partition or PBS queue.",
    )
    default_walltime_hours: float = Field(
        default=4.0,
        gt=0,
        description="Default maximum walltime in hours (4h by default).",
    )
    multinode_supported: bool = Field(
        default=False,
        description="Allow multi-node allocations (--nodes > 1) on this cluster profile.",
    )
    default_artifacts: dict[str, str] = Field(
        default_factory=dict,
        description="Optional default artifact ID/alias per software (e.g. {orca = 'orca611'}).",
    )

    @model_validator(mode="after")
    def _validate_topology_and_multinode(self) -> ClusterProfile:
        if self.multinode_supported and self.scratch.topology == "node-local":
            raise ValueError(
                "multinode_supported=true is not allowed with scratch.topology='node-local' "
                "in v0.1.0 (multi-node requires 'shared' scratch)"
            )
        return self


class CjobsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=1, ge=1)
    active_profile: str = Field(default="default")
    profiles: dict[str, ClusterProfile] = Field(
        default_factory=lambda: {"default": ClusterProfile()}
    )
    software: dict[str, SoftwareEntry] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_active_profile(self) -> CjobsConfig:
        if not self.profiles:
            raise ValueError("at least one cluster profile must be defined")
        if self.active_profile not in self.profiles:
            available = ", ".join(sorted(self.profiles))
            raise ValueError(
                f"active_profile '{self.active_profile}' not found in profiles ({available})"
            )
        return self

    def get_profile(self, name: str | None = None) -> tuple[str, ClusterProfile]:
        target = name or self.active_profile
        if target not in self.profiles:
            available = ", ".join(sorted(self.profiles))
            raise KeyError(f"Profile '{target}' not found. Available profiles: {available}")
        return target, self.profiles[target]
