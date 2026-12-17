"""Scientific software recipes (ORCA, Gaussian 16, xTB, CREST)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SoftwareRecipe:
    name: str
    default_input_glob: str
    mpi_single_threaded: bool
    omp_stacksize: str | None
    success_marker: str | None
    marker_file: str | None
    failure_cleanup_globs: tuple[str, ...]
    needs_gauss_scrdir: bool = False

    def build_launch_command(
        self,
        *,
        kind: str,
        container_runtime: str,
        invoke_mode: str = "run",
        extra_flags: str = "",
        standalone: bool = False,
    ) -> str:
        """Return the bash launch command (backgrounded with `&`) executed inside `$jobDir`."""
        flags = extra_flags.strip()

        if self.name == "orca":
            if kind == "container":
                if invoke_mode == "exec":
                    return (
                        f"{container_runtime} exec \\\n"
                        '    --bind="$PWD":"$PWD" \\\n'
                        '    --pwd "$PWD" \\\n'
                        '    "$stagedArtifact" \\\n'
                        '    orca "$job" 1> "$basename.out" 2> stderr.log &'
                    )
                return (
                    f"{container_runtime} run \\\n"
                    '    --bind="$PWD":"$PWD" \\\n'
                    '    "$stagedArtifact" \\\n'
                    '    "$PWD" \\\n'
                    '    "$job" 1> "$basename.out" 2> stderr.log &'
                )
            return '"$stagedArtifact" "$job" 1> "$basename.out" 2> stderr.log &'

        if self.name == "gaussian":
            if kind == "container":
                if invoke_mode == "exec":
                    return (
                        f"{container_runtime} exec \\\n"
                        '    --bind="$PWD":"$PWD" \\\n'
                        '    --pwd "$PWD" \\\n'
                        '    "$stagedArtifact" \\\n'
                        '    g16 "$job" 2> stderr.log &'
                    )
                return (
                    f"{container_runtime} run \\\n"
                    '    --bind="$PWD":"$PWD" \\\n'
                    '    "$stagedArtifact" \\\n'
                    '    "$PWD" \\\n'
                    '    g16 "$job" 2> stderr.log &'
                )
            return '"$stagedArtifact" "$job" 2> stderr.log &'

        if self.name == "xtb":
            flag_part = f" {flags}" if flags else ""
            if kind == "container":
                if invoke_mode == "exec":
                    return (
                        f"{container_runtime} exec \\\n"
                        '    --bind="$PWD":"$PWD" \\\n'
                        '    --pwd "$PWD" \\\n'
                        '    "$stagedArtifact" \\\n'
                        f'    xtb "$job"{flag_part} > xtb.output 2> stderr.log &'
                    )
                return (
                    f"{container_runtime} run \\\n"
                    '    --bind="$PWD":"$PWD" \\\n'
                    '    "$stagedArtifact" \\\n'
                    '    "$PWD" \\\n'
                    f'    xtb "$job"{flag_part} > xtb.output 2> stderr.log &'
                )
            return f'"$stagedArtifact" "$job"{flag_part} > xtb.output 2> stderr.log &'

        if self.name == "crest":
            if standalone and flags:
                parts = flags.split()
                first_flag = parts[0]
                rest_flags = " ".join(parts[1:])
                rest_part = f" {rest_flags}" if rest_flags else ""
                crest_args = f'{first_flag} "$job"{rest_part}'
            else:
                flag_part = f" {flags}" if flags else ""
                crest_args = f'"$job"{flag_part}'

            if kind == "container":
                if invoke_mode == "exec":
                    return (
                        f"{container_runtime} exec \\\n"
                        '    --bind="$PWD":"$PWD" \\\n'
                        '    --pwd "$PWD" \\\n'
                        '    "$stagedArtifact" \\\n'
                        f"    crest {crest_args} > crest.output 2> stderr.log &"
                    )
                return (
                    f"{container_runtime} run \\\n"
                    '    --bind="$PWD":"$PWD" \\\n'
                    '    "$stagedArtifact" \\\n'
                    '    "$PWD" \\\n'
                    f"    crest {crest_args} > crest.output 2> stderr.log &"
                )
            return f'"$stagedArtifact" {crest_args} > crest.output 2> stderr.log &'

        raise ValueError(f"Unsupported software recipe: {self.name}")


RECIPES: dict[str, SoftwareRecipe] = {
    "orca": SoftwareRecipe(
        name="orca",
        default_input_glob="*.inp",
        mpi_single_threaded=True,
        omp_stacksize=None,
        success_marker="ORCA TERMINATED NORMALLY",
        marker_file="$basename.out",
        failure_cleanup_globs=(
            "*.tmp",
            "*.tmp.*",
            "*.PAUX.tmp",
            "*.PINP0.tmp",
            "*.bas",
            "*.bas[0-9]*",
            "*.densities",
        ),
    ),
    "gaussian": SoftwareRecipe(
        name="gaussian",
        default_input_glob="*.gjf",
        mpi_single_threaded=False,
        omp_stacksize="4G",
        success_marker="Normal termination of Gaussian",
        marker_file="$basename.log",
        failure_cleanup_globs=(
            "*.rwf",
            "*.int",
            "*.d2e",
            "*.skr",
        ),
        needs_gauss_scrdir=True,
    ),
    "xtb": SoftwareRecipe(
        name="xtb",
        default_input_glob="*.xyz",
        mpi_single_threaded=False,
        omp_stacksize="4G",
        success_marker="normal termination of xtb",
        marker_file="xtb.output",
        failure_cleanup_globs=("*.tmp",),
    ),
    "crest": SoftwareRecipe(
        name="crest",
        default_input_glob="*.xyz",
        mpi_single_threaded=False,
        omp_stacksize="4G",
        success_marker="CREST terminated normally",
        marker_file="crest.output",
        failure_cleanup_globs=("*.tmp",),
    ),
}


def get_recipe(name: str) -> SoftwareRecipe:
    key = name.lower().strip()
    if key not in RECIPES:
        supported = ", ".join(sorted(RECIPES))
        raise ValueError(f"Unknown software '{name}'. Supported: {supported}")
    return RECIPES[key]
