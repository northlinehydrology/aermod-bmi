"""Fixtures: AERMOD builds and fresh copies of EPA's small test cases (tests/epa).

The exchange build is found as the package finds it (AERMOD_EXCHANGE, build/exchange/, or ``aermod-bmi build``'s
folder); the stock build from AERMOD_STOCK or build/stock/; AERMET as aermod_bmi.aermet finds it (AERMET,
build/aermet/, or ``aermod-bmi build --aermet``'s folder). Tests that need one are skipped without it, or fail
with AERMOD_BMI_REQUIRE=1 (as in CI, so a build that went missing can't pass unseen).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aermod_bmi import find_executable

ROOT = Path(__file__).resolve().parents[1]
EPA = ROOT / "tests" / "epa"
EXE = ".exe" if sys.platform == "win32" else ""

DATE = re.compile(r"\b\d\d/\d\d/\d\d\b")
TIME = re.compile(r"\b\d\d:\d\d:\d\d\b")


def _missing(why: str):
    if os.environ.get("AERMOD_BMI_REQUIRE") == "1":
        pytest.fail(why)
    pytest.skip(why)


@pytest.fixture(scope="session")
def exchange_exe() -> Path:
    try:
        exe = find_executable()
    except FileNotFoundError as e:
        _missing(str(e))
    if not exe.exists():
        _missing(f"no AERMOD exchange executable at {exe}")
    return exe


@pytest.fixture(scope="session")
def stock_exe() -> Path:
    exe = Path(os.environ.get("AERMOD_STOCK", ROOT / "build" / "stock" / f"aermod{EXE}"))
    if not exe.exists():
        _missing(f"no stock AERMOD at {exe} (tools/build_aermod.sh, or set AERMOD_STOCK)")
    return exe


@pytest.fixture(scope="session")
def aermet_exe() -> Path:
    from aermod_bmi.aermet import find_aermet
    try:
        exe = find_aermet()
    except FileNotFoundError as e:
        _missing(str(e))
    if not exe.exists():
        _missing(f"no AERMET at {exe} (tools/build_aermet.sh, or set AERMET)")
    return exe


def make_case(work: Path) -> Path:
    """A fresh copy of EPA's small cases at ``work``, laid out as EPA's suite is: inputs/, meteorology/, Outputs/,
    postfiles/, plotfiles/."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    shutil.copytree(EPA / "inputs", work / "inputs")
    shutil.copytree(EPA / "meteorology", work / "meteorology")
    for d in ("Outputs", "postfiles", "plotfiles"):
        (work / d).mkdir()
    return work


def write_config(work: Path, name: str, exe: Path | None = None, run_dir: str | None = None) -> Path:
    """A TOML config that runs ``name`` with its main output in Outputs/, as EPA's suite does."""
    cfg = work / f"{name}.toml"
    text = f'input = "inputs/{name}.inp"\noutput = "../Outputs/{name}.out"\n'
    if exe is not None:
        text += f'executable = "{Path(exe).as_posix()}"\n'
    if run_dir is not None:
        text += f'run_dir = "{run_dir}"\n'
    cfg.write_text(text)
    return cfg


def run_stock(exe: Path, work: Path, name: str) -> None:
    r = subprocess.run([str(exe), f"{name}.inp", f"../Outputs/{name}.out"], cwd=work / "inputs",
                       capture_output=True)
    assert r.returncode == 0, r.stdout.decode(errors="replace")[-2000:]


def output_files(work: Path) -> dict[str, Path]:
    return {f"{d}/{f.name}": f for d in ("Outputs", "postfiles", "plotfiles")
            for f in sorted((work / d).iterdir())}


def masked(path: Path) -> list[str]:
    """A file's lines with the run's date and time masked."""
    text = path.read_bytes().decode("latin-1")
    return [TIME.sub("hh:mm:ss", DATE.sub("mm/dd/yy", ln)) for ln in text.splitlines()]
