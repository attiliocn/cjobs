"""ORCA input resource parser (%pal nprocs / ! palN and %maxcore) and natural sorting."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

_PAL_BANG_RE = re.compile(r"(?:^|\s)pal(\d+)(?:\s|$)", re.IGNORECASE)
_PAL_BLOCK_START_RE = re.compile(r"^\s*%pal(?:\s|$)", re.IGNORECASE)
_NPROCS_RE = re.compile(r"\bnprocs\s+(\d+)", re.IGNORECASE)
_END_RE = re.compile(r"(?:^|\s)end(?:\s|$)", re.IGNORECASE)
_MAXCORE_RE = re.compile(r"^\s*%maxcore\s+(\d+)", re.IGNORECASE)
_NATURAL_CHUNK_RE = re.compile(r"(\d+)")


class OrcaParseError(ValueError):
    """Raised when ORCA inputs have missing or conflicting resource declarations."""


@dataclass(frozen=True)
class OrcaResources:
    nprocs: int | None
    maxcore_mb: int | None


@dataclass(frozen=True)
class OrcaBatchResources:
    nprocs: int
    maxcore_mb: int
    recommended_mem_gb: int
    warnings: tuple[str, ...]


def natural_sort_key(text: str) -> list[int | str]:
    """Sort key matching natural order (e.g. water2.inp before water10.inp)."""
    return [int(part) if part.isdigit() else part.lower() for part in _NATURAL_CHUNK_RE.split(text)]


def parse_orca_input(path: Path) -> OrcaResources:
    """Extract nprocs (%pal nprocs N or ! palN) and %maxcore N (MB) from an ORCA input file."""
    nprocs: int | None = None
    maxcore_mb: int | None = None
    in_pal = False

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue

        if line.startswith("!"):
            match = _PAL_BANG_RE.search(line)
            if match:
                nprocs = int(match.group(1))

        if _PAL_BLOCK_START_RE.match(line):
            in_pal = True

        if in_pal:
            nprocs_match = _NPROCS_RE.search(line)
            if nprocs_match:
                nprocs = int(nprocs_match.group(1))
            if _END_RE.search(line) and not re.fullmatch(r"%pal", line, re.IGNORECASE):
                in_pal = False

        maxcore_match = _MAXCORE_RE.match(line)
        if maxcore_match:
            maxcore_mb = int(maxcore_match.group(1))

    return OrcaResources(nprocs=nprocs, maxcore_mb=maxcore_mb)


def calculate_orca_memory_gb(
    nprocs: int,
    maxcore_mb: int,
    *,
    surplus_factor: float = 2.0,
) -> int:
    """Compute Slurm/PBS total RAM (GB) with safety margin above nprocs * %maxcore.

    ORCA's manual recommends at least ~33% headroom (maxcore * nprocs <= 0.75 * RAM),
    and DLPNO-CCSD(T) production runs empirically benefit from 100% surplus (factor 2.0).
    """
    if nprocs <= 0 or maxcore_mb <= 0:
        raise ValueError("nprocs and maxcore_mb must be positive integers")
    if surplus_factor < 1.0:
        raise ValueError("surplus_factor must be >= 1.0")
    total_mb = surplus_factor * nprocs * maxcore_mb
    return math.ceil(total_mb / 1000.0)


def validate_orca_batch(
    paths: list[Path],
    *,
    surplus_factor: float = 2.0,
) -> OrcaBatchResources:
    """Parse a batch of ORCA inputs, enforcing uniform nprocs and sizing memory safely."""
    if not paths:
        raise OrcaParseError("No ORCA input files provided.")

    nprocs: int | None = None
    max_maxcore = 0
    warnings: list[str] = []

    for path in paths:
        res = parse_orca_input(path)
        if res.nprocs is None or res.nprocs <= 0:
            raise OrcaParseError(
                f"Could not detect core count (%pal nprocs or ! palN) in '{path.name}'."
            )
        if res.maxcore_mb is None or res.maxcore_mb <= 0:
            raise OrcaParseError(f"Could not detect %maxcore in '{path.name}'.")

        if nprocs is None:
            nprocs = res.nprocs
        elif res.nprocs != nprocs:
            raise OrcaParseError(
                f"Inputs with different core counts are not allowed in the same batch: "
                f"'{path.name}' declares {res.nprocs} cores (expected {nprocs})."
            )

        if max_maxcore > 0 and res.maxcore_mb != max_maxcore:
            warnings.append(
                f"'{path.name}' uses %maxcore {res.maxcore_mb} MB "
                f"(another input uses {max_maxcore} MB); sizing memory from the largest value."
            )
        if res.maxcore_mb > max_maxcore:
            max_maxcore = res.maxcore_mb

    assert nprocs is not None
    recommended_mem_gb = calculate_orca_memory_gb(
        nprocs, max_maxcore, surplus_factor=surplus_factor
    )
    return OrcaBatchResources(
        nprocs=nprocs,
        maxcore_mb=max_maxcore,
        recommended_mem_gb=recommended_mem_gb,
        warnings=tuple(warnings),
    )
