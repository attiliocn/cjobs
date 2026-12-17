"""Job script generation and fail-fast validation."""

from .builder import GeneratedBatch, GenerationError, JobSpec, generate_jobs

__all__ = [
    "GeneratedBatch",
    "GenerationError",
    "JobSpec",
    "generate_jobs",
]
