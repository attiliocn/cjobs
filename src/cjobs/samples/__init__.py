"""Bundled sample geometries for smoke-testing generated job scripts.

The XYZ files live in ``samples/data`` and ship with the package, so
``cj sample water`` works on a login node where no repository checkout exists.
Provenance and licensing are documented in ``samples/data/ATTRIBUTION.md``
(GMTKN55 subsets, CC-BY-4.0).
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

SUITE_DIRNAME = "cj_smoke-tests"

_ATTRIBUTION = (
    "GMTKN55-derived geometry, CC-BY-4.0 (L. Goerigk et al., "
    "Phys. Chem. Chem. Phys. 2017, 19, 32184; DOI 10.1039/C7CP04913G)."
)


class SampleError(Exception):
    """Raised when a sample cannot be resolved or written."""


@dataclass(frozen=True)
class Sample:
    key: str
    filename: str
    atoms: int
    summary: str
    aliases: tuple[str, ...] = ()


SAMPLES: tuple[Sample, ...] = (
    Sample(
        key="water",
        filename="water27_h2o.xyz",
        atoms=3,
        summary="WATER27 H2O monomer: single point / smoke test of jobfile generation.",
        aliases=("h2o", "water27"),
    ),
    Sample(
        key="ts",
        filename="bhperi_13ts_1a.xyz",
        atoms=9,
        summary="BHPERI 13ts_1a (N2O + C2H4, 27.6 kcal/mol): optts / IRC.",
        aliases=("bhperi", "transition-state"),
    ),
    Sample(
        key="melatonin",
        filename="mconf_1_melatonin.xyz",
        atoms=33,
        summary="MCONF_1 melatonin global minimum: opt / single point on a medium molecule.",
        aliases=("mconf", "conformer"),
    ),
)

_BY_NAME: dict[str, Sample] = {
    name: sample for sample in SAMPLES for name in (sample.key, *sample.aliases)
}


def list_samples() -> tuple[Sample, ...]:
    """Return every bundled sample, in display order."""
    return SAMPLES


def attribution_note() -> str:
    """Return the one-line license/attribution notice for the sample geometries."""
    return _ATTRIBUTION


def resolve_sample(name: str) -> Sample:
    """Look up a sample by key or alias (case-insensitive)."""
    sample = _BY_NAME.get(name.strip().lower())
    if sample is None:
        known = ", ".join(sample.key for sample in SAMPLES)
        raise SampleError(f"Unknown sample '{name}'. Available: {known}.")
    return sample


def read_sample_xyz(sample: Sample) -> str:
    """Return the XYZ text bundled for ``sample``."""
    try:
        return files("cjobs.samples").joinpath("data", sample.filename).read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError) as exc:  # corrupted/partial install
        raise SampleError(f"Bundled sample file missing: {sample.filename}") from exc


def write_sample(sample: Sample, directory: Path, *, overwrite: bool = False) -> Path:
    """Write ``sample`` into ``directory`` and return the written path."""
    directory = directory.expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / sample.filename
    if target.exists() and not overwrite:
        raise SampleError(f"{target} already exists; pass --force to overwrite.")
    target.write_text(read_sample_xyz(sample), encoding="utf-8")
    return target


def write_smoke_suite(directory: Path, *, overwrite: bool = False) -> Path:
    """Create the smoke-test suite directory (currently an empty placeholder)."""
    target = directory.expanduser()
    if target.exists():
        if not target.is_dir():
            raise SampleError(f"{target} exists and is not a directory.")
        if any(target.iterdir()) and not overwrite:
            raise SampleError(
                f"{target} already exists and is not empty; pass --force to overwrite."
            )
    target.mkdir(parents=True, exist_ok=True)
    return target
