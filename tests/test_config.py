"""Tests for configuration schema validation, TOML persistence, and doctor checks."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from cjobs.cli import app
from cjobs.config import (
    CheckStatus,
    CjobsConfig,
    ClusterProfile,
    ConfigError,
    ContainerConfig,
    ScratchConfig,
    SoftwareEntry,
    SoftwareStoreConfig,
    load_config,
    run_doctor,
    save_config,
)
from cjobs.config.wizard import DetectedEnvironment, detect_environment, run_init_wizard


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


runner = CliRunner()


def test_cli_config_nuke_removes_config_and_temp_file(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("schema_version = 1\n", encoding="utf-8")
    temp_file = cfg_file.with_suffix(".toml.tmp")
    temp_file.write_text("stale", encoding="utf-8")

    res = runner.invoke(app, ["profiles", "nuke", "--config", str(cfg_file), "--yes"])
    assert res.exit_code == 0, res.output
    assert not cfg_file.exists()
    assert not temp_file.exists()
    assert "Removed" in res.output
    assert "Configuration cleared" in res.output

    res_again = runner.invoke(app, ["profiles", "nuke", "--config", str(cfg_file), "--yes"])
    assert res_again.exit_code == 0, res_again.output
    assert "Nothing to remove" in res_again.output


def test_cli_config_nuke_uses_env_config_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "from-env.toml"
    cfg_file.write_text("schema_version = 1\n", encoding="utf-8")
    monkeypatch.setenv("CJOBS_CONFIG", str(cfg_file))

    res = runner.invoke(app, ["profiles", "nuke", "--yes"])
    assert res.exit_code == 0, res.output
    assert not cfg_file.exists()


def test_detect_environment_returns_none_when_tools_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("cjobs.config.wizard.shutil.which", lambda _name: None)
    detected = detect_environment()
    assert detected.scheduler is None
    assert detected.container_runtime is None
    assert detected.rclone_available is False
    assert detected.partitions == []


def test_detect_environment_slurm_and_apptainer(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = {
        "sbatch": "/usr/bin/sbatch",
        "sinfo": "/usr/bin/sinfo",
        "apptainer": "/usr/bin/apptainer",
        "rclone": "/usr/bin/rclone",
    }
    monkeypatch.setattr("cjobs.config.wizard.shutil.which", lambda name: tools.get(name))

    class _Proc:
        returncode = 0
        stdout = "cpu*\ngpu\n"

    monkeypatch.setattr("cjobs.config.wizard.subprocess.run", lambda *a, **k: _Proc())
    detected = detect_environment()
    assert detected.scheduler == "slurm"
    assert detected.container_runtime == "apptainer"
    assert detected.rclone_available is True
    assert detected.partitions == ["cpu", "gpu"]


def test_detect_environment_prefers_singularity_over_apptainer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools = {
        "sbatch": "/usr/bin/sbatch",
        "sinfo": "/usr/bin/sinfo",
        "singularity": "/usr/bin/singularity",
        "apptainer": "/usr/bin/apptainer",
    }
    monkeypatch.setattr("cjobs.config.wizard.shutil.which", lambda name: tools.get(name))

    class _Proc:
        returncode = 0
        stdout = "cpu*\n"

    monkeypatch.setattr("cjobs.config.wizard.subprocess.run", lambda *a, **k: _Proc())
    assert detect_environment().container_runtime == "singularity"


def test_profile_and_init_defaults() -> None:
    assert ScratchConfig().topology == "shared"
    assert SoftwareStoreConfig().local_dir == "~/containers/local"
    assert ContainerConfig().runtime == "singularity"
    assert ClusterProfile().default_walltime_hours == 4.0


def test_detect_environment_pbs_and_singularity(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = {"qsub": "/usr/bin/qsub", "singularity": "/usr/bin/singularity"}
    monkeypatch.setattr("cjobs.config.wizard.shutil.which", lambda name: tools.get(name))
    detected = detect_environment()
    assert detected.scheduler == "pbs-pro"
    assert detected.container_runtime == "singularity"
    assert detected.rclone_available is False
    assert detected.partitions == []


def test_non_interactive_init_requires_detected_scheduler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "cjobs.config.wizard.detect_environment",
        lambda: DetectedEnvironment(None, None, False, []),
    )
    cfg_file = tmp_path / "config.toml"
    with pytest.raises(RuntimeError, match="No scheduler detected"):
        run_init_wizard(config_path=cfg_file, non_interactive=True)
    assert not cfg_file.exists()


def test_non_interactive_init_uses_none_runtime_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "cjobs.config.wizard.detect_environment",
        lambda: DetectedEnvironment("slurm", None, False, ["cpu"]),
    )
    monkeypatch.setattr(
        "cjobs.config.wizard.SoftwareStoreConfig",
        lambda: SoftwareStoreConfig(local_dir=str(tmp_path / "software")),
    )
    cfg_file = tmp_path / "config.toml"
    saved, cfg = run_init_wizard(
        config_path=cfg_file, non_interactive=True, profile_name="local"
    )
    assert saved == cfg_file
    profile = cfg.profiles["local"]
    assert profile.scheduler == "slurm"
    assert profile.containers.runtime == "none"
    assert profile.containers.module_load == []
    assert profile.scratch.topology == "shared"
    assert profile.default_walltime_hours == 4.0
    assert profile.default_partition == "cpu"


def test_cli_config_nuke_prompts_for_confirmation(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("schema_version = 1\n", encoding="utf-8")

    res_no = runner.invoke(app, ["profiles", "nuke", "--config", str(cfg_file)], input="n\n")
    assert res_no.exit_code == 1
    assert "Aborted" in res_no.output
    assert cfg_file.exists()

    res_yes = runner.invoke(app, ["profiles", "nuke", "--config", str(cfg_file)], input="y\n")
    assert res_yes.exit_code == 0, res_yes.output
    assert not cfg_file.exists()
