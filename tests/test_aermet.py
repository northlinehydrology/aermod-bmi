"""aermod_bmi.aermet: AERMET's ONSITE inputs from an hourly weather table (docs/aermet.md).

The main check is against an NWS-station AERMET run: EPA's AERMET test case EX01 (Albany, NY, March 1988: CD-144
surface observations and a 6201 sounding; tests/aermet/ex01, from EPA's aermet_test_cases.zip) is run as EPA ran
it, its extracted surface observations are turned into a weather table in UTC and SI units, and that table goes
back through write_inputs and AERMET's ONSITE path with the same sounding and surface characteristics. The surface
files must agree hour by hour, and AERMOD must give the same concentrations from both.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aermod_bmi.aermet import (LAND_USE_ALBEDO, LAND_USE_BOWEN, LAND_USE_ROUGHNESS, SFC_COLUMNS, Options, Site,
                               Surface, UpperAir, cloud_cover_from_longwave, read_pfl, read_sfc,
                               relative_humidity_from_specific, run_aermet, saturation_vapor_pressure, write_inputs)

ROOT = Path(__file__).resolve().parents[1]
EX01 = ROOT / "tests" / "aermet" / "ex01"
IGRA = ROOT / "tests" / "aermet" / "igra" / "USM00072632-2026-07.txt"
EPA = ROOT / "tests" / "epa"
SIGMA = 5.670374419e-8


def hours(start: str, n: int) -> np.ndarray:
    return np.datetime64(start, "s") + np.arange(n) * np.timedelta64(1, "h")


def table(t, **over):
    n = len(t)
    w = dict(time=t, air_temperature=np.full(n, 290.0), wind_speed=np.full(n, 3.0),
             wind_direction=np.full(n, 200.0), relative_humidity=np.full(n, 60.0),
             surface_air_pressure=np.full(n, 98500.0), precipitation=np.zeros(n), cloud_cover=np.full(n, 0.3))
    w.update(over)
    return w


SITE = Site(latitude=42.17, longitude=-83.78, elevation=240.0, utc_offset=-5)
SURFACE = Surface.annual(0.18, 0.8, 0.1)


# ---- the writer, without AERMET ----

def test_data_file_units_and_hours(tmp_path):
    # UTC hour-ending 04, 05, 06 on Jan 1 are LST 23 and 24 on Dec 31 and hour 1 on Jan 1
    t = hours("2020-01-01T04", 3)
    w = table(t, air_temperature=np.array([274.384, np.nan, 270.0]), relative_humidity=np.array([55.0, 60.0, 65.0]),
              surface_air_pressure=np.array([98500.0, 99000.0, 101000.0]),
              precipitation=np.array([1.25, 0.0, np.nan]), cloud_cover=np.array([0.44, 1.0, 0.0]),
              downward_shortwave=np.array([0.0, 0.0, 0.0]), mixing_height=np.array([350.0, 400.0, 450.0]))
    inp = write_inputs(w, SITE, SURFACE, tmp_path)
    lines = inp.data.read_text().splitlines()
    assert lines == [
        "2019 12 31 23 1.23 55.0 3.00 200.0 9850 125 4 0.0 350.0",
        "2019 12 31 24 99 60.0 3.00 200.0 9900 0 10 0.0 400.0",
        "2020 1 1 1 -3.15 65.0 3.00 200.0 10100 -9 0 0.0 450.0",
    ]
    assert (inp.first, inp.last) == ("2019/12/31", "2020/01/01")
    control = inp.control.read_text()
    assert "READ       1 OSYR OSMO OSDY OSHR TT01 RH01 WS02 WD02 PRES PRCP TSKC INSO MHGT" in control
    assert "OSHEIGHTS  2 10" in control
    assert "LOCATION   99999 42.170N 83.780W 0 240" in control
    # mixing heights and no sounding: METPREP LOCATION carries the GMT to LST conversion
    assert "METPREP\n   XDATES     2019/12/31 TO 2020/01/01\n   LOCATION   99999 42.170N 83.780W 5" in control
    assert "UPPERAIR" not in control
    assert "METHOD     STABLEBL ADJ_U*" in control


def test_hour_beginning_times(tmp_path):
    t = hours("2020-01-01T05", 2)
    a = write_inputs(table(t), SITE, SURFACE, tmp_path / "a", hour_ending=False,
                     upper_air=UpperAir("ua.txt", "IGRA", "USM00072632", 42.7, -83.47, 329.0))
    assert [ln.split()[:4] for ln in a.data.read_text().splitlines()] == [["2020", "1", "1", "1"],
                                                                          ["2020", "1", "1", "2"]]
    control = a.control.read_text()
    assert "UPPERAIR\n   DATA       ua.txt IGRA\n   XDATES     2020/01/01 TO 2020/01/01\n" in control
    assert "LOCATION   00072632 42.700N 83.470W 5 329" in control   # the 8 characters AERMET compares
    assert "METPREP\n   XDATES     2020/01/01 TO 2020/01/01\n   METHOD" in control   # no METPREP LOCATION


def test_wind_components_and_one_level(tmp_path):
    t = hours("2020-06-01T06", 4)
    # from the north, from the east, from the south-west, calm
    w = table(t, eastward_wind=np.array([0.0, -5.0, 2.0, 0.0]), northward_wind=np.array([-5.0, 0.0, 2.0, 0.0]))
    del w["wind_speed"], w["wind_direction"]
    site = Site(42.17, -83.78, 240.0, -5, wind_height=10.0, temperature_height=10.0)
    inp = write_inputs(w, site, SURFACE, tmp_path, upper_air=UpperAir("u", "IGRA", "1", 42.0, -83.0, 300.0))
    rows = [ln.split() for ln in inp.data.read_text().splitlines()]
    assert [(r[6], r[7]) for r in rows] == [("5.00", "360.0"), ("5.00", "90.0"), ("2.83", "225.0"), ("0.00", "0.0")]
    assert "OSHEIGHTS  10" in inp.control.read_text()
    assert "TT01 RH01 WS01 WD01" in inp.control.read_text()


def test_specific_humidity(tmp_path):
    t, p = 293.15, 98000.0
    e = 0.5 * saturation_vapor_pressure(t) * 100.0  # Pa, at 50% RH
    q = 0.622 * e / (p - 0.378 * e)
    assert relative_humidity_from_specific(q, p, t) == pytest.approx(50.0, rel=1e-9)
    w = table(hours("2020-06-01T06", 1), specific_humidity=np.array([q]), air_temperature=np.array([t]),
              surface_air_pressure=np.array([p]))
    del w["relative_humidity"]
    inp = write_inputs(w, SITE, SURFACE, tmp_path, upper_air=UpperAir("u", "IGRA", "1", 42.0, -83.0, 300.0))
    assert inp.data.read_text().split()[5] == "50.0"


def test_cloud_cover_from_longwave():
    t = np.array([280.0, 280.0, 300.0])
    rh = np.array([70.0, 70.0, 40.0])
    e = rh / 100 * saturation_vapor_pressure(t)
    eps_clr = 1.24 * (e / t) ** (1 / 7)
    clear = eps_clr * SIGMA * t**4
    overcast = SIGMA * t**4
    assert cloud_cover_from_longwave(clear, t, rh) == pytest.approx([0, 0, 0], abs=1e-12)
    assert cloud_cover_from_longwave(overcast, t, rh) == pytest.approx([1, 1, 1])
    half = (0.5 + 0.5 * eps_clr) * SIGMA * t**4
    assert cloud_cover_from_longwave(half, t, rh) == pytest.approx([0.5, 0.5, 0.5])
    assert cloud_cover_from_longwave(clear * 0.9, t, rh).min() == 0.0       # clipped
    assert cloud_cover_from_longwave(overcast * 1.1, t, rh).max() == 1.0


def test_land_use():
    one = Surface.from_land_use({"cultivated": 1.0}, moisture="wet")
    assert one.frequency == "SEASONAL" and one.values.shape == (4, 1, 3)
    for s in range(4):
        want = (LAND_USE_ALBEDO["cultivated"][s], LAND_USE_BOWEN["wet"]["cultivated"][s],
                LAND_USE_ROUGHNESS["cultivated"][s])
        assert one.values[s, 0] == pytest.approx(want)
    mix = Surface.from_land_use({"urban": 1.0, "grassland": 3.0})   # normalized to 0.25 and 0.75
    summer = 2
    assert mix.values[summer, 0, 0] == pytest.approx(0.25 * 0.16 + 0.75 * 0.18)
    assert mix.values[summer, 0, 1] == pytest.approx(2.0**0.25 * 0.8**0.75)
    assert mix.values[summer, 0, 2] == pytest.approx(1.0**0.25 * 0.10**0.75)
    two = Surface.from_land_use([{"water": 1}, {"urban": 1}], sectors=[(0, 180), (180, 360)])
    lines = two.lines()
    assert lines[:3] == ["   FREQ_SECT  SEASONAL 2", "   SECTOR     1 0 180", "   SECTOR     2 180 360"]
    assert len(lines) == 3 + 8
    with pytest.raises(ValueError):
        Surface.from_land_use({"forest": 1.0})
    assert Surface.from_aersurface("aersurface.out").lines() == ["   AERSURF    aersurface.out"]


def test_needs_cloud_cover_and_upper_air(tmp_path):
    t = hours("2020-06-01T06", 2)
    w = table(t)
    with pytest.raises(ValueError, match="sounding"):
        write_inputs(w, SITE, SURFACE, tmp_path)
    del w["cloud_cover"]
    with pytest.raises(KeyError, match="cloud_cover"):
        write_inputs(w, SITE, SURFACE, tmp_path, upper_air=UpperAir("u", "IGRA", "1", 42.0, -83.0, 300.0))


# ---- with AERMET ----

def _ex01_table(oqa: Path) -> dict:
    """EX01's extracted NWS surface observations (AERMET's SURFACE QAOUT: LST, hour-ending) as a weather table in UTC
    and SI units, with cloud cover chosen as AERMET chooses it for NWS data (mod_pbl.f90, clouds: opaque, then total,
    then ASOS sky)."""
    rows = [ln.split() for ln in oqa.read_text().splitlines()[5:] if ln.strip()]
    lst = np.array([np.datetime64(f"{r[0][:4]}-{r[0][4:6]}-{r[0][6:]}T00") + np.timedelta64(int(r[1]), "h")
                    for r in rows])

    def col(j, missing):
        return np.array([np.nan if float(r[j]) == missing else float(r[j]) for r in rows])

    tskc = col(6, -1.0)
    asky = col(8, 99.0)
    total, opaque = tskc // 100, tskc % 100
    cloud = np.where(opaque != 99, opaque, np.where(total != 99, total, asky)) / 10.0
    return dict(time=lst + np.timedelta64(5, "h"),  # EST is UTC-5
                air_temperature=col(9, 999.0) + 273.15, relative_humidity=col(11, 999.0),
                wind_direction=col(12, 999.0), wind_speed=col(13, 999.0),
                surface_air_pressure=col(5, 99999.0) * 100.0, precipitation=col(3, -9.0), cloud_cover=cloud)


@pytest.fixture(scope="module")
def ex01(tmp_path_factory, aermet_exe):
    """EPA's EX01 run as EPA ran it; a reference NWS run over all ten days; and the same hours through write_inputs
    and the ONSITE path."""
    work = tmp_path_factory.mktemp("ex01")
    shutil.copytree(EX01, work, dirs_exist_ok=True)
    for f in ("EX01_MP.SFC", "EX01_MP.PFL"):
        (work / f).rename(work / f"EPA_{f}")
    for inp in ("EX01_S1.INP", "EX01_S2.INP"):
        r = subprocess.run([str(aermet_exe), inp], cwd=work, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout[-2000:]
    # the reference: EPA's stage 2 over all ten days, with NWS wind directions as reported (not randomized)
    s2 = (work / "EX01_S2.INP").read_text()
    for a, b in (("1988/03/01 1988/03/4", "1988/03/01 1988/03/10"), ("WIND_DIR  RANDOM", "WIND_DIR  NORAND"),
                 ("EX01_MP", "REF"), ("EX01_S2", "REF_S2")):
        assert a in s2
        s2 = s2.replace(a, b)
    (work / "REF_S2.INP").write_text(s2)
    r = subprocess.run([str(aermet_exe), "REF_S2.INP"], cwd=work, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:]

    # Albany County airport (EX01_S1.INP's LOCATION); anemometer at 6.1 m (EX01_S2.INP's NWS_HGT); calms in the
    # record are speed 0, so any threshold below its lowest reported speed (1 knot) keeps them calm
    site = Site(42.75, -73.8, 83.8, -5, id="14735", wind_height=6.1, temperature_height=2.0, threshold=0.3)
    inputs = write_inputs(_ex01_table(work / "EX01_SF.OQA"), site, Surface.annual(0.15, 2.0, 0.12), work / "onsite",
                          upper_air=UpperAir(work / "14735-88.UA", "6201FB", "00014735", 42.75, -73.8, 83.8),
                          options=Options(adjust_ustar=False))   # as EX01, which doesn't use ADJ_U*
    result = run_aermet(inputs, exe=aermet_exe)
    return work, result


def _rows(path: Path) -> list[str]:
    return path.read_bytes().decode().replace("\r\n", "\n").splitlines()


def test_epa_ex01_reproduced(ex01):
    """Our AERMET build gives EPA's EX01 output exactly (the SFC header aside: it carries the run's version)."""
    work, _ = ex01
    assert _rows(work / "EX01_MP.SFC")[1:] == _rows(work / "EPA_EX01_MP.SFC")[1:]
    assert _rows(work / "EX01_MP.PFL") == _rows(work / "EPA_EX01_MP.PFL")


def test_onsite_matches_nws_run(ex01):
    work, result = ex01
    assert result.errors == []
    ref, got = read_sfc(work / "REF.SFC"), read_sfc(result.sfc)
    assert len(ref["hour"]) == len(got["hour"]) == 240
    assert "OS_ID: 14735" in got["header"]
    # where precipitation is missing (all of EX01), AERMET writes precipitation code 0 for NWS data and 99 for
    # ONSITE data (mod_pbl.f90, precip); everything else is the same to the last digit AERMET writes
    for name in SFC_COLUMNS:
        if name == "precipitation_code":
            assert np.all(ref["precipitation"] == -9.0)
            assert np.all(ref[name] == 0) and np.all(got[name] == 99)
            continue
        np.testing.assert_array_equal(got[name], ref[name], err_msg=name)
    assert {c.split()[0] for c in got["codes"]} == {"NAD-OS"}
    # the profile: the NWS run writes one level, the anemometer's; the ONSITE run writes temperature at 2 m and wind
    # at 6.1 m, the heights they stand for, with the same values
    # (a calm hour's wind is 0 in the NWS profile and missing in the ONSITE one: AERMET's convention, mod_pbl.f90,
    # winds; AERMOD takes the calm from the surface file either way)
    rp, gp = read_pfl(work / "REF.PFL"), read_pfl(result.pfl)
    wind, temp = gp["height"] == 6.1, gp["height"] == 2.0
    assert np.all(rp["height"] == 6.1) and wind.sum() == temp.sum() == 240
    calm = rp["wind_speed"] == 0
    assert 0 < calm.sum() < 240
    assert np.all(gp["wind_speed"][wind][calm] == 99) and np.all(gp["wind_direction"][wind][calm] == 999)
    for name in ("wind_speed", "wind_direction"):
        np.testing.assert_array_equal(gp[name][wind][~calm], rp[name][~calm], err_msg=name)
    np.testing.assert_array_equal(gp["air_temperature"][temp], rp["air_temperature"])


def test_aermod_same_concentrations(ex01, stock_exe, tmp_path):
    """EPA's aertest source and receptors, run by stock AERMOD on each met: the same hourly concentrations."""
    work, result = ex01
    post = {}
    for name, sfc, pfl in (("nws", work / "REF.SFC", work / "REF.PFL"), ("onsite", result.sfc, result.pfl)):
        d = tmp_path / name
        d.mkdir()
        text = (EPA / "inputs" / "aertest.inp").read_text()
        for a, b in (("../meteorology/aermet2.sfc", sfc.as_posix()), ("../meteorology/aermet2.pfl", pfl.as_posix()),
                     ("SITEDATA  99999  1988  HUDSON", "SITEDATA  14735  1988"),
                     ("../Outputs/", ""), ("../plotfiles/", ""), ("../postfiles/", "")):
            assert a in text
            text = text.replace(a, b)
        (d / "a.inp").write_text(text)
        r = subprocess.run([str(stock_exe), "a.inp", "a.out"], cwd=d, capture_output=True)
        assert r.returncode == 0
        assert "0 Fatal Error Message(s)" in (d / "a.out").read_text(errors="replace")
        post[name] = [ln for ln in (d / "AERTEST_01H.PST").read_text().splitlines() if not ln.startswith("*")]
    assert len(post["nws"]) == 240 * 144
    assert post["onsite"] == post["nws"]


def test_igra_sounding(tmp_path, aermet_exe):
    """A real IGRA 2 file (Detroit/White Lake, MI, 30 June-7 July 2026; tests/aermet/igra): AERMET reads every
    sounding under the station's ID, takes each day's 12 UTC (07 LST) sounding, and computes convective mixing
    heights from the table's heat flux, with the lapse rate above them from the sounding."""
    t = hours("2026-07-01T06", 5 * 24)
    lst_hour = (np.arange(len(t)) % 24) + 1
    w = table(t, air_temperature=293.0 + 6 * np.sin((lst_hour - 9) / 24 * 2 * np.pi),
              wind_direction=np.full(len(t), 220.0),
              surface_air_pressure=np.full(len(t), 97500.0), cloud_cover=np.full(len(t), 0.2),
              downward_shortwave=np.maximum(0.0, 850 * np.sin((lst_hour - 6.5) / 13 * np.pi)))
    sounding = UpperAir(IGRA.resolve(), "IGRA", "USM00072632", 42.6989, -83.4714, 330.2)
    result = run_aermet(write_inputs(w, SITE, Surface.from_land_use({"cultivated": 0.7, "urban": 0.3}), tmp_path,
                                     upper_air=sounding), exe=aermet_exe)
    assert result.errors == []
    assert not [m for m in result.warnings if " W30 " in m]   # station ID matched on every sounding
    msg = result.messages.read_text()
    assert "NUMBER OF UNIQUE VALID SOUNDINGS:     9" in msg
    for day in range(1, 6):
        assert f"SOUNDING FOR DATE: 2026070{day} IS 2026070{day} HR 07" in msg
    assert "NO SOUNDING AVAILABLE" not in msg and "NO CONVECTIVE PARAMETERS" not in msg
    sfc = read_sfc(result.sfc)
    assert len(sfc["hour"]) == 120
    for day in range(1, 6):
        conv = (sfc["day"] == day) & (sfc["sensible_heat_flux"] > 0)
        zic = sfc["convective_mixing_height"][conv]
        assert conv.sum() >= 10 and np.all(zic > 0)
        assert np.all(np.diff(zic) >= 0)   # the convective layer grows through the day
    lapse = sfc["lapse_rate_above_cbl"][sfc["sensible_heat_flux"] > 0]
    assert np.all(lapse >= 0.005) and np.any(lapse > 0.005)   # from the sounding, not AERMET's no-sounding 0.005


def test_mixing_heights_and_precipitation(tmp_path, aermet_exe):
    """Mixing heights and no sounding: every convective hour's height is the one given. Precipitation comes through
    with AERMET's type by temperature."""
    t = hours("2020-07-01T06", 72)
    lst_hour = (np.arange(72) % 24) + 1
    day = (lst_hour > 7) & (lst_hour < 20)
    mhgt = np.where(day, 900.0 + 10 * lst_hour, 250.0)
    prcp = np.where(lst_hour == 3, 2.5, 0.0)
    temp = 290.0 + 6 * np.sin((lst_hour - 9) / 24 * 2 * np.pi)
    temp[24 + 2] = 271.0   # frozen on day 2, hour 3
    w = table(t, air_temperature=temp, precipitation=prcp, mixing_height=mhgt,
              downward_shortwave=np.maximum(0.0, 850 * np.sin((lst_hour - 6.5) / 13 * np.pi)))
    result = run_aermet(write_inputs(w, SITE, Surface.from_land_use({"cultivated": 0.7, "urban": 0.3}), tmp_path),
                        exe=aermet_exe)
    sfc = read_sfc(result.sfc)
    assert len(sfc["hour"]) == 72
    convective = sfc["sensible_heat_flux"] > 0
    assert convective.sum() > 20
    np.testing.assert_array_equal(sfc["convective_mixing_height"][convective], mhgt[convective])
    assert np.all(sfc["convective_mixing_height"][~convective] == -999.0)
    assert np.all(sfc["lapse_rate_above_cbl"][convective] == 0.005)   # no sounding: AERMET's default
    rain = sfc["hour"] == 3
    assert np.all(sfc["precipitation"][rain] == 2.5) and np.all(sfc["precipitation"][~rain] == 0)
    assert list(sfc["precipitation_code"][rain]) == [11, 22, 11]   # liquid, frozen below 0 C, liquid
