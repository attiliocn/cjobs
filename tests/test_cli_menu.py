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
    "software",
    "sources",
    "modules",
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
        ["gen", "orca"],
        ["gen", "gaussian"],
        ["gen", "xtb"],
        ["gen", "crest"],
        ["gen", "gxtb"],
        ["probe"],
        ["init"],
        ["update"],
        ["doctor"],
        ["sample"],
        ["sample", "get"],
        ["profiles", "use"],
        ["software"],
        ["software", "info"],
        ["software", "add"],
        ["software", "remove"],
        ["sources"],
        ["sources", "add"],
        ["sources", "remove"],
        ["modules"],
    ],
)
def test_commands_requiring_args_show_help_when_called_empty(args: list[str]) -> None:
    res = runner.invoke(app, args)
    assert "Usage:" in res.output
    assert "Missing argument" not in res.output


def test_submit_top_level_command_removed() -> None:
    res = runner.invoke(app, ["submit", "orca"])
    assert res.exit_code != 0
    assert "No such command" in res.output


def test_gen_group_lists_software_subcommands() -> None:
    res = runner.invoke(app, ["gen", "--help"])
    assert res.exit_code == 0, res.output
    commands = re.findall(r"^│ ([a-z]+)\s{2,}", res.output, re.M)
    assert commands == ["orca", "gaussian", "xtb", "crest", "gxtb"]


def test_gen_orca_help_panels_and_flags() -> None:
    res = runner.invoke(app, ["gen", "orca", "--help"])
    assert res.exit_code == 0, res.output
    out = res.output
    titles = [
        "╭─ Job ",
        "╭─ Resources ",
        "╭─ Scheduler Options ",
        "╭─ Supporting files ",
        "╭─ Environment ",
        "╭─ Configuration ",
        "╭─ ORCA ",
    ]
    positions = [out.index(t) for t in titles]
    assert positions == sorted(positions)
    assert "--submit" in out
    assert "--scheduler-options" in out
    assert "--send-dir" in out
    assert "--env" in out
    assert "--mem-surplus" in out
    assert "--xtb-version" in out
    for excluded in [
        "--nodes",
        "--flags",
        "--standalone",
        "--use-input",
        "--use-reference",
        "--crest-version",
    ]:
        assert excluded not in out


def test_software_sources_modules_command_order() -> None:
    sw = runner.invoke(app, ["software", "--help"])
    assert sw.exit_code == 0, sw.output
    assert re.findall(r"^│ ([a-z]+)\s{2,}", sw.output, re.M) == ["list", "info", "add", "remove"]

    src = runner.invoke(app, ["sources", "--help"])
    assert src.exit_code == 0, src.output
    assert re.findall(r"^│ ([a-z]+)\s{2,}", src.output, re.M) == ["list", "add", "remove", "sync"]

    mods = runner.invoke(app, ["modules", "--help"])
    assert mods.exit_code == 0, mods.output
    assert re.findall(r"^│ ([a-z]+)\s{2,}", mods.output, re.M) == ["list"]


def test_gen_software_specific_help_isolation() -> None:
    gaussian = runner.invoke(app, ["gen", "gaussian", "--help"])
    assert gaussian.exit_code == 0, gaussian.output
    for excluded in [
        "--mem-surplus",
        "--flags",
        "--standalone",
        "--use-input",
        "--use-reference",
        "--xtb-version",
        "--crest-version",
    ]:
        assert excluded not in gaussian.output

    xtb = runner.invoke(app, ["gen", "xtb", "--help"])
    assert xtb.exit_code == 0, xtb.output
    assert "xTB" in xtb.output
    assert "--flags" in xtb.output
    assert "--use-input" in xtb.output
    assert "--xtb-version" in xtb.output
    assert "xtb.inp" in xtb.output
    for excluded in ["--mem-surplus", "--standalone", "--use-reference", "--crest-version"]:
        assert excluded not in xtb.output

    crest = runner.invoke(app, ["gen", "crest", "--help"])
    assert crest.exit_code == 0, crest.output
    assert "CREST" in crest.output
    for included in [
        "--flags",
        "--standalone",
        "--use-input",
        "--use-reference",
        "--xtb-version",
        "--crest-version",
    ]:
        assert included in crest.output
    assert "crest.inp" in crest.output
    assert "coord.ref" in crest.output
    assert "--mem-surplus" not in crest.output

    gxtb = runner.invoke(app, ["gen", "gxtb", "--help"])
    assert gxtb.exit_code == 0, gxtb.output
    assert "g-xTB" in gxtb.output
    assert "--flags" in gxtb.output
    assert "--env" in gxtb.output
    for excluded in [
        "--mem-surplus",
        "--standalone",
        "--use-input",
        "--use-reference",
        "--xtb-version",
        "--crest-version",
    ]:
        assert excluded not in gxtb.output


@pytest.mark.parametrize(
    "args",
    [
        ["gen", "--help"],
        ["probe", "--help"],
        ["init", "--help"],
        ["update", "--help"],
        ["doctor", "--help"],
        ["sample", "--help"],
        ["software", "--help"],
        ["sources", "--help"],
        ["modules", "--help"],
        ["profiles", "--help"],
    ],
)
def test_subcommand_panels_render_commands_before_options(args: list[str]) -> None:
    res = runner.invoke(app, args)
    assert res.exit_code == 0, res.output
    out = res.output
    assert "Commands" in out
    assert "Options" in out
    assert out.index("Commands") < out.index("Options")
