"""Level-2 local Bash runtime tests: staging, trap/SIGTERM shutdown, archiving, and cleanup."""

from __future__ import annotations

import os
import signal
import subprocess
import tarfile
import time
from pathlib import Path

from cjobs.config import ClusterProfile, ContainerConfig, ScratchConfig, SoftwareStoreConfig
from cjobs.generator import JobSpec, generate_jobs
from cjobs.software import ResolvedArtifact


def _make_fake_orca_binary(path: Path, body: str) -> Path:
    path.write_text("#!/bin/bash\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_profile(tmp_path: Path) -> tuple[ClusterProfile, Path]:
    scratch_root = tmp_path / "fake_scratch"
    sw_dir = tmp_path / "home_software"
    sw_dir.mkdir(exist_ok=True)
    profile = ClusterProfile(
        scheduler="slurm",
        scratch=ScratchConfig(
            base_dir=str(scratch_root),
            jobs_subdir="jobs",
            topology="node-local",
            direct_access=True,
        ),
        containers=ContainerConfig(runtime="none"),
        software_store=SoftwareStoreConfig(local_dir=str(sw_dir)),
    )
    return profile, scratch_root


def test_runtime_success_archives_and_deletes_staged_binary(tmp_path: Path) -> None:
    profile, scratch_root = _make_profile(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    inp = work_dir / "water.inp"
    inp.write_text("! pal2\n%maxcore 2000\n")

    fake_orca = _make_fake_orca_binary(
        tmp_path / "home_software" / "fake-orca",
        'echo "Running $1"\n'
        'echo "FINAL SINGLE POINT ENERGY -76.123"\n'
        'echo "****ORCA TERMINATED NORMALLY****"\n'
        'echo "checkpoint" > water.gbw\n'
        "exit 0\n",
    )

    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=ResolvedArtifact(alias="orca", software="orca", kind="binary", path=fake_orca),
        software="orca",
        mode="single",
        inputs=[inp],
        work_dir=work_dir,
        job_name="water",
        nodes=1,
        ntasks=2,
        mem_gb=8,
        walltime_hours=1.0,
    )
    batch = generate_jobs(spec)
    script = batch.scripts[0]

    env = os.environ.copy()
    env.update(
        {
            "SLURM_JOB_ID": "101",
            "SLURM_SUBMIT_DIR": str(work_dir),
        }
    )
    proc = subprocess.run(
        ["bash", str(script)], cwd=work_dir, env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"

    archive = work_dir / "water_101.tar.gz"
    assert archive.is_file()
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getnames()
    assert "water/water.out" in members
    assert "water/water.gbw" in members
    assert not any("fake-orca" in m for m in members)

    # Scratch exeDir (including staged binary) must be completely gone
    assert not (scratch_root / "jobs" / "101").exists()
    # Original binary in $HOME must still exist untouched
    assert fake_orca.is_file()


def test_runtime_failure_strips_orca_temporaries_and_creates_failed_archive(tmp_path: Path) -> None:
    profile, scratch_root = _make_profile(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    inp = work_dir / "mol.inp"
    inp.write_text("! pal2\n%maxcore 2000\n")

    fake_orca = _make_fake_orca_binary(
        tmp_path / "home_software" / "fake-orca-fail",
        'echo "ORCA crashed with OOM"\n'
        'echo "huge" > mol.tmp\n'
        'echo "huge" > mol.bas0\n'
        'echo "huge" > mol.PAUX.tmp\n'
        'echo "huge" > mol.densities\n'
        'echo "keep" > mol.gbw\n'
        "exit 137\n",
    )

    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=ResolvedArtifact(alias=None, software="orca", kind="binary", path=fake_orca),
        software="orca",
        mode="single",
        inputs=[inp],
        work_dir=work_dir,
        job_name="mol",
        nodes=1,
        ntasks=2,
        mem_gb=8,
        walltime_hours=1.0,
    )
    script = generate_jobs(spec).scripts[0]
    env = {**os.environ, "SLURM_JOB_ID": "102", "SLURM_SUBMIT_DIR": str(work_dir)}
    proc = subprocess.run(
        ["bash", str(script)], cwd=work_dir, env=env, capture_output=True, text=True
    )
    assert proc.returncode != 0

    archive = work_dir / "mol_102_failed.tar.gz"
    assert archive.is_file()
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getnames()
    assert "mol/mol.out" in members
    assert "mol/mol.gbw" in members
    assert "mol/mol.tmp" not in members
    assert "mol/mol.bas0" not in members
    assert "mol/mol.PAUX.tmp" not in members
    assert "mol/mol.densities" not in members
    assert not (scratch_root / "jobs" / "102").exists()


def test_runtime_sigterm_trap_stops_child_archives_and_cleans_scratch(tmp_path: Path) -> None:
    profile, scratch_root = _make_profile(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    inp = work_dir / "long.inp"
    inp.write_text("! pal2\n%maxcore 2000\n")
    started_marker = tmp_path / "started.flag"

    fake_orca = _make_fake_orca_binary(
        tmp_path / "home_software" / "fake-orca-sleep",
        "trap 'echo \"saved_restart\" > long.gbw; exit 143' TERM\n"
        'echo "started" > long.tmp\n'
        f'touch "{started_marker}"\n'
        "sleep 30 &\n"
        "wait $!\n",
    )

    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=ResolvedArtifact(alias=None, software="orca", kind="binary", path=fake_orca),
        software="orca",
        mode="single",
        inputs=[inp],
        work_dir=work_dir,
        job_name="long",
        nodes=1,
        ntasks=2,
        mem_gb=8,
        walltime_hours=1.0,
    )
    script = generate_jobs(spec).scripts[0]
    env = {
        **os.environ,
        "SLURM_JOB_ID": "103",
        "SLURM_SUBMIT_DIR": str(work_dir),
        "CJOBS_SHUTDOWN_GRACE": "5",
    }
    proc = subprocess.Popen(
        ["bash", str(script)],
        cwd=work_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 5.0
    while not started_marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert started_marker.exists(), "Fake ORCA did not start in time"

    proc.send_signal(signal.SIGTERM)
    stdout, stderr = proc.communicate(timeout=10)
    assert proc.returncode != 0, f"Expected non-zero after SIGTERM:\n{stdout}\n{stderr}"

    archive = work_dir / "long_103_failed.tar.gz"
    assert archive.is_file()
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getnames()
    assert "long/long.gbw" in members
    assert "long/long.tmp" not in members
    assert not (scratch_root / "jobs" / "103").exists()


def test_runtime_tar_failure_preserves_scratch_and_removes_partial_archive(tmp_path: Path) -> None:
    profile, scratch_root = _make_profile(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    inp = work_dir / "safe.inp"
    inp.write_text("! pal2\n%maxcore 2000\n")

    fake_orca = _make_fake_orca_binary(
        tmp_path / "home_software" / "fake-orca-ok",
        'echo "****ORCA TERMINATED NORMALLY****"\nexit 0\n',
    )
    fake_bin_dir = tmp_path / "fake_bin"
    fake_bin_dir.mkdir()
    fake_tar = fake_bin_dir / "tar"
    fake_tar.write_text("#!/bin/bash\nexit 2\n", encoding="utf-8")
    fake_tar.chmod(0o755)

    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=ResolvedArtifact(alias=None, software="orca", kind="binary", path=fake_orca),
        software="orca",
        mode="single",
        inputs=[inp],
        work_dir=work_dir,
        job_name="safe",
        nodes=1,
        ntasks=2,
        mem_gb=8,
        walltime_hours=1.0,
    )
    script = generate_jobs(spec).scripts[0]
    env = {
        **os.environ,
        "PATH": f"{fake_bin_dir}:{os.environ['PATH']}",
        "SLURM_JOB_ID": "104",
        "SLURM_SUBMIT_DIR": str(work_dir),
    }
    proc = subprocess.run(
        ["bash", str(script)], cwd=work_dir, env=env, capture_output=True, text=True
    )
    assert proc.returncode != 0
    assert not (work_dir / "safe_104.tar.gz").exists()
    # Critical safety invariant: scratch MUST be preserved when tar fails!
    assert (scratch_root / "jobs" / "104" / "safe" / "safe.out").is_file()


def test_runtime_sequential_mode_runs_and_archives_multiple_inputs(tmp_path: Path) -> None:
    profile, scratch_root = _make_profile(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    inp1 = work_dir / "w1.inp"
    inp2 = work_dir / "w2.inp"
    inp1.write_text("! pal2\n%maxcore 2000\n")
    inp2.write_text("! pal2\n%maxcore 2000\n")

    fake_orca = _make_fake_orca_binary(
        tmp_path / "home_software" / "fake-orca-sequential",
        'echo "ORCA TERMINATED NORMALLY"\nexit 0\n',
    )
    spec = JobSpec(
        profile_name="default",
        profile=profile,
        artifact=ResolvedArtifact(alias=None, software="orca", kind="binary", path=fake_orca),
        software="orca",
        mode="sequential",
        inputs=[inp1, inp2],
        work_dir=work_dir,
        job_name="mass",
        nodes=1,
        ntasks=2,
        mem_gb=8,
        walltime_hours=1.0,
    )
    script = generate_jobs(spec).scripts[0]
    env = {**os.environ, "SLURM_JOB_ID": "105", "SLURM_SUBMIT_DIR": str(work_dir)}
    proc = subprocess.run(
        ["bash", str(script)], cwd=work_dir, env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert (work_dir / "w1_105.tar.gz").is_file()
    assert (work_dir / "w2_105.tar.gz").is_file()
    assert not (scratch_root / "jobs" / "105").exists()
