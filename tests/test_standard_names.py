"""docs/standard-names.md against the names the BMI returns and the CSDMS Standard Names registry.

Every name passes the CSN grammar; the table lists exactly the names AermodBmi can return, with the right in/out;
each row's status matches the pinned registry (tests/data/csdms_names.txt). The first checks need no AERMOD: they
read the names from the constants ``initialize`` builds them from. The last runs EPA's cases and needs the exchange
build, as the other BMI tests do.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from aermod_bmi import AermodBmi, bmi

from conftest import make_case, write_config

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "standard-names.md"
REGISTRY = ROOT / "tests" / "data" / "csdms_names.txt"

# The docs page is in the checkout, not the wheel: tools/check_wheel.py copies only tests/ next to the installed
# package, so there these checks are skipped (CI runs them on the checkout).
if not DOC.exists():
    pytest.skip(f"{DOC} is not here (tests run outside the checkout)", allow_module_level=True)

# CSDMS Standard Names grammar (csdms/standard_names_registry README, standard_names package)
CSN = re.compile(r"^[a-z]([a-zA-Z0-9~-]|_(?!_))*(__)[a-z0-9]([a-z0-9~-]|_(?!_))*[a-z0-9]$")
GROUP = ":<group>"


def standard(name: str) -> str:
    """The standard name: the BMI name without its source group."""
    return name.split(":", 1)[0]


def table() -> dict[str, dict[str, str]]:
    """The doc's rows by BMI name."""
    rows = {}
    for ln in DOC.read_text().splitlines():
        if not ln.startswith("| `"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        assert len(cells) == 7, ln
        name = cells[0].strip("`")
        assert name not in rows, f"{name} listed twice"
        rows[name] = dict(zip(("inout", "units", "status", "closest", "model", "meaning"), cells[1:]))
    return rows


def registry() -> set[str]:
    return {ln.strip() for ln in REGISTRY.read_text().splitlines() if ln.strip() and not ln.startswith("#")}


def every_name() -> dict[str, str]:
    """Every name ``initialize`` can give a variable, with its role: ``in, out`` for inputs (also readable), ``out``
    for the rest."""
    names = {f"{q}{GROUP}": "out" for q in bmi.OUTPUTS.values()}
    names |= {n: "out" for n in bmi.RECEPTOR_STATIC}
    names |= {n: "in, out" for n in bmi.INPUTS}
    return names


def test_the_registry_copy():
    names = registry()
    assert len(names) == 3066
    assert "land_surface__elevation" in names


def test_names_follow_the_grammar():
    for name in every_name():
        assert CSN.match(standard(name)), name


def test_the_table_lists_every_name_once():
    rows = table()
    assert {n: r["inout"] for n, r in rows.items()} == every_name()


def test_status_matches_the_registry():
    names = registry()
    for name, row in table().items():
        assert row["status"] == ("registry" if standard(name) in names else "new"), name
        closest = row["closest"].strip("`")
        if closest:
            assert row["status"] == "new" and closest in names, name


@pytest.mark.parametrize("case", ["aertest", "testgas", "grsm"])
def test_a_run_returns_names_from_the_table(exchange_exe, tmp_path, case):
    rows = table()
    m = AermodBmi()
    m.initialize(str(write_config(make_case(tmp_path / "case"), case, exchange_exe)))
    try:
        groups = m.groups
        ins = set(m.get_input_var_names())
        outs = set(m.get_output_var_names())
    finally:
        m.finalize()
    assert ins <= outs
    for name in outs:
        q, _, group = name.partition(":")
        assert not group or group in groups, name
        row = rows[f"{q}{GROUP}" if group else q]
        assert row["inout"] == ("in, out" if name in ins else "out"), name
