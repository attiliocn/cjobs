"""Tests for the CLI menu layout: command panels, grouping, and version command."""

from __future__ import annotations

import re

import pytest
from typer.testing import CliRunner

from cjobs import __version__
from cjobs.cli import app

runner = CliRunner()

EXPECTED_COMMAND_ORDER = [
    "gen",
    "submit",
    "software",
    "sample",
    "probe",
    "init",
    "profiles",
    "doctor",
    "version",
    "update",
]


def test_version_command_prints_version() -> None:
    res = runner.invoke(app, ["version"])
    assert res.exit_code == 0, res.output
    assert res.output.strip() == f"cjobs {__version__}"


@pytest.mark.parametrize("flag", ["--version", "--update"])
def test_removed_top_level_flags(flag: str) -> None:
    res = runner.invoke(app, [flag])
    assert res.exit_code != 0
    assert "No such option" in res.output


def test_main_help_groups_and_panel_order() -> None:
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0, res.output
    out = res.output

    # Command panels come before option panels; ADDINS is the last panel.
    titles = ["Execution", "Environment", "Configuration", "Options", "ADDINS"]
    positions = [out.index(title) for title in titles]
    assert positions == sorted(positions)

    # Commands appear in the dictated order across the panels.
    commands = re.findall(r"^│ ([a-z]+)\s{2,}", out, re.M)
    assert commands == EXPECTED_COMMAND_ORDER


def test_completion_options_in_addins_panel() -> None:
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0, res.output
    out = res.output
    addins = out[out.index("ADDINS") :]
    assert "--install-completion" in addins
    assert "--show-completion" in addins
    # The completion switches are not duplicated in the default Options panel.
    options = out[out.index("Options") : out.index("ADDINS")]
    assert "--install-completion" not in options
    assert "--show-completion" not in options


@pytest.mark.parametrize(
    "args",
    [
        ["gen"],
        ["submit"],
        ["profiles", "use"],
        ["software", "add"],
        ["software", "add", "artifact"],
        ["software", "add", "source"],
    ],
)
def test_commands_requiring_args_show_help_when_called_empty(args: list[str]) -> None:
    res = runner.invoke(app, args)
    assert "Usage:" in res.output
    assert "Missing argument" not in res.output


@pytest.mark.parametrize(
    "args",
    [
        ["software", "--help"],
        ["profiles", "--help"],
        ["software", "add", "--help"],
        ["software", "sources", "--help"],
    ],
)
def test_subcommand_panels_render_commands_before_options(args: list[str]) -> None:
    res = runner.invoke(app, args)
    assert res.exit_code == 0, res.output
    out = res.output
    assert "Commands" in out
    assert "Options" in out
    assert out.index("Commands") < out.index("Options")
