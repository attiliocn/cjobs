"""Tests for ORCA input resource parsing and natural sorting."""

from __future__ import annotations

from pathlib import Path

import pytest

from cjobs.parsers.orca import (
    OrcaParseError,
    calculate_orca_memory_gb,
    natural_sort_key,
    parse_orca_input,
    validate_orca_batch,
)


def test_natural_sort_order() -> None:
    names = ["water10.inp", "water2.inp", "water1.inp", "water20.inp"]
    assert sorted(names, key=natural_sort_key) == [
        "water1.inp",
        "water2.inp",
        "water10.inp",
        "water20.inp",
    ]


def test_parse_orca_pal_block_and_maxcore(tmp_path: Path) -> None:
    inp = tmp_path / "mol.inp"
    inp.write_text(
        "# Comment with ! pal99\n! DLPNO-CCSD(T1) TightPNO\n%maxcore 16000\n%pal\n  nprocs 8\nend\n"
    )
    res = parse_orca_input(inp)
    assert res.nprocs == 8
    assert res.maxcore_mb == 16000


def test_parse_orca_bang_pal_shorthand(tmp_path: Path) -> None:
    inp = tmp_path / "mol.inp"
    inp.write_text("! B3LYP def2-SVP PAL4\n%maxcore 4000\n")
    res = parse_orca_input(inp)
    assert res.nprocs == 4
    assert res.maxcore_mb == 4000


def test_calculate_orca_memory_gb() -> None:
    # 2.0 * 8 * 16000 MB = 256000 MB -> 256 GB
    assert calculate_orca_memory_gb(8, 16000, surplus_factor=2.0) == 256
    # 1.34 * 4 * 15000 MB = 80400 MB -> 81 GB (ceil)
    assert calculate_orca_memory_gb(4, 15000, surplus_factor=1.34) == 81


def test_validate_orca_batch_rejects_mismatched_cores(tmp_path: Path) -> None:
    f1 = tmp_path / "a.inp"
    f2 = tmp_path / "b.inp"
    f1.write_text("! pal4\n%maxcore 8000\n")
    f2.write_text("! pal8\n%maxcore 8000\n")
    with pytest.raises(OrcaParseError, match="different core counts"):
        validate_orca_batch([f1, f2])


def test_validate_orca_batch_warns_on_differing_maxcore(tmp_path: Path) -> None:
    f1 = tmp_path / "a.inp"
    f2 = tmp_path / "b.inp"
    f1.write_text("! pal4\n%maxcore 8000\n")
    f2.write_text("! pal4\n%maxcore 16000\n")
    batch = validate_orca_batch([f1, f2])
    assert batch.nprocs == 4
    assert batch.maxcore_mb == 16000
    assert batch.recommended_mem_gb == 128
    assert len(batch.warnings) == 1
