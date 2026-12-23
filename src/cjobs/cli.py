"""Typer CLI entrypoint for cjobs."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from typer.completion import install_callback as _install_completion_callback
from typer.completion import show_callback as _show_completion_callback

from cjobs import __version__
from cjobs.cli_help import (
    PANEL_ADDINS,
    PANEL_CONFIG,
    PANEL_ENVIRONMENT,
    PANEL_EXECUTION,
    PANEL_GEN_CREST,
    PANEL_GEN_ENV,
    PANEL_GEN_GXTB,
    PANEL_GEN_JOB,
    PANEL_GEN_ORCA,
    PANEL_GEN_RESOURCES,
    PANEL_GEN_SCHEDULER,
    PANEL_GEN_SUPPORT,
    PANEL_GEN_XTB,
    CjobsMainGroup,
    CommandsFirstGroup,
    GenGroup,
    SoftwareGroup,
    SourcesGroup,
)
from cjobs.config import (
    CheckStatus,
    CjobsConfig,
    ClusterProfile,
    ConfigError,
    get_config_path,
    load_config,
    run_doctor,
    save_config,
)
from cjobs.config.models import SoftwareKind
from cjobs.config.wizard import run_init_wizard
from cjobs.generator import GenerationError, JobSpec, generate_jobs
from cjobs.generator.builder import JobMode, parse_env_var
from cjobs.parsers.orca import OrcaParseError, natural_sort_key, validate_orca_batch
from cjobs.probe import (
    ComputeProbeError,
    infer_cluster_profile,
    probe_login_node,
    render_markdown_report,
    run_compute_probe,
    sanitize_profile_name,
)
from cjobs.probe.login import get_slurm_partition_idle_cpus
from cjobs.probe.report import build_probe_report
from cjobs.samples import (
    SUITE_DIRNAME,
    SampleError,
    attribution_note,
    list_samples,
    resolve_sample,
    write_sample,
    write_smoke_suite,
)
from cjobs.schedulers import get_scheduler_backend
from cjobs.software import (
    ResolvedArtifact,
    SoftwareError,
    add_software_source,
    get_recipe,
    list_available_modules,
    list_source_artifacts,
    register_software,
    remove_software,
    remove_software_source,
    resolve_artifact,
    sidecar_path_for,
    sync_from_remote,
)
from cjobs.update import (
    DEFAULT_REF,
    UpdateError,
    check_for_update,
    install_spec,
    perform_update,
)

app = typer.Typer(
    name="cjobs",
    help="HPC job generation and workflow suite for scientific computing.",
    rich_markup_mode="rich",
    cls=CjobsMainGroup,
    add_completion=False,
)
gen_app = typer.Typer(
    help="Generate scheduler job script(s) for a software recipe (optionally submit with --submit).",
    no_args_is_help=True,
    cls=GenGroup,
)
probe_app = typer.Typer(
    help=(
        "Map cluster structure and write diagnostic reports.\n\n"
        "Usage: cj probe start [--no-compute] [-P PART]... [--scratch-dir DIR] "
        "[--timeout SEC] [--save-profile NAME] [-o PATH] [--no-file] [--json] [--config PATH]"
    ),
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
init_app = typer.Typer(
    help=(
        "Create or update a cjobs cluster profile interactively.\n\n"
        "Usage: cj init start [--profile/-p NAME] [--from-probe PATH] [--config PATH]"
    ),
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
update_app = typer.Typer(
    help=(
        "Check for or install cjobs updates via uv.\n\n"
        "Usage: cj update check [--ref REF] | cj update start [--ref REF]"
    ),
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
doctor_app = typer.Typer(
    help=(
        "Validate cjobs configuration and login-node environment.\n\n"
        "Usage: cj doctor start [--profile/-p NAME] [--check-remote] [--config PATH]"
    ),
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
sample_app = typer.Typer(
    help="List or write ready-to-run sample XYZ inputs and the smoke-test suite.",
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
profiles_app = typer.Typer(
    help="Inspect and manage cjobs cluster profiles.",
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
software_app = typer.Typer(
    help="Manage software artifacts (.sif/binaries) and aliases.",
    no_args_is_help=True,
    cls=SoftwareGroup,
)
sources_app = typer.Typer(
    help="Manage persistent software/container sources and rclone sync.",
    no_args_is_help=True,
    cls=SourcesGroup,
)
modules_app = typer.Typer(
    help="Inspect cluster environment modules.",
    no_args_is_help=True,
    cls=CommandsFirstGroup,
)
app.add_typer(gen_app, name="gen", rich_help_panel=PANEL_EXECUTION)
app.add_typer(software_app, name="software", rich_help_panel=PANEL_ENVIRONMENT)
app.add_typer(sources_app, name="sources", rich_help_panel=PANEL_ENVIRONMENT)
app.add_typer(modules_app, name="modules", rich_help_panel=PANEL_ENVIRONMENT)
app.add_typer(sample_app, name="sample", rich_help_panel=PANEL_ENVIRONMENT)
app.add_typer(probe_app, name="probe", rich_help_panel=PANEL_CONFIG)
app.add_typer(init_app, name="init", rich_help_panel=PANEL_CONFIG)
app.add_typer(profiles_app, name="profiles", rich_help_panel=PANEL_CONFIG)
app.add_typer(doctor_app, name="doctor", rich_help_panel=PANEL_CONFIG)
app.add_typer(update_app, name="update", rich_help_panel=PANEL_CONFIG)

console = Console()
err_console = Console(stderr=True)

BANNER = r"""
       _       _
  ___ (_) ___ | |__  ___
 / __|| |/ _ \| '_ \/ __|
| (__ | | (_) | |_) \__ \
 \___|/ |\___/|_.__/|___/
    |__/
""".strip("\n")


def _run_update(*, check_only: bool, ref: str) -> int:
    """Shared implementation for `cj update`. Returns the exit code."""
    err_console.print(f"[dim]Checking {ref} for updates (timeout 5s)...[/dim]")
    try:
        status = check_for_update(ref)
    except UpdateError as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        return 1

    if not status.update_available:
        console.print(f"[green]cjobs is up to date[/green] (v{status.current}, ref {ref}).")
        return 0

    console.print(
        f"[yellow]Update available:[/yellow] v{status.current} -> [bold]v{status.latest}[/bold] (ref {ref})"
    )
    if check_only:
        console.print("Run [bold]cj update[/bold] to install it.")
        return 0

    console.print(f"[cyan]Updating via uv[/cyan]: {install_spec(ref)}")
    try:
        code = perform_update(ref)
    except UpdateError as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        return 1
    if code != 0:
        err_console.print(f"[red]ERROR:[/red] uv exited with status {code}.")
        return code
    console.print("[green]Update completed.[/green] Run [bold]cj version[/bold] to confirm.")
    return 0


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    # Completion switches are re-declared here instead of using Typer's
    # add_completion=True: the built-in completion options do not accept
    # rich_help_panel, and cjobs renders them in the trailing ADDINS panel.
    # The app is created with add_completion=False; callbacks come from
    # typer.completion (review when bumping Typer). See cjobs/cli_help.py.
    install_completion: Annotated[
        bool,
        typer.Option(
            "--install-completion",
            help="Install completion for the current shell.",
            callback=_install_completion_callback,
            is_eager=True,
            rich_help_panel=PANEL_ADDINS,
        ),
    ] = False,
    show_completion: Annotated[
        bool,
        typer.Option(
            "--show-completion",
            help="Show completion for the current shell, to copy it or customize the installation.",
            callback=_show_completion_callback,
            is_eager=True,
            rich_help_panel=PANEL_ADDINS,
        ),
    ] = False,
) -> None:
    """cjobs HPC suite."""
    if ctx.invoked_subcommand is None:
        console.print(f"[bold cyan]{BANNER}[/bold cyan]")
        console.print(
            f"[dim]HPC Job & Workflow Suite · v{__version__} · alias:[/dim] [bold]cj[/bold]\n"
        )
        typer.echo(ctx.get_help())
        raise typer.Exit()


@update_app.command("check")
def update_check(
    ref: Annotated[
        str,
        typer.Option("--ref", help="Git branch/tag of the repository to compare against."),
    ] = DEFAULT_REF,
) -> None:
    """Check whether a newer cjobs version is available without installing."""
    code = _run_update(check_only=True, ref=ref)
    if code != 0:
        raise typer.Exit(code=code)


@update_app.command("start")
def update_start(
    ref: Annotated[
        str,
        typer.Option("--ref", help="Git branch/tag of the repository to compare against."),
    ] = DEFAULT_REF,
) -> None:
    """Check for a newer cjobs version and install it through uv when available."""
    code = _run_update(check_only=False, ref=ref)
    if code != 0:
        raise typer.Exit(code=code)


@app.command("version", rich_help_panel=PANEL_CONFIG)
def version_cmd() -> None:
    """Show the installed cjobs version."""
    console.print(f"cjobs {__version__}")


@init_app.command("start")
def init_start(
    profile: Annotated[
        str | None, typer.Option("--profile", "-p", help="Cluster profile name.")
    ] = None,
    from_probe: Annotated[
        Path | None,
        typer.Option(
            "--from-probe",
            help="Pre-fill wizard defaults from a JSON report generated by 'cj probe start'.",
        ),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Override path to config.toml."),
    ] = None,
) -> None:
    """Create or update a cjobs cluster profile interactively."""
    try:
        saved, cfg = run_init_wizard(
            config_path=config_path,
            profile_name=profile,
            from_probe=from_probe,
            console=console,
        )
    except Exception as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]Configuration saved:[/green] {saved} (active profile: [cyan]{cfg.active_profile}[/cyan])"
    )
    console.print("Run [bold]cjobs doctor start[/bold] to validate your environment.")


@doctor_app.command("start")
def doctor_start(
    profile: Annotated[
        str | None, typer.Option("--profile", "-p", help="Cluster profile to validate.")
    ] = None,
    check_remote: Annotated[
        bool,
        typer.Option("--check-remote", help="Probe rclone remote connectivity if configured."),
    ] = False,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Override path to config.toml."),
    ] = None,
) -> None:
    """Validate cjobs configuration and login-node environment."""
    results = run_doctor(
        config_path=config_path,
        profile_name=profile,
        check_remote=check_remote,
    )
    table = Table(title="cjobs doctor", box=box.SQUARE)
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Details")

    has_fail = False
    for res in results:
        if res.status == CheckStatus.OK:
            badge = "[green]OK[/green]"
        elif res.status == CheckStatus.WARN:
            badge = "[yellow]WARN[/yellow]"
        else:
            badge = "[red]FAIL[/red]"
            has_fail = True
        table.add_row(res.name, badge, res.detail)

    console.print(table)
    if has_fail:
        raise typer.Exit(code=1)


@probe_app.command("start")
def probe_start(
    compute: Annotated[
        bool,
        typer.Option(
            "--compute/--no-compute",
            help="Also submit a lightweight blocking probe job to a compute node (default: enabled when a scheduler is detected).",
        ),
    ] = True,
    partition: Annotated[
        list[str] | None,
        typer.Option(
            "--partition",
            "-P",
            help="Partition/queue(s) to probe (repeatable; defaults to all detected partitions).",
        ),
    ] = None,
    scratch_dir: Annotated[
        str,
        typer.Option("--scratch-dir", help="Candidate scratch base directory to probe."),
    ] = "/scratch/$USER",
    timeout: Annotated[
        int,
        typer.Option(
            "--timeout",
            help="Max seconds to wait for the compute-node probe job before cancelling and falling back.",
        ),
    ] = 60,
    save_profile: Annotated[
        str | None,
        typer.Option(
            "--save-profile",
            help="Save the inferred cluster profile to config.toml under this name and set it active.",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Write probe logfile to this explicit path (.md or .json). Defaults to writing both ./cjobs_probe_<host>_<YYYYMMDD>_<hash>.{md,json}.",
        ),
    ] = None,
    no_file: Annotated[
        bool,
        typer.Option("--no-file", help="Do not write a probe logfile to disk."),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print the full probe report as JSON to stdout."),
    ] = False,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Override path to config.toml (used with --save-profile)."),
    ] = None,
) -> None:
    """Map cluster structure automatically and write a diagnostic + config logfile.

    By default also probes a compute node when a scheduler is available
    (--no-compute skips it).
    """
    err_console.print("[dim]Probing login node...[/dim]")
    login_info = probe_login_node(scratch_candidates=[scratch_dir])
    compute_results: list = []
    compute_warnings: list[str] = []
    selected_partitions = list(partition) if partition else []
    primary_partition: str | None = selected_partitions[0] if selected_partitions else None

    if compute:
        if login_info.scheduler == "unknown":
            err_console.print(
                "[yellow]Note:[/yellow] No Slurm/PBS scheduler detected on this host; "
                "skipping compute-node probe (use --no-compute for login-only mode)."
            )
        else:
            scheduler = "pbs-pro" if login_info.scheduler == "pbs-pro" else "slurm"
            target_partitions: list[str | None]
            if selected_partitions:
                target_partitions = list(selected_partitions)
            elif login_info.partitions:
                target_partitions = [p.name for p in login_info.partitions]
            else:
                target_partitions = [None]

            part_gres_map = {p.name: p.gres for p in login_info.partitions}
            total_parts = len(target_partitions)
            for idx, part_name in enumerate(target_partitions, start=1):
                part_desc = part_name or "default"
                has_gpu = bool(part_name and "gpu" in part_gres_map.get(part_name, "").lower())
                idle_note = ""
                if scheduler == "slurm" and part_name:
                    idle_cpus = get_slurm_partition_idle_cpus(part_name)
                    if idle_cpus == 0:
                        warn_msg = (
                            f"Skipped partition '{part_desc}': 0 idle CPUs reported by sinfo."
                        )
                        compute_warnings.append(warn_msg)
                        err_console.print(f"[yellow]WARNING:[/yellow] {warn_msg}")
                        continue
                    if idle_cpus is not None:
                        idle_note = f", idle_cpus={idle_cpus}"
                gpu_note = ", gres=gpu:1" if (scheduler == "slurm" and has_gpu) else ""
                err_console.print(
                    f"[cyan]Running compute-node probe[/cyan] "
                    f"[{idx}/{total_parts}] (scheduler={scheduler}, partition={part_desc}"
                    f"{idle_note}{gpu_note}, scratch={scratch_dir}, timeout={timeout}s)..."
                )
                try:
                    res_part = run_compute_probe(
                        scheduler=scheduler,
                        work_dir=Path.cwd(),
                        scratch_base=scratch_dir,
                        partition=part_name,
                        request_gpu=(scheduler == "slurm" and has_gpu),
                        timeout_seconds=timeout,
                        on_status=lambda msg: err_console.print(f"[dim]{msg}[/dim]"),
                    )
                    compute_results.append(res_part)
                except ComputeProbeError as exc:
                    warn_msg = f"partition '{part_desc}': {exc}"
                    compute_warnings.append(warn_msg)
                    err_console.print(f"[yellow]WARNING:[/yellow] {warn_msg}")
                    err_console.print(
                        "[dim]Continuing with remaining results. "
                        "Pass --partition <name> or --timeout <sec> if needed.[/dim]"
                    )

    report = build_probe_report(
        login_info,
        compute_partitions=compute_results,
        scratch_base=scratch_dir,
    )
    for warn_msg in compute_warnings:
        report.notes.append(f"Compute-node probe did not complete ({warn_msg})")
    profile_slug = save_profile or sanitize_profile_name(report.login.hostname)

    if output is not None:
        targets = [output]
    elif not no_file and not as_json:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        short_hash = uuid.uuid4().hex[:8]
        stem = f"cjobs_probe_{profile_slug}_{stamp}_{short_hash}"
        targets = [Path.cwd() / f"{stem}.md", Path.cwd() / f"{stem}.json"]
    else:
        targets = []

    for log_target in targets:
        if log_target.suffix.lower() == ".json":
            log_target.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
        else:
            log_target.write_text(
                render_markdown_report(
                    report,
                    profile_name=profile_slug,
                    default_partition=primary_partition,
                ),
                encoding="utf-8",
            )
        if not as_json:
            console.print(f"[green]Probe logfile written:[/green] {log_target}")

    if save_profile:
        inferred = infer_cluster_profile(report, default_partition=primary_partition)
        target_cfg_path = get_config_path(config_path)
        existing_cfg: CjobsConfig | None = None
        if target_cfg_path.is_file():
            try:
                existing_cfg = load_config(target_cfg_path)
            except ConfigError:
                existing_cfg = None

        if existing_cfg is not None:
            profiles = {**existing_cfg.profiles, save_profile: inferred}
            new_cfg = CjobsConfig(
                schema_version=existing_cfg.schema_version,
                active_profile=save_profile,
                profiles=profiles,
                software=dict(existing_cfg.software),
            )
        else:
            new_cfg = CjobsConfig(active_profile=save_profile, profiles={save_profile: inferred})

        saved = save_config(new_cfg, target_cfg_path)
        Path(inferred.software_store.local_dir).expanduser().mkdir(parents=True, exist_ok=True)
        console.print(
            f"[green]Saved inferred profile[/green] [cyan]{save_profile}[/cyan] to {saved}"
        )

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
        return

    summary = Table(title=f"Cluster Probe — {report.login.hostname}", box=box.SQUARE)
    summary.add_column("Property", style="bold")
    summary.add_column("Value")
    summary.add_row(
        "Scheduler (detected)",
        f"{report.login.scheduler} ({report.login.scheduler_version or 'n/a'})",
    )
    summary.add_row("OS", report.login.os_release or "unknown")
    summary.add_row(
        "Inferred scratch",
        f"{report.inferred_scratch_base} (topology={report.inferred_scratch_topology}, direct_access={report.inferred_direct_access})",
    )
    summary.add_row("Inferred container runtime", report.inferred_container_runtime)
    summary.add_row("Environment modules", "yes" if report.login.has_environment_modules else "no")
    if report.compute is not None:
        summary.add_row(
            "Compute node",
            f"{report.compute.hostname} (cpus={report.compute.cpus}, mem={report.compute.mem_total_mb}MB, "
            f"fs={report.compute.scratch_fs_type or 'n/a'}, internet={report.compute.outbound_internet})",
        )
    console.print(summary)

    if report.login.partitions:
        ptable = Table(title="Partitions / Queues", box=box.SQUARE)
        ptable.add_column("Name", style="bold")
        ptable.add_column("Nodes")
        ptable.add_column("CPUs")
        ptable.add_column("Mem (MB)")
        ptable.add_column("TmpDisk")
        ptable.add_column("MaxTime")
        ptable.add_column("GRES")
        for p in report.login.partitions:
            label = f"{p.name} *" if p.is_default else p.name
            ptable.add_row(
                label, p.nodes, p.cpus_per_node, p.mem_mb, p.tmp_disk_mb, p.max_time, p.gres
            )
        console.print(ptable)

    for note in report.notes:
        console.print(f"[dim]Note:[/dim] {note}")


@profiles_app.command("path")
def profiles_path_cmd(
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Show the resolved configuration file path."""
    console.print(str(get_config_path(config_path)))


@profiles_app.command("show")
def profiles_show(
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Display the validated configuration and cluster profiles."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title=f"Cluster Profiles (active: {cfg.active_profile})", box=box.SQUARE)
    table.add_column("Profile", style="bold")
    table.add_column("Scheduler")
    table.add_column("Scratch")
    table.add_column("Runtime")
    table.add_column("Software Dir")
    table.add_column("Multi-node")

    for name, prof in sorted(cfg.profiles.items()):
        marker = " *" if name == cfg.active_profile else ""
        scratch_desc = f"{prof.scratch.base_dir} ({prof.scratch.topology}, direct={prof.scratch.direct_access})"
        table.add_row(
            f"{name}{marker}",
            prof.scheduler,
            scratch_desc,
            prof.containers.runtime,
            prof.software_store.local_dir,
            "yes" if prof.multinode_supported else "no",
        )
    console.print(table)


@profiles_app.command("use", no_args_is_help=True)
def profiles_use(
    profile: Annotated[str, typer.Argument(help="Profile name to set as active.")],
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Switch the active cluster profile."""
    try:
        cfg = load_config(config_path)
        cfg.get_profile(profile)
        updated = cfg.model_copy(update={"active_profile": profile})
        saved = save_config(updated, config_path)
    except (ConfigError, KeyError) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]Active profile set to[/green] [cyan]{profile}[/cyan] ({saved})")


@profiles_app.command("nuke")
def profiles_nuke(
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Skip the confirmation prompt.")
    ] = False,
) -> None:
    """Delete the cjobs configuration file to start from a clean state."""
    path = get_config_path(config_path)
    candidates = [path, path.with_suffix(".toml.tmp")]
    existing = [c for c in candidates if c.is_file() or c.is_symlink()]
    if not existing:
        console.print(f"[dim]Nothing to remove: {path} not found.[/dim]")
        return
    if not yes and not typer.confirm(f"Delete {path}? This cannot be undone.", default=False):
        console.print("[yellow]Aborted.[/yellow]")
        raise typer.Exit(code=1)

    removed: list[Path] = []
    try:
        for candidate in existing:
            candidate.unlink()
            removed.append(candidate)
    except OSError as exc:
        err_console.print(f"[red]ERROR:[/red] failed to remove {candidate}: {exc}")
        raise typer.Exit(code=1) from exc

    for candidate in removed:
        console.print(f"[green]Removed:[/green] {candidate}")
    console.print("Configuration cleared. Run [bold]cj init[/bold] to create a new profile.")


@software_app.command("list")
def software_list(
    software: Annotated[
        str | None,
        typer.Option(
            "--software", help="Filter artifacts containing this tool in metadata (e.g. orca)."
        ),
    ] = None,
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Cluster profile.")] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """List registered aliases and every artifact across all configured sources."""
    try:
        cfg = load_config(config_path)
        _, prof = cfg.get_profile(profile)
    except (ConfigError, KeyError) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if cfg.software:
        reg_table = Table(title="Registered Software Aliases", box=box.SQUARE, show_lines=True)
        reg_table.add_column("Alias", style="bold")
        reg_table.add_column("Software")
        reg_table.add_column("Kind")
        reg_table.add_column("Mode")
        reg_table.add_column("Path")
        reg_table.add_column("Description")
        for alias, entry in sorted(cfg.software.items()):
            reg_table.add_row(
                alias,
                entry.software,
                entry.kind,
                entry.invoke_mode or "auto",
                entry.path,
                entry.description,
            )
        console.print(reg_table)
    else:
        console.print(
            "[dim]No software aliases registered yet. Use 'cjobs software add'.[/dim]"
        )

    listings = list_source_artifacts(prof)
    if software:
        listings = [
            item
            for item in listings
            if item.metadata is not None and item.metadata.has_tool(software)
        ]

    local_table = Table(
        title="Artifacts Across Configured Sources", box=box.SQUARE, show_lines=True
    )
    local_table.add_column("Artifact ID", style="bold cyan", no_wrap=True)
    local_table.add_column("Source", no_wrap=True)
    local_table.add_column("Mode", no_wrap=True)
    local_table.add_column("Details", overflow="fold")
    for item in listings:
        src_label = f"{item.source_name} (ro)" if item.readonly else item.source_name
        notes = ""
        details = Text("contents: ", style="dim")
        if item.metadata is not None:
            details.append(item.metadata.summary_tools())
            notes = item.metadata.notes
        elif item.metadata_error:
            details.append("invalid metadata", style="red")
            notes = item.metadata_error
        else:
            details.append("no metadata", style="dim")
        details.append("\nfile: ", style="dim")
        details.append(item.path.name)
        if notes:
            details.append("\nnote: ", style="dim")
            details.append(notes)
        local_table.add_row(item.display_id, src_label, item.invoke_mode, details)
    console.print(local_table)


def _print_artifact_info(
    target: str,
    profile: str | None,
    config_path: Path | None,
) -> None:
    """Print full metadata and invocation details for a container or binary."""
    try:
        cfg = load_config(config_path)
        _, prof = cfg.get_profile(profile)
        resolved = resolve_artifact(cfg, prof, target, require_exists=True)
    except (ConfigError, KeyError, SoftwareError) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    meta = resolved.metadata
    sidecar = sidecar_path_for(resolved.path)
    lines = [
        f"[bold]Path:[/bold] {resolved.path}",
        f"[bold]Source:[/bold] {resolved.source_name or 'explicit path'}",
        f"[bold]Kind:[/bold] {resolved.kind}   [bold]Invoke mode:[/bold] [cyan]{resolved.invoke_mode}[/cyan]",
        f"[bold]Metadata file:[/bold] {sidecar if sidecar.is_file() else 'not found'}",
    ]
    if meta is not None:
        lines.extend(
            [
                f"[bold]ID:[/bold] [cyan]{meta.id}[/cyan]   [bold]Build date:[/bold] {meta.build_date or '-'}",
                f"[bold]Base image:[/bold] {meta.base_image or '-'}   [bold]MPI:[/bold] {meta.mpi or '-'}",
            ]
        )
        if meta.sha256:
            lines.append(f"[bold]SHA256:[/bold] {meta.sha256}")
        if meta.notes:
            lines.append(f"[bold]Notes:[/bold] {meta.notes}")
    elif resolved.metadata_error:
        lines.append(f"[red]Metadata error:[/red] {resolved.metadata_error}")

    title = meta.id if meta is not None else resolved.path.name
    console.print(Panel("\n".join(lines), title=f"Artifact Info — {title}", border_style="cyan"))

    if meta is not None and meta.tools:
        ttable = Table(title="Bundled Tools", box=box.SQUARE)
        ttable.add_column("Tool", style="bold")
        ttable.add_column("Version")
        ttable.add_column("Notes")
        for tool in meta.tools:
            ttable.add_row(tool.name, tool.version or "-", tool.notes or "-")
        console.print(ttable)


def _print_sources_list(
    profile: str | None,
    config_path: Path | None,
) -> None:
    """Print configured software sources in priority order."""
    try:
        cfg = load_config(config_path)
        active_name, prof = cfg.get_profile(profile)
    except (ConfigError, KeyError) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title=f"Software Sources (profile: {active_name})", box=box.SQUARE)
    table.add_column("#", style="dim")
    table.add_column("Name", style="bold")
    table.add_column("Kind")
    table.add_column("Path")
    table.add_column("Remote")
    table.add_column("Access")
    for idx, src in enumerate(prof.software_store.resolved_sources(), start=1):
        table.add_row(
            str(idx),
            src.name,
            src.kind,
            src.path,
            src.remote or "-",
            "read-only" if src.readonly else "read-write",
        )
    console.print(table)


@software_app.command("info", no_args_is_help=True)
def software_info(
    target: Annotated[
        str,
        typer.Argument(help="Artifact target (alias, metadata id, filename, or path)."),
    ],
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Cluster profile.")] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Show full metadata (.meta.toml) and invocation details for an artifact."""
    _print_artifact_info(target, profile, config_path)


@software_app.command("add", no_args_is_help=True)
def software_add(
    alias: Annotated[str, typer.Argument(help="Short alias (e.g. orca611, g16).")],
    software: Annotated[
        str, typer.Argument(help="Recipe name: orca, gaussian, xtb, crest, or gxtb.")
    ],
    path: Annotated[
        str, typer.Argument(help="Filename in software_dir or absolute path in $HOME.")
    ],
    kind: Annotated[
        SoftwareKind | None,
        typer.Option(
            "--kind", "-k", help="Artifact kind: container or binary (auto-detected if omitted)."
        ),
    ] = None,
    description: Annotated[str, typer.Option("--description", "-d", help="Optional notes.")] = "",
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Register a container or binary alias in config.toml."""
    try:
        cfg = load_config(config_path)
        saved, entry = register_software(
            cfg,
            alias=alias,
            software=software,
            path=path,
            kind=kind,
            description=description,
            config_path=config_path,
        )
    except Exception as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(
        f"[green]Registered[/green] [cyan]{alias}[/cyan] -> {entry.software} ({entry.kind}): {entry.path} ({saved})"
    )


@software_app.command("remove", no_args_is_help=True)
def software_remove(
    alias: Annotated[str, typer.Argument(help="Registered software alias to remove.")],
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip confirmation prompt."),
    ] = False,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Remove a registered software alias from config.toml."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    if alias not in cfg.software:
        console.print(f"[dim]Alias '{alias}' is not registered (nothing to remove).[/dim]")
        return
    if not yes:
        if not typer.confirm(f"Remove software alias '{alias}' from config.toml?", default=False):
            console.print("Aborted.")
            raise typer.Exit(code=1)
    saved, _ = remove_software(cfg, alias=alias, config_path=config_path)
    console.print(f"[green]Removed alias[/green] [cyan]{alias}[/cyan] ({saved})")


@sources_app.command("list")
def sources_list(
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Cluster profile.")] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """List configured software sources in priority order."""
    _print_sources_list(profile, config_path)


@sources_app.command("add", no_args_is_help=True)
def sources_add(
    name: Annotated[str, typer.Argument(help="Short source name (e.g. home, group, gdrive).")],
    path: Annotated[
        str,
        typer.Argument(help="Persistent directory path (or local $HOME cache dir for rclone)."),
    ],
    remote: Annotated[
        str | None,
        typer.Option("--remote", "-r", help="Optional rclone remote (e.g. gdrive:containers)."),
    ] = None,
    readonly: Annotated[
        bool,
        typer.Option("--readonly", help="Mark as read-only (e.g. shared group directory)."),
    ] = False,
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Cluster profile.")] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Add or update a software source on the active cluster profile."""
    try:
        cfg = load_config(config_path)
        saved, src = add_software_source(
            cfg,
            profile_name=profile,
            name=name,
            path=path,
            remote=remote,
            readonly=readonly,
            config_path=config_path,
        )
    except Exception as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    extra = f" (remote={src.remote})" if src.remote else (" (read-only)" if src.readonly else "")
    console.print(
        f"[green]Added source[/green] [cyan]{src.name}[/cyan] [{src.kind}] -> {src.path}{extra} ({saved})"
    )


@sources_app.command("remove", no_args_is_help=True)
def sources_remove(
    name: Annotated[str, typer.Argument(help="Source name to remove from the profile.")],
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip confirmation prompt."),
    ] = False,
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Cluster profile.")] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Remove a configured software source from a cluster profile."""
    try:
        cfg = load_config(config_path)
        _, prof = cfg.get_profile(profile)
    except (ConfigError, KeyError) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    if not any(s.name == name for s in prof.software_store.resolved_sources()):
        console.print(f"[dim]Source '{name}' is not configured (nothing to remove).[/dim]")
        return
    if not yes:
        if not typer.confirm(f"Remove source '{name}' from config.toml?", default=False):
            console.print("Aborted.")
            raise typer.Exit(code=1)
    saved, _ = remove_software_source(
        cfg, profile_name=profile, name=name, config_path=config_path
    )
    console.print(f"[green]Removed source[/green] [cyan]{name}[/cyan] ({saved})")


@sources_app.command("sync")
def sources_sync(
    source: Annotated[
        str | None,
        typer.Option("--source", "-s", help="Sync only this named rclone source (default: all)."),
    ] = None,
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Cluster profile.")] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview rclone sync without copying.")
    ] = False,
    config_path: Annotated[Path | None, typer.Option("--config", help="Override path.")] = None,
) -> None:
    """Sync containers/binaries from configured rclone remote(s) to $HOME on the login node.

    With no --source given, syncs every configured rclone source.
    """
    try:
        cfg = load_config(config_path)
        _, prof = cfg.get_profile(profile)
        synced = sync_from_remote(prof, source_name=source, dry_run=dry_run)
    except (ConfigError, KeyError, SoftwareError) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    action = "Dry-run completed" if dry_run else "Sync completed"
    for src, _ in synced:
        console.print(f"[green]{action} ({src.name}):[/green] {src.remote} -> {src.path}")


@modules_app.command("list")
def modules_list(
    module_filter: Annotated[
        str | None,
        typer.Argument(help="Optional case-insensitive substring filter."),
    ] = None,
) -> None:
    """List available cluster environment modules (`module avail`)."""
    supported, mods = list_available_modules(filter_text=module_filter)
    if not supported:
        err_console.print(
            "[yellow]Environment Modules (`module avail`) not detected on this host.[/yellow]"
        )
        raise typer.Exit(code=1)
    title = f"Available Modules ({len(mods)})"
    if module_filter:
        title += f" — filter: {module_filter}"
    table = Table(title=title, box=box.SQUARE)
    table.add_column("Module", style="bold")
    for mod in mods:
        table.add_row(mod)
    console.print(table)


def _valid_artifact_ids(cfg: CjobsConfig, prof: ClusterProfile, software: str) -> list[str]:
    """Return IDs/aliases that can be passed as --artifact for a software recipe."""
    ids: list[str] = []
    seen: set[str] = set()
    for item in list_source_artifacts(prof):
        if item.metadata is not None and item.metadata.has_tool(software):
            if item.display_id not in seen:
                seen.add(item.display_id)
                ids.append(item.display_id)
    for alias, entry in sorted(cfg.software.items()):
        if entry.software == software and alias not in seen:
            seen.add(alias)
            ids.append(alias)
    return ids


def _resolve_inputs(software: str, raw_inputs: list[Path] | None, work_dir: Path) -> list[Path]:
    if raw_inputs:
        return [p if p.is_absolute() else work_dir / p for p in raw_inputs]
    recipe = get_recipe(software)
    discovered = [p for p in work_dir.glob(recipe.default_input_glob) if p.is_file()]
    discovered.sort(key=lambda p: natural_sort_key(p.name))
    return discovered


def _build_env_map(
    software: str,
    raw_env_vars: list[str] | None,
    *,
    xtb_version: str | None,
    crest_version: str | None,
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Build job environment exports from --env and explicit software version flags."""
    env_map: dict[str, str] = {}
    for raw in raw_env_vars or []:
        key, value = parse_env_var(raw)
        env_map[key] = value

    explicit: list[tuple[str, str]] = []
    if xtb_version is not None:
        if software == "orca":
            env_key = "ORCA_XTB_VERSION"
        elif software in ("xtb", "crest"):
            env_key = "XTB_VERSION"
        else:
            raise GenerationError(f"--xtb-version is not applicable to '{software}'.")
        prior = env_map.get(env_key)
        if prior is not None and prior != xtb_version:
            raise GenerationError(
                f"Conflicting values for {env_key}: --env sets '{prior}', "
                f"--xtb-version sets '{xtb_version}'."
            )
        env_map[env_key] = xtb_version
        explicit.append(("xtb", env_key))

    if crest_version is not None:
        if software != "crest":
            raise GenerationError(f"--crest-version is not applicable to '{software}'.")
        prior = env_map.get("CREST_VERSION")
        if prior is not None and prior != crest_version:
            raise GenerationError(
                f"Conflicting values for CREST_VERSION: --env sets '{prior}', "
                f"--crest-version sets '{crest_version}'."
            )
        env_map["CREST_VERSION"] = crest_version
        explicit.append(("crest", "CREST_VERSION"))

    return env_map, explicit


def _validate_version_selection(
    artifact: ResolvedArtifact,
    explicit: list[tuple[str, str]],
    env_map: dict[str, str],
) -> None:
    """Validate explicit version selections against container sidecar `[[tools]]`."""
    metadata = artifact.metadata
    if metadata is None:
        return
    for tool, env_key in explicit:
        available = metadata.tool_versions(tool)
        if not available:
            continue
        requested = env_map[env_key]
        normalized = {version.strip().lower() for version in available}
        if requested.strip().lower() not in normalized:
            raise GenerationError(
                f"{tool} version '{requested}' is not available in artifact '{metadata.id}' "
                f"(available: {', '.join(available)})."
            )


def _run_gen_or_submit(
    *,
    do_submit: bool,
    software: str,
    inputs: list[Path] | None,
    artifact: str | None,
    mode: JobMode | None,
    name: str | None,
    cores: int | None,
    mem_gb: int | None,
    mem_surplus: float | None,
    time_hours: float | None,
    partition: str | None,
    scheduler_options: list[str] | None,
    flags: str,
    standalone: bool,
    send_files: list[str] | None,
    send_dir: list[str] | None,
    use_input: bool,
    use_reference: bool,
    env_vars: list[str] | None,
    xtb_version: str | None,
    crest_version: str | None,
    dry_run: bool,
    profile: str | None,
    config_path: Path | None,
) -> None:
    work_dir = Path.cwd()
    try:
        if mem_gb is not None and mem_surplus is not None:
            raise GenerationError(
                "Use either --mem-gb/-m (explicit total RAM) or --mem-surplus "
                "(auto-sized from input), not both."
            )
        cfg = load_config(config_path)
        active_name, prof = cfg.get_profile(profile)
        recipe = get_recipe(software)
        env_map, explicit_versions = _build_env_map(
            recipe.name,
            env_vars,
            xtb_version=xtb_version,
            crest_version=crest_version,
        )
        chosen_artifact = artifact or prof.default_artifacts.get(recipe.name)
        if not chosen_artifact:
            valid_ids = _valid_artifact_ids(cfg, prof, recipe.name)
            if valid_ids:
                ids_line = f"Valid IDs: {', '.join(valid_ids)}."
            else:
                ids_line = (
                    f"No valid artifact IDs found for '{recipe.name}'; "
                    "run 'cj software list' to inspect configured sources."
                )
            raise GenerationError(
                f"No artifact specified for '{recipe.name}'. Pass --artifact/-a <id> "
                f"or set profiles.{active_name}.default_artifacts.{recipe.name} in config.toml.\n"
                f"{ids_line}"
            )
        resolved_artifact = resolve_artifact(
            cfg,
            prof,
            chosen_artifact,
            expected_software=recipe.name,
            require_exists=True,
        )
        _validate_version_selection(resolved_artifact, explicit_versions, env_map)
        input_paths = _resolve_inputs(recipe.name, inputs, work_dir)
        if not input_paths:
            raise GenerationError(
                f"No input files found (pattern '{recipe.default_input_glob}') in {work_dir}."
            )

        resolved_mode: JobMode = (
            mode if mode is not None else ("single" if len(input_paths) == 1 else "array")
        )

        # Auto-detect ORCA resources when cores or mem_gb are omitted
        resolved_cores = cores
        resolved_mem_gb = mem_gb
        if recipe.name == "orca" and (resolved_cores is None or resolved_mem_gb is None):
            surplus_factor = 2.0 if mem_surplus is None else mem_surplus
            batch_res = validate_orca_batch(input_paths, surplus_factor=surplus_factor)
            for warn in batch_res.warnings:
                err_console.print(f"[yellow]WARNING:[/yellow] {warn}")
            if resolved_cores is None:
                resolved_cores = batch_res.nprocs
            if resolved_mem_gb is None:
                resolved_mem_gb = batch_res.recommended_mem_gb

        if resolved_cores is None:
            raise GenerationError(
                "Please specify --cores/-c (auto-detection is available for ORCA inputs)."
            )
        if resolved_mem_gb is None:
            raise GenerationError(
                "Please specify --mem-gb/-m (auto-detection is available for ORCA inputs)."
            )

        resolved_time = time_hours if time_hours is not None else prof.default_walltime_hours
        if name:
            resolved_name = name
        elif resolved_mode == "single" and len(input_paths) == 1:
            resolved_name = input_paths[0].stem
        elif resolved_mode in ("array", "sequential"):
            resolved_name = f"{resolved_mode}-{recipe.name}"
        else:
            resolved_name = input_paths[0].stem

        # Block if execution outputs already exist for any selected input.
        # Control files (cjobs_*) are never blocked so users can re-generate freely.
        for inp in input_paths:
            stem = inp.stem
            for candidate in (
                work_dir / f"{stem}.tar.gz",
                work_dir / f"{stem}_failed.tar.gz",
                work_dir / f"{stem}.stdout",
            ):
                if candidate.exists():
                    raise GenerationError(
                        f"Output file already exists for '{inp.name}': {candidate.name}. "
                        "Remove or move existing outputs before generating a new job."
                    )

        extra_files: list[tuple[str, str]] = []
        for fname in send_files or []:
            extra_files.append((fname, ""))
        if use_input:
            extra_files.append(("${basename}.inp", f"{recipe.name}.inp"))
        if use_reference:
            extra_files.append(("${basename}.ref", "coord.ref"))

        spec = JobSpec(
            profile_name=active_name,
            profile=prof,
            artifact=resolved_artifact,
            software=recipe.name,
            mode=resolved_mode,
            inputs=input_paths,
            work_dir=work_dir,
            job_name=resolved_name,
            nodes=1,
            ntasks=resolved_cores,
            mem_gb=resolved_mem_gb,
            walltime_hours=resolved_time,
            partition=partition,
            extra_flags=flags,
            standalone=standalone,
            additional_files=extra_files,
            additional_dirs=list(send_dir or []),
            scheduler_options=list(scheduler_options or []),
            env_vars=env_map,
            use_input=use_input,
        )
        existing_controls: list[Path] = []
        if not dry_run:
            if resolved_mode == "single":
                for inp in input_paths:
                    p = work_dir / f"cjobs_{inp.stem}.sh"
                    if p.exists():
                        existing_controls.append(p)
            else:
                for p in (
                    work_dir / f"cjobs_{resolved_name}.sh",
                    work_dir / f"cjobs_{resolved_name}.csv",
                ):
                    if p.exists():
                        existing_controls.append(p)
        batch = generate_jobs(spec, write_files=not dry_run)
        for existing in existing_controls:
            err_console.print(
                f"[yellow]WARNING:[/yellow] Overwrote existing file: {existing.name} "
                "(use --name if a previous batch is still queued)."
            )
    except (
        ConfigError,
        KeyError,
        SoftwareError,
        OrcaParseError,
        GenerationError,
        ValueError,
    ) as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if dry_run:
        console.print("[yellow]Dry-run mode:[/yellow] no files written and no jobs submitted.")
        for script_path in batch.scripts:
            console.print(f"  Would generate: [cyan]{script_path.name}[/cyan]")
        if batch.csv_file:
            console.print(f"  Would generate: [cyan]{batch.csv_file.name}[/cyan]")
        return

    for script_path in batch.scripts:
        console.print(f"[green]Generated:[/green] {script_path}")
    if batch.csv_file:
        console.print(f"[green]Generated:[/green] {batch.csv_file}")

    if not do_submit:
        return

    backend = get_scheduler_backend(prof.scheduler)
    if not shutil.which(backend.submit_cmd):
        err_console.print(
            f"[red]ERROR:[/red] Scheduler command '{backend.submit_cmd}' not found in PATH. "
            "Scripts were generated; submit them on the cluster login node."
        )
        raise typer.Exit(code=1)

    resolved_partition = partition if partition is not None else prof.default_partition
    for script_path in batch.scripts:
        cmd = backend.build_submit_args(str(script_path), partition=resolved_partition)
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err_console.print(
                f"[red]ERROR submitting {script_path.name}:[/red] {proc.stderr.strip()}"
            )
            raise typer.Exit(code=proc.returncode)
        console.print(f"[green]Submitted ({backend.submit_cmd}):[/green] {proc.stdout.strip()}")


@sample_app.command("list")
def sample_list() -> None:
    """List bundled sample XYZ inputs, aliases, and license attribution."""
    table = Table(title="Bundled samples", box=box.SQUARE)
    table.add_column("Name", style="cyan", no_wrap=True)
    table.add_column("File", style="green", no_wrap=True)
    table.add_column("Atoms", justify="right")
    table.add_column("Description")
    for sample in list_samples():
        table.add_row(sample.key, sample.filename, str(sample.atoms), sample.summary)
    console.print(table)
    console.print(f"[dim]{attribution_note()}[/dim]")
    console.print("Usage: [bold]cj sample get <name>[/bold]  (aliases: h2o, bhperi, mconf).")


@sample_app.command("get", no_args_is_help=True)
def sample_get(
    name: Annotated[
        str | None,
        typer.Argument(help="Sample to write: water, ts, or melatonin (see 'cj sample list')."),
    ] = None,
    directory: Annotated[
        Path, typer.Option("--dir", "-d", help="Destination directory (defaults to CWD).")
    ] = Path("."),
    overwrite: Annotated[
        bool, typer.Option("--force", "-f", help="Overwrite an existing file.")
    ] = False,
    every: Annotated[bool, typer.Option("--all", help="Write every sample.")] = False,
) -> None:
    """Write a ready-to-run sample XYZ into the target directory."""
    selected = list_samples() if every else (resolve_sample(name or ""),)
    for sample in selected:
        try:
            path = write_sample(sample, directory, overwrite=overwrite)
        except SampleError as exc:
            err_console.print(f"[red]ERROR:[/red] {exc}")
            raise typer.Exit(code=1) from exc
        console.print(f"[green]Wrote:[/green] {path} ({sample.atoms} atoms)")
    console.print(f"[dim]{attribution_note()}[/dim]")


@sample_app.command("suite")
def sample_suite(
    directory: Annotated[
        Path,
        typer.Option(
            "--dir",
            "-d",
            help=f"Destination directory (defaults to ./{SUITE_DIRNAME}).",
        ),
    ] = Path(SUITE_DIRNAME),
    overwrite: Annotated[
        bool,
        typer.Option(
            "--force",
            "-f",
            help="Allow reusing a non-empty destination directory.",
        ),
    ] = False,
) -> None:
    """Create the smoke-test suite folder (placeholder until suite artifacts are bundled)."""
    try:
        target = write_smoke_suite(directory, overwrite=overwrite)
    except SampleError as exc:
        err_console.print(f"[red]ERROR:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]Created:[/green] {target}")
    console.print(
        "[dim]Smoke-test suite artifacts are not bundled yet; this currently creates an empty folder.[/dim]"
    )


# Shared parameter types for `cj gen <software>` (panel order follows declaration).
GenInputsArg = Annotated[
    list[Path] | None,
    typer.Argument(help="Input files (auto-discovers matching files in CWD if omitted)."),
]
GenArtifactOpt = Annotated[
    str | None,
    typer.Option(
        "--artifact",
        "-a",
        help="Metadata ID (e.g. orca611), alias, filename, or path (uses profile default_artifacts if omitted).",
        rich_help_panel=PANEL_GEN_JOB,
    ),
]
GenModeOpt = Annotated[
    JobMode | None,
    typer.Option(
        "--mode",
        help="Job mode: single, array, or sequential (default: single for 1 input, array for multiple).",
        rich_help_panel=PANEL_GEN_JOB,
    ),
]
GenNameOpt = Annotated[
    str | None,
    typer.Option(
        "--name",
        "-n",
        help="Job name (defaults to input stem or batch name).",
        rich_help_panel=PANEL_GEN_JOB,
    ),
]
GenSubmitOpt = Annotated[
    bool,
    typer.Option(
        "--submit",
        help="Submit generated script(s) to the configured scheduler.",
        rich_help_panel=PANEL_GEN_JOB,
    ),
]
GenDryRunOpt = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="Validate without writing files or submitting.",
        rich_help_panel=PANEL_GEN_JOB,
    ),
]
GenCoresOpt = Annotated[
    int | None,
    typer.Option(
        "--cores",
        "-c",
        help="CPU cores / ntasks (auto-parsed for ORCA).",
        rich_help_panel=PANEL_GEN_RESOURCES,
    ),
]
GenMemGbOpt = Annotated[
    int | None,
    typer.Option(
        "--mem-gb",
        "-m",
        help="Total RAM in GB.",
        rich_help_panel=PANEL_GEN_RESOURCES,
    ),
]
GenTimeOpt = Annotated[
    float | None,
    typer.Option(
        "--time",
        "-t",
        help="Walltime in hours.",
        rich_help_panel=PANEL_GEN_RESOURCES,
    ),
]
GenPartitionOpt = Annotated[
    str | None,
    typer.Option(
        "--partition",
        help="Slurm partition or PBS queue (see scheduler docs for more directives).",
        rich_help_panel=PANEL_GEN_SCHEDULER,
    ),
]
GenSchedulerOptionsOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--scheduler-options",
        help="Raw scheduler directive passed straight to #SBATCH/#PBS (repeatable).",
        rich_help_panel=PANEL_GEN_SCHEDULER,
    ),
]
GenSendFilesOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--send-files",
        help="Additional file(s) to stage into the job directory (repeatable).",
        rich_help_panel=PANEL_GEN_SUPPORT,
    ),
]
GenSendDirOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--send-dir",
        help="Additional directory/directories to stage into the job directory (repeatable).",
        rich_help_panel=PANEL_GEN_SUPPORT,
    ),
]
GenEnvOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--env",
        help="Export KEY=VALUE in the job environment (repeatable).",
        rich_help_panel=PANEL_GEN_ENV,
    ),
]
GenProfileOpt = Annotated[
    str | None,
    typer.Option(
        "--profile",
        "-p",
        help="Cluster profile.",
        rich_help_panel=PANEL_CONFIG,
    ),
]
GenConfigOpt = Annotated[
    Path | None,
    typer.Option(
        "--config",
        help="Override path to config.toml.",
        rich_help_panel=PANEL_CONFIG,
    ),
]


@gen_app.command("orca", no_args_is_help=True)
def gen_orca_cmd(
    inputs: GenInputsArg = None,
    artifact: GenArtifactOpt = None,
    mode: GenModeOpt = None,
    name: GenNameOpt = None,
    submit: GenSubmitOpt = False,
    dry_run: GenDryRunOpt = False,
    cores: GenCoresOpt = None,
    mem_gb: Annotated[
        int | None,
        typer.Option(
            "--mem-gb",
            "-m",
            help="Total RAM in GB (mutually exclusive with --mem-surplus).",
            rich_help_panel=PANEL_GEN_RESOURCES,
        ),
    ] = None,
    time_hours: GenTimeOpt = None,
    partition: GenPartitionOpt = None,
    scheduler_options: GenSchedulerOptionsOpt = None,
    send_files: GenSendFilesOpt = None,
    send_dir: GenSendDirOpt = None,
    env_vars: GenEnvOpt = None,
    profile: GenProfileOpt = None,
    config_path: GenConfigOpt = None,
    mem_surplus: Annotated[
        float | None,
        typer.Option(
            "--mem-surplus",
            help="RAM multiplier above nprocs * %maxcore (default 2.0; mutually exclusive with --mem-gb).",
            rich_help_panel=PANEL_GEN_ORCA,
        ),
    ] = None,
    xtb_version: Annotated[
        str | None,
        typer.Option(
            "--xtb-version",
            help=(
                "xTB version used by ORCA's otool_xtb (exports ORCA_XTB_VERSION; "
                "validated against container metadata when available)."
            ),
            rich_help_panel=PANEL_GEN_ORCA,
        ),
    ] = None,
) -> None:
    """Generate ORCA job script(s) (auto-discovers *.inp in CWD if INPUTS omitted)."""
    _run_gen_or_submit(
        do_submit=submit,
        software="orca",
        inputs=inputs,
        artifact=artifact,
        mode=mode,
        name=name,
        cores=cores,
        mem_gb=mem_gb,
        mem_surplus=mem_surplus,
        time_hours=time_hours,
        partition=partition,
        scheduler_options=scheduler_options,
        flags="",
        standalone=False,
        send_files=send_files,
        send_dir=send_dir,
        use_input=False,
        use_reference=False,
        env_vars=env_vars,
        xtb_version=xtb_version,
        crest_version=None,
        dry_run=dry_run,
        profile=profile,
        config_path=config_path,
    )


@gen_app.command("gaussian", no_args_is_help=True)
def gen_gaussian_cmd(
    inputs: GenInputsArg = None,
    artifact: GenArtifactOpt = None,
    mode: GenModeOpt = None,
    name: GenNameOpt = None,
    submit: GenSubmitOpt = False,
    dry_run: GenDryRunOpt = False,
    cores: GenCoresOpt = None,
    mem_gb: GenMemGbOpt = None,
    time_hours: GenTimeOpt = None,
    partition: GenPartitionOpt = None,
    scheduler_options: GenSchedulerOptionsOpt = None,
    send_files: GenSendFilesOpt = None,
    send_dir: GenSendDirOpt = None,
    env_vars: GenEnvOpt = None,
    profile: GenProfileOpt = None,
    config_path: GenConfigOpt = None,
) -> None:
    """Generate Gaussian job script(s) (auto-discovers *.gjf/*.com in CWD if INPUTS omitted)."""
    _run_gen_or_submit(
        do_submit=submit,
        software="gaussian",
        inputs=inputs,
        artifact=artifact,
        mode=mode,
        name=name,
        cores=cores,
        mem_gb=mem_gb,
        mem_surplus=None,
        time_hours=time_hours,
        partition=partition,
        scheduler_options=scheduler_options,
        flags="",
        standalone=False,
        send_files=send_files,
        send_dir=send_dir,
        use_input=False,
        use_reference=False,
        env_vars=env_vars,
        xtb_version=None,
        crest_version=None,
        dry_run=dry_run,
        profile=profile,
        config_path=config_path,
    )


@gen_app.command("xtb", no_args_is_help=True)
def gen_xtb_cmd(
    inputs: GenInputsArg = None,
    artifact: GenArtifactOpt = None,
    mode: GenModeOpt = None,
    name: GenNameOpt = None,
    submit: GenSubmitOpt = False,
    dry_run: GenDryRunOpt = False,
    cores: GenCoresOpt = None,
    mem_gb: GenMemGbOpt = None,
    time_hours: GenTimeOpt = None,
    partition: GenPartitionOpt = None,
    scheduler_options: GenSchedulerOptionsOpt = None,
    send_files: GenSendFilesOpt = None,
    send_dir: GenSendDirOpt = None,
    env_vars: GenEnvOpt = None,
    profile: GenProfileOpt = None,
    config_path: GenConfigOpt = None,
    flags: Annotated[
        str,
        typer.Option(
            "--flags",
            "-f",
            help="Extra CLI flags for xtb.",
            rich_help_panel=PANEL_GEN_XTB,
        ),
    ] = "",
    xtb_version: Annotated[
        str | None,
        typer.Option(
            "--xtb-version",
            help=(
                "xTB version to run (exports XTB_VERSION; validated against container "
                "metadata when available)."
            ),
            rich_help_panel=PANEL_GEN_XTB,
        ),
    ] = None,
    use_input: Annotated[
        bool,
        typer.Option(
            "--use-input",
            help=(
                "Stage <basename>.inp as xtb.inp (xTB default input filename) and add "
                "--input xtb.inp unless already in --flags; the staged name is standard, "
                "so the same input can be shared across N geometries."
            ),
            rich_help_panel=PANEL_GEN_XTB,
        ),
    ] = False,
) -> None:
    """Generate xTB job script(s) (auto-discovers *.xyz/*.coord in CWD if INPUTS omitted)."""
    _run_gen_or_submit(
        do_submit=submit,
        software="xtb",
        inputs=inputs,
        artifact=artifact,
        mode=mode,
        name=name,
        cores=cores,
        mem_gb=mem_gb,
        mem_surplus=None,
        time_hours=time_hours,
        partition=partition,
        scheduler_options=scheduler_options,
        flags=flags,
        standalone=False,
        send_files=send_files,
        send_dir=send_dir,
        use_input=use_input,
        use_reference=False,
        env_vars=env_vars,
        xtb_version=xtb_version,
        crest_version=None,
        dry_run=dry_run,
        profile=profile,
        config_path=config_path,
    )


@gen_app.command("crest", no_args_is_help=True)
def gen_crest_cmd(
    inputs: GenInputsArg = None,
    artifact: GenArtifactOpt = None,
    mode: GenModeOpt = None,
    name: GenNameOpt = None,
    submit: GenSubmitOpt = False,
    dry_run: GenDryRunOpt = False,
    cores: GenCoresOpt = None,
    mem_gb: GenMemGbOpt = None,
    time_hours: GenTimeOpt = None,
    partition: GenPartitionOpt = None,
    scheduler_options: GenSchedulerOptionsOpt = None,
    send_files: GenSendFilesOpt = None,
    send_dir: GenSendDirOpt = None,
    env_vars: GenEnvOpt = None,
    profile: GenProfileOpt = None,
    config_path: GenConfigOpt = None,
    flags: Annotated[
        str,
        typer.Option(
            "--flags",
            "-f",
            help="Extra CLI flags for crest.",
            rich_help_panel=PANEL_GEN_CREST,
        ),
    ] = "",
    xtb_version: Annotated[
        str | None,
        typer.Option(
            "--xtb-version",
            help=(
                "xTB version called by CREST (exports XTB_VERSION; validated against "
                "container metadata when available)."
            ),
            rich_help_panel=PANEL_GEN_CREST,
        ),
    ] = None,
    crest_version: Annotated[
        str | None,
        typer.Option(
            "--crest-version",
            help=(
                "CREST version to run (exports CREST_VERSION; validated against container "
                "metadata when available)."
            ),
            rich_help_panel=PANEL_GEN_CREST,
        ),
    ] = None,
    standalone: Annotated[
        bool,
        typer.Option(
            "--standalone",
            help="CREST standalone argument order.",
            rich_help_panel=PANEL_GEN_CREST,
        ),
    ] = False,
    use_input: Annotated[
        bool,
        typer.Option(
            "--use-input",
            help=(
                "Stage <basename>.inp as crest.inp (CREST default input filename) and add "
                "--cinp crest.inp unless already in --flags; the staged name is standard, "
                "so the same input can be shared across N geometries."
            ),
            rich_help_panel=PANEL_GEN_CREST,
        ),
    ] = False,
    use_reference: Annotated[
        bool,
        typer.Option(
            "--use-reference",
            help=(
                "Stage <basename>.ref as coord.ref (CREST default reference filename); "
                "the standard name lets the same reference be shared across geometries."
            ),
            rich_help_panel=PANEL_GEN_CREST,
        ),
    ] = False,
) -> None:
    """Generate CREST job script(s) (auto-discovers *.xyz/*.coord in CWD if INPUTS omitted)."""
    _run_gen_or_submit(
        do_submit=submit,
        software="crest",
        inputs=inputs,
        artifact=artifact,
        mode=mode,
        name=name,
        cores=cores,
        mem_gb=mem_gb,
        mem_surplus=None,
        time_hours=time_hours,
        partition=partition,
        scheduler_options=scheduler_options,
        flags=flags,
        standalone=standalone,
        send_files=send_files,
        send_dir=send_dir,
        use_input=use_input,
        use_reference=use_reference,
        env_vars=env_vars,
        xtb_version=xtb_version,
        crest_version=crest_version,
        dry_run=dry_run,
        profile=profile,
        config_path=config_path,
    )


@gen_app.command("gxtb", no_args_is_help=True)
def gen_gxtb_cmd(
    inputs: GenInputsArg = None,
    artifact: GenArtifactOpt = None,
    mode: GenModeOpt = None,
    name: GenNameOpt = None,
    submit: GenSubmitOpt = False,
    dry_run: GenDryRunOpt = False,
    cores: GenCoresOpt = None,
    mem_gb: GenMemGbOpt = None,
    time_hours: GenTimeOpt = None,
    partition: GenPartitionOpt = None,
    scheduler_options: GenSchedulerOptionsOpt = None,
    send_files: GenSendFilesOpt = None,
    send_dir: GenSendDirOpt = None,
    env_vars: GenEnvOpt = None,
    profile: GenProfileOpt = None,
    config_path: GenConfigOpt = None,
    flags: Annotated[
        str,
        typer.Option(
            "--flags",
            "-f",
            help="Extra CLI flags for gxtb.",
            rich_help_panel=PANEL_GEN_GXTB,
        ),
    ] = "",
) -> None:
    """Generate g-xTB job script(s) (auto-discovers *.xyz in CWD if INPUTS omitted)."""
    _run_gen_or_submit(
        do_submit=submit,
        software="gxtb",
        inputs=inputs,
        artifact=artifact,
        mode=mode,
        name=name,
        cores=cores,
        mem_gb=mem_gb,
        mem_surplus=None,
        time_hours=time_hours,
        partition=partition,
        scheduler_options=scheduler_options,
        flags=flags,
        standalone=False,
        send_files=send_files,
        send_dir=send_dir,
        use_input=False,
        use_reference=False,
        env_vars=env_vars,
        xtb_version=None,
        crest_version=None,
        dry_run=dry_run,
        profile=profile,
        config_path=config_path,
    )
