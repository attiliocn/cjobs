"""Slurm scheduler backend."""

from __future__ import annotations

from .base import SchedulerBackend


class SlurmBackend(SchedulerBackend):
    def __init__(self) -> None:
        super().__init__(
            name="slurm",
            submit_cmd="sbatch",
            job_id_var="SLURM_JOB_ID",
            array_task_var="SLURM_ARRAY_TASK_ID",
            array_job_var="SLURM_ARRAY_JOB_ID",
            submit_dir_var="SLURM_SUBMIT_DIR",
            header_template="partials/slurm_header.sh.j2",
        )

    def build_submit_args(self, script_path: str, *, partition: str | None = None) -> list[str]:
        cmd = [self.submit_cmd]
        if partition:
            cmd.extend(["--partition", partition])
        cmd.append(script_path)
        return cmd
