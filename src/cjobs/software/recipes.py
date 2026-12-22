"""Scientific software recipes (ORCA, Gaussian 16, xTB, g-xTB, CREST)."""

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
        num_threads: int | None = None,
        use_input: bool = False,
    ) -> str:
        """Return the bash launch command (backgrounded with `&`) executed inside `$jobDir`."""
        flags = extra_flags.strip()
        tokens = flags.split() if flags else []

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
            xtb_tokens = list(tokens)
            has_input = any(t == "--input" or t.startswith("--input=") for t in xtb_tokens)
            if use_input and not has_input:
                xtb_tokens.extend(["--input", "xtb.inp"])
            xtb_flags = " ".join(xtb_tokens)
            flag_part = f" {xtb_flags}" if xtb_flags else ""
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

        if self.name == "gxtb":
            flag_part = f" {flags}" if flags else ""
            if kind == "container":
                if invoke_mode == "exec":
                    return (
                        f"{container_runtime} exec \\\n"
                        '    --bind="$PWD":"$PWD" \\\n'
                        '    --pwd "$PWD" \\\n'
                        '    "$stagedArtifact" \\\n'
                        f'    gxtb "$job"{flag_part} > gxtb.output 2> stderr.log &'
                    )
                return (
                    f"{container_runtime} run \\\n"
                    '    --bind="$PWD":"$PWD" \\\n'
                    '    "$stagedArtifact" \\\n'
                    '    "$PWD" \\\n'
                    f'    gxtb "$job"{flag_part} > gxtb.output 2> stderr.log &'
                )
            return f'"$stagedArtifact" "$job"{flag_part} > gxtb.output 2> stderr.log &'

        if self.name == "crest":
            user_tokens = list(tokens)
            auto_tokens: list[str] = []
            has_threads = any(
                t in ("-T", "--threads")
                or t.startswith("--threads=")
                or (t.startswith("-T") and t[2:].isdigit())
                for t in user_tokens
            )
            if num_threads is not None and num_threads >= 1 and not has_threads:
                auto_tokens.extend(["-T", str(num_threads)])
            has_cinp = any(t == "--cinp" or t.startswith("--cinp=") for t in user_tokens)
            if use_input and not has_cinp:
                auto_tokens.extend(["--cinp", "crest.inp"])

            if standalone and user_tokens:
                first_flag = user_tokens[0]
                rest_tokens = user_tokens[1:] + auto_tokens
                rest_flags = " ".join(rest_tokens)
                rest_part = f" {rest_flags}" if rest_flags else ""
                crest_args = f'{first_flag} "$job"{rest_part}'
            else:
                crest_tokens = user_tokens + auto_tokens
                crest_flags = " ".join(crest_tokens)
                flag_part = f" {crest_flags}" if crest_flags else ""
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
    "gxtb": SoftwareRecipe(
        name="gxtb",
        default_input_glob="*.xyz",
        mpi_single_threaded=False,
        omp_stacksize="4G",
        success_marker=None,
        marker_file=None,
        failure_cleanup_globs=("*.tmp",),
    ),
}


def get_recipe(name: str) -> SoftwareRecipe:
    key = name.lower().strip()
    if key not in RECIPES:
        supported = ", ".join(sorted(RECIPES))
        raise ValueError(f"Unknown software '{name}'. Supported: {supported}")
    return RECIPES[key]
