"""Custom Rich help rendering for the cjobs CLI.

Typer's default rich help prints option panels before command panels. The
cjobs menus put the commands first, grouped into named panels (`Execution`,
`Environment`, `Configuration`), and keep the completion switches in a trailing
`ADDINS` panel.

Only group help (`TyperGroup`) is affected; single-command help keeps Typer's
default rendering (arguments then options).

---

Technical debt / review notes (kept on purpose until Typer offers a public hook):

* Typer has no public API to reorder help panels: ``rich_format_help``
  hard-codes Arguments -> Options -> Commands. ``_rich_format_help_commands_first``
  below is a port of ``typer.rich_utils.rich_format_help`` (written against
  Typer 0.29.4) with the command panels moved ahead of the option panels.
  It imports Typer internals (``typer.rich_utils._print_commands_panel``,
  ``_print_options_panel``, ``_get_help_text``, ``_get_rich_console``,
  ``_fix_linebreaks``, ``_make_rich_text``, ``_RICH_HELP_PANEL_NAME``,
  ``highlighter``; ``typer.core.HAS_RICH``, ``MARKUP_MODE_KEY``).
  When upgrading Typer, re-check those names and re-run
  ``tests/test_cli_menu.py``; if Typer exposes a panel-order hook, drop the
  port and use the public API instead.
* The ``ADDINS`` panel for ``--install-completion`` / ``--show-completion`` is
  configured in ``cjobs.cli.main`` (see the comment there): Typer's automatic
  completion options do not accept ``rich_help_panel``, so the app uses
  ``add_completion=False`` and re-declares those two options itself.
"""

# NOTE: the private Typer helpers imported below are not a public API; see the
# module docstring (review when bumping Typer).

from __future__ import annotations

from collections import defaultdict
from typing import ClassVar

from rich.align import Align
from rich.padding import Padding
from typer import rich_utils as _ru
from typer.core import HAS_RICH, MARKUP_MODE_KEY, TyperArgument, TyperGroup, TyperOption

PANEL_EXECUTION = "Execution"
PANEL_ENVIRONMENT = "Environment"
PANEL_CONFIG = "Configuration"
PANEL_ADDINS = "ADDINS"

PANEL_GEN_JOB = "Job"
PANEL_GEN_RESOURCES = "Resources"
PANEL_GEN_SCHEDULER = "Scheduler Options"
PANEL_GEN_SUPPORT = "Supporting files"
PANEL_GEN_ENV = "Environment"
PANEL_GEN_ORCA = "ORCA"
PANEL_GEN_XTB = "xTB"
PANEL_GEN_GXTB = "g-xTB"
PANEL_GEN_CREST = "CREST"

# Order of the top-level commands across all panels (Typer preserves the order
# of `list_commands`, so this drives both panel order and item order).
MAIN_COMMAND_ORDER: tuple[str, ...] = (
    # Execution
    "gen",
    # Environment
    "software",
    "sources",
    "modules",
    "sample",
    # Configuration
    "probe",
    "init",
    "profiles",
    "doctor",
    "version",
    "update",
)

GEN_COMMAND_ORDER: tuple[str, ...] = ("orca", "gaussian", "xtb", "crest", "gxtb")
SOFTWARE_COMMAND_ORDER: tuple[str, ...] = ("list", "info", "add", "remove")
SOURCES_COMMAND_ORDER: tuple[str, ...] = ("list", "add", "remove", "sync")

class CommandsFirstGroup(TyperGroup):
    """TyperGroup that renders command panels before option panels."""

    # Optional explicit command order; empty keeps Typer's registration order.
    command_order: ClassVar[tuple[str, ...]] = ()

    def list_commands(self, ctx):
        names = super().list_commands(ctx)
        if not self.command_order:
            return names
        ordered = [name for name in self.command_order if name in names]
        ordered.extend(name for name in names if name not in self.command_order)
        return ordered

    def format_help(self, ctx, formatter) -> None:
        if not HAS_RICH or self.rich_markup_mode is None:
            return super().format_help(ctx, formatter)
        if ctx.obj is None:
            ctx.obj = {}
        if isinstance(ctx.obj, dict):
            ctx.obj[MARKUP_MODE_KEY] = self.rich_markup_mode
        return _rich_format_help_commands_first(
            obj=self,
            ctx=ctx,
            markup_mode=self.rich_markup_mode,
        )


class CjobsMainGroup(CommandsFirstGroup):
    """Top-level cjobs group: fixed command/panel ordering."""

    command_order = MAIN_COMMAND_ORDER


class GenGroup(CommandsFirstGroup):
    """`cj gen` group: orca, gaussian, xtb, crest, gxtb in this order."""

    command_order = GEN_COMMAND_ORDER


class SoftwareGroup(CommandsFirstGroup):
    """`cj software` group: list, info, add, remove in this order."""

    command_order = SOFTWARE_COMMAND_ORDER


class SourcesGroup(CommandsFirstGroup):
    """`cj sources` group: list, add, remove, sync in this order."""

    command_order = SOURCES_COMMAND_ORDER


def _rich_format_help_commands_first(*, obj, ctx, markup_mode) -> None:
    """Mirror of Typer's rich_format_help with command panels printed first."""
    console = _ru._get_rich_console()

    # Usage
    console.print(
        Padding(_ru.highlighter(obj.get_usage(ctx)), 1),
        style=_ru.STYLE_USAGE_COMMAND,
    )

    # Help text
    if obj.help:
        console.print(
            Padding(
                Align(
                    _ru._get_help_text(obj=obj, markup_mode=markup_mode),
                    pad=False,
                ),
                (0, 1, 1, 1),
            )
        )

    panel_to_arguments: defaultdict[str, list[TyperArgument]] = defaultdict(list)
    panel_to_options: defaultdict[str, list[TyperOption]] = defaultdict(list)
    for param in obj.get_params(ctx):
        if getattr(param, "hidden", False):
            continue
        if isinstance(param, TyperArgument):
            panel_name = (
                getattr(param, _ru._RICH_HELP_PANEL_NAME, None) or _ru.ARGUMENTS_PANEL_TITLE
            )
            panel_to_arguments[panel_name].append(param)
        elif isinstance(param, TyperOption):
            panel_name = (
                getattr(param, _ru._RICH_HELP_PANEL_NAME, None) or _ru.OPTIONS_PANEL_TITLE
            )
            panel_to_options[panel_name].append(param)

    # Command panels first (default "Commands" panel, then named groups in
    # registration order).
    panel_to_commands: defaultdict[str, list] = defaultdict(list)
    for command_name in obj.list_commands(ctx):
        command = obj.get_command(ctx, command_name)
        if command and not command.hidden:
            panel_name = (
                getattr(command, _ru._RICH_HELP_PANEL_NAME, None)
                or _ru.COMMANDS_PANEL_TITLE
            )
            panel_to_commands[panel_name].append(command)

    max_cmd_len = max(
        [
            len(command.name or "")
            for commands in panel_to_commands.values()
            for command in commands
        ],
        default=0,
    )

    default_commands = panel_to_commands.get(_ru.COMMANDS_PANEL_TITLE, [])
    _ru._print_commands_panel(
        name=_ru.COMMANDS_PANEL_TITLE,
        commands=default_commands,
        markup_mode=markup_mode,
        console=console,
        cmd_len=max_cmd_len,
    )
    for panel_name, commands in panel_to_commands.items():
        if panel_name == _ru.COMMANDS_PANEL_TITLE:
            continue
        _ru._print_commands_panel(
            name=panel_name,
            commands=commands,
            markup_mode=markup_mode,
            console=console,
            cmd_len=max_cmd_len,
        )

    # Argument panels
    default_arguments = panel_to_arguments.get(_ru.ARGUMENTS_PANEL_TITLE, [])
    _ru._print_options_panel(
        name=_ru.ARGUMENTS_PANEL_TITLE,
        params=default_arguments,
        ctx=ctx,
        markup_mode=markup_mode,
        console=console,
    )
    for panel_name, arguments in panel_to_arguments.items():
        if panel_name == _ru.ARGUMENTS_PANEL_TITLE:
            continue
        _ru._print_options_panel(
            name=panel_name,
            params=arguments,
            ctx=ctx,
            markup_mode=markup_mode,
            console=console,
        )

    # Option panels
    default_options = panel_to_options.get(_ru.OPTIONS_PANEL_TITLE, [])
    _ru._print_options_panel(
        name=_ru.OPTIONS_PANEL_TITLE,
        params=default_options,
        ctx=ctx,
        markup_mode=markup_mode,
        console=console,
    )
    for panel_name, options in panel_to_options.items():
        if panel_name == _ru.OPTIONS_PANEL_TITLE:
            continue
        _ru._print_options_panel(
            name=panel_name,
            params=options,
            ctx=ctx,
            markup_mode=markup_mode,
            console=console,
        )

    # Epilogue
    if obj.epilog:
        lines = obj.epilog.split("\n\n")
        epilogue = _ru._fix_linebreaks(lines, markup_mode)
        epilogue_text = _ru._make_rich_text(text=epilogue, markup_mode=markup_mode)
        console.print(Padding(Align(epilogue_text, pad=False), 1))
