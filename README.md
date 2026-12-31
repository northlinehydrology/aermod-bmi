# aermod-bmi

[![test](https://github.com/northlinehydrology/aermod-bmi/actions/workflows/test.yml/badge.svg)](https://github.com/northlinehydrology/aermod-bmi/actions/workflows/test.yml)
[![nightly](https://github.com/northlinehydrology/aermod-bmi/actions/workflows/nightly.yml/badge.svg)](https://github.com/northlinehydrology/aermod-bmi/actions/workflows/nightly.yml)
[![PyPI](https://img.shields.io/pypi/v/aermod-bmi)](https://pypi.org/project/aermod-bmi/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25002769.svg)](https://doi.org/10.5281/zenodo.25002769)

A Basic Model Interface ([BMI 2.0](https://bmi.readthedocs.io), CSDMS) for AERMOD, EPA's preferred model for
dispersion near a source (40 CFR 51, Appendix W). Stock AERMOD stepped one hour at a time under outside control:
emissions in, concentrations and deposition out, with output identical to an unpatched run.

**aermod-bmi is not affiliated with or endorsed by the U.S. Environmental Protection Agency.** It is named for
AERMOD so that people looking for that model can find it, and it will be renamed if EPA asks.

**Status:** 0.3.0, released 2026-12-22 ([PyPI](https://pypi.org/project/aermod-bmi/), [Zenodo](https://doi.org/10.5281/zenodo.25002769)), alpha: the interface may
still change. It works with AERMOD 26135. [docs/feasibility.md](docs/feasibility.md) reads that version's source and
finds a faithful wrapper possible, with conditions. What it has:

- `AermodBmi`, a BMI 2.0 model in Python with hours as its time unit (below);
- the exchange mode it runs on ([docs/exchange.md](docs/exchange.md)): a patch to EPA's source (`patches/26135/`)
  and a Fortran module (`fortran/`) that pause AERMOD every hour, take the next hour's emissions and give back the
  hour's values at every receptor;
- `aermod-bmi build`, which builds AERMOD from EPA's source at a pinned checksum with the exchange mode
  (`tools/build_aermod.sh` in a source checkout, which also builds stock AERMOD);
- scripts that run EPA's test cases and compare them with EPA's reference files (`tools/run_epa_cases.sh`,
  `tools/compare_epa_cases.py`), and one that checks the exchange mode against stock AERMOD
  (`tools/check_exchange.py`);
- `aermod_bmi.aermet`, AERMOD's meteorology from a study's own hourly weather through stock AERMET
  ([docs/aermet.md](docs/aermet.md)), and `tools/build_aermet.sh`;
- CI that builds both on Linux, macOS and Windows and checks them, and the Python package, on two of EPA's test
  cases; runs CSDMS's BMI conformance tests (bmi-tester, every stage, with its unit checks) on five, on every push
  and each night (`tools/bmi_conformance.py`); and before a release installs the wheel alone on each, builds its own
  AERMOD and runs the whole suite (`tools/check_wheel.py`).

On macOS 14 (Apple silicon) with gfortran 16, all 61 of EPA's test cases run; 164 of 205 reference files are
identical and the rest are within 0.2% of each file's peak value ([COMPATIBILITY.md](COMPATIBILITY.md)).

## Why

AERMOD runs from its first hour to its last with every emission fixed in its input files before it starts. Some
questions need something outside the model to react to what it computes, hour by hour:

- a plant that switches from on-site engines to the grid when modelled NO2 at the fence line gets close to a limit;
- a cooling system that changes mode on a high-particulate day, which changes both drift and power demand;
- a coupled basin model that takes the hour's nitrogen deposition into its land and streams, and needs the mass
  that leaves the basin as well.

These need the same feedback swatplus-bmi gives SWAT+: run an hour, look, decide, run the next. BMI is the interface
that coupling frameworks (CSDMS tools, NOAA's NextGen, eWaterCycle) expect, and a driver such as
[Basin Ledger](https://github.com/northlinehydrology/basinledger) steps BMI models together.

## How it works

The same design as [swatplus-bmi](https://github.com/northlinehydrology/swatplus-bmi):

- **AERMOD's side (done).** A small patch adds an exchange mode, off unless AERMOD is started with `--exchange`.
  AERMOD's hour loop (`HRLOOP` in `aermod.f`) already does one hour at a time; with the mode on, AERMOD pauses at
  the top of each hour. Values set while paused go in after AERMOD reads the hour's own emissions, as its
  hourly-emissions file's would, and apply to that hour only. The hour's values are summed where AERMOD sums its
  averages, so they are its own 1-hour values to the bit.
- **The connection (done).** Text commands over AERMOD's standard input and output, arrays as raw 8-byte reals.
  One AERMOD per process; a paused AERMOD can be duplicated with `fork` to branch scenarios (not on Windows).
- **Python's side (done).** `AermodBmi`, a BMI 2.0 model with hours as its time unit.
- **Inputs:** each source's emission rate, and each stack's exit temperature and velocity, so plume rise follows
  load; for the NO2 options (OLM, PVMRM, TTRM, GRSM), background ozone and NOx by sector, standing in for their
  hourly files' values.
- **Outputs:** hourly concentration (µg/m³) and dry and wet deposition (g/m² over the hour) by receptor and source
  group.
- **Weather:** AERMOD keeps reading AERMET's files. `aermod_bmi.aermet` makes them from a study's own hourly
  weather through stock AERMET (below).

Two limits come from AERMOD itself (details in the feasibility note):

- AERMOD has no chemistry from NOx to nitric acid or nitrate. Nitrate deposition means a second run with HNO3 as its
  own pollutant at an assumed conversion fraction.
- Gas deposition is a non-default option that needs AERMOD's `ALPHA` flag.

## Use from Python

```bash
pip install aermod-bmi  # or: uv add aermod-bmi
aermod-bmi build        # downloads EPA's source, checks it, patches it and builds AERMOD
                        # (needs bash, curl, git, gcc and gfortran)
```

```python
import numpy as np
from aermod_bmi import AermodBmi

m = AermodBmi()
m.initialize("case/inputs/plant.inp")         # an AERMOD input file, or a TOML config (AermodBmi.initialize)
conc = "atmosphere_air_pollutant__mass_concentration:ALL"
q = "source_pollutant__emission_rate"
while m.get_current_time() < m.get_end_time():
    m.set_value_at_indices(q, [0], [250.0])   # g/s from the first source, for the next hour only
    m.update()
    hour = m.get_value(conc, np.empty(m.get_grid_size(0)))    # ug/m3 at every receptor
m.finalize()                                  # AERMOD writes its tables and output files
```

Grids of points in AERMOD's coordinates (m): the receptors (grid 0), the sources (grid 1), and the sources whose
emissions AERMOD takes as a rate (grid 4: point, volume and buoyant line sources), per unit area (grid 5: area,
polygon, circular, open pit and `LINE` sources) and per unit length (grid 6: `RLINE`, `RLINEXT`), each when the run
has sources of that kind, so that every emission variable has one unit. Runs that read hourly background ozone or NOx
files for the NO2 options also have a grid of their sectors (`vector`, one node per sector): ozone is grid 2, NOx
grid 3.

| Variable | Grid | Units | |
|---|---|---|---|
| `atmosphere_air_pollutant__mass_concentration:<group>` | receptors | AERMOD's (µg/m³ by default) | the hour's value, one variable per source group |
| `land_surface_pollutant__one-hour_time_integral_of_deposition_mass_flux:<group>` | receptors | AERMOD's (g/m² over the hour by default) | total deposition, with `DEPOS` |
| `land_surface_pollutant__one-hour_time_integral_of_dry_deposition_mass_flux:<group>`, `..._wet_deposition_...` | receptors | as above | with `DDEP`, `WDEP` |
| `land_surface__elevation`, `receptor__hill_height_scale`, `receptor__above-ground_height` | receptors | m | |
| `source_pollutant__emission_rate` | rate sources (grid 4) | g s-1 | input and output |
| `source_pollutant__emission_mass_flux` | area sources (grid 5) | g s-1 m-2 | input and output |
| `source_pollutant__mass-per-length_emission_rate` | `RLINE` sources (grid 6) | g s-1 m-1 | input and output |
| `source_exit_flue-gas__temperature` | sources | K | input and output; `POINT` sources only |
| `source_exit_flue-gas_flow__speed` | sources | m/s | input and output; `POINT` sources only |
| `atmosphere_air_ozone~background__concentration` | ozone sectors (grid 2) | the hourly file's (ppb, ppm, ug m-3) | input and output; runs with an hourly ozone file for an NO2 option |
| `atmosphere_air_nox-as-nitrogen-dioxide~background__concentration` | NOx sectors (grid 3) | the hourly file's (as NO2) | input and output; GRSM runs with an hourly NOx file |

Values read after an update are AERMOD's own for the hour just done, to the bit. A value set applies to the next
hour only, as a line of AERMOD's hourly emissions file would; NaN leaves a source to AERMOD. Background ozone and
NOx set stand in for their hourly files' values for the hour, before AERMOD's checks, so AERMOD treats them as it
would the file's (docs/exchange.md). Time 0 is before the
surface file's first record, and the run has one step per record up to `STARTEND`'s end: AERMOD reads, and the
model steps through, records before a `STARTEND` start too, with zero values. Runs with `MAXDCONT` or `TTRM2`, and
event runs, can't be stepped (docs/exchange.md). `get_value_ptr` is declined: the values live in the AERMOD
process.

### Branching

`branch(run_dir)` duplicates a paused model: the new one goes on in a copy of the run folder at `run_dir` and
writes its own outputs there. Both keep the hours so far, so a warm-up, or the hours before a decision, is run once
and every scenario goes on from it:

```python
m.update_until(4380)                          # half a year, once
grid = m.branch("runs/grid-power")            # a second AERMOD from here
m.set_value(q, engines_on)                    # each scenario its own emissions, hour by hour
grid.set_value(q, engines_off)
```

The run folder (`run_dir` in the TOML config; by default the input file's folder) is what a branch copies, so it
must hold every file AERMOD writes; files it only reads can be anywhere. Branching uses `fork`, so it works on Linux
and macOS, not Windows. Stepped to the end, a branch and the run it came from each write exactly what the run would
have written unbranched, file for file.

Beyond BMI: `date` (the last hour, YYYYMMDDHH), `calm`, `missing`, `source_names`, `source_types`, `groups`,
`output_types`, `hourly_values()` (every type, group and receptor at once) and `get_grid_object_names(1)`.

### Standard names

Variable names follow the CSDMS Standard Names rules. The registry was last updated in 2016, so all but one
(`land_surface__elevation`) are new names built by the rules. [docs/standard-names.md](docs/standard-names.md) lists
each name with its status, AERMOD's variable and its meaning, and a test holds that table to the BMI.

## Meteorology from a study's own weather

A coupled study runs every model on one weather record. `aermod_bmi.aermet` writes AERMET's ONSITE inputs from an
hourly table of that record (temperature, wind, humidity, pressure, precipitation, cloud cover and, if there,
shortwave radiation and mixing height), runs stock AERMET 26135 and reads the surface and profile files AERMOD takes.
AERMET is EPA's, unchanged. Design, choices and checks: [docs/aermet.md](docs/aermet.md).

```bash
aermod-bmi build --aermet     # also builds AERMET from EPA's source at a pinned checksum
```

```python
from aermod_bmi.aermet import Site, Surface, UpperAir, write_inputs, run_aermet, read_sfc

# weather: a dict of arrays or a DataFrame: time (UTC, end of the hour), air_temperature (K), wind_speed (m/s) and
# wind_direction (or eastward_wind, northward_wind), relative_humidity (%) or specific_humidity, surface_air_pressure
# (Pa), precipitation (mm), cloud_cover (0-1); optional downward_shortwave (W/m2), mixing_height (m)
site = Site(latitude=42.17, longitude=-83.78, elevation=240.0, utc_offset=-5)   # 10 m wind, 2 m temperature
surface = Surface.from_land_use({"cultivated": 0.6, "deciduous_forest": 0.25, "urban": 0.15})  # or from_aersurface
sounding = UpperAir("USM00072632-data.txt", "IGRA", "USM00072632", 42.6989, -83.4714, 330.2)   # or a mixing_height column
result = run_aermet(write_inputs(weather, site, surface, "met", upper_air=sounding))
result.sfc, result.pfl                        # AERMOD's ME SURFFILE and PROFFILE
```

Checked on EPA's AERMET test case EX01: its NWS observations, put through this path, give the NWS run's surface file
hour by hour, and AERMOD gives identical concentrations from both. AORC has no cloud cover:
`cloud_cover_from_longwave` estimates it from longwave radiation (with insolation, AERMET finds daytime cloud itself).

## Build AERMOD

In a source checkout, without the package. Needs gfortran, gcc, git, curl, and unzip or Python (whichever is
there unpacks EPA's zip).

```bash
tools/build_aermod.sh                 # downloads EPA's source, checks it, builds build/stock/aermod
tools/build_aermod.sh --exchange      # the same with the exchange mode: build/exchange/aermod
tools/run_epa_cases.sh build/stock/aermod tests/epa build/epa
python3 -I tools/compare_epa_cases.py tests/epa/reference build/epa build/epa/compare.tsv --fail-above 0.002
python3 -I tools/check_exchange.py build/stock/aermod build/exchange/aermod tests/epa build/check_exchange
uv run pytest                         # the package's tests, against both builds
uv run python tools/bmi_conformance.py grsm   # CSDMS's BMI tests on one of EPA's cases (aertest, testgas, olm, pvmrm)
```

EPA's full test suite (489 MB) is at
`https://gaftp.epa.gov/Air/aqmg/SCRAM/models/preferred/aermod/aermod_test_cases.zip`; unzip it and point
`run_epa_cases.sh`, `compare_epa_cases.py` and `check_exchange.py` at its `aermet26135_aermod26135` folder.
`check_exchange.py` has two forms on it: `--short`, 15 cases chosen so each source type and each place the patch
touches runs at least once (a few minutes), and the default long form, every case (about 400,000 hours). Each case's
folder is removed once its checks pass, so the work folder holds about one case at a time; `--keep` keeps them all.

## Prior work

We know of no BMI or other hour-by-hour coupling interface for AERMOD. [PyAERMOD](https://pypi.org/project/pyaermod/)
writes AERMOD inputs, runs EPA's executable and reads its output, from Python; [AERMODr](https://github.com/ebailey78/AERMODr)
and [aermod](https://github.com/dKvale/aermod) do similar work from R. They run AERMOD whole, which is what most
dispersion studies need.

Thanks to EPA's Air Quality Modeling Group for AERMOD, AERMET, their source and their test cases (`tests/epa` and
`tests/aermet` hold a few of them).

## AI use

aermod-bmi is designed and directed by Andrew Sommerlot and built with an AI coding assistant (Claude, by
Anthropic), which wrote most of the code, tests and documentation under his direction and review.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Supported AERMOD versions and
how a new one is added are in [COMPATIBILITY.md](COMPATIBILITY.md).

## Citing, license

BSD 3-Clause (see LICENSE), copyright Andrew Sommerlot. AERMOD and AERMET are public domain software from EPA and
are not included here; the build script downloads them from EPA. Citation details are in
[CITATION.cff](CITATION.cff).
