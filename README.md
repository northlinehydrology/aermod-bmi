# aermod-bmi

[![test](https://github.com/northlinehydrology/aermod-bmi/actions/workflows/test.yml/badge.svg)](https://github.com/northlinehydrology/aermod-bmi/actions/workflows/test.yml)

A Basic Model Interface ([BMI 2.0](https://bmi.readthedocs.io), CSDMS) for AERMOD, EPA's preferred model for
dispersion near a source (40 CFR 51, Appendix W). The plan is stock AERMOD stepped one hour at a time under
outside control: emissions in, concentrations and deposition out, with output identical to an unpatched run.

**aermod-bmi is not affiliated with or endorsed by the U.S. Environmental Protection Agency.** It is named for
AERMOD so that people looking for that model can find it, and it will be renamed if EPA asks.

**Status: feasibility, no wrapper yet.** [docs/feasibility.md](docs/feasibility.md) reads AERMOD 26135's source
and finds a faithful wrapper possible, with conditions. What exists today:

- a script that builds stock AERMOD from EPA's source at a pinned checksum (`tools/build_stock.sh`);
- scripts that run EPA's test cases and compare them with EPA's reference files (`tools/run_epa_cases.sh`,
  `tools/compare_epa_cases.py`);
- CI that builds AERMOD on Linux, macOS and Windows and checks two of EPA's test cases on each.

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

## How it will work

The same design as [swatplus-bmi](https://github.com/northlinehydrology/swatplus-bmi):

- **AERMOD's side.** A small patch adds an exchange mode, off by default. AERMOD's hour loop (`HRLOOP`,
  `aermod.f:865-1501`) already does one hour at a time; with the mode on, AERMOD pauses twice an hour: once after
  reading the hour's emissions and background, where values set from outside replace them, and once after the
  hour's concentrations and deposition are computed, where they can be read.
- **The connection.** Text commands over AERMOD's standard input and output, arrays as raw 8-byte reals. One AERMOD
  per process; branching by `fork`.
- **Python's side.** `AermodBmi`, a BMI 2.0 model with hours as its time unit.
- **Inputs:** each source's emission rate, stack temperature and exit velocity, through AERMOD's own hourly-emissions
  path, so plume rise follows load; background ozone and NOx for the NO2 options.
- **Outputs:** hourly concentration (µg/m³) and dry and wet deposition (g/m² per hour) by receptor and source group.
- **Weather:** AERMOD keeps reading AERMET's files. AERMET's onsite path can take a gridded weather record's wind,
  temperature, humidity, pressure, radiation, precipitation and mixing height.

Two limits come from AERMOD itself (details in the feasibility note):

- AERMOD has no chemistry from NOx to nitric acid or nitrate. Nitrate deposition means a second run with HNO3 as its
  own pollutant at an assumed conversion fraction.
- Gas deposition is a non-default option that needs AERMOD's `ALPHA` flag.

## Build stock AERMOD

Needs gfortran and curl.

```bash
tools/build_stock.sh            # downloads EPA's source, checks it, builds build/stock/aermod
tools/run_epa_cases.sh build/stock/aermod tests/epa build/epa
python3 -I tools/compare_epa_cases.py tests/epa/reference build/epa build/epa/compare.tsv --fail-above 0.002
```

EPA's full test suite (489 MB) is at
`https://gaftp.epa.gov/Air/aqmg/SCRAM/models/preferred/aermod/aermod_test_cases.zip`; unzip it and point
`run_epa_cases.sh` and `compare_epa_cases.py` at its `aermet26135_aermod26135` folder.

## Prior work

We know of no BMI or other hour-by-hour coupling interface for AERMOD. [PyAERMOD](https://pypi.org/project/pyaermod/)
writes AERMOD inputs, runs EPA's executable and reads its output, from Python; [AERMODr](https://github.com/ebailey78/AERMODr)
and [aermod](https://github.com/dKvale/aermod) do similar work from R. They run AERMOD whole, which is what most
dispersion studies need.

Thanks to EPA's Air Quality Modeling Group for AERMOD, AERMET, their source and their test cases.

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
