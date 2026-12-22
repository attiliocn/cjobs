"""Tests for automated cluster probing (`cjobs probe`)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from cjobs.cli import app
from cjobs.config import load_config
from cjobs.probe import (
    ComputeProbeError,
    ComputeProbeInfo,
    FilesystemInfo,
    LoginNodeInfo,
    PartitionInfo,
    infer_cluster_profile,
    parse_compute_probe_output,
    parse_slurm_sinfo,
    render_compute_probe_script,
    render_markdown_report,
)
from cjobs.probe.report import build_probe_report

runner = CliRunner()


def test_parse_slurm_sinfo() -> None:
    sample = (
        "normal*|12|40|192000|500000|7-00:00:00|(null)\n"
        "gpu|2|32|256000|1000000|3-00:00:00|gpu:a100:2\n"
        "normal*|4|40|192000|500000|7-00:00:00|(null)\n"
    )
    parts = parse_slurm_sinfo(sample)
    assert len(parts) == 2
    assert parts[0].name == "normal"
    assert parts[0].is_default is True
    assert parts[0].cpus_per_node == "40"
    assert parts[1].name == "gpu"
    assert parts[1].gres == "gpu:a100:2"


def test_compute_probe_script_valid_and_runs_locally(tmp_path: Path) -> None:
    out_file = tmp_path / "probe.out"
    scratch_dir = tmp_path / "scratch_sim"
    sentinel_name = ".cjobs_probe_test123"

    for sched in ("slurm", "pbs-pro"):
        script_text = render_compute_probe_script(
            scheduler=sched,  # type: ignore[arg-type]
            output_file=out_file,
            sentinel_name=sentinel_name,
            scratch_base=str(scratch_dir),
            partition="normal",
        )
        script_path = tmp_path / f"probe_{sched}.sh"
        script_path.write_text(script_text, encoding="utf-8")
        check = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True)
        assert check.returncode == 0, check.stderr

    # Execute the generated Slurm probe script locally
    proc = subprocess.run(
        ["bash", str(tmp_path / "probe_slurm.sh")],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert out_file.is_file()
    assert (scratch_dir / sentinel_name).is_file()

    parsed = parse_compute_probe_output(
        out_file.read_text(encoding="utf-8"),
        sentinel_visible_from_login=True,
    )
    assert parsed.hostname != ""
    assert parsed.cpus is not None and parsed.cpus >= 1
    assert parsed.scratch_writable is True
    assert parsed.sentinel_visible_from_login is True


def test_infer_profile_shared_vs_node_local() -> None:
    login = LoginNodeInfo(
        hostname="login01",
        scheduler="slurm",
        partitions=[PartitionInfo(name="normal", is_default=True, nodes="10", cpus_per_node="40")],
        filesystems=[FilesystemInfo(target="/scratch/$USER", exists=False, writable=False)],
        tools={"sbatch": "/usr/bin/sbatch"},
    )

    compute_local = ComputeProbeInfo(
        hostname="c01",
        cpus=40,
        mem_total_mb=192000,
        scratch_path="/scratch/user",
        scratch_fs_type="xfs",
        scratch_writable=True,
        sentinel_visible_from_login=False,
        container_runtime="singularity",
        outbound_internet=False,
    )
    report_local = build_probe_report(login, compute_local)
    prof_local = infer_cluster_profile(report_local)
    assert prof_local.scratch.topology == "node-local"
    assert prof_local.scratch.direct_access is False
    assert prof_local.containers.runtime == "singularity"
    assert prof_local.default_partition == "normal"

    compute_shared = compute_local.model_copy(
        update={"scratch_fs_type": "lustre", "sentinel_visible_from_login": True}
    )
    report_shared = build_probe_report(login, compute_shared)
    prof_shared = infer_cluster_profile(report_shared)
    assert prof_shared.scratch.topology == "shared"
    assert prof_shared.scratch.direct_access is True

    md = render_markdown_report(report_shared)
    assert "# cjobs Cluster Probe Log (`login01`)" in md
    assert "```toml" in md
    assert "[profiles.login01]" in md
    assert "lustre" in md


def test_cli_probe_default_logfile_and_save_profile(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "config.toml"

    # Default run without --output must automatically write both cjobs_probe_<profile>_<YYYYMMDD>_<hash>.{md,json}
    res = runner.invoke(
        app,
        [
            "probe",
            "start",
            "--save-profile",
            "localbox",
            "--config",
            str(cfg_file),
        ],
    )
    assert res.exit_code == 0, res.output
    md_files = list(tmp_path.glob("cjobs_probe_localbox_*_*.md"))
    json_files = list(tmp_path.glob("cjobs_probe_localbox_*_*.json"))
    assert len(md_files) == 1
    assert len(json_files) == 1
    assert md_files[0].stem == json_files[0].stem
    auto_log = md_files[0]
    log_text = auto_log.read_text(encoding="utf-8")
    assert "# cjobs Cluster Probe Log" in log_text
    assert "## Suggested `~/.config/cjobs/config.toml`" in log_text
    assert "[profiles.localbox]" in log_text
    assert "## Login-Node Tools" in log_text
    json_payload = json.loads(json_files[0].read_text(encoding="utf-8"))
    assert "login" in json_payload
    assert "inferred_scratch_topology" in json_payload

    cfg = load_config(cfg_file)
    assert cfg.active_profile == "localbox"
    assert "localbox" in cfg.profiles

    # --no-file must not create a new file
    no_file_dir = tmp_path / "clean"
    no_file_dir.mkdir()
    monkeypatch.chdir(no_file_dir)
    res_nf = runner.invoke(app, ["probe", "start", "--no-file"])
    assert res_nf.exit_code == 0, res_nf.output
    assert list(no_file_dir.iterdir()) == []

    res_json = runner.invoke(app, ["probe", "start", "--json"])
    assert res_json.exit_code == 0, res_json.output
    data = json.loads(res_json.stdout)
    assert "login" in data
    assert "inferred_scratch_topology" in data


def test_cli_probe_runs_compute_by_default_when_scheduler_present(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    fake_login = LoginNodeInfo(
        hostname="headnode",
        scheduler="slurm",
        partitions=[PartitionInfo(name="normal", is_default=True)],
        tools={"sbatch": "/usr/bin/sbatch"},
    )
    fake_compute = ComputeProbeInfo(
        hostname="node01",
        cpus=32,
        mem_total_mb=128000,
        scratch_path="/scratch/user",
        scratch_fs_type="xfs",
        scratch_writable=True,
        sentinel_visible_from_login=False,
        container_runtime="singularity",
        outbound_internet=True,
    )
    called: list[bool] = []

    def _fake_run_compute_probe(**kwargs):
        called.append(True)
        return fake_compute

    monkeypatch.setattr("cjobs.cli.probe_login_node", lambda **kw: fake_login)
    monkeypatch.setattr("cjobs.cli.run_compute_probe", _fake_run_compute_probe)

    res = runner.invoke(app, ["probe", "start"])
    assert res.exit_code == 0, res.output
    assert called == [True]
    md_files = list(tmp_path.glob("cjobs_probe_headnode_*_*.md"))
    json_files = list(tmp_path.glob("cjobs_probe_headnode_*_*.json"))
    assert len(md_files) == 1
    assert len(json_files) == 1
    log_text = md_files[0].read_text(encoding="utf-8")
    assert "## Compute-Node Probe" in log_text
    assert "node01" in log_text

    # --no-compute skips Phase 2 even when a scheduler is present
    called.clear()
    res_nc = runner.invoke(app, ["probe", "start", "--no-compute", "--no-file"])
    assert res_nc.exit_code == 0, res_nc.output
    assert called == []

    # Timeout/error in Phase 2 falls back gracefully to login-node report
    def _failing_probe(**kwargs):
        raise ComputeProbeError("timed out after 10s (cancelled from queue)")

    monkeypatch.setattr("cjobs.cli.run_compute_probe", _failing_probe)
    res_fb = runner.invoke(app, ["probe", "start", "--timeout", "10", "--json"])
    assert res_fb.exit_code == 0, res_fb.output
    fb_data = json.loads(res_fb.stdout)
    assert fb_data["compute"] is None
    assert any("timed out" in n for n in fb_data["notes"])


def test_parse_slurm_scontrol_config_and_nss_notes() -> None:
    from cjobs.probe.login import parse_slurm_scontrol_config

    raw = (
        "TaskPlugin = task/affinity,task/cgroup\n"
        "ProctrackType = proctrack/cgroup\n"
        "DefMemPerCPU = 2000\n"
        "MaxMemPerCPU = 4000\n"
        "UnrelatedKey = ignore_me\n"
    )
    parsed = parse_slurm_scontrol_config(raw)
    assert parsed == {
        "TaskPlugin": "task/affinity,task/cgroup",
        "ProctrackType": "proctrack/cgroup",
        "DefMemPerCPU": "2000",
        "MaxMemPerCPU": "4000",
    }

    login = LoginNodeInfo(
        hostname="mcurie00",
        scheduler="slurm",
        tools={"singularity": "/usr/bin/singularity", "apptainer": "/usr/bin/apptainer"},
        scheduler_config=parsed,
    )
    compute = ComputeProbeInfo(
        hostname="mcurie04",
        uid="4016",
        gid="4016",
        whoami_ok=False,
        getent_passwd_ok=False,
        getent_group_ok=False,
        home_writable=True,
        submit_dir_writable=True,
        container_runtime="singularity",
        container_error="FATAL: unknown userid 4016",
    )
    # Login-only prefers singularity over apptainer (consistent with init)
    assert build_probe_report(login, None).inferred_container_runtime == "singularity"

    report = build_probe_report(login, compute)
    assert any("cgroups" in n for n in report.notes)
    assert any("DefMemPerCPU" in n for n in report.notes)
    assert any("NSS/SSSD" in n for n in report.notes)
    assert any("unknown userid 4016" in n for n in report.notes)

    md = render_markdown_report(report)
    assert "## Scheduler Policy (`scontrol show config`)" in md
    assert "FATAL: unknown userid 4016" in md
    assert "whoami_ok=`False`" in md


def test_cli_probe_probes_all_partitions_by_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    fake_login = LoginNodeInfo(
        hostname="mcurie00",
        scheduler="slurm",
        partitions=[
            PartitionInfo(name="cpu", is_default=True),
            PartitionInfo(name="fat", is_default=False),
            PartitionInfo(name="gpu", is_default=False),
        ],
        tools={"sbatch": "/usr/bin/sbatch"},
    )
    probed: list[str | None] = []

    def _fake_run_compute_probe(*, partition=None, **kwargs):
        probed.append(partition)
        if partition == "gpu":
            raise ComputeProbeError("partition busy")
        return ComputeProbeInfo(
            partition=partition or "",
            hostname=f"{partition}-01",
            cpus=16,
            scratch_path="/scratch/user",
            scratch_fs_type="nfs4",
            scratch_writable=True,
            sentinel_visible_from_login=True,
            container_runtime="singularity",
        )

    monkeypatch.setattr("cjobs.cli.probe_login_node", lambda **kw: fake_login)
    monkeypatch.setattr("cjobs.cli.run_compute_probe", _fake_run_compute_probe)

    res = runner.invoke(app, ["probe", "start", "--json"])
    assert res.exit_code == 0, res.output
    assert probed == ["cpu", "fat", "gpu"]
    data = json.loads(res.stdout)
    assert [c["partition"] for c in data["compute_partitions"]] == ["cpu", "fat"]
    assert data["compute"]["partition"] == "cpu"
    assert any("partition 'gpu'" in n for n in data["notes"])


def test_parse_slurm_partition_idle_cpus_and_skip_zero_idle(
    tmp_path: Path, monkeypatch
) -> None:
    from cjobs.probe.login import parse_slurm_partition_idle_cpus

    sample = (
        "idle|0/80/0/80\n"
        "mix|20/20/0/40\n"
        "drain|0/40/0/40\n"
        "down*|0/40/0/40\n"
    )
    assert parse_slurm_partition_idle_cpus(sample) == 100
    assert parse_slurm_partition_idle_cpus("alloc|40/0/0/40\n") == 0

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    fake_login = LoginNodeInfo(
        hostname="sms",
        scheduler="slurm",
        partitions=[
            PartitionInfo(name="slow"),
            PartitionInfo(name="normal", is_default=True),
        ],
        tools={"sbatch": "/usr/bin/sbatch", "sinfo": "/usr/bin/sinfo"},
    )
    probed: list[str | None] = []

    monkeypatch.setattr("cjobs.cli.probe_login_node", lambda **kw: fake_login)
    monkeypatch.setattr(
        "cjobs.cli.get_slurm_partition_idle_cpus",
        lambda part: 0 if part == "slow" else 40,
    )
    monkeypatch.setattr(
        "cjobs.cli.run_compute_probe",
        lambda *, partition=None, **kw: (
            probed.append(partition)
            or ComputeProbeInfo(partition=partition or "", hostname="c1", container_runtime="singularity")
        ),
    )

    res = runner.invoke(app, ["probe", "start", "--json"])
    assert res.exit_code == 0, res.output
    assert probed == ["normal"]
    data = json.loads(res.stdout)
    assert any("Skipped partition 'slow': 0 idle CPUs" in n for n in data["notes"])


def test_parse_compute_probe_output_strips_ansi_codes() -> None:
    raw = (
        "HOSTNAME=mcurie03\n"
        "CONTAINER_RUNTIME=singularity\n"
        "CONTAINER_VERSION=\n"
        "CONTAINER_ERROR=\x1b[33mWARNING:\x1b[0m unknown userid 4016 "
        "\x1b[31mFATAL:\x1b[0m failed\n"
    )
    parsed = parse_compute_probe_output(raw, partition="cpu")
    assert parsed.container_error == "WARNING: unknown userid 4016 FATAL: failed"
    assert "\x1b[" not in parsed.container_error


def test_probe_gpu_request_and_parsing(tmp_path: Path) -> None:
    out_file = tmp_path / "probe.out"
    cpu_script = render_compute_probe_script(
        scheduler="slurm",
        output_file=out_file,
        sentinel_name=".s",
        partition="cpu",
        request_gpu=False,
    )
    gpu_script = render_compute_probe_script(
        scheduler="slurm",
        output_file=out_file,
        sentinel_name=".s",
        partition="gpu",
        request_gpu=True,
    )
    assert "#SBATCH --gres=gpu:1" not in cpu_script
    assert "#SBATCH --gres=gpu:1" in gpu_script
    assert "nvidia-smi" in gpu_script

    parsed = parse_compute_probe_output(
        "HOSTNAME=mcurie07\n"
        "GPUS=NVIDIA A100-SXM4-40GB, 40960 MiB, 550.54.15\n"
        "GPU_ERROR=\n",
        partition="gpu",
    )
    assert parsed.gpus == "NVIDIA A100-SXM4-40GB, 40960 MiB, 550.54.15"
    assert parsed.gpu_error == ""

    login = LoginNodeInfo(hostname="mcurie00", scheduler="slurm")
    report = build_probe_report(login, compute_partitions=[parsed])
    md = render_markdown_report(report)
    assert "GPUs (`nvidia-smi`)" in md
    assert "NVIDIA A100-SXM4-40GB" in md
