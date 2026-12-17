"""Scheduler backends (Slurm and PBS Pro)."""

from .base import SchedulerBackend, format_walltime_hhmmss
from .pbs import PbsProBackend
from .slurm import SlurmBackend

BACKENDS: dict[str, SchedulerBackend] = {
    "slurm": SlurmBackend(),
    "pbs-pro": PbsProBackend(),
}


def get_scheduler_backend(name: str) -> SchedulerBackend:
    if name not in BACKENDS:
        supported = ", ".join(sorted(BACKENDS))
        raise ValueError(f"Unsupported scheduler '{name}'. Supported: {supported}")
    return BACKENDS[name]


__all__ = [
    "BACKENDS",
    "PbsProBackend",
    "SchedulerBackend",
    "SlurmBackend",
    "format_walltime_hhmmss",
    "get_scheduler_backend",
]
