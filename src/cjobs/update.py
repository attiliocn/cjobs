"""Self-update support: compare the installed version against the remote repository."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from cjobs import __version__

REPO = "attiliocn/cjobs"
DEFAULT_REF = "refactor"
SPEC_ENV_VAR = "CJOBS_UPDATE_SPEC"
UV_INSTALL_DOCS = "https://docs.astral.sh/uv/getting-started/installation/"

_VERSION_RE = re.compile(r"^\s*(\d+)\.(\d+)\.(\d+)")
_REMOTE_VERSION_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")


class UpdateError(RuntimeError):
    """Raised when the update check or the update itself cannot be completed."""


@dataclass(frozen=True)
class UpdateStatus:
    current: str
    latest: str
    ref: str

    @property
    def update_available(self) -> bool:
        return parse_version(self.latest) > parse_version(self.current)


def parse_version(text: str) -> tuple[int, int, int]:
    """Parse the leading MAJOR.MINOR.PATCH of a version string."""
    match = _VERSION_RE.match(text)
    if not match:
        raise UpdateError(f"Cannot parse version string: {text!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def remote_version_url(ref: str) -> str:
    return f"https://raw.githubusercontent.com/{REPO}/{ref}/src/cjobs/__init__.py"


def install_spec(ref: str) -> str:
    """pip/uv requirement used to (re)install cjobs from the repository."""
    return os.environ.get(SPEC_ENV_VAR) or f"git+https://github.com/{REPO}.git@{ref}"


def fetch_remote_version(
    ref: str = DEFAULT_REF,
    *,
    timeout: float = 5.0,
    opener: Callable[..., object] = urllib.request.urlopen,
) -> str:
    """Read `__version__` from the remote repository without cloning (short timeout)."""
    url = remote_version_url(ref)
    try:
        with opener(url, timeout=timeout) as response:  # type: ignore[operator]
            body = response.read().decode("utf-8", errors="replace")  # type: ignore[attr-defined]
    except urllib.error.HTTPError as exc:
        hint = " (repository may be private or the ref does not exist)" if exc.code == 404 else ""
        raise UpdateError(f"Remote returned HTTP {exc.code} for {url}{hint}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(
            f"Could not reach {url} within {timeout:.0f}s ({exc}). "
            "Is this host offline (e.g. a compute node)?"
        ) from exc

    match = _REMOTE_VERSION_RE.search(body)
    if not match:
        raise UpdateError(f"Could not find __version__ in remote file {url}.")
    return match.group(1)


def check_for_update(
    ref: str = DEFAULT_REF,
    *,
    timeout: float = 5.0,
    opener: Callable[..., object] = urllib.request.urlopen,
) -> UpdateStatus:
    latest = fetch_remote_version(ref, timeout=timeout, opener=opener)
    return UpdateStatus(current=__version__, latest=latest, ref=ref)


def is_uv_tool_install() -> bool:
    """True when running from an environment managed by `uv tool install`."""
    return f"{os.sep}uv{os.sep}tools{os.sep}" in sys.prefix


def perform_update(ref: str = DEFAULT_REF) -> int:
    """Reinstall cjobs through uv, streaming uv's own output so the user sees progress."""
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise UpdateError(f"'uv' not found in PATH. Install it first: {UV_INSTALL_DOCS}")
    if not is_uv_tool_install():
        raise UpdateError(
            "This cjobs is not installed via 'uv tool install' (development checkout?); "
            "update it with git/uv sync instead."
        )
    cmd = [uv_bin, "tool", "install", "--reinstall", install_spec(ref)]
    return subprocess.run(cmd, check=False).returncode
