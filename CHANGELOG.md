# Changelog

## 0.3.0 (unreleased)

- **Breaking:** the BMI variables take CSDMS Standard Names, one name per quantity across Northline's BMI wrappers
  (docs/standard-names.md). The `:<group>` suffix stays. Renamed:
  - `air_pollutant__mass_concentration` -> `atmosphere_air_pollutant__mass_concentration`
  - `land_surface_pollutant__deposition_mass_per_area`, `..._dry_...`, `..._wet_...` ->
    `land_surface_pollutant__one-hour_time_integral_of_deposition_mass_flux`, `..._dry_...`, `..._wet_...`
  - `receptor__flagpole_height` -> `receptor__above-ground_height`
  - `source_pollutant__emission_rate_per_area` -> `source_pollutant__emission_mass_flux`
  - `source_pollutant__emission_rate_per_length` -> `source_pollutant__mass-per-length_emission_rate`
  - `source_flue_gas__exit_temperature` -> `source_exit_flue-gas__temperature`
  - `source_flue_gas__exit_speed` -> `source_exit_flue-gas_flow__speed`
  - `atmosphere_ozone__background_concentration` -> `atmosphere_air_ozone~background__concentration`
  - `atmosphere_nitrogen~oxides__background_concentration` ->
    `atmosphere_air_nox-as-nitrogen-dioxide~background__concentration`

  `land_surface__elevation`, `receptor__hill_height_scale` and `source_pollutant__emission_rate` keep their names.
- **Breaking:** emissions are three variables, one for each unit AERMOD takes them in, so that each has one unit, as
  BMI asks: `source_pollutant__emission_rate` (g s-1) on grid 4, the point, volume and buoyant line sources;
  `source_pollutant__emission_mass_flux` (g s-1 m-2) on grid 5, the area, polygon, circular, open pit and `LINE`
  sources; and `source_pollutant__mass-per-length_emission_rate` (g s-1 m-1) on grid 6, `RLINE` and `RLINEXT`. Each is
  there when the run has sources of that kind. `source_pollutant__emission_rate` was on grid 1 with every source,
  and on a run with more than one kind its units were `g s-1 | g s-1 m-2 (by source type)`. Grid 1 keeps every
  source, with the exit temperature and speed.
- Background NOx's units are the hourly file's alone (`ppb`), without `(as NO2)`, so they parse as UDUNITS; the
  values are as NO2, as before (README).
- CSDMS's BMI conformance tests (bmi-tester, every stage, with its unit checks) on each of EPA's five small cases, in
  CI on Linux, macOS and Windows and each night (`tools/bmi_conformance.py`).

## 0.2.0 (2026-12-11)

AERMOD's meteorology from a study's own weather, and background ozone and NOx as inputs. The exchange protocol is
now 2: an AERMOD built by 0.1.0 is refused, so rebuild it with `aermod-bmi build`.

- The release check builds AERMET too: `publish.yml` beside AERMOD, and `tools/check_wheel.py` through the installed
  wheel's `aermod-bmi build --aermet`.
- AERMOD's meteorology from a study's own hourly weather (`aermod_bmi.aermet`, docs/aermet.md): `write_inputs` turns
  an hourly table (UTC, SI units: temperature, wind or its components, relative or specific humidity, pressure,
  precipitation, cloud cover, and optionally shortwave and mixing height) and a site into AERMET's ONSITE inputs in
  local standard time; `run_aermet` runs stock AERMET 26135; `read_sfc` and `read_pfl` read its files. Upper air from
  a sounding (IGRA or AERMET's other formats), mixing heights, or both. Surface characteristics from AERSURFACE's
  file, given values, or land use fractions with the AERMET user guide's tables. `cloud_cover_from_longwave` for a
  record without cloud cover (AORC). EPA's AERMET test case EX01 put through it gives the NWS run's surface file on
  all 240 hours, and AERMOD identical concentrations (tests/test_aermet.py). A week of White Lake, MI's IGRA 2
  record reads cleanly through it; for IGRA, `UpperAir` takes IGRA's own 11-character station ID and writes the 8
  characters AERMET compares (`USM00072632` becomes `00072632`).
- `tools/build_aermet.sh` and `aermod-bmi build --aermet` build stock AERMET 26135 from EPA's source at a pinned
  checksum.
- The build no longer needs `unzip`: without it, Python's `zipfile` unpacks EPA's zip (`aermod-bmi build` passes its
  own interpreter). Some Windows runner images have no `unzip`, and Git bash's `tar` can't read a zip.
- Background ozone and NOx as inputs for the NO2 options: `atmosphere_ozone__background_concentration` (OLM, PVMRM,
  TTRM, GRSM with an hourly `OZONEFIL`) and `atmosphere_nitrogen~oxides__background_concentration` (GRSM with an
  hourly `NOX_FILE`), one value per sector on grids 2 and 3, in the file's units. A value set stands in for the
  file's for the next hour, before AERMOD's checks, minimum on stable hours and 24-hour maximum. EPA's OLM, PVMRM
  and GRSM cases, stepped over wrong files with the right values set, give output identical to stock AERMOD's;
  EPA's whole suite (53 input files) is unchanged with nothing set. Exchange protocol 2 (rebuild with
  `aermod-bmi build`).
- Test cases: EPA's OLM, PVMRM and GRSM cases cut to ten days (`tests/epa`).
- An AERMOD built by another aermod-bmi version is refused with its path and how to rebuild it; before, the
  error was hidden behind a stray `@paused`.
- `tools/check_exchange.py` has a short form (`--short`: 15 of EPA's cases covering every source type and each place
  the patch touches, a few minutes) beside the long one (the whole suite), and removes each case's folder once its
  checks pass (`--keep` to keep them). The long form used to leave over 35 GB behind.

## 0.1.0 (2026-12-09)

First release, for AERMOD 26135.

- Release workflow (`publish.yml`): a tag `v*` builds AERMOD and runs the tests, installs the wheel alone on Linux,
  macOS and Windows where it builds its own AERMOD and runs the whole suite (`tools/check_wheel.py`), and publishes
  to PyPI by trusted publishing. CI installs Ubuntu's own gfortran.
- A run that AERMOD stops before its first hour (a setup error, or `RUNORNOT NOT`) is reported as such, with where
  AERMOD's messages are.
- Branching: `AermodBmi.branch(run_dir)` duplicates a paused AERMOD with `fork`, and the copy goes on in a copy of
  the run folder (docs/exchange.md, Branching). Files AERMOD reads hour by hour get descriptors of their own at the
  same offset; files it writes are opened again in the copy. A branch, and the run it came from, write exactly
  what the run would have written unbranched. Linux and macOS; refused on Windows. The TOML config's `run_dir` names
  the folder a branch copies.
- `AermodBmi`, AERMOD as a BMI 2.0 model in Python (package `aermod-bmi`): one step per hour of meteorology, the
  hour's concentration and deposition at every receptor by source group, and each source's emission rate and each
  stack's exit temperature and velocity as inputs for the next hour. Stepped through it, AERMOD writes output
  identical to stock AERMOD's on EPA's 46 steppable test cases.
- `aermod-bmi build` builds AERMOD with the exchange mode from the package's own copy of the patch and build script
  (`AERMOD_BMI_HOME`); `tools/build_aermod.sh` takes `AERMOD_BMI_VENDOR` for where EPA's source goes.
- Exchange mode for AERMOD 26135 (docs/exchange.md): a patch (`patches/26135/0001-exchange-mode.patch`) and a
  Fortran module (`fortran/aermod_exchange.f90`, C helpers in `fortran/exchange_io.c`). Started with `--exchange`,
  AERMOD pauses every hour, takes the next hour's emission rate, exit temperature and exit velocity by source, and
  gives back the hour's values at every receptor by source group and output type. Without `--exchange` its output is
  unchanged.
- `tools/build_aermod.sh` (was `tools/build_stock.sh`) builds stock AERMOD or, with `--exchange`, the patched one.
- `tools/check_exchange.py` checks the exchange mode against stock AERMOD: output files identical with and without
  `--exchange`, stepped hour by hour; the hour's values equal to AERMOD's 1-hour post and plot files; a set value
  applies to the next hour only; hourly emissions set through the exchange equal to the same numbers in an hourly
  emissions file; the protocol's replies. CI runs it on Linux, macOS and Windows.
- Feasibility note for a faithful BMI wrapper of AERMOD 26135 (docs/feasibility.md): where the hour loop splits,
  settable inputs and outputs, stops and global state, AERMET's onsite path for a gridded weather record, run-time
  rates, and the two limits that come from AERMOD (no NOx-to-nitrate chemistry; gas deposition only under `ALPHA`).
- Build of stock AERMOD from EPA's source at a pinned checksum, and scripts to run EPA's test cases and compare them
  with EPA's reference files.
