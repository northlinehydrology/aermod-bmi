"""Background ozone and NOx for the NO2 options, set through the BMI: a value set stands in for the hourly file's,
so a run whose file is wrong, stepped with the right values set, writes exactly what stock AERMOD writes on the
right file. The cases are EPA's OLM, PVMRM and GRSM cases cut to ten days (tests/epa/inputs)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from aermod_bmi import AermodBmi, ExchangeError
from aermod_bmi.bmi import GRID_NOX, GRID_OZONE, NOX, OZONE

from conftest import make_case, masked, output_files, run_stock, write_config

HOURS = 240


def start(exe, work, name) -> AermodBmi:
    m = AermodBmi()
    m.initialize(str(write_config(work, name, exe)))
    return m


def values(path: Path) -> list[float]:
    return [float(ln.split()[4]) for ln in path.read_text().splitlines()]


def rewrite(path: Path, value: float) -> None:
    """Every valid hour of a (i2,3i3,f9.3) background file set to ``value``; missing hours (negative) kept."""
    out = []
    for ln in path.read_text().splitlines():
        v = float(ln.split()[4])
        out.append(ln[:11] + f"{(value if v >= 0 else v):9.3f}")
    path.write_text("\n".join(out) + "\n")


def valid(v: float, ozone: bool) -> bool:
    return v >= 0 and (v < 900 or not ozone)


def same_files(a: Path, b: Path) -> bool:
    fa, fb = output_files(a), output_files(b)
    assert sorted(fa) == sorted(fb)
    return all(masked(fa[k]) == masked(fb[k]) for k in fa)


@pytest.mark.parametrize("name", ["olm", "pvmrm", "grsm"])
def test_values_set_stand_in_for_the_files(exchange_exe, stock_exe, tmp_path, name):
    stock = make_case(tmp_path / "stock")
    run_stock(stock_exe, stock, name)

    work = make_case(tmp_path / "bmi")
    files = {OZONE: work / "inputs" / "ozone10.dat"}
    if name == "grsm":
        files[NOX] = work / "inputs" / "nox10.dat"
    want = {var: values(f) for var, f in files.items()}
    for f in files.values():
        rewrite(f, 5.0)

    m = start(exchange_exe, work, name)
    assert set(m.get_input_var_names()) >= set(files)
    assert m.get_var_units(OZONE) == "ppb" and m.get_grid_size(GRID_OZONE) == 1
    assert m.get_grid_type(GRID_OZONE) == "vector" and m.get_grid_rank(GRID_OZONE) == 1
    assert m.get_grid_object_names(GRID_OZONE) == ["SECT1"]
    if name == "grsm":
        assert m.get_var_units(NOX) == "ppb (as NO2)" and m.get_grid_size(GRID_NOX) == 1
    else:
        assert NOX not in m.get_input_var_names()
    assert m.get_end_time() == HOURS

    for h in range(HOURS):
        for var, vals in want.items():
            if valid(vals[h], var == OZONE):
                m.set_value(var, [vals[h]])
        m.update()
        for var, vals in want.items():
            assert m.get_value(var, np.empty(1))[0] == vals[h], (var, h)    # set, or the file's missing value
    m.finalize()
    assert same_files(stock, work)


def test_the_files_values_matter(exchange_exe, stock_exe, tmp_path):
    """The test above has teeth: the rewritten ozone file, not set over, changes what AERMOD writes."""
    stock = make_case(tmp_path / "stock")
    run_stock(stock_exe, stock, "olm")
    work = make_case(tmp_path / "bmi")
    rewrite(work / "inputs" / "ozone10.dat", 5.0)
    m = start(exchange_exe, work, "olm")
    m.update_until(HOURS)
    assert m.get_value(OZONE, np.empty(1))[0] == 5.0
    m.finalize()
    assert not same_files(stock, work)


def test_a_value_set_lasts_one_hour_and_nan_leaves_the_file(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    file = values(work / "inputs" / "ozone10.dat")
    m = start(exchange_exe, work, "olm")
    try:
        m.set_value(OZONE, [12.5])
        m.update()
        assert m.get_value(OZONE, np.empty(1))[0] == 12.5
        m.update()
        assert m.get_value(OZONE, np.empty(1))[0] == file[1]
        m.set_value(OZONE, [np.nan])
        m.update()
        assert m.get_value(OZONE, np.empty(1))[0] == file[2]
        m.set_value_at_indices(OZONE, [0], [0.0])
        m.update()
        assert m.get_value(OZONE, np.empty(1))[0] == 0.0
    finally:
        m.finalize()


def test_refusals(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    m = start(exchange_exe, work, "olm")
    try:
        for bad, why in ((-1.0, "0 or more"), (900.0, "under 900")):
            with pytest.raises(ExchangeError, match=why):
                m.set_value(OZONE, [bad])
        with pytest.raises(ValueError, match="2 values for 1 sectors"):
            m.set_value(OZONE, [1.0, 2.0])
        with pytest.raises(ExchangeError, match="outside 1..1"):
            m._x.set("ozone", 1, 10.0)
        with pytest.raises(ExchangeError, match="GRSM run that reads an hourly NOx file"):
            m._x.set("nox", 0, 10.0)
        with pytest.raises(KeyError, match="no grid 3"):
            m.get_grid_size(GRID_NOX)
        with pytest.raises(NotImplementedError, match="sectors"):
            m.get_grid_x(GRID_OZONE, np.empty(1))
        m.update()      # nothing refused was kept
        assert m.get_value(OZONE, np.empty(1))[0] == values(work / "inputs" / "ozone10.dat")[0]
    finally:
        m.finalize()

    m = start(exchange_exe, work, "aertest")
    try:
        assert OZONE not in m.get_output_var_names() and NOX not in m.get_output_var_names()
        with pytest.raises(KeyError, match="no grid 2"):
            m.get_grid_size(GRID_OZONE)
        with pytest.raises(ExchangeError, match="hourly ozone file"):
            m._x.set_all("ozone", [10.0])
    finally:
        m.finalize()
