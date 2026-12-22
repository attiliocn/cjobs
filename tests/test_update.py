"""Tests for the self-update checker (`cj update`)."""

from __future__ import annotations

import io
import urllib.error

import pytest
from typer.testing import CliRunner

from cjobs import __version__
from cjobs.cli import app
from cjobs.update import (
    UpdateError,
    UpdateStatus,
    check_for_update,
    fetch_remote_version,
    install_spec,
    parse_version,
)

runner = CliRunner()


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _opener_returning(text: str):
    def _open(url, timeout=None):
        return _FakeResponse(text.encode("utf-8"))

    return _open


def test_parse_and_compare_versions() -> None:
    assert parse_version("0.10.2") > parse_version("0.9.9")
    assert parse_version("1.0.0") > parse_version("0.99.99")
    assert UpdateStatus("0.6.0", "0.7.0", "refactor").update_available
    assert not UpdateStatus("0.7.0", "0.7.0", "refactor").update_available
    assert not UpdateStatus("0.8.0", "0.7.0", "refactor").update_available
    with pytest.raises(UpdateError):
        parse_version("garbage")


def test_fetch_remote_version_and_errors() -> None:
    opener = _opener_returning('"""doc"""\n\n__version__ = "9.9.9"\n')
    assert fetch_remote_version("refactor", opener=opener) == "9.9.9"

    with pytest.raises(UpdateError, match="__version__"):
        fetch_remote_version("refactor", opener=_opener_returning("nothing here"))

    def _http_404(url, timeout=None):
        full_url = url.full_url if hasattr(url, "full_url") else url
        raise urllib.error.HTTPError(full_url, 404, "Not Found", {}, None)  # type: ignore[arg-type]

    with pytest.raises(UpdateError, match="private"):
        fetch_remote_version("refactor", opener=_http_404)

    def _offline(url, timeout=None):
        raise urllib.error.URLError("no route")

    with pytest.raises(UpdateError, match="offline"):
        fetch_remote_version("refactor", opener=_offline)


def test_install_spec_default_and_override(monkeypatch) -> None:
    monkeypatch.delenv("CJOBS_UPDATE_SPEC", raising=False)
    assert install_spec("refactor") == "git+https://github.com/attiliocn/cjobs.git@refactor"
    monkeypatch.setenv("CJOBS_UPDATE_SPEC", "git+ssh://git@github.com/attiliocn/cjobs.git@refactor")
    assert install_spec("refactor").startswith("git+ssh://")


def test_check_for_update_uses_installed_version() -> None:
    status = check_for_update("refactor", opener=_opener_returning('__version__ = "99.0.0"\n'))
    assert status.current == __version__
    assert status.update_available


def test_cli_update_check_reports_without_installing(monkeypatch) -> None:
    monkeypatch.setattr(
        "cjobs.cli.check_for_update", lambda ref: UpdateStatus(__version__, "99.0.0", ref)
    )
    called: list[str] = []
    monkeypatch.setattr("cjobs.cli.perform_update", lambda ref: called.append(ref) or 0)

    res = runner.invoke(app, ["update", "check"])
    assert res.exit_code == 0, res.output
    assert "Update available" in res.output
    assert called == []


def test_cli_update_installs_when_newer(monkeypatch) -> None:
    monkeypatch.setattr(
        "cjobs.cli.check_for_update", lambda ref: UpdateStatus(__version__, "99.0.0", ref)
    )
    called: list[str] = []
    monkeypatch.setattr("cjobs.cli.perform_update", lambda ref: called.append(ref) or 0)

    res = runner.invoke(app, ["update", "start"])
    assert res.exit_code == 0, res.output
    assert called == ["refactor"]
    assert "Update completed" in res.output


def test_cli_update_up_to_date_and_offline(monkeypatch) -> None:
    monkeypatch.setattr(
        "cjobs.cli.check_for_update", lambda ref: UpdateStatus(__version__, __version__, ref)
    )
    res = runner.invoke(app, ["update", "start"])
    assert res.exit_code == 0, res.output
    assert "up to date" in res.output

    def _offline(ref):
        raise UpdateError("Could not reach host")

    monkeypatch.setattr("cjobs.cli.check_for_update", _offline)
    res_off = runner.invoke(app, ["update", "check"])
    assert res_off.exit_code == 1


def test_perform_update_execs_uv_with_matching_python(monkeypatch) -> None:
    import sys

    from cjobs.update import perform_update

    monkeypatch.setattr("cjobs.update.shutil.which", lambda name: "/usr/bin/uv")
    monkeypatch.setattr("cjobs.update.is_uv_tool_install", lambda: True)
    monkeypatch.delenv("CJOBS_UPDATE_SPEC", raising=False)

    captured: list[tuple[str, list[str]]] = []

    def _fake_execv(path: str, args: list[str]) -> None:
        captured.append((path, args))

    monkeypatch.setattr("cjobs.update.os.execv", _fake_execv)
    perform_update("refactor")

    assert len(captured) == 1
    path, args = captured[0]
    assert path == "/usr/bin/uv"
    assert args == [
        "/usr/bin/uv",
        "tool",
        "install",
        "--reinstall",
        "--force",
        "--python",
        f"{sys.version_info.major}.{sys.version_info.minor}",
        "git+https://github.com/attiliocn/cjobs.git@refactor",
    ]
