"""Render scheduler job scripts with Jinja2 and perform fail-fast validation."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from jinja2 import Environment, PackageLoader

from cjobs import __version__
from cjobs.config.models import ClusterProfile
from cjobs.parsers.orca import natural_sort_key
from cjobs.schedulers import format_walltime_hhmmss, get_scheduler_backend
from cjobs.software.manager import ResolvedArtifact
from cjobs.software.recipes import get_recipe

JobMode = Literal["single", "array", "sequential"]
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SAFE_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class GenerationError(ValueError):
    """Raised when a job specification fails validation."""


@dataclass(frozen=True)
class JobSpec:
    profile_name: str
    profile: ClusterProfile
    artifact: ResolvedArtifact
    software: str
    mode: JobMode
    inputs: list[Path]
    work_dir: Path
    job_name: str
    nodes: int
    ntasks: int
    mem_gb: int
    walltime_hours: float
    partition: str | None = None
    extra_flags: str = ""
    standalone: bool = False
    additional_files: list[tuple[str, str]] = field(default_factory=list)
    additional_dirs: list[str] = field(default_factory=list)
    scheduler_options: list[str] = field(default_factory=list)
    env_vars: dict[str, str] = field(default_factory=dict)
    use_input: bool = False


def parse_env_var(raw: str) -> tuple[str, str]:
    """Parse and validate a KEY=VALUE string for `--env`."""
    if "\n" in raw or "\r" in raw or "\x00" in raw:
        raise GenerationError("Invalid --env entry: must not contain newlines or NUL characters.")
    if "=" not in raw:
        raise GenerationError(f"Invalid --env entry '{raw}': expected KEY=VALUE format.")
    key, value = raw.split("=", 1)
    key = key.strip()
    if not _SAFE_ENV_KEY_RE.match(key):
        raise GenerationError(
            f"Invalid --env variable name '{key}': use only letters, digits, and '_'."
        )
    return key, value


def validate_scheduler_option(raw: str) -> str:
    """Validate a raw pass-through directive for #SBATCH / #PBS headers."""
    if "\n" in raw or "\r" in raw or "\x00" in raw:
        raise GenerationError(
            "Invalid scheduler option: must not contain newlines or NUL characters."
        )
    opt = raw.strip()
    if not opt:
        raise GenerationError("Invalid scheduler option: value cannot be empty.")
    upper = opt.upper()
    if upper.startswith("#SBATCH") or upper.startswith("#PBS"):
        raise GenerationError(
            f"Invalid scheduler option '{opt}': omit the '#SBATCH'/'#PBS' prefix "
            "(cjobs adds it automatically)."
        )
    if not opt.startswith("-"):
        raise GenerationError(
            f"Invalid scheduler option '{opt}': directive must start with '-' "
            "(e.g. '--account=chem' for Slurm or '-A chem' for PBS)."
        )
    return opt


@dataclass(frozen=True)
class GeneratedBatch:
    scripts: list[Path]
    csv_file: Path | None
    rendered_contents: dict[Path, str]


def _make_jinja_env() -> Environment:
    env = Environment(
        loader=PackageLoader("cjobs.generator", "templates"),
        keep_trailing_newline=True,
        trim_blocks=False,
        lstrip_blocks=False,
        comment_start_string="{##",
        comment_end_string="##}",
    )
    env.filters["shell_quote"] = shlex.quote
    return env


def _validate_spec(spec: JobSpec) -> None:
    if not _SAFE_NAME_RE.match(spec.job_name):
        raise GenerationError(
            f"Invalid job name '{spec.job_name}'. Use only letters, digits, '.', '_' and '-'."
        )
    if not spec.inputs:
        raise GenerationError("At least one input file is required.")
    if spec.nodes < 1:
        raise GenerationError("nodes must be >= 1.")
    if spec.nodes > 1 and not spec.profile.multinode_supported:
        raise GenerationError(
            f"Multi-node jobs (--nodes={spec.nodes}) are disabled on profile '{spec.profile_name}' "
            f"(scratch.topology={spec.profile.scratch.topology}, multinode_supported=false)."
        )
    if spec.ntasks < 1:
        raise GenerationError("ntasks/cores must be >= 1.")
    if spec.mem_gb < 1:
        raise GenerationError("mem_gb must be >= 1.")
    if spec.walltime_hours <= 0:
        raise GenerationError("walltime_hours must be > 0.")
    if spec.artifact.kind == "container" and spec.profile.containers.runtime == "none":
        raise GenerationError(
            f"Artifact '{spec.artifact.path.name}' is a container, but profile '{spec.profile_name}' "
            "has containers.runtime='none'."
        )
    for inp in spec.inputs:
        if not _SAFE_NAME_RE.match(inp.name):
            raise GenerationError(
                f"Invalid input filename '{inp.name}'. Use only letters, digits, '.', '_' and '-'."
            )
        if not inp.is_file():
            raise GenerationError(f"Input file not found: {inp}")
    for opt in spec.scheduler_options:
        validate_scheduler_option(opt)
    for dname in spec.additional_dirs:
        if not dname.strip() or "\n" in dname or "\r" in dname or "\x00" in dname:
            raise GenerationError(f"Invalid directory name for --send-dir: '{dname}'.")
    for env_key, env_val in spec.env_vars.items():
        if not _SAFE_ENV_KEY_RE.match(env_key):
            raise GenerationError(f"Invalid environment variable name: '{env_key}'.")
        if "\n" in env_val or "\r" in env_val or "\x00" in env_val:
            raise GenerationError(
                f"Invalid value for environment variable '{env_key}': must not contain newlines or NUL."
            )


def _write_csv(csv_path: Path, input_names: list[str]) -> None:
    lines = [f"{idx},{name}\n" for idx, name in enumerate(input_names, start=1)]
    csv_path.write_text("".join(lines), encoding="utf-8")


def generate_jobs(spec: JobSpec, *, write_files: bool = True) -> GeneratedBatch:
    """Validate spec, render Jinja2 job script(s), and optionally write them to disk."""
    _validate_spec(spec)

    sorted_inputs = sorted(spec.inputs, key=lambda p: natural_sort_key(p.name))
    input_names = [p.name for p in sorted_inputs]

    backend = get_scheduler_backend(spec.profile.scheduler)
    recipe = get_recipe(spec.software)
    env = _make_jinja_env()
    template = env.get_template("job.sh.j2")

    walltime = format_walltime_hhmmss(spec.walltime_hours)
    partition = spec.partition if spec.partition is not None else spec.profile.default_partition
    num_threads = 1 if recipe.mpi_single_threaded else spec.ntasks
    launch_command = recipe.build_launch_command(
        kind=spec.artifact.kind,
        container_runtime=spec.profile.containers.runtime,
        invoke_mode=spec.artifact.invoke_mode,
        extra_flags=spec.extra_flags,
        standalone=spec.standalone,
        num_threads=num_threads,
        use_input=spec.use_input,
    )

    base_context = {
        "cjobs_version": __version__,
        "profile_name": spec.profile_name,
        "scheduler": backend.name,
        "header_template": backend.header_template,
        "job_id_var": backend.job_id_var,
        "array_task_var": backend.array_task_var,
        "submit_dir_var": backend.submit_dir_var,
        "software": recipe.name,
        "mode": spec.mode,
        "nodes": spec.nodes,
        "ntasks": spec.ntasks,
        "mem_gb": spec.mem_gb,
        "walltime": walltime,
        "partition": partition,
        "local_dir": str(spec.work_dir.resolve()),
        "scratch_base_dir": spec.profile.scratch.base_dir.rstrip("/"),
        "scratch_jobs_subdir": spec.profile.scratch.jobs_subdir.strip("/"),
        "artifact_path": str(spec.artifact.path),
        "artifact_kind": spec.artifact.kind,
        "module_load": list(spec.profile.containers.module_load),
        "additional_files": list(spec.additional_files),
        "additional_dirs": [d.strip().rstrip("/") for d in spec.additional_dirs],
        "scheduler_options": [validate_scheduler_option(opt) for opt in spec.scheduler_options],
        "env_vars": dict(spec.env_vars),
        "needs_gauss_scrdir": recipe.needs_gauss_scrdir,
        "num_threads": num_threads,
        "mpi_single_threaded": recipe.mpi_single_threaded,
        "omp_stacksize": recipe.omp_stacksize,
        "launch_command": launch_command,
        "success_marker": recipe.success_marker,
        "marker_file": recipe.marker_file,
        "failure_cleanup_globs": list(recipe.failure_cleanup_globs),
    }

    scripts: list[Path] = []
    rendered_contents: dict[Path, str] = {}
    csv_path: Path | None = None

    if spec.mode == "single":
        for inp in sorted_inputs:
            stem = inp.stem
            script_name = f"cjobs_{stem}.sh"
            script_path = spec.work_dir / script_name
            ctx = {
                **base_context,
                "job_name": stem if len(sorted_inputs) > 1 else spec.job_name,
                "num_inputs": 1,
                "csv_filename": None,
                "single_input": inp.name,
            }
            content = template.render(**ctx)
            scripts.append(script_path)
            rendered_contents[script_path] = content
            if write_files:
                script_path.write_text(content, encoding="utf-8")
                script_path.chmod(0o755)
    else:
        csv_filename = f"cjobs_{spec.job_name}.csv"
        csv_path = spec.work_dir / csv_filename
        script_path = spec.work_dir / f"cjobs_{spec.job_name}.sh"
        ctx = {
            **base_context,
            "job_name": spec.job_name,
            "num_inputs": len(input_names),
            "csv_filename": csv_filename,
            "single_input": None,
        }
        content = template.render(**ctx)
        scripts.append(script_path)
        rendered_contents[script_path] = content
        if write_files:
            _write_csv(csv_path, input_names)
            script_path.write_text(content, encoding="utf-8")
            script_path.chmod(0o755)

    return GeneratedBatch(
        scripts=scripts,
        csv_file=csv_path,
        rendered_contents=rendered_contents,
    )
