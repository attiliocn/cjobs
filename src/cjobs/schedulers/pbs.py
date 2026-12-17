"""PBS Pro scheduler backend."""

from __future__ import annotations

from .base import SchedulerBackend


class PbsProBackend(SchedulerBackend):
    def __init__(self) -> None:
        super().__init__(
            name="pbs-pro",
            submit_cmd="qsub",
            job_id_var="PBS_JOBID",
            array_task_var="PBS_ARRAY_INDEX",
            array_job_var="PBS_JOBID",
            submit_dir_var="PBS_O_WORKDIR",
            header_template="partials/pbs_header.sh.j2",
        )

    def build_submit_args(self, script_path: str, *, partition: str | None = None) -> list[str]:
        cmd = [self.submit_cmd]
        if partition:
            cmd.extend(["-q", partition])
        cmd.append(script_path)
        return cmd
