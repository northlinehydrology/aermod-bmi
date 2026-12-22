"""Branching: a paused AERMOD duplicated with fork, each copy going on by itself. A branch must give exactly what
the run would have given without branching, and branches must not touch each other's files."""

from __future__ import annotations

import sys

import numpy as np
import pytest

from aermod_bmi import AermodBmi, ExchangeError

from conftest import make_case, masked, output_files, write_config

CONC = "atmosphere_air_pollutant__mass_concentration:ALL"
Q = "source_pollutant__emission_rate"

fork_only = pytest.mark.skipif(sys.platform == "win32", reason="branching needs fork")


def start(exe, work, name, run_dir=".") -> AermodBmi:
    m = AermodBmi()
    m.initialize(str(write_config(work, name, exe, run_dir)))
    return m


def hourly(m: AermodBmi) -> np.ndarray:
    return m.hourly_values().copy()


def go(m: AermodBmi, until: float, sets=None, record=None) -> None:
    """Step to ``until``; sets maps an hour k to emission rates set before hour k + 1; record collects each
    hour's values by hour."""
    while m.get_current_time() < until:
        k = int(m.get_current_time())
        if sets and k in sets:
            m.set_value(Q, np.atleast_1d(sets[k]))
        m.update()
        if record is not None:
            record[k + 1] = hourly(m)


def same_files(a, b) -> None:
    fa, fb = output_files(a), output_files(b)
    assert sorted(fa) == sorted(fb)
    for k in fa:
        assert masked(fa[k]) == masked(fb[k]), k


@fork_only
@pytest.mark.parametrize("name,at,sets", [("aertest", 20, {30: 750.0, 31: 0.0}), ("testgas", 3, {4: 50.0})])
def test_a_branch_gives_what_the_run_would_have(exchange_exe, tmp_path, name, at, sets):
    straight = make_case(tmp_path / "straight")
    m = start(exchange_exe, straight, name)
    want = {}
    go(m, m.get_end_time(), sets, want)
    m.finalize()

    parent = make_case(tmp_path / "parent")
    p = start(exchange_exe, parent, name)
    go(p, at, sets)
    b = p.branch(tmp_path / "branch")
    assert (b.get_current_time(), b.date) == (p.get_current_time(), p.date)
    assert b.run_dir == (tmp_path / "branch").resolve() and b.output_file.is_relative_to(b.run_dir)
    got_p, got_b = {}, {}
    go(b, b.get_end_time(), sets, got_b)          # the branch first, the parent after: neither moves the other
    go(p, p.get_end_time(), sets, got_p)
    b.finalize()
    p.finalize()
    for k in range(at + 1, int(m.get_end_time()) + 1):
        assert (got_b[k] == want[k]).all() and (got_p[k] == want[k]).all(), k
    same_files(straight, parent)
    same_files(straight, tmp_path / "branch")
    assert "branched after hour" in (tmp_path / "branch" / "inputs" / "exchange.log").read_text()


@fork_only
def test_branches_go_their_own_ways(exchange_exe, tmp_path):
    """Three scenarios from hour 20, one a branch of a branch, run interleaved; each hour differs from the base
    only where its own sets say, and values set before a branch apply in both."""
    base = make_case(tmp_path / "base")
    m = start(exchange_exe, base, "aertest")
    want = {}
    go(m, 96, None, want)
    m.finalize()

    p = start(exchange_exe, make_case(tmp_path / "p"), "aertest")
    go(p, 20)
    got = {"p": {}, "b1": {}, "b2": {}}

    def step(k, r):
        r.update()
        got[k][int(r.get_current_time())] = hourly(r)

    p.set_value(Q, np.array([1000.0]))                       # set before branching: for hour 21 in both
    b1 = p.branch(tmp_path / "b1")
    step("p", p)
    step("b1", b1)
    b1.set_value(Q, np.array([250.0]))                       # b1's own: hour 22
    b2 = b1.branch(tmp_path / "b2")                          # b2 inherits it
    got["b2"][21] = got["b1"][21]
    step("b2", b2)
    b2.set_value(Q, np.array([0.0]))                         # b2's own: hour 23
    runs = {"p": (p, {21: 2.0}), "b1": (b1, {21: 2.0, 22: 0.5}), "b2": (b2, {21: 2.0, 22: 0.5, 23: 0.0})}
    while any(r.get_current_time() < 96 for r, _ in runs.values()):
        for k, (r, _) in runs.items():                       # one hour each, in turn
            if r.get_current_time() < 96:
                step(k, r)
    for k, (r, scale) in runs.items():
        r.finalize()
        for h in range(21, 97):
            assert (got[k][h] == want[h] * scale.get(h, 1.0)).all(), (k, h)


@fork_only
def test_refused_when_aermod_writes_outside_the_run_folder(exchange_exe, tmp_path):
    work = make_case(tmp_path / "case")
    m = start(exchange_exe, work, "aertest", run_dir="inputs")   # outputs go to ../Outputs, outside it
    try:
        m.update_until(5)
        with pytest.raises(ExchangeError, match="outside the run folder"):
            m.branch(tmp_path / "b")
        assert not (tmp_path / "b").exists()
        with pytest.raises(FileExistsError):
            m.branch(work)
        m.update()                                           # still paused and well after a refusal
        assert m.get_current_time() == 6
    finally:
        m.finalize()


@fork_only
def test_a_branch_dropped_unfinished_stops(exchange_exe, tmp_path):
    p = start(exchange_exe, make_case(tmp_path / "p"), "aertest")
    go(p, 10)
    b = p.branch(tmp_path / "b")
    pid = b._x.pid
    b.finalize()                                             # before the end: stopped, no tables
    import os
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    go(p, 96)
    p.finalize()


@fork_only
def test_paths_with_spaces(exchange_exe, tmp_path):
    """A run folder and a branch folder with spaces in their names (the paths cross to AERMOD in quotes)."""
    work = make_case(tmp_path / "a run")
    p = start(exchange_exe, work, "aertest")
    go(p, 30)
    b = p.branch(tmp_path / "scenario b, with spaces")
    want, got = {}, {}
    go(p, 96, None, want)
    go(b, 96, None, got)
    p.finalize()
    b.finalize()
    assert all((got[k] == want[k]).all() for k in want)
    same_files(work, tmp_path / "scenario b, with spaces")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_branching_on_windows(exchange_exe, tmp_path):
    m = start(exchange_exe, make_case(tmp_path / "case"), "aertest")
    try:
        with pytest.raises(ExchangeError, match="fork"):
            m.branch(tmp_path / "b")
    finally:
        m.finalize()
