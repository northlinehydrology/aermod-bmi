"""Reading what the BMI needs from an AERMOD input file; no AERMOD needed."""

from pathlib import Path

from aermod_bmi.exchange import NO_END
from aermod_bmi.inp import emission_label, met_hours, output_units, records, surface_file

from conftest import EPA

SFC_HEADER = "   42.750N   73.800W   UA_ID: 14735   SF_ID: 14735   OS_ID:   VERSION: 24142\n"


def sfc(path: Path, hours: list[tuple[int, int, int, int]]) -> Path:
    path.write_text(SFC_HEADER + "".join(f"{y:2d} {m:2d} {d:2d} 1 {h:2d} 1.0\n" for y, m, d, h in hours))
    return path


def test_surface_file_and_hours():
    for name, hours in (("aertest", 96), ("testgas", 6)):
        f = surface_file(EPA / "inputs" / f"{name}.inp")
        assert f.parent.name == "meteorology"
        assert met_hours(f) == hours


def test_hours_stop_at_startend_across_a_century(tmp_path):
    f = sfc(tmp_path / "x.sfc", [(99, 12, 31, 23), (99, 12, 31, 24), (0, 1, 1, 1), (0, 1, 1, 2), (0, 1, 1, 3)])
    assert met_hours(f) == 5
    assert met_hours(f, NO_END) == 5
    assert met_hours(f, 2000010102) == 4
    assert met_hours(f, 1999123124) == 2
    assert met_hours(f, 1999123123) == 1


def test_included_files_quotes_and_backslashes(tmp_path):
    (tmp_path / "met").mkdir()
    sfc(tmp_path / "met" / "a b.sfc", [(88, 3, 1, 1)])
    (tmp_path / "me.inc").write_text('ME SURFFILE  "met/a b.sfc"\n')
    (tmp_path / "x.inp").write_text("** a comment\nCO STARTING\n   TITLEONE x\nCO FINISHED\n"
                                    "ME STARTING\n   INCLUDED me.inc\n   PROFFILE ..\\met\\x.pfl\nME FINISHED\n")
    assert surface_file(tmp_path / "x.inp") == (tmp_path / "met" / "a b.sfc").resolve()
    assert ("ME", "PROFFILE", ["..\\met\\x.pfl"]) in records(tmp_path / "x.inp")


def test_output_units(tmp_path):
    inp = tmp_path / "x.inp"
    inp.write_text("SO STARTING\nSO FINISHED\n")
    assert output_units(inp, ["CONC", "DDEP"]) == {"CONC": "ug m-3", "DDEP": "g m-2"}
    inp.write_text("SO STARTING\n   EMISUNIT 1.0E3 GRAMS/SEC MILLIGRAMS/M**3\nSO FINISHED\n")
    assert output_units(inp, ["CONC"]) == {"CONC": "mg m-3"}
    inp.write_text("SO STARTING\n   EMISUNIT 3600 GRAMS/SEC MICROGRAMS/M**2\nSO FINISHED\n")
    assert output_units(inp, ["DDEP"]) == {"DDEP": "ug m-2"}
    inp.write_text("SO STARTING\n   CONCUNIT 1 GRAMS/SEC PARTS/M**3\n   DEPOUNIT 3.6E9 GRAM/SEC MICROGRAMS/M**2\n"
                   "SO FINISHED\n")
    assert output_units(inp, ["CONC", "WDEP"]) == {"CONC": "PARTS/M**3", "WDEP": "ug m-2"}
    assert output_units(EPA / "inputs" / "testgas.inp", ["CONC", "DDEP", "WDEP"]) == {
        "CONC": "ug m-3", "DDEP": "ug m-2", "WDEP": "ug m-2"}


def test_emission_label(tmp_path):
    inp = tmp_path / "x.inp"
    inp.write_text("SO STARTING\n   EMISUNIT 1.0E6 GRAMS/SEC MICROGRAMS/M**3\nSO FINISHED\n")
    assert emission_label(inp) is None
    inp.write_text("SO STARTING\n   EMISUNIT 1.26E5 LB/HR MICROGRAMS/M**3\nSO FINISHED\n")
    assert emission_label(inp) == "LB/HR"
    assert emission_label(EPA / "inputs" / "aertest.inp") is None
