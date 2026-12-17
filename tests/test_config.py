"""Tests for configuration schema validation, TOML persistence, and doctor checks."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from cjobs.config import (
    CheckStatus,
    CjobsConfig,
    ClusterProfile,
    ConfigError,
    ScratchConfig,
    SoftwareEntry,
    SoftwareStoreConfig,
    load_config,
    run_doctor,
    save_config,
)


def test_software_store_rejects_scratch_path() -> None:
    with pytest.raises(ValidationError, match="never in /scratch"):
        SoftwareStoreConfig(local_dir="/scratch/$USER/containers")


def test_multinode_rejected_with_node_local_scratch() -> None:
    with pytest.raises(ValidationError, match="node-local"):
        ClusterProfile(
            scratch=ScratchConfig(topology="node-local"),
            multinode_supported=True,
        )


def test_multinode_allowed_with_shared_scratch() -> None:
    profile = ClusterProfile(
        scratch=ScratchConfig(topology="shared", direct_access=False),
        multinode_supported=True,
    )
    assert profile.multinode_supported is True


def test_unknown_config_key_rejected(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('schema_version = 1\nactive_profile = "default"\nunknown_key = 42\n')
    with pytest.raises(ConfigError, match="unknown_key"):
        load_config(cfg_file)


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    sw_dir = tmp_path / "software"
    sw_dir.mkdir()
    cfg = CjobsConfig(
        active_profile="cloudufscar",
        profiles={
            "cloudufscar": ClusterProfile(
                scheduler="slurm",
                scratch=ScratchConfig(
                    base_dir="/scratch/$USER",
                    topology="node-local",
                    direct_access=True,
                ),
                software_store=SoftwareStoreConfig(
                    local_dir=str(sw_dir),
                    rclone_remote="sintcatmol:containers",
                ),
                default_partition="normal",
            )
        },
        software={
            "orca611": SoftwareEntry(
                software="orca",
                kind="container",
                path="orca-611.sif",
                description="ORCA 6.1.1 Singularity container",
            )
        },
    )
    save_config(cfg, cfg_file)
    reloaded = load_config(cfg_file)
    assert reloaded == cfg


def test_doctor_reports_missing_registered_artifact(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    sw_dir = tmp_path / "software"
    sw_dir.mkdir()
    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(
                software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
            )
        },
        software={"orca611": SoftwareEntry(software="orca", kind="container", path="missing.sif")},
    )
    save_config(cfg, cfg_file)
    results = run_doctor(config_path=cfg_file)
    sw_checks = [r for r in results if r.name == "software:orca611"]
    assert len(sw_checks) == 1
    assert sw_checks[0].status == CheckStatus.FAIL
