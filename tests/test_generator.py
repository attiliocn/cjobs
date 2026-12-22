"""Tests for Jinja2 script generation, bash syntax, shellcheck, and CLI commands."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cjobs.cli import app
from cjobs.config import (
    CjobsConfig,
    ClusterProfile,
    ContainerConfig,
    ScratchConfig,
    SoftwareStoreConfig,
    save_config,
)
from cjobs.generator import GenerationError, JobSpec, generate_jobs
from cjobs.software import ResolvedArtifact

runner = CliRunner()


def _assert_valid_bash(script_path: Path) -> None:
    proc = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True)
    assert proc.returncode == 0, f"bash -n failed for {script_path}:\n{proc.stderr}"

    shellcheck = shutil.which("shellcheck")
    if shellcheck:
        sc = subprocess.run(
            [shellcheck, "-s", "bash", "-e", "SC2034", str(script_path)],
            capture_output=True,
            text=True,
        )
        assert sc.returncode == 0, f"shellcheck failed:\n{sc.stdout}\n{sc.stderr}"


@pytest.mark.parametrize("scheduler", ["slurm", "pbs-pro"])
@pytest.mark.parametrize("mode", ["single", "array", "sequential"])
@pytest.mark.parametrize("software", ["orca", "gaussian", "xtb", "crest", "gxtb"])
def test_generate_all_combinations_valid_bash(
    tmp_path: Path,
    scheduler: str,
    mode: str,
    software: str,
) -> None:
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    sw_dir = tmp_path / "software"
    sw_dir.mkdir()
    artifact_file = sw_dir / f"{software}.sif"
    artifact_file.write_text("fake container")

    ext = {"orca": ".inp", "gaussian": ".gjf", "xtb": ".xyz", "crest": ".xyz", "gxtb": ".xyz"}[
        software
    ]
    inp1 = work_dir / f"mol1{ext}"
    inp2 = work_dir / f"mol2{ext}"
    inp1.write_text("input 1\n")
    inp2.write_text("input 2\n")

    profile = ClusterProfile(
        scheduler=scheduler,  # type: ignore[arg-type]
        containers=ContainerConfig(runtime="apptainer", module_load=["apptainer"]),
        software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
        default_partition="compute",
    )
    artifact = ResolvedArtifact(alias=None, software=software, kind="container", path=artifact_file)
    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=artifact,
        software=software,
        mode=mode,  # type: ignore[arg-type]
        inputs=[inp2, inp1],
        work_dir=work_dir,
        job_name="batch1",
        nodes=1,
        ntasks=4,
        mem_gb=32,
        walltime_hours=24.0,
        extra_flags="--gfn 2 --opt" if software in ("xtb", "crest") else ("--opt" if software == "gxtb" else ""),
    )
    batch = generate_jobs(spec)
    assert len(batch.scripts) == (2 if mode == "single" else 1)
    for script in batch.scripts:
        _assert_valid_bash(script)
        text = script.read_text(encoding="utf-8")
        assert "module load apptainer" in text
        if software == "orca":
            assert "MKL_NUM_THREADS=1" in text
            assert "OMP_NUM_THREADS=1" in text
        else:
            assert "MKL_NUM_THREADS=4" in text
        if scheduler == "slurm":
            assert "#SBATCH --signal=B:TERM@60" in text
        else:
            assert "#PBS -l select=1:ncpus=4:mem=32gb" in text

    if mode in ("array", "sequential"):
        assert batch.csv_file is not None
        assert batch.csv_file.read_text() == f"1,mol1{ext}\n2,mol2{ext}\n"


def test_multinode_blocked_when_profile_disallows(tmp_path: Path) -> None:
    inp = tmp_path / "water.inp"
    inp.write_text("! pal4\n%maxcore 4000\n")
    art = tmp_path / "orca.sif"
    art.write_text("sif")
    profile = ClusterProfile(
        scratch=ScratchConfig(topology="node-local"),
        multinode_supported=False,
    )
    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=ResolvedArtifact(alias=None, software="orca", kind="container", path=art),
        software="orca",
        mode="single",
        inputs=[inp],
        work_dir=tmp_path,
        job_name="water",
        nodes=2,
        ntasks=4,
        mem_gb=32,
        walltime_hours=1.0,
    )
    with pytest.raises(GenerationError, match="Multi-node jobs"):
        generate_jobs(spec)


def test_cli_init_gen_auto_orca(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "config.toml"
    sw_dir = tmp_path / "software"
    sw_dir.mkdir()
    orca_bin = sw_dir / "orca"
    orca_bin.write_text("#!/bin/bash\n")
    orca_bin.chmod(0o755)

    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(
                software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
            )
        }
    )
    save_config(cfg, cfg_file)

    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "water2.inp").write_text("! pal4\n%maxcore 8000\n")
    (work_dir / "water10.inp").write_text("! pal4\n%maxcore 8000\n")
    monkeypatch.chdir(work_dir)

    res = runner.invoke(
        app,
        [
            "gen",
            "orca",
            "--artifact",
            "orca",
            "--mode",
            "array",
            "--name",
            "waters",
            "--config",
            str(cfg_file),
        ],
    )
    assert res.exit_code == 0, res.output
    csv_text = (work_dir / "cjobs_waters.csv").read_text()
    assert csv_text == "1,water2.inp\n2,water10.inp\n"
    script_text = (work_dir / "cjobs_waters.sh").read_text()
    assert "#SBATCH --ntasks=4" in script_text
    assert "#SBATCH --mem=64G" in script_text


def test_cli_no_args_prints_ascii_banner_and_help() -> None:
    res = runner.invoke(app, [])
    assert res.exit_code == 0
    assert "/ __|| |/ _ \\" in res.output
    assert "Execution" in res.output
    assert "Configuration" in res.output


def test_cli_gen_orca_mem_gb_and_mem_surplus_mutually_exclusive(
    tmp_path: Path, monkeypatch
) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "orca-6.1.1.sif").write_text("dummy")
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(
                software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
            )
        }
    )
    save_config(cfg, cfg_file)
    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "h2o.inp").write_text("! pal4\n%maxcore 4000\n")
    monkeypatch.chdir(work_dir)

    res = runner.invoke(
        app,
        [
            "gen",
            "orca",
            "--artifact",
            "orca",
            "--mem-gb",
            "16",
            "--mem-surplus",
            "1.5",
            "--config",
            str(cfg_file),
        ],
    )
    assert res.exit_code != 0
    assert "mutually exclusive" in res.output or "not both" in res.output


def test_cli_gen_scheduler_options_and_send_dir(tmp_path: Path, monkeypatch) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "orca-6.1.1.sif").write_text("dummy")
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(
                software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
            )
        }
    )
    save_config(cfg, cfg_file)
    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "h2o.inp").write_text("! pal4\n%maxcore 4000\n")
    (work_dir / "extra_dir").mkdir()
    monkeypatch.chdir(work_dir)

    res = runner.invoke(
        app,
        [
            "gen",
            "orca",
            "--artifact",
            "orca-6.1.1.sif",
            "--mode",
            "single",
            "--scheduler-options",
            "--account=chem",
            "--scheduler-options",
            "--exclude=mcurie04",
            "--send-dir",
            "extra_dir",
            "--config",
            str(cfg_file),
        ],
    )
    assert res.exit_code == 0, res.output
    script_text = (work_dir / "cjobs_h2o.sh").read_text()
    assert "#SBATCH --account=chem" in script_text
    assert "#SBATCH --exclude=mcurie04" in script_text
    assert 'if [[ -d "$localDir/extra_dir" ]]; then' in script_text
    assert 'cp -r "$localDir/extra_dir" "$jobDir/"' in script_text


def test_validate_scheduler_option_integrity() -> None:
    from cjobs.generator.builder import validate_scheduler_option

    assert validate_scheduler_option("  --account=chem  ") == "--account=chem"
    assert validate_scheduler_option("-A chem") == "-A chem"
    for bad in ["", "   ", "--a\nrm -rf /", "--a\rfoo", "--a\x00b", "#SBATCH --qos=x", "#PBS -A x", "account=chem"]:
        with pytest.raises(GenerationError):
            validate_scheduler_option(bad)


def test_cli_gen_default_names_warn_overwrite_and_block_outputs(
    tmp_path: Path, monkeypatch
) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "orca-6.1.1.sif").write_text("dummy")
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(
                software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
            )
        }
    )
    save_config(cfg, cfg_file)
    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "w1.inp").write_text("! pal4\n%maxcore 4000\n")
    (work_dir / "w2.inp").write_text("! pal4\n%maxcore 4000\n")
    monkeypatch.chdir(work_dir)

    res1 = runner.invoke(
        app,
        ["gen", "orca", "--artifact", "orca-6.1.1.sif", "--mode", "array", "--config", str(cfg_file)],
    )
    assert res1.exit_code == 0, res1.output
    assert (work_dir / "cjobs_array-orca.sh").is_file()
    assert (work_dir / "cjobs_array-orca.csv").is_file()

    # Re-running before submission is allowed and warns about overwriting control files.
    res2 = runner.invoke(
        app,
        ["gen", "orca", "--artifact", "orca-6.1.1.sif", "--mode", "array", "--config", str(cfg_file)],
    )
    assert res2.exit_code == 0, res2.output
    assert "Overwrote existing file" in res2.output

    # Sequential default name is sequential-orca and stdout matches <job_name>.stdout.
    res_seq = runner.invoke(
        app,
        ["gen", "orca", "--artifact", "orca-6.1.1.sif", "--mode", "sequential", "--config", str(cfg_file)],
    )
    assert res_seq.exit_code == 0, res_seq.output
    seq_script = (work_dir / "cjobs_sequential-orca.sh").read_text()
    assert "#SBATCH --output=sequential-orca.stdout" in seq_script

    # Existing execution outputs block generation.
    (work_dir / "w1.tar.gz").write_text("existing")
    res_blk = runner.invoke(
        app,
        ["gen", "orca", "--artifact", "orca-6.1.1.sif", "--mode", "array", "--config", str(cfg_file)],
    )
    assert res_blk.exit_code != 0
    assert "Output file already exists" in res_blk.output
    assert "w1.tar.gz" in res_blk.output


def test_cli_gen_default_mode_single_for_one_input_array_for_multiple(
    tmp_path: Path, monkeypatch
) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "orca-6.1.1.sif").write_text("dummy")
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(
        profiles={
            "default": ClusterProfile(
                software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
            )
        }
    )
    save_config(cfg, cfg_file)
    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "only.inp").write_text("! pal4\n%maxcore 4000\n")
    monkeypatch.chdir(work_dir)

    res_one = runner.invoke(
        app,
        ["gen", "orca", "--artifact", "orca-6.1.1.sif", "only.inp", "--config", str(cfg_file)],
    )
    assert res_one.exit_code == 0, res_one.output
    assert (work_dir / "cjobs_only.sh").is_file()
    assert not (work_dir / "cjobs_only.csv").exists()
    assert "#SBATCH --array=" not in (work_dir / "cjobs_only.sh").read_text()

    (work_dir / "second.inp").write_text("! pal4\n%maxcore 4000\n")
    res_many = runner.invoke(
        app,
        [
            "gen",
            "orca",
            "--artifact",
            "orca-6.1.1.sif",
            "only.inp",
            "second.inp",
            "--config",
            str(cfg_file),
        ],
    )
    assert res_many.exit_code == 0, res_many.output
    assert (work_dir / "cjobs_array-orca.sh").is_file()
    assert (work_dir / "cjobs_array-orca.csv").is_file()
    assert "#SBATCH --array=1-2" in (work_dir / "cjobs_array-orca.sh").read_text()


def test_slurm_header_distinguishes_mpi_vs_openmp(tmp_path: Path) -> None:
    prof = ClusterProfile(
        scheduler="slurm",
        scratch=ScratchConfig(base_dir="/scratch/$USER", topology="shared"),
        containers=ContainerConfig(runtime="singularity"),
        software_store=SoftwareStoreConfig(local_dir=str(tmp_path / "sw")),
    )
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    inp_orca = tmp_path / "a.inp"
    inp_orca.write_text("! pal4\n%maxcore 2000\n")
    inp_xtb = tmp_path / "b.xyz"
    inp_xtb.write_text("1\n\nH 0 0 0\n")
    art = ResolvedArtifact(
        alias="orca",
        path=sw_dir / "tool.sif",
        kind="container",
        software="orca",
        invoke_mode="exec",
    )

    orca_batch = generate_jobs(
        JobSpec(
            profile_name="p",
            profile=prof,
            artifact=art,
            software="orca",
            mode="single",
            inputs=[inp_orca],
            work_dir=tmp_path,
            job_name="a",
            nodes=1,
            ntasks=8,
            mem_gb=16,
            walltime_hours=1.0,
        ),
        write_files=False,
    )
    orca_text = next(iter(orca_batch.rendered_contents.values()))
    assert "#SBATCH --ntasks=8" in orca_text
    assert "#SBATCH --cpus-per-task=" not in orca_text

    xtb_art = ResolvedArtifact(
        alias="xtb",
        path=sw_dir / "xtb.sif",
        kind="container",
        software="xtb",
        invoke_mode="exec",
    )
    xtb_batch = generate_jobs(
        JobSpec(
            profile_name="p",
            profile=prof,
            artifact=xtb_art,
            software="xtb",
            mode="single",
            inputs=[inp_xtb],
            work_dir=tmp_path,
            job_name="b",
            nodes=1,
            ntasks=8,
            mem_gb=16,
            walltime_hours=1.0,
        ),
        write_files=False,
    )
    xtb_text = next(iter(xtb_batch.rendered_contents.values()))
    assert "#SBATCH --ntasks=1" in xtb_text
    assert "#SBATCH --cpus-per-task=8" in xtb_text


def _runtime_profile(tmp_path: Path) -> ClusterProfile:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir(exist_ok=True)
    return ClusterProfile(
        scheduler="slurm",
        scratch=ScratchConfig(base_dir="/scratch/$USER", topology="shared"),
        containers=ContainerConfig(runtime="singularity"),
        software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
    )


def test_xtb_recipe_use_input_env_and_omp_exports(tmp_path: Path) -> None:
    prof = _runtime_profile(tmp_path)
    inp = tmp_path / "mol.xyz"
    inp.write_text("1\n\nH 0 0 0\n")
    art = ResolvedArtifact(
        alias="xtb",
        path=tmp_path / "sw" / "xtb.sif",
        kind="container",
        software="xtb",
        invoke_mode="exec",
    )
    batch = generate_jobs(
        JobSpec(
            profile_name="p",
            profile=prof,
            artifact=art,
            software="xtb",
            mode="single",
            inputs=[inp],
            work_dir=tmp_path,
            job_name="mol",
            nodes=1,
            ntasks=4,
            mem_gb=8,
            walltime_hours=1.0,
            extra_flags="--gfn 2",
            use_input=True,
            env_vars={"XTB_VERSION": "6.5.1", "CUSTOM_VAR": "a b"},
        ),
        write_files=False,
    )
    text = next(iter(batch.rendered_contents.values()))
    assert 'xtb "$job" --gfn 2 --input xtb.inp > xtb.output' in text
    assert "export XTB_VERSION=6.5.1" in text
    assert "export CUSTOM_VAR='a b'" in text
    assert 'export OMP_STACKSIZE="${OMP_STACKSIZE:-4G}"' in text
    assert "export OMP_MAX_ACTIVE_LEVELS=1" in text


def test_xtb_recipe_does_not_duplicate_input_flag(tmp_path: Path) -> None:
    prof = _runtime_profile(tmp_path)
    inp = tmp_path / "mol.xyz"
    inp.write_text("1\n\nH 0 0 0\n")
    art = ResolvedArtifact(
        alias="xtb",
        path=tmp_path / "sw" / "xtb.sif",
        kind="container",
        software="xtb",
        invoke_mode="exec",
    )
    batch = generate_jobs(
        JobSpec(
            profile_name="p",
            profile=prof,
            artifact=art,
            software="xtb",
            mode="single",
            inputs=[inp],
            work_dir=tmp_path,
            job_name="mol",
            nodes=1,
            ntasks=4,
            mem_gb=8,
            walltime_hours=1.0,
            extra_flags="--input custom.inp",
            use_input=True,
        ),
        write_files=False,
    )
    text = next(iter(batch.rendered_contents.values()))
    assert text.count("--input") == 1
    assert "--input custom.inp" in text


def test_crest_recipe_auto_threads_cinp_and_no_duplicates(tmp_path: Path) -> None:
    prof = _runtime_profile(tmp_path)
    inp = tmp_path / "mol.xyz"
    inp.write_text("1\n\nH 0 0 0\n")
    art = ResolvedArtifact(
        alias="crest",
        path=tmp_path / "sw" / "crest.sif",
        kind="container",
        software="crest",
        invoke_mode="exec",
    )

    def _render(flags: str) -> str:
        batch = generate_jobs(
            JobSpec(
                profile_name="p",
                profile=prof,
                artifact=art,
                software="crest",
                mode="single",
                inputs=[inp],
                work_dir=tmp_path,
                job_name="mol",
                nodes=1,
                ntasks=8,
                mem_gb=8,
                walltime_hours=1.0,
                extra_flags=flags,
                use_input=True,
            ),
            write_files=False,
        )
        return next(iter(batch.rendered_contents.values()))

    auto = _render("")
    assert 'crest "$job" -T 8 --cinp crest.inp > crest.output' in auto

    explicit = _render("-T 2 --cinp custom.inp")
    assert explicit.count("-T 2") == 1
    assert explicit.count("--cinp") == 1
    assert '-T 2 --cinp custom.inp' in explicit


def test_gxtb_recipe_uses_gxtb_command(tmp_path: Path) -> None:
    prof = _runtime_profile(tmp_path)
    inp = tmp_path / "mol.xyz"
    inp.write_text("1\n\nH 0 0 0\n")
    art = ResolvedArtifact(
        alias="gxtb",
        path=tmp_path / "sw" / "xtb-crest.sif",
        kind="container",
        software="gxtb",
        invoke_mode="exec",
    )
    batch = generate_jobs(
        JobSpec(
            profile_name="p",
            profile=prof,
            artifact=art,
            software="gxtb",
            mode="single",
            inputs=[inp],
            work_dir=tmp_path,
            job_name="mol",
            nodes=1,
            ntasks=4,
            mem_gb=8,
            walltime_hours=1.0,
        ),
        write_files=False,
    )
    text = next(iter(batch.rendered_contents.values()))
    assert 'gxtb "$job" > gxtb.output' in text


def test_cli_gen_env_version_flags_and_sidecar_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "xtb-crest.sif").write_text("fake container")
    (sw_dir / "xtb-crest.meta.toml").write_text(
        'schema_version = 1\n'
        'id = "xtbcrest"\n'
        'invoke_mode = "exec"\n'
        '[[tools]]\nname = "xtb"\nversion = "6.5.1"\n'
        '[[tools]]\nname = "xtb"\nversion = "6.8.0"\n'
        '[[tools]]\nname = "crest"\nversion = "2.12"\n'
        '[[tools]]\nname = "crest"\nversion = "3.0.2"\n'
        '[[tools]]\nname = "gxtb"\nversion = "201"\n'
    )
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(
        profiles={"default": ClusterProfile(software_store=SoftwareStoreConfig(local_dir=str(sw_dir)))}
    )
    save_config(cfg, cfg_file)
    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "mol.xyz").write_text("1\n\nH 0 0 0\n")
    monkeypatch.chdir(work_dir)

    xtb_res = runner.invoke(
        app,
        [
            "gen",
            "xtb",
            "mol.xyz",
            "--artifact",
            "xtbcrest",
            "-c",
            "4",
            "-m",
            "8",
            "--use-input",
            "--xtb-version",
            "6.5.1",
            "--env",
            "CUSTOM_VAR=hello world",
            "--config",
            str(cfg_file),
        ],
    )
    assert xtb_res.exit_code == 0, xtb_res.output
    xtb_script = (work_dir / "cjobs_mol.sh").read_text()
    assert "export XTB_VERSION=6.5.1" in xtb_script
    assert "export CUSTOM_VAR='hello world'" in xtb_script
    assert "--input xtb.inp" in xtb_script

    crest_res = runner.invoke(
        app,
        [
            "gen",
            "crest",
            "mol.xyz",
            "--artifact",
            "xtbcrest",
            "-c",
            "8",
            "-m",
            "8",
            "--crest-version",
            "3.0.2",
            "--xtb-version",
            "6.8.0",
            "--use-input",
            "--use-reference",
            "--config",
            str(cfg_file),
        ],
    )
    assert crest_res.exit_code == 0, crest_res.output
    crest_script = (work_dir / "cjobs_mol.sh").read_text()
    assert "export CREST_VERSION=3.0.2" in crest_script
    assert "export XTB_VERSION=6.8.0" in crest_script
    assert "-T 8" in crest_script
    assert "--cinp crest.inp" in crest_script

    bad_version = runner.invoke(
        app,
        [
            "gen",
            "xtb",
            "mol.xyz",
            "--artifact",
            "xtbcrest",
            "-c",
            "4",
            "-m",
            "8",
            "--xtb-version",
            "9.9.9",
            "--config",
            str(cfg_file),
        ],
    )
    assert bad_version.exit_code != 0
    assert "not available" in bad_version.output
    assert "6.5.1" in bad_version.output and "6.8.0" in bad_version.output

    conflict = runner.invoke(
        app,
        [
            "gen",
            "xtb",
            "mol.xyz",
            "--artifact",
            "xtbcrest",
            "-c",
            "4",
            "-m",
            "8",
            "--xtb-version",
            "6.5.1",
            "--env",
            "XTB_VERSION=6.8.0",
            "--config",
            str(cfg_file),
        ],
    )
    assert conflict.exit_code != 0
    assert "Conflicting values for XTB_VERSION" in conflict.output

    gxtb_res = runner.invoke(
        app,
        [
            "gen",
            "gxtb",
            "mol.xyz",
            "--artifact",
            "xtbcrest",
            "-c",
            "4",
            "-m",
            "8",
            "--config",
            str(cfg_file),
        ],
    )
    assert gxtb_res.exit_code == 0, gxtb_res.output
    assert 'gxtb "$job" > gxtb.output' in (work_dir / "cjobs_mol.sh").read_text()

def test_cli_gen_returns_error_for_invalid_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sw_dir = tmp_path / "sw"
    sw_dir.mkdir()
    (sw_dir / "xtb.sif").write_text("fake container")
    cfg_file = tmp_path / "config.toml"
    cfg = CjobsConfig(
        profiles={"default": ClusterProfile(software_store=SoftwareStoreConfig(local_dir=str(sw_dir)))}
    )
    save_config(cfg, cfg_file)
    work_dir = tmp_path / "calc"
    work_dir.mkdir()
    (work_dir / "mol.xyz").write_text("1\n\nH 0 0 0\n")
    monkeypatch.chdir(work_dir)

    res = runner.invoke(
        app,
        [
            "gen",
            "xtb",
            "mol.xyz",
            "--artifact",
            "xtb.sif",
            "-c",
            "4",
            "-m",
            "8",
            "--env",
            "INVALID",
            "--config",
            str(cfg_file),
        ],
    )
    assert res.exit_code != 0
    assert "KEY=VALUE" in res.output
