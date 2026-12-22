"""AermodBmi on EPA's small cases: what it reports, that stepping it changes nothing, that a value set applies to the
next hour only, and that it refuses what AERMOD wouldn't use."""

from __future__ import annotations

import math

import numpy as np
import pytest

from aermod_bmi import AermodBmi, ExchangeError

from conftest import make_case, masked, output_files, run_stock, write_config

CONC = "atmosphere_air_pollutant__mass_concentration:ALL"
Q = "source_pollutant__emission_rate"
TS = "source_exit_flue-gas__temperature"
VS = "source_exit_flue-gas_flow__speed"


def start(exe, work, name) -> AermodBmi:
    m = AermodBmi()
    m.initialize(str(write_config(work, name, exe)))
    return m


def value(m: AermodBmi, name: str) -> np.ndarray:
    return m.get_value(name, np.empty(m.get_grid_size(m.get_var_grid(name))))


def every_hour(m: AermodBmi, before=None) -> list[np.ndarray]:
    """Step to the end, reading CONC every hour; before(m, k) runs before hour k + 1."""
    out = []
    while m.get_current_time() < m.get_end_time():
        if before:
            before(m, int(m.get_current_time()))
        m.update()
        out.append(value(m, CONC).copy())
    return out


def test_information(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    m = start(exchange_exe, work, "aertest")
    try:
        assert m.get_component_name().startswith("AERMOD 26135")
        assert (m.get_start_time(), m.get_end_time(), m.get_current_time()) == (0.0, 96.0, 0.0)
        assert (m.get_time_units(), m.get_time_step()) == ("h", 1.0)
        assert m.get_input_var_names() == (Q, TS, VS)
        assert CONC in m.get_output_var_names()
        assert {n: m.get_var_units(n) for n in (CONC, Q, TS, VS)} == {
            CONC: "ug m-3", Q: "g s-1", TS: "K", VS: "m s-1"}
        assert (m.get_var_grid(CONC), m.get_var_grid(Q), m.get_var_grid(TS)) == (0, 4, 1)
        assert (m.get_var_type(CONC), m.get_var_itemsize(CONC), m.get_var_location(CONC)) == ("float64", 8, "node")
        assert m.get_var_nbytes(CONC) == 8 * 144
        assert (m.get_grid_type(0), m.get_grid_rank(0), m.get_grid_size(0), m.get_grid_size(1)) == ("points", 2, 144, 1)
        assert (m.source_names, m.source_types, m.groups, m.output_types) == (["STACK1"], ["POINT"], ["ALL"], ["CONC"])
        # GRIDPOLR from STACK1 at the origin: first ring 175 m, first direction 10 degrees from north
        x, y = m.get_grid_x(0, np.empty(144)), m.get_grid_y(0, np.empty(144))
        assert x[0] == pytest.approx(175 * math.sin(math.radians(10)), abs=1e-3)
        assert y[0] == pytest.approx(175 * math.cos(math.radians(10)), abs=1e-3)
        assert m.get_grid_x(1, np.empty(1))[0] == 0.0
        assert m.get_grid_object_names(1) == ["STACK1"]
        assert (value(m, "land_surface__elevation") == 0).all()
        m.update()
        assert m.date == 1988030101 and not m.missing
        assert value(m, Q)[0] == 500.0 and value(m, TS)[0] == 425.0 and value(m, VS)[0] == 15.0
        with pytest.raises(NotImplementedError):
            m.get_value_ptr(CONC)
        with pytest.raises(KeyError):
            m.get_var_units("nothing_here")
        idx = np.array([5, 0, 143])
        assert (m.get_value_at_indices(CONC, np.empty(3), idx) == value(m, CONC)[idx]).all()
    finally:
        m.finalize()


@pytest.mark.parametrize("name", ["aertest", "testgas"])
def test_stepped_run_matches_stock(exchange_exe, stock_exe, tmp_path, name):
    """Stepped hour by hour through the BMI, reading every variable each hour, AERMOD writes exactly what stock
    AERMOD writes; and the hours' values are its own (their highest per receptor is its 1-hour plot file's)."""
    stock = make_case(tmp_path / "stock")
    run_stock(stock_exe, stock, name)

    work = make_case(tmp_path / "bmi")
    m = start(exchange_exe, work, name)
    hours = []
    while m.get_current_time() < m.get_end_time():
        m.update()
        hours.append({n: value(m, n).copy() for n in m.get_output_var_names()})
    assert m.ended and len(hours) == m.get_end_time()
    m.finalize()

    a, b = output_files(stock), output_files(work)
    assert sorted(a) == sorted(b)
    for k in a:
        assert masked(a[k]) == masked(b[k]), k

    if name == "aertest":
        peak = np.max([h[CONC] for h in hours], axis=0)
        plot = [ln.split() for ln in masked(work / "plotfiles" / "AERTEST_01H.PLT") if not ln.startswith("*")]
        assert len(plot) == 144
        assert np.allclose([float(p[2]) for p in plot], peak, rtol=0, atol=5.1e-6)
    else:
        assert {n.split(":")[0] for n in hours[0] if ":" in n} == {
            "atmosphere_air_pollutant__mass_concentration",
            "land_surface_pollutant__one-hour_time_integral_of_dry_deposition_mass_flux",
            "land_surface_pollutant__one-hour_time_integral_of_wet_deposition_mass_flux"}


def test_a_set_applies_to_the_next_hour_only(exchange_exe, tmp_path):
    base = every_hour(start(exchange_exe, make_case(tmp_path / "base"), "aertest"))

    def before(m, k):
        if k == 10:
            m.set_value(Q, np.array([1000.0]))                  # twice STACK1's own
        if k == 20:
            m.set_value(TS, np.array([425.0]))                  # its own values, given back
            m.set_value(VS, np.array([15.0]))
        if k == 30:
            m.set_value_at_indices(VS, np.array([0]), np.array([30.0]))

    m = start(exchange_exe, make_case(tmp_path / "set"), "aertest")
    seen = {}

    def check(m, k):
        if k in (11, 12, 31, 32):
            seen[k] = (value(m, Q)[0], value(m, VS)[0])
        before(m, k)

    got = every_hour(m, check)
    m.finalize()
    assert seen == {11: (1000.0, 15.0), 12: (500.0, 15.0), 31: (500.0, 30.0), 32: (500.0, 15.0)}
    for k, (g, b) in enumerate(zip(got, base)):
        if k == 10:
            assert (g == 2 * b).all() and b.max() > 0       # no background or NO2 option: exactly twice
        elif k == 30:
            assert not (g == b).all()
        else:
            assert (g == b).all(), k


def test_two_sources(exchange_exe, tmp_path):
    """A stack and a volume source: exit temperature and velocity are the stack's only, and sets at different
    indices in one pause add up."""
    work = make_case(tmp_path / "case")
    inp = work / "inputs" / "aertest.inp"
    text = inp.read_text()
    i = text.index("SO BUILDHGT")
    inp.write_text(text[:i] + "   LOCATION  VOL1  VOLUME  100.0  0.0  0.0\n"
                              "   SRCPARAM  VOL1  10.0  5.0  10.0  5.0\n" + text[i:])
    m = start(exchange_exe, work, "aertest")
    try:
        assert (m.source_names, m.source_types) == (["STACK1", "VOL1"], ["POINT", "VOLUME"])
        assert m.get_var_units(Q) == "g s-1"
        m.update()
        ts = value(m, TS)
        assert ts[0] == 425.0 and np.isnan(ts[1])
        assert value(m, Q).tolist() == [500.0, 10.0]
        with pytest.raises(ExchangeError):
            m.set_value_at_indices(TS, np.array([1]), np.array([400.0]))
        with pytest.raises(ExchangeError):                 # all or nothing: the stack's value isn't kept either
            m.set_value(VS, np.array([20.0, 20.0]))
        m.set_value(TS, np.array([430.0, np.nan]))         # NaN leaves the volume source alone
        m.set_value_at_indices(Q, np.array([0]), np.array([600.0]))
        m.set_value_at_indices(Q, np.array([1]), np.array([20.0]))
        m.update()
        assert value(m, Q).tolist() == [600.0, 20.0]
        assert value(m, TS)[0] == 430.0 and value(m, VS)[0] == 15.0
        m.update()
        assert value(m, Q).tolist() == [500.0, 10.0] and value(m, TS)[0] == 425.0
    finally:
        m.finalize()


def test_time_and_refusals(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    m = start(exchange_exe, work, "aertest")
    try:
        with pytest.raises(ValueError):
            m.update_until(2.5)
        with pytest.raises(ValueError):
            m.update_until(97)
        m.update_until(5)
        assert m.get_current_time() == 5.0 and m.date == 1988030105
        with pytest.raises(ValueError):
            m.update_until(4)
        with pytest.raises(KeyError):
            m.set_value(CONC, np.zeros(144))
        with pytest.raises(ValueError):
            m.set_value(Q, np.array([1.0, 2.0]))
        with pytest.raises(ValueError):
            m.set_value_at_indices(Q, np.array([0]), np.array([np.inf]))
        with pytest.raises(IndexError):
            m.set_value_at_indices(Q, np.array([1]), np.array([1.0]))
        m.update_until(96)
        assert m.ended
        with pytest.raises(ValueError):
            m.update()
    finally:
        m.finalize()
    assert (work / "Outputs" / "aertest.out").exists()


def test_finalize_before_the_end_stops_aermod(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    m = start(exchange_exe, work, "aertest")
    m.update_until(3)
    m.finalize()
    m.finalize()                                         # a second finalize does nothing
    plot = work / "plotfiles" / "AERTEST_01H.PLT"        # opened at setup, written only at the end
    assert not plot.exists() or not [ln for ln in masked(plot) if not ln.startswith("*")]


def test_the_channel_carries_values_exactly(exchange_exe, tmp_path):
    m = start(exchange_exe, make_case(tmp_path / "case"), "aertest")
    try:
        v = np.array([1.5, -0.0, 5e-324, 1e308, -np.inf, np.nan, 0.1, 1 / 3])
        back = m._x.echo(v)
        assert back.tobytes() == v.tobytes()
        m._x.ping()
    finally:
        m.finalize()


def test_initialize_from_an_input_file(exchange_exe, tmp_path, monkeypatch):
    """A plain .inp: AERMOD runs in its folder and writes <name>.out there."""
    work = make_case(tmp_path / "case")
    monkeypatch.setenv("AERMOD_EXCHANGE", str(exchange_exe))
    m = AermodBmi()
    m.initialize(str(work / "inputs" / "testgas.inp"))
    assert m.output_file == work / "inputs" / "testgas.out"
    assert m.get_end_time() == 6.0
    assert m.get_var_units("land_surface_pollutant__one-hour_time_integral_of_dry_deposition_mass_flux:ALL") == "ug m-2"
    m.update_until(6)
    m.finalize()
    assert (work / "inputs" / "testgas.out").exists()


@pytest.mark.parametrize("old,new", [("MODELOPT  CONC   FLAT", "MODELOPT  CONC   FLAT\n   FROBNICATE 1"),
                                     ("RUNORNOT RUN", "RUNORNOT NOT")])
def test_aermod_stopping_at_setup_is_reported(exchange_exe, tmp_path, old, new):
    work = make_case(tmp_path / "case")
    inp = work / "inputs" / "aertest.inp"
    inp.write_text(inp.read_text().replace(old, new))
    with pytest.raises(ExchangeError, match="before its first hour") as e:
        start(exchange_exe, work, "aertest")
    assert "aertest.out" in str(e.value)


def test_run_dir_must_hold_the_input(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    cfg = write_config(work, "aertest", exchange_exe, run_dir="meteorology")
    with pytest.raises(ValueError, match="isn't inside the run folder"):
        AermodBmi().initialize(str(cfg))


def test_mixed_source_types_and_no_op_updates(exchange_exe, tmp_path):
    """A stack and an area source: each emission unit is its own variable, on a grid of the sources of that kind,
    so each variable has one unit; setting one leaves the other kind's sources alone. update_until the current hour
    does nothing."""
    work = make_case(tmp_path / "case")
    inp = work / "inputs" / "aertest.inp"
    text = inp.read_text()
    i = text.index("SO BUILDHGT")
    inp.write_text(text[:i] + "   LOCATION  AREA1  AREA  100.0  0.0  0.0\n"
                              "   SRCPARAM  AREA1  0.001  2.0  50.0  50.0\n" + text[i:])
    m = start(exchange_exe, work, "aertest")
    try:
        qa = "source_pollutant__emission_mass_flux"
        assert (m.get_var_units(Q), m.get_var_units(qa)) == ("g s-1", "g s-1 m-2")
        assert (m.get_var_grid(Q), m.get_var_grid(qa)) == (4, 5)
        assert (m.get_grid_object_names(4), m.get_grid_object_names(5)) == (["STACK1"], ["AREA1"])
        assert "source_pollutant__mass-per-length_emission_rate" not in m.get_input_var_names()
        x = np.empty(1)
        assert m.get_grid_x(5, x)[0] == 100.0
        m.update_until(0)
        assert m.get_current_time() == 0
        m.update_until(3.0)
        m.update_until(3)
        assert m.get_current_time() == 3 and value(m, Q).tolist() == [500.0] and value(m, qa).tolist() == [0.001]
        m.set_value(qa, np.array([0.002]))                  # the area source only
        m.update()
        assert value(m, Q).tolist() == [500.0] and value(m, qa).tolist() == [0.002]
        m.update()
        assert value(m, qa).tolist() == [0.001]             # back to its own the hour after
    finally:
        m.finalize()


def test_a_build_from_another_version_is_named(exchange_exe, tmp_path, monkeypatch):
    """An AERMOD built by an older aermod-bmi speaks an older protocol: the error says to build it again."""
    import aermod_bmi.exchange
    monkeypatch.setattr(aermod_bmi.exchange, "PROTOCOL", aermod_bmi.exchange.PROTOCOL + 1)
    work = make_case(tmp_path / "case")
    with pytest.raises(ExchangeError, match="build it again with `aermod-bmi build`"):
        start(exchange_exe, work, "aertest")
