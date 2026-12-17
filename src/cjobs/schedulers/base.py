"""Base scheduler backend abstraction."""

from __future__ import annotations

from dataclasses import dataclass


def format_walltime_hhmmss(hours: float) -> str:
    """Convert fractional hours to HH:MM:SS string."""
    if hours <= 0:
        raise ValueError("Walltime hours must be positive")
    total_seconds = int(round(hours * 3600))
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


@dataclass(frozen=True)
class SchedulerBackend:
    name: str
    submit_cmd: str
    job_id_var: str
    array_task_var: str
    array_job_var: str
    submit_dir_var: str
    header_template: str

    def build_submit_args(self, script_path: str, *, partition: str | None = None) -> list[str]:
        raise NotImplementedError
