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
from cjobs.config.wizard import detect_environment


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


def test_init_start_prefills_from_probe_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cjobs.probe.models import (
        ClusterProbeReport,
        ComputeProbeInfo,
        LoginNodeInfo,
        PartitionInfo,
    )

    report = ClusterProbeReport(
        login=LoginNodeInfo(
            hostname="mcurie00.ufscar.br",
            scheduler="slurm",
            partitions=[
                PartitionInfo(name="cpu", is_default=True),
                PartitionInfo(name="gpu", is_default=False),
            ],
        ),
        compute=ComputeProbeInfo(
            partition="cpu",
            hostname="mcurie01",
            scratch_path="/scratch/$USER",
            scratch_fs_type="xfs",
            scratch_writable=True,
            sentinel_visible_from_login=False,
            container_runtime="singularity",
        ),
        inferred_scheduler="slurm",
        inferred_scratch_base="/scratch/$USER",
        inferred_scratch_topology="node-local",
        inferred_direct_access=False,
        inferred_container_runtime="singularity",
    )
    probe_json = tmp_path / "probe.json"
    probe_json.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    cfg_file = tmp_path / "config.toml"
    monkeypatch.setenv("HOME", str(tmp_path))

    # Accept every pre-filled default interactively (press Enter on each prompt)
    res = runner.invoke(
        app,
        ["init", "start", "--from-probe", str(probe_json), "--config", str(cfg_file)],
        input="\n" * 12,
    )
    assert res.exit_code == 0, res.output
    saved_cfg = load_config(cfg_file)
    assert saved_cfg.active_profile == "mcurie00"
    prof = saved_cfg.profiles["mcurie00"]
    assert prof.scheduler == "slurm"
    assert prof.scratch.topology == "node-local"
    assert prof.scratch.direct_access is False
    assert prof.containers.runtime == "singularity"
    assert prof.default_partition == "cpu"


def test_init_start_rejects_removed_non_interactive_flag() -> None:
    res = runner.invoke(app, ["init", "start", "--non-interactive"])
    assert res.exit_code != 0
    assert "No such option" in res.output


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
