# aermod-bmi: can stock AERMOD be wrapped faithfully as a BMI component?

Dec 8, 2026. Feasibility spike, no wrapper code. Source read: AERMOD 26135 (EPA SCRAM,
`aermod_source.zip`, sha256 `5092c1d6…11cd8ed`) and the AERMET user guide (EPA SCRAM,
`models/met/aermet/aermet_userguide.pdf`) and AERMET 26135 source (`aermet_source.zip`, sha256
`11b0f7ef…f7088686`). File and line references below are to
`vendor/aermod_26135/aermod_source_v26135/`.

## Verdict

**Yes, with conditions.** AERMOD's run is already one block per hour, with no time stepping inside the
hour and very few stops. It fits the pattern swatplus-bmi uses for SWAT+: a small patch adds an
exchange mode, and the patched process pauses once an hour and answers commands over stdin/stdout.
The conditions:

1. **Nitrate deposition isn't in AERMOD.** AERMOD's NO2 options (ARM2, OLM, PVMRM, GRSM, TTRM) only
   convert NO to NO2. Nothing turns NOx into nitric acid or nitrate. Depositing nitrogen as HNO3 means
   running HNO3 as its own pollutant, with an emission rate equal to NOx times an assumed conversion
   fraction (an assumption), in a second AERMOD process (AERMOD runs one pollutant per run).
2. **Gas deposition is a non-default, ALPHA-flagged option.** `GASDEPDF`, `GASDEPVD`, `GDLANUSE` and
   `GDSEASON` are refused under DFAULT (error 196) and without `MODELOPT ALPHA` (error 198)
   (`coset.f:744-776`; messages at `modules.f:2173-2182`). Concentrations, the control signal, stay
   on regulatory default options. Gas deposition, the basin input, runs on options EPA labels
   experimental, and the study has to say so.
3. **One model per process.** All state lives in Fortran module globals (`MODULE MAIN1`,
   `modules.f:1`, plus ten more modules through `modules.f:4332`). One AERMOD per process, as with
   SWAT+; branching by `fork`, as swatplus-bmi already does.

## Where the run splits

The main program (`aermod.f:1-734`) runs setup, then calls `HRLOOP` once, then writes output.

| BMI call | AERMOD code | Notes |
|---|---|---|
| `initialize` | `aermod.f:185-413`: open files, `PRESET`, `ALLSETUP`, `VARINI`, `SETUP`, `VDP1`, `ALLRESULT`, `RESINI`, `NUMPR1`, `PRIME1`, `INPSUM`, then `RESINI` / `RSINIT` | Reads the normal `.inp` control file. Command-line handling (`aermod.f:90-171`) becomes the wrapper's. |
| `update` (one hour) | body of `HOUR_LOOP`, `aermod.f:865-1501` | Reads one hour of met (`METEXT`), hourly emissions (`HRQREAD` + `HRQEXT`), background and ozone, then `CALC`, the NO2 option, averaging and high-value updates, then flushes the hour. |
| `finalize` | `aermod.f:418-731` | Period and annual averages, high-value tables, output files, message summary, closing files. |

Two pause points in the hour, like swatplus-bmi's `exch_pause` / `exch_apply` / `exch_record`:

- **Apply** after the hourly emissions block and the background and ozone reads (after
  `aermod.f:1163`), before `CALC` (`aermod.f:1309`). Values set while paused replace the hour's
  inputs.
- **Record** after the NO2 option (`aermod.f:1361`) and before `AVEVAL` is flushed
  (`aermod.f:1421`). The hour's results are copied out for `get_value`.

State that carries from hour to hour, and so has to survive a pause or a branch: the averaging and
high-value arrays, the daily-max arrays (`MXDVAL`), line counters (`IQLINE`, `IOLINE`, `IBLINE`), and
the last two hours' precipitation for wet deposition (`prec1`, `prec2`, `aermod.f:1498-1499`).
`fork` copies all of it.

## Inputs that become settable

| Variable | AERMOD array | Where it enters |
|---|---|---|
| Emission rate per source (g/s) | `AQS(ISRC)` | `HRQEXT`, `aermod.f:2211` onward; then scaled by any `EMISFACT` factor (`calc2.f:52-92`) |
| Stack exit temperature (K), exit velocity (m/s) | `ATS(ISRC)`, `AVS(ISRC)` | same; point sources |
| Release height, initial sigmas | `AHS`, `ASYINI`, `ASZINI` | same; volume, area, line sources with hourly sigmas |
| Background ozone | `O3CONC` | `aermod.f:1053-1111`; used by OLM, PVMRM, GRSM, TTRM |
| Background NOx | `NOXBGCONC` | `aermod.f:1114-1159`; GRSM |
| Background concentration | `BGCONC` | `aermod.f:990-1030` |

The faithful path: sources the controller drives are declared `HOURLY` in the control file, and the
wrapper supplies the values `HRQREAD` would have read from the HOUREMIS file (`HRQS`, `HRTS`,
`HRVS`), then lets AERMOD's own `HRQEXT` put them in place. The test is that the same numbers
given through `set_value` and through a HOUREMIS file give identical output.

Plume rise follows the stack's temperature and velocity each hour, so an engine at part load
changes rise as well as rate.

## Outputs

- **Hourly concentration or deposition by receptor and source group:** `AVEVAL(NUMREC, NUMGRP,
  NUMAVE, NUMTYP)` (allocated `aermod.f:4778`), read for the 1-hour averaging period before the
  flush. `NUMTYP` holds the output types requested (CONC, DEPOS, DDEP, WDEP).
- **Units:** concentration µg/m³ (`EMIFAC` 1e6); deposition g/m² per hour (`EMIFAC` 3600, from g/s)
  (`coset.f:2134-2223`).
- **By source:** one source group per source gives attribution, or `CHI(NUMREC, NUMSRC, NUMTYP)` when
  an NO2 option is on.
- **Grid:** receptors are points (BMI `points` or `unstructured`); summing to HRUs and the in-basin
  total, and the balance against emissions, happens in the coupling layer.

## Weather from one record

AERMOD reads AERMET's two hourly files (surface `.SFC`, profile `.PFL`) through `METEXT`. Keeping
that is the faithful path: AERMET runs as a step in the coupled study's weather build, and AERMOD reads its
output. No met is set through BMI.

AERMET's `ONSITE` / `PROG` pathway reads a user-formatted ASCII file (AERMET user guide §1.1, §3.5)
and accepts, among others (guide Table B-3, B-4): wind speed and direction and temperature by level,
`PRES`, `RHUM`, `INSO` (insolation), `RDOW` (longwave down), `NRAD`, `HFLX`, `USTR`, `PRCP`, `TSKC`,
and `MHGT` (mixing height). AORC's hourly wind, temperature, humidity, pressure, shortwave and
longwave and precipitation map onto these.

The one gap is upper air. Without onsite mixing heights, AERMET needs a morning sounding each day; a
day without one gets no convective calculations, and AERMOD computes nothing for those hours (guide
§3.7.7.7, p. 3-74). Two ways to fill it:

- NWS/IGRA morning soundings (the standard path), or
- mixing height supplied as `MHGT` (e.g. ERA5 boundary-layer height), with `METPREP LOCATION` set
  for the time conversion (guide §3.7.4, p. 3-58).

Either is a declared added source in the one weather record. Whether AORC's winds are good enough
for dispersion (calms, stable night hours) is a separate check, against a nearby ASOS station.

Built Dec 10, 2026 as `aermod_bmi.aermet` (docs/aermet.md): ONSITE rather than PROG, both upper-air
options, and a check against an NWS-station run.

## Stops and errors

Errors mostly set `FATAL` or `RUNERR` and fall through to the end of the run, which maps onto BMI
status codes. Hard `STOP`s are few: command-line handling (`aermod.f:90-171`, replaced by the
wrapper), "all input pathways missing" (`setup.f:307`, `evset.f:696`), and three internal PRIME
array checks (`prime.f:164`, `prime.f:169`, `prime.f:3641`). The wrapper turns these into a reported
failure, as swatplus-bmi does for SWAT+'s.

AERMOD writes 39 progress and error lines to the screen (`WRITE(*,…)`), e.g. "Now Processing Data
For Day No." (`aermod.f:1172`). In exchange mode these must go to stderr or be marked, so they don't
mix with replies on stdout.

## Build and test cases

**Builds.** AERMOD 26135 and AERMET 26135 both compile with Homebrew gfortran 16.1 on this Mac (Apple
silicon, macOS 14), using EPA's own file order (`gfortran-aermod.bat`) without `-static`: no errors,
4 warnings.

**EPA test cases.** EPA's suite (`aermod_test_cases.zip`, case set `aermet26135_aermod26135`, 61
control files) all ran to completion (`tools/run_epa_cases.sh`; 256 s in total). Plot and post files
compared with EPA's reference files, headers skipped (`tools/compare_epa_cases.py`):

| | files |
|---|---|
| identical | 164 of 205 |
| differ | 41 |

The 41 are numerical, not logic: the worst difference in any file is under 0.2% of that file's peak
value (RLINE road cases: 0.18% at most, e.g. 255 against a peak of 316,000; capped stack: 1.1
against 1,015). Single
receptor-hours can differ more in relative terms (capped stack STACK1C: 19.36 against 20.43). Most
are in the last printed digit. Building with `-ffp-contract=off` (no fused multiply-add) changed the
counts very little, so the source is the compiler and maths library (EPA's references are from
their Windows build), not the code. Two consequences:

- The wrapper is held to **our own stock build on the same platform, byte for byte**. EPA's
  references are checked with a stated tolerance, as a platform check.
- A study records the platform and compiler its AERMOD ran on.

**Run time** (stock, including writing every hour to post files):

| Case | Sources × receptors × hours | Time | Per source-receptor-hour |
|---|---|---|---|
| `no2_1yrAK_arm2` (points, NO2 ARM2) | 3 × 54 × 8,760 | 11.0 s | ~8 µs |
| `testpm10` (points) | 2 × 36 × 43,824 | 23.0 s | ~7 µs |
| `blp_urban` (buoyant line) | 2 × 225 × 8,784 | 12.0 s | ~3 µs |
| `surfcoal` (area sources) | 159 × 10 × 720 | 28.3 s | ~25 µs |

For a campus with, say, 20 engine stacks and 2,000 receptors (fence line, nearby homes, monitors and
HRU centroids), one year is about 350 million source-receptor-hours: on the order of 45 minutes per
pollutant at ~8 µs, more with building downwash. Ten years is a working day per pollutant [estimate,
from the rates above]. Ways to bring it down: identical stacks grouped as one source, fewer
receptors where the basin is far from the campus, receptors split across processes (each receptor is
computed on its own in an hour; to check for the NO2 options), and the unit-impact stand-in for
calibration and ensembles.

## Plan for a faithful wrapper

Steps 1 and the first two tests of step 3 are done (Dec 8, 2026; [exchange.md](exchange.md)). As built, AERMOD
pauses once an hour, at the top of the loop, and values set while paused go in after the hour's own emissions are
read; the hour's values are summed where AERMOD sums its averages rather than read from them at a second pause, so
they are exact whatever averaging periods the run asks for. AERMOD's console writes and stops needed no change:
the console goes to a file, and a stop closes the channel, which the caller reports.

1. **Patch, don't fork the code.** A patch set against the EPA release (`patches/26135/`), adding
   an exchange module and two calls in `HOUR_LOOP` that return at once unless AERMOD is started with
   `--exchange`. Stock behaviour is unchanged without the flag.
2. **Python side:** `AermodBmi`, BMI 2.0, one AERMOD process per instance, commands over stdin and
   stdout with arrays as raw 8-byte reals (swatplus-bmi's protocol). Time unit hours; the coupling
   driver calls it 24 times a day or uses `update_until`.
3. **Tests against stock AERMOD:**
   - every EPA test case run with `--exchange` and no values set matches the stock executable's
     output byte for byte;
   - HOUREMIS given as a file and the same values given through `set_value` give identical output;
   - pausing, branching and resuming give the same result as an unbroken run.
4. **Two processes for NOx:** one for NOx/NO2 concentration (regulatory options; the control
   signal), one for HNO3 deposition (ALPHA gas deposition, conversion fraction an assumption that goes
   in the study's sensitivity analysis). Drift PM as particle deposition in its own run.
5. **Pin and audit:** pinned to EPA's version; each new release is a deliberate upgrade with the
   test cases rerun.

## Risks

- **Nitrate depends on an assumption.** The conversion fraction drives in-basin nitrogen
  deposition. If that becomes a finding, CALPUFF (which has NOx-to-nitrate chemistry and wet and dry
  deposition) is the fallback, at the cost of CALMET's 3-D wind fields.
- **ALPHA options.** Gas deposition results carry EPA's experimental label.
- **Run time** grows with receptors times sources times hours; see the measurement above. A
  unit-impact stand-in (stored hourly fields per unit emission) can be checked against the wrapper
  for calibration and ensembles.
- **AERMOD's own file reads.** Met, ozone and background files are read inside the hour; the
  wrapper either keeps the files (faithful) or sets values at the apply pause. Both paths must agree.
