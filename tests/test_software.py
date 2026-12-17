"""Tests for login-node software/container manager."""

from __future__ import annotations

from pathlib import Path

import pytest

from cjobs.config import CjobsConfig, ClusterProfile, SoftwareStoreConfig, load_config, save_config
from cjobs.software import (
    SoftwareError,
    list_local_artifacts,
    register_software,
    resolve_artifact,
)


def test_list_and_resolve_artifacts(tmp_path: Path) -> None:
    sw_dir = tmp_path / "software"
    sw_dir.mkdir()
    sif = sw_dir / "orca-6.1.1.sif"
    sif.write_text("fake sif")
    binary = sw_dir / "my-xtb"
    binary.write_text("#!/bin/bash\n")
    binary.chmod(0o755)
    ignored = sw_dir / "notes.txt"
    ignored.write_text("not executable")

    profile = ClusterProfile(software_store=SoftwareStoreConfig(local_dir=str(sw_dir)))
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(profiles={"default": profile})
    save_config(cfg, cfg_file)

    found = list_local_artifacts(profile)
    assert [p.name for p in found] == ["my-xtb", "orca-6.1.1.sif"]

    register_software(
        cfg,
        alias="orca611",
        software="orca",
        path="orca-6.1.1.sif",
        config_path=cfg_file,
    )
    reloaded = load_config(cfg_file)
    resolved = resolve_artifact(reloaded, profile, "orca611", expected_software="orca")
    assert resolved.kind == "container"
    assert resolved.path == sif


def test_resolve_artifact_rejects_scratch_path(tmp_path: Path) -> None:
    profile = ClusterProfile(software_store=SoftwareStoreConfig(local_dir=str(tmp_path)))
    cfg = CjobsConfig(profiles={"default": profile})
    with pytest.raises(SoftwareError, match="never in /scratch"):
        resolve_artifact(cfg, profile, "/scratch/user/orca.sif", require_exists=False)
