"""Phase 2: Optional lightweight compute-node probe job."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from cjobs.config.models import ContainerRuntime, SchedulerType

from .models import ComputeProbeInfo


class ComputeProbeError(RuntimeError):
    """Raised when the compute-node probe job fails to submit or complete."""


def render_compute_probe_script(
    *,
    scheduler: SchedulerType,
    output_file: Path,
    sentinel_name: str,
    scratch_base: str = "/scratch/$USER",
    partition: str | None = None,
    module_load: list[str] | None = None,
    request_gpu: bool = False,
) -> str:
    """Render a minimal, self-contained Bash probe script for a compute node."""
    lines: list[str] = ["#!/bin/bash"]

    if scheduler == "slurm":
        lines.extend(
            [
                "#SBATCH --job-name=cjobs-probe",
                f"#SBATCH --output={shlex.quote(str(output_file.with_suffix('.stdout')))}",
                "#SBATCH --nodes=1",
                "#SBATCH --ntasks=1",
                "#SBATCH --mem=1G",
                "#SBATCH --time=00:05:00",
            ]
        )
        if partition:
            lines.append(f"#SBATCH --partition={partition}")
        if request_gpu:
            lines.append("#SBATCH --gres=gpu:1")
    else:
        lines.extend(
            [
                "#PBS -N cjobs-probe",
                f"#PBS -o {shlex.quote(str(output_file.with_suffix('.stdout')))}",
                f"#PBS -e {shlex.quote(str(output_file.with_suffix('.stderr')))}",
                "#PBS -l select=1:ncpus=1:mem=1gb",
                "#PBS -l walltime=00:05:00",
            ]
        )
        if partition:
            lines.append(f"#PBS -q {partition}")

    lines.append("")
    for mod in module_load or []:
        lines.append(f"module load {shlex.quote(mod)} 2>/dev/null || true")

    out_q = shlex.quote(str(output_file))
    sentinel_q = shlex.quote(sentinel_name)

    lines.extend(
        [
            f"OUT_FILE={out_q}",
            f'SCRATCH_BASE="{scratch_base}"',
            f"SENTINEL_NAME={sentinel_q}",
            "",
            'HOST_VAL="$(hostname 2>/dev/null || echo unknown)"',
            'CPUS_VAL="$(nproc 2>/dev/null || echo "")"',
            "MEM_VAL=\"$(free -m 2>/dev/null | awk '/^Mem:/ {print $2}')\"",
            "SHM_VAL=\"$(df -Pm /dev/shm 2>/dev/null | awk 'NR==2 {print $2}')\"",
            'ULIMIT_STACK="$(ulimit -s 2>/dev/null || echo unknown)"',
            'TMPDIR_VAL="${TMPDIR:-}"',
            "",
            "SCRATCH_WRITABLE=0",
            'SCRATCH_FS=""',
            'if mkdir -p "$SCRATCH_BASE" 2>/dev/null && touch "$SCRATCH_BASE/$SENTINEL_NAME" 2>/dev/null; then',
            "    SCRATCH_WRITABLE=1",
            '    SCRATCH_FS="$(df -PT "$SCRATCH_BASE" 2>/dev/null | awk \'NR==2 {print $2}\')"',
            "fi",
            "",
            'CT_RUNTIME="none"',
            'CT_VERSION=""',
            'CT_ERROR=""',
            "if command -v singularity >/dev/null 2>&1; then",
            '    CT_RUNTIME="singularity"',
            '    CT_RAW="$(singularity --version 2>&1)" && CT_VERSION="$CT_RAW" || CT_ERROR="$CT_RAW"',
            "elif command -v apptainer >/dev/null 2>&1; then",
            '    CT_RUNTIME="apptainer"',
            '    CT_RAW="$(apptainer --version 2>&1)" && CT_VERSION="$CT_RAW" || CT_ERROR="$CT_RAW"',
            "fi",
            'CT_VERSION="$(printf \'%s\' "$CT_VERSION" | tr \'\\n\\r\' \'  \')"',
            'CT_ERROR="$(printf \'%s\' "$CT_ERROR" | tr \'\\n\\r\' \'  \')"',
            "",
            'GPUS_VAL=""',
            'GPU_ERROR=""',
            "if command -v nvidia-smi >/dev/null 2>&1; then",
            '    if GPU_RAW="$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1)"; then',
            '        GPUS_VAL="$(printf \'%s\' "$GPU_RAW" | tr \'\\n\\r\' \'; \' | sed \'s/[; ]*$//\')"',
            "    else",
            '        GPU_ERROR="$(printf \'%s\' "$GPU_RAW" | tr \'\\n\\r\' \'  \')"',
            "    fi",
            "fi",
            "",
            'UID_VAL="$(id -u 2>/dev/null || echo "")"',
            'GID_VAL="$(id -g 2>/dev/null || echo "")"',
            'ENV_USER="${USER:-}"',
            'ENV_HOME="${HOME:-}"',
            'WHOAMI_OK=0; whoami >/dev/null 2>&1 && WHOAMI_OK=1',
            'GETENT_PASSWD_OK=0; command -v getent >/dev/null 2>&1 && getent passwd "$UID_VAL" >/dev/null 2>&1 && GETENT_PASSWD_OK=1',
            'GETENT_GROUP_OK=0; command -v getent >/dev/null 2>&1 && getent group "$GID_VAL" >/dev/null 2>&1 && GETENT_GROUP_OK=1',
            "",
            "HOME_WRITABLE=0",
            'if [[ -n "$HOME" && -d "$HOME" ]]; then',
            f'    touch "$HOME/{sentinel_name}" 2>/dev/null && {{ HOME_WRITABLE=1; rm -f "$HOME/{sentinel_name}" 2>/dev/null || true; }}',
            "fi",
            'SUBMIT_DIR_VAL="${SLURM_SUBMIT_DIR:-${PBS_O_WORKDIR:-$PWD}}"',
            "SUBMIT_DIR_WRITABLE=0",
            'if [[ -n "$SUBMIT_DIR_VAL" && -d "$SUBMIT_DIR_VAL" ]]; then',
            f'    touch "$SUBMIT_DIR_VAL/{sentinel_name}" 2>/dev/null && {{ SUBMIT_DIR_WRITABLE=1; rm -f "$SUBMIT_DIR_VAL/{sentinel_name}" 2>/dev/null || true; }}',
            "fi",
            "",
            'INET_VAL="unknown"',
            "if command -v curl >/dev/null 2>&1; then",
            "    if curl -sI --connect-timeout 3 --max-time 5 https://pypi.org >/dev/null 2>&1; then",
            '        INET_VAL="true"',
            "    else",
            '        INET_VAL="false"',
            "    fi",
            "fi",
            "",
            'cat > "$OUT_FILE" <<EOF',
            "HOSTNAME=$HOST_VAL",
            "CPUS=$CPUS_VAL",
            "MEM_TOTAL_MB=$MEM_VAL",
            "SHM_SIZE_MB=$SHM_VAL",
            "TMPDIR=$TMPDIR_VAL",
            "SCRATCH_PATH=$SCRATCH_BASE",
            "SCRATCH_FS_TYPE=$SCRATCH_FS",
            "SCRATCH_WRITABLE=$SCRATCH_WRITABLE",
            "HOME_WRITABLE=$HOME_WRITABLE",
            "SUBMIT_DIR_WRITABLE=$SUBMIT_DIR_WRITABLE",
            "CONTAINER_RUNTIME=$CT_RUNTIME",
            "CONTAINER_VERSION=$CT_VERSION",
            "CONTAINER_ERROR=$CT_ERROR",
            "GPUS=$GPUS_VAL",
            "GPU_ERROR=$GPU_ERROR",
            "UID=$UID_VAL",
            "GID=$GID_VAL",
            "ENV_USER=$ENV_USER",
            "ENV_HOME=$ENV_HOME",
            "WHOAMI_OK=$WHOAMI_OK",
            "GETENT_PASSWD_OK=$GETENT_PASSWD_OK",
            "GETENT_GROUP_OK=$GETENT_GROUP_OK",
            "OUTBOUND_INTERNET=$INET_VAL",
            "ULIMIT_STACK=$ULIMIT_STACK",
            "EOF",
            "",
            "exit 0",
            "",
        ]
    )
    return "\n".join(lines)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text).strip()


def _to_int(value: str) -> int | None:
    try:
        return int(value.strip())
    except (ValueError, AttributeError):
        return None


def _to_bool_flag(value: str | None) -> bool | None:
    if value is None or value == "":
        return None
    if value == "1":
        return True
    if value == "0":
        return False
    return None


def _refresh_dir_cache(directory: Path) -> None:
    """Force NFS directory entry cache revalidation before stat/is_file checks."""
    try:
        os.listdir(directory)
    except OSError:
        pass


def _read_sacct_summary(job_id: str) -> str:
    if not shutil.which("sacct"):
        return ""
    try:
        proc = subprocess.run(
            [
                "sacct",
                "-j",
                job_id,
                "--format=JobID,State,ExitCode,Elapsed,NodeList,Reason",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def _read_tail(path: Path, max_lines: int = 20) -> str:
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-max_lines:]).strip()


def parse_compute_probe_output(
    text: str,
    *,
    sentinel_visible_from_login: bool | None = None,
    partition: str = "",
) -> ComputeProbeInfo:
    """Parse KEY=VALUE output written by the compute-node probe script."""
    kv: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        kv[k.strip()] = v.strip()

    raw_rt = kv.get("CONTAINER_RUNTIME", "none").lower()
    rt: ContainerRuntime = raw_rt if raw_rt in ("apptainer", "singularity", "none") else "none"  # type: ignore[assignment]

    raw_inet = kv.get("OUTBOUND_INTERNET", "unknown").lower()
    inet: bool | None = True if raw_inet == "true" else (False if raw_inet == "false" else None)

    return ComputeProbeInfo(
        partition=partition,
        hostname=kv.get("HOSTNAME", ""),
        cpus=_to_int(kv.get("CPUS", "")),
        mem_total_mb=_to_int(kv.get("MEM_TOTAL_MB", "")),
        shm_size_mb=_to_int(kv.get("SHM_SIZE_MB", "")),
        tmpdir=kv.get("TMPDIR", ""),
        scratch_path=kv.get("SCRATCH_PATH", ""),
        scratch_fs_type=kv.get("SCRATCH_FS_TYPE", "").lower(),
        scratch_writable=kv.get("SCRATCH_WRITABLE") == "1",
        sentinel_visible_from_login=sentinel_visible_from_login,
        container_runtime=rt,
        container_version=_strip_ansi(kv.get("CONTAINER_VERSION", "")),
        container_error=_strip_ansi(kv.get("CONTAINER_ERROR", "")),
        gpus=_strip_ansi(kv.get("GPUS", "")),
        gpu_error=_strip_ansi(kv.get("GPU_ERROR", "")),
        outbound_internet=inet,
        ulimit_stack=kv.get("ULIMIT_STACK", ""),
        uid=kv.get("UID", ""),
        gid=kv.get("GID", ""),
        env_user=kv.get("ENV_USER", ""),
        env_home=kv.get("ENV_HOME", ""),
        whoami_ok=_to_bool_flag(kv.get("WHOAMI_OK")),
        getent_passwd_ok=_to_bool_flag(kv.get("GETENT_PASSWD_OK")),
        getent_group_ok=_to_bool_flag(kv.get("GETENT_GROUP_OK")),
        home_writable=_to_bool_flag(kv.get("HOME_WRITABLE")),
        submit_dir_writable=_to_bool_flag(kv.get("SUBMIT_DIR_WRITABLE")),
    )


def _is_job_active(scheduler: SchedulerType, job_id: str) -> bool:
    if scheduler == "slurm":
        if not shutil.which("squeue"):
            return True
        proc = subprocess.run(
            ["squeue", "-h", "-j", job_id, "-o", "%T"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    if not shutil.which("qstat"):
        return True
    proc = subprocess.run(
        ["qstat", job_id],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return proc.returncode == 0


def _cancel_job(scheduler: SchedulerType, job_id: str) -> None:
    cancel_bin = "scancel" if scheduler == "slurm" else "qdel"
    if shutil.which(cancel_bin):
        try:
            subprocess.run([cancel_bin, job_id], capture_output=True, timeout=5, check=False)
        except OSError:
            pass


def run_compute_probe(
    *,
    scheduler: SchedulerType,
    work_dir: Path,
    scratch_base: str = "/scratch/$USER",
    partition: str | None = None,
    module_load: list[str] | None = None,
    request_gpu: bool = False,
    timeout_seconds: int = 60,
    on_status: Callable[[str], None] | None = None,
) -> ComputeProbeInfo:
    """Submit a tiny non-blocking probe job, stream live progress, and cancel on timeout/Ctrl+C."""
    submit_bin = "sbatch" if scheduler == "slurm" else "qsub"
    if not shutil.which(submit_bin):
        raise ComputeProbeError(
            f"Scheduler command '{submit_bin}' not found in PATH; cannot run compute-node probe."
        )

    def _emit(msg: str) -> None:
        if on_status is not None:
            on_status(msg)

    probe_id = uuid.uuid4().hex[:8]
    sentinel_name = f".cjobs_probe_{probe_id}"
    script_path = work_dir / f".cjobs_probe_{probe_id}.sh"
    out_path = work_dir / f".cjobs_probe_{probe_id}.out"

    script_text = render_compute_probe_script(
        scheduler=scheduler,
        output_file=out_path,
        sentinel_name=sentinel_name,
        scratch_base=scratch_base,
        partition=partition,
        module_load=module_load,
        request_gpu=request_gpu,
    )
    script_path.write_text(script_text, encoding="utf-8")
    script_path.chmod(0o755)

    job_id: str | None = None
    try:
        if scheduler == "slurm":
            cmd = ["sbatch", "--parsable"]
            if partition:
                cmd.extend(["--partition", partition])
            cmd.append(str(script_path))
        else:
            cmd = ["qsub"]
            if partition:
                cmd.extend(["-q", partition])
            cmd.append(str(script_path))

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
        if proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise ComputeProbeError(f"Compute probe submission failed: {err}")

        raw_id = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ""
        job_id = raw_id.split(";", 1)[0].strip() if raw_id else None
        _emit(
            f"Submitted compute probe job {job_id or '(unknown id)'} via {submit_bin}; "
            f"waiting up to {timeout_seconds}s (Ctrl+C to skip compute probe)..."
        )

        start = time.monotonic()
        last_report = start
        try:
            while not out_path.is_file():
                _refresh_dir_cache(work_dir)
                if out_path.is_file():
                    break
                elapsed = int(time.monotonic() - start)
                if elapsed >= timeout_seconds:
                    if job_id:
                        _cancel_job(scheduler, job_id)
                    raise ComputeProbeError(
                        f"Compute probe job {job_id or ''} timed out after {timeout_seconds}s "
                        "(cancelled from queue)."
                    )
                if job_id and elapsed >= 3 and not _is_job_active(scheduler, job_id):
                    # Revalidate NFS directory entries for up to 10s after job exits
                    for _ in range(10):
                        time.sleep(1.0)
                        _refresh_dir_cache(work_dir)
                        if out_path.is_file():
                            break
                    if not out_path.is_file():
                        details: list[str] = []
                        stdout_tail = _read_tail(out_path.with_suffix(".stdout"))
                        stderr_tail = _read_tail(out_path.with_suffix(".stderr"))
                        if stdout_tail:
                            details.append(f"stdout tail:\n{stdout_tail}")
                        if stderr_tail:
                            details.append(f"stderr tail:\n{stderr_tail}")
                        if scheduler == "slurm":
                            sacct_out = _read_sacct_summary(job_id)
                            if sacct_out:
                                details.append(f"sacct:\n{sacct_out}")
                        extra = ("\n" + "\n".join(details)) if details else ""
                        raise ComputeProbeError(
                            f"Compute probe job {job_id} finished without writing output file.{extra}"
                        )
                    break
                if time.monotonic() - last_report >= 5.0:
                    _emit(
                        f"Waiting for compute probe job {job_id or ''}... ({elapsed}s / {timeout_seconds}s)"
                    )
                    last_report = time.monotonic()
                time.sleep(1.0)
        except KeyboardInterrupt as exc:
            if job_id:
                _emit(f"Interrupted; cancelling compute probe job {job_id}...")
                _cancel_job(scheduler, job_id)
            raise ComputeProbeError("Compute probe cancelled by user.") from exc

        _emit(f"Compute probe job {job_id or ''} completed.")
        raw_output = out_path.read_text(encoding="utf-8", errors="replace")
        prelim = parse_compute_probe_output(raw_output)

        sentinel_visible: bool | None = None
        if prelim.scratch_writable and prelim.scratch_path:
            scratch_dir_path = Path(prelim.scratch_path)
            _refresh_dir_cache(scratch_dir_path)
            sentinel_path = scratch_dir_path / sentinel_name
            if sentinel_path.exists():
                sentinel_visible = True
                try:
                    sentinel_path.unlink()
                except OSError:
                    pass
            else:
                sentinel_visible = False

        return parse_compute_probe_output(
            raw_output,
            sentinel_visible_from_login=sentinel_visible,
            partition=partition or "",
        )
    finally:
        for temp_file in (
            script_path,
            out_path,
            out_path.with_suffix(".stdout"),
            out_path.with_suffix(".stderr"),
        ):
            try:
                temp_file.unlink(missing_ok=True)
            except OSError:
                pass
