"""Tests for login-node software/container manager."""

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
    SoftwareSource,
    SoftwareStoreConfig,
    load_config,
    run_doctor,
    save_config,
)
from cjobs.software import (
    SoftwareError,
    add_software_source,
    list_local_artifacts,
    list_source_artifacts,
    parse_module_avail_output,
    register_software,
    resolve_artifact,
)

runner = CliRunner()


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


def test_multiple_sources_priority_and_readonly_doctor(tmp_path: Path) -> None:
    home_dir = tmp_path / "home_sw"
    group_dir = tmp_path / "group_sw"
    gdrive_dir = tmp_path / "gdrive_cache"
    for d in (home_dir, group_dir, gdrive_dir):
        d.mkdir()

    # Same filename in both home and group: home has higher priority
    (home_dir / "orca.sif").write_text("personal orca")
    (group_dir / "orca.sif").write_text("group orca")
    (group_dir / "g16.sif").write_text("group g16")
    (gdrive_dir / "xtb.sif").write_text("drive xtb")

    store = SoftwareStoreConfig(
        local_dir=str(home_dir),
        sources=[
            SoftwareSource(name="home", kind="local", path=str(home_dir)),
            SoftwareSource(name="group", kind="local", path=str(group_dir), readonly=True),
            SoftwareSource(
                name="gdrive",
                kind="rclone",
                path=str(gdrive_dir),
                remote="sintcatmol:containers",
            ),
        ],
    )
    profile = ClusterProfile(software_store=store)
    cfg = CjobsConfig(profiles={"default": profile})
    cfg_file = tmp_path / "config.toml"
    save_config(cfg, cfg_file)

    listings = list_source_artifacts(profile)
    assert [(item.source_name, item.path.name) for item in listings] == [
        ("home", "orca.sif"),
        ("group", "g16.sif"),
        ("group", "orca.sif"),
        ("gdrive", "xtb.sif"),
    ]

    # Priority resolution: home wins for orca.sif, group resolves g16.sif, gdrive resolves xtb.sif
    resolved_orca = resolve_artifact(cfg, profile, "orca.sif")
    assert resolved_orca.path == home_dir / "orca.sif"
    assert resolved_orca.source_name == "home"

    resolved_g16 = resolve_artifact(cfg, profile, "g16.sif", expected_software="gaussian")
    assert resolved_g16.path == group_dir / "g16.sif"
    assert resolved_g16.source_name == "group"

    resolved_xtb = resolve_artifact(cfg, profile, "xtb.sif", expected_software="xtb")
    assert resolved_xtb.path == gdrive_dir / "xtb.sif"
    assert resolved_xtb.source_name == "gdrive"

    # Doctor checks all sources cleanly (including readonly group dir)
    checks = {r.name: r for r in run_doctor(config_path=cfg_file)}
    assert checks["source:home"].status == CheckStatus.OK
    assert checks["source:group"].status == CheckStatus.OK
    assert "Readable shared dir" in checks["source:group"].detail


def test_software_source_validation_rules() -> None:
    with pytest.raises(ValidationError, match="never in /scratch"):
        SoftwareSource(name="bad", kind="local", path="/scratch/group")
    with pytest.raises(ValidationError, match="requires 'remote'"):
        SoftwareSource(name="bad", kind="rclone", path="~/cache")
    with pytest.raises(ValidationError, match="cannot be readonly"):
        SoftwareSource(name="bad", kind="rclone", path="~/cache", remote="gdrive:ct", readonly=True)


def test_add_software_source_and_cli(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    home_dir = tmp_path / "home_sw"
    group_dir = tmp_path / "group_sw"
    home_dir.mkdir()
    group_dir.mkdir()

    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(software_store=SoftwareStoreConfig(local_dir=str(home_dir)))
        }
    )
    save_config(cfg, cfg_file)

    add_software_source(
        cfg,
        name="group",
        path=str(group_dir),
        readonly=True,
        config_path=cfg_file,
    )
    reloaded = load_config(cfg_file)
    sources = reloaded.profiles["default"].software_store.resolved_sources()
    assert [s.name for s in sources] == ["default", "group"]
    assert sources[1].readonly is True

    res = runner.invoke(app, ["sources", "list", "--config", str(cfg_file)])
    assert res.exit_code == 0, res.output
    assert "group" in res.output
    assert "read-only" in res.output


def test_parse_module_avail_output() -> None:
    sample = (
        "/opt/ohpc/pub/modulefiles:\n"
        "orca/\n"
        "orca/5.0.4\n"
        "orca/6.1.1(default)\n"
        "singularity/3.11.4\n"
        "--- /usr/share/modules ---\n"
        "gcc/12.2.0\n"
        "openmpi/4.1.6\n"
        "Where:\n"
        "D: Default Module\n"
    )
    all_mods = parse_module_avail_output(sample)
    assert all_mods == [
        "gcc/12.2.0",
        "openmpi/4.1.6",
        "orca/5.0.4",
        "orca/6.1.1(default)",
        "singularity/3.11.4",
    ]
    orca_only = parse_module_avail_output(sample, filter_text="ORCA")
    assert orca_only == ["orca/5.0.4", "orca/6.1.1(default)"]


def test_cli_software_modules(monkeypatch) -> None:
    monkeypatch.setattr(
        "cjobs.cli.list_available_modules",
        lambda filter_text=None: (True, ["orca/6.1.1", "singularity/3.11"]),
    )
    res = runner.invoke(app, ["modules", "list"])
    assert res.exit_code == 0, res.output
    assert "orca/6.1.1" in res.output
    assert "singularity/3.11" in res.output


def test_cli_software_list_modules_with_filter(monkeypatch) -> None:
    seen: list[str | None] = []

    def _fake(filter_text=None):
        seen.append(filter_text)
        return True, ["orca/6.1.1"]

    monkeypatch.setattr("cjobs.cli.list_available_modules", _fake)
    res = runner.invoke(app, ["modules", "list", "orca"])
    assert res.exit_code == 0, res.output
    assert seen == ["orca"]
    assert "orca/6.1.1" in res.output


def test_cli_software_add_source_and_artifact(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    sw_dir = tmp_path / "softwares"
    sw_dir.mkdir()
    group_dir = tmp_path / "group"
    group_dir.mkdir()
    save_config(
        CjobsConfig(
            profiles={
                "default": ClusterProfile(
                    software_store=SoftwareStoreConfig(local_dir=str(sw_dir))
                )
            }
        ),
        cfg_file,
    )

    res_src = runner.invoke(
        app,
        [
            "sources",
            "add",
            "group",
            str(group_dir),
            "--readonly",
            "--config",
            str(cfg_file),
        ],
    )
    assert res_src.exit_code == 0, res_src.output
    assert "Added source" in res_src.output
    reloaded = load_config(cfg_file)
    sources = reloaded.profiles["default"].software_store.resolved_sources()
    assert any(s.name == "group" and s.readonly for s in sources)

    res_rm_src = runner.invoke(
        app,
        ["sources", "remove", "group", "--yes", "--config", str(cfg_file)],
    )
    assert res_rm_src.exit_code == 0, res_rm_src.output
    assert "Removed source" in res_rm_src.output
    sources_after = load_config(cfg_file).profiles["default"].software_store.resolved_sources()
    assert not any(s.name == "group" for s in sources_after)

    (sw_dir / "orca-6.1.1.sif").write_text("x")
    res_art = runner.invoke(
        app,
        [
            "software",
            "add",
            "orca611",
            "orca",
            "orca-6.1.1.sif",
            "--config",
            str(cfg_file),
        ],
    )
    assert res_art.exit_code == 0, res_art.output
    assert "Registered" in res_art.output
    assert load_config(cfg_file).software["orca611"].software == "orca"

    res_rm_art = runner.invoke(
        app,
        ["software", "remove", "orca611", "--yes", "--config", str(cfg_file)],
    )
    assert res_rm_art.exit_code == 0, res_rm_art.output
    assert "Removed alias" in res_rm_art.output
    assert "orca611" not in load_config(cfg_file).software


def test_cli_gen_missing_artifact_lists_valid_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "orca-6.1.1.sif").write_text("x")
    (sw_dir / "orca-6.1.1.meta.toml").write_text(
        "schema_version = 1\n"
        'id = "orca611"\n'
        'invoke_mode = "exec"\n'
        '[[tools]]\nname = "orca"\nversion = "6.1.1"\n',
        encoding="utf-8",
    )
    cfg_file = tmp_path / "config.toml"
    save_config(
        CjobsConfig(
            profiles={
                "default": ClusterProfile(
                    software_store=SoftwareStoreConfig(
                        local_dir=str(sw_dir),
                        sources=[
                            SoftwareSource(name="home", kind="local", path=str(sw_dir))
                        ],
                    )
                )
            }
        ),
        cfg_file,
    )
    (tmp_path / "water.inp").write_text("! HF\n")
    monkeypatch.chdir(tmp_path)

    res = runner.invoke(app, ["gen", "orca", "--config", str(cfg_file)])
    assert res.exit_code == 1
    assert "No artifact specified for 'orca'" in res.output
    assert "Valid IDs: orca611" in res.output


def test_cli_software_sync(monkeypatch, tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    source = SoftwareSource(
        name="nas",
        kind="rclone",
        path=str(tmp_path / "cache"),
        remote="nas:containers",
    )
    save_config(
        CjobsConfig(
            profiles={
                "default": ClusterProfile(
                    software_store=SoftwareStoreConfig(sources=[source])
                )
            }
        ),
        cfg_file,
    )
    monkeypatch.setattr(
        "cjobs.cli.sync_from_remote",
        lambda prof, source_name=None, dry_run=False: [(source, None)],
    )
    res = runner.invoke(app, ["sources", "sync", "--config", str(cfg_file)])
    assert res.exit_code == 0, res.output
    assert "Sync completed (nas)" in res.output


def test_sidecar_metadata_id_resolution_tiebreaking_and_exec_mode(
    tmp_path: Path, monkeypatch
) -> None:
    home_dir = tmp_path / "home_sw"
    group_dir = tmp_path / "group_sw"
    home_dir.mkdir()
    group_dir.mkdir()

    # Two builds of the same id in group_dir: newer build_date must win
    old_sif = group_dir / "orca-6.1.1_2026-01-01.sif"
    old_sif.write_text("old sif")
    (group_dir / "orca-6.1.1_2026-01-01.meta.toml").write_text(
        "schema_version = 1\n"
        'id = "orca611"\n'
        'invoke_mode = "run"\n'
        'build_date = "2026-01-01"\n'
        '[[tools]]\nname = "orca"\nversion = "6.1.1"\n',
        encoding="utf-8",
    )

    new_sif = group_dir / "orca-6.1.1_xtb-6.7.1_2026-12-17.sif"
    new_sif.write_text("new sif")
    (group_dir / "orca-6.1.1_xtb-6.7.1_2026-12-17.meta.toml").write_text(
        "schema_version = 1\n"
        'id = "orca611"\n'
        'invoke_mode = "exec"\n'
        'build_date = "2026-12-17"\n'
        'base_image = "ubuntu:22.04"\n'
        'mpi = "openmpi 4.1.8"\n'
        'notes = "xTB 6.7.1 linked as otool_xtb"\n'
        '[[tools]]\nname = "orca"\nversion = "6.1.1"\n'
        '[[tools]]\nname = "xtb"\nversion = "6.7.1"\nnotes = "otool_xtb"\n',
        encoding="utf-8",
    )

    # Legacy container without .meta.toml defaults to invoke_mode="run"
    legacy_sif = home_dir / "g16-legacy.sif"
    legacy_sif.write_text("legacy")

    profile = ClusterProfile(
        software_store=SoftwareStoreConfig(
            local_dir=str(home_dir),
            sources=[
                SoftwareSource(name="home", kind="local", path=str(home_dir)),
                SoftwareSource(name="group", kind="local", path=str(group_dir), readonly=True),
            ],
        ),
        default_artifacts={"orca": "orca611"},
    )
    cfg = CjobsConfig(profiles={"default": profile})
    cfg_file = tmp_path / "config.toml"
    save_config(cfg, cfg_file)

    # Resolving by short metadata id picks the newest build_date automatically
    resolved = resolve_artifact(cfg, profile, "orca611", expected_software="orca")
    assert resolved.path == new_sif
    assert resolved.invoke_mode == "exec"
    assert resolved.metadata is not None
    assert resolved.metadata.summary_tools() == "orca 6.1.1, xtb 6.7.1"

    # Legacy container without sidecar defaults to run
    resolved_legacy = resolve_artifact(cfg, profile, "g16-legacy.sif", expected_software="gaussian")
    assert resolved_legacy.invoke_mode == "run"

    # CLI list & info display metadata
    res_list = runner.invoke(app, ["software", "list", "--config", str(cfg_file)])
    assert res_list.exit_code == 0, res_list.output
    assert "Artifact ID" in res_list.output
    assert "orca611" in res_list.output
    assert "orca 6.1.1" in res_list.output
    assert "xtb 6.7.1" in res_list.output

    res_info = runner.invoke(app, ["software", "info", "orca611", "--config", str(cfg_file)])
    assert res_info.exit_code == 0, res_info.output
    assert "openmpi 4.1.8" in res_info.output
    assert "otool_xtb" in res_info.output

    # Generating ORCA job without -a uses default_artifacts and renders `exec` mode
    calc_dir = tmp_path / "calc"
    calc_dir.mkdir()
    (calc_dir / "water.inp").write_text("! pal4\n%maxcore 4000\n")
    monkeypatch.chdir(calc_dir)

    res_gen = runner.invoke(
        app,
        ["gen", "orca", "--mode", "single", "--config", str(cfg_file)],
    )
    assert res_gen.exit_code == 0, res_gen.output
    script = (calc_dir / "cjobs_water.sh").read_text(encoding="utf-8")
    assert "singularity exec \\" in script
    assert '--pwd "$PWD"' in script
    assert 'orca "$job"' in script
