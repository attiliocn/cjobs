"""Bundled sample geometries (`cj sample`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cjobs.cli import app
from cjobs.samples import (
    SAMPLES,
    SampleError,
    list_samples,
    read_sample_xyz,
    resolve_sample,
    write_sample,
)

runner = CliRunner()


@pytest.mark.parametrize("sample", list_samples(), ids=lambda s: s.key)
def test_bundled_xyz_matches_declared_atom_count(sample) -> None:
    lines = [ln for ln in read_sample_xyz(sample).splitlines() if ln.strip()]
    assert int(lines[0]) == sample.atoms
    assert len(lines) == sample.atoms + 2  # count + comment + atoms
    for line in lines[2:]:
        fields = line.split()
        assert len(fields) == 4, line
        assert fields[0].isalpha()
        [float(value) for value in fields[1:]]


def test_sample_registry_keys_are_unique() -> None:
    keys = [sample.key for sample in SAMPLES]
    assert len(keys) == len(set(keys)) == 3
    assert {sample.filename for sample in SAMPLES} == {
        s.filename for s in list_samples()
    }


def test_aliases_resolve_to_same_sample() -> None:
    assert resolve_sample("WATER").key == resolve_sample("h2o").key == "water"
    assert resolve_sample(" ts ").key == "ts"


def test_unknown_sample_raises() -> None:
    with pytest.raises(SampleError, match="Unknown sample 'unobtainium'"):
        resolve_sample("unobtainium")


def test_write_sample_refuses_overwrite_without_force(tmp_path: Path) -> None:
    sample = resolve_sample("water")
    written = write_sample(sample, tmp_path)
    assert written.read_text(encoding="utf-8") == read_sample_xyz(sample)
    with pytest.raises(SampleError, match="already exists"):
        write_sample(sample, tmp_path)
    write_sample(sample, tmp_path, overwrite=True)


def test_cli_list_shows_every_sample() -> None:
    res = runner.invoke(app, ["sample", "--list"])
    assert res.exit_code == 0, res.stdout
    for sample in list_samples():
        assert sample.key in res.stdout
        assert sample.filename in res.stdout
    assert "CC-BY-4.0" in res.stdout


def test_cli_help_documents_no_arg_default() -> None:
    res = runner.invoke(app, ["sample", "--help"])
    assert res.exit_code == 0, res.stdout
    out = " ".join(res.output.replace("│", " ").split())
    assert "With no sample given, lists the bundled samples" in out
    assert "default when no sample is given" in out


def test_cli_writes_sample_into_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    res = runner.invoke(app, ["sample", "melatonin"])
    assert res.exit_code == 0, res.stdout
    target = tmp_path / "mconf_1_melatonin.xyz"
    assert target.exists()
    assert target.read_text(encoding="utf-8").splitlines()[0] == "33"


def test_cli_honours_dir_option(tmp_path: Path) -> None:
    destination = tmp_path / "inputs"
    res = runner.invoke(app, ["sample", "ts", "--dir", str(destination)])
    assert res.exit_code == 0, res.stdout
    assert (destination / "bhperi_13ts_1a.xyz").exists()


def test_cli_all_writes_three_samples(tmp_path: Path) -> None:
    res = runner.invoke(app, ["sample", "--all", "--dir", str(tmp_path)])
    assert res.exit_code == 0, res.stdout
    assert len(list(tmp_path.glob("*.xyz"))) == 3


def test_cli_existing_file_fails_without_force(tmp_path: Path) -> None:
    runner.invoke(app, ["sample", "water", "--dir", str(tmp_path)])
    res = runner.invoke(app, ["sample", "water", "--dir", str(tmp_path)])
    assert res.exit_code == 1
    res_force = runner.invoke(app, ["sample", "water", "--dir", str(tmp_path), "--force"])
    assert res_force.exit_code == 0, res_force.stdout
