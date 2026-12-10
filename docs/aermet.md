# AERMOD's meteorology from a study's own weather

Dec 10, 2026. Design note for `aermod_bmi.aermet`, with the decisions it makes and the ones left to the study.

AERMOD reads AERMET's surface file (`.sfc`) and profile file (`.pfl`). A coupled study runs every model on one
weather record (one forcing per study), so AERMOD's meteorology has to come from that record, not from the nearest
airport's. `aermod_bmi.aermet` writes AERMET's inputs from a generic hourly weather table, runs stock AERMET 26135
and reads its two files. AERMET and AERMOD are EPA's, unchanged: this is a preprocessing step, and AERMOD keeps
reading AERMET's files as it always does (docs/feasibility.md, "Weather from one record").

References are to the AERMET user guide for 26135 (EPA, `aermet_userguide.pdf` on SCRAM) and to AERMET's source
(`aermet_source.zip`, sha256 `11b0f7ef…f7088686`, file and line as `mod_pbl.f90:4010`).

## What it does

```
weather table (UTC, SI)  ->  write_inputs  ->  aermet.inp + aermet_onsite.dat  ->  AERMET  ->  aermet.sfc, aermet.pfl
site (lat, lon, elevation, UTC offset, heights)          upper air (IGRA) and/or mixing heights
surface characteristics (land use, or AERSURFACE's file)
```

| Weather column | Units | AERMET variable |
|---|---|---|
| `time` | UTC, end of the hour (`hour_ending=False` for the start) | `OSYR OSMO OSDY OSHR`, written in LST, hours 1-24 |
| `air_temperature` | K | `TT` at the temperature height |
| `wind_speed`, `wind_direction` (or `eastward_wind`, `northward_wind`) | m/s, degrees from | `WS`, `WD` at the wind height |
| `relative_humidity` (or `specific_humidity` with pressure) | %, (kg/kg) | `RH` at the temperature height |
| `surface_air_pressure` | Pa | `PRES` (mb × 10) |
| `precipitation` | mm over the hour | `PRCP` (mm × 100) |
| `cloud_cover` | 0-1 | `TSKC` (tenths) |
| `downward_shortwave` (optional) | W/m² | `INSO` |
| `mixing_height` (optional) | m | `MHGT` |

Wind and temperature are two ONSITE levels at their own heights (10 m and 2 m by default), as they are measured or
modelled; AERMET takes the reference wind from the lowest level above 7 z0 and the reference temperature from the
lowest temperature level (`mod_pbl.f90`, `winds`, `temps`).

## Decisions made here

1. **ONSITE pathway, overland.** AERMET has two pathways for data that are not NWS observations: ONSITE
   (site-specific measurements) and PROG (prognostic model output, normally from MMIF). Over land, PROG ignores
   cloud cover and u* (`mod_pbl.f90:3869`, `:4010`; guide Table B-3 note), so its stable hours need a temperature
   difference between two heights (`DT01` with `METHOD STABLEBL BULKRN`), which a surface forcing (AORC, ERA5's
   single levels) doesn't have. ONSITE keeps cloud cover and runs the algorithms AERMET runs on NWS data: stable
   hours from cloud cover (θ* = 0.09(1 − 0.5n²)), convective hours from net radiation and the Bowen ratio. The SFC
   header names the run as site-specific data (`OS_ID`), and AERMOD reads it as it reads any ONSITE run.
2. **Two heights, not one.** Temperature at its own height (2 m) and wind at its own (10 m), not both at 10 m.
3. **Insolation when the record has it.** `downward_shortwave` goes in as `INSO`. AERMET then computes convective
   net radiation from the study's own radiation, and replaces daytime cloud cover with an equivalent cloud cover
   from insolation against its clear-sky value (`mod_pbl.f90:10120-10166`). Cloud cover from the record still sets
   the stable hours. With `INSO`, AERMET does no cloud-cover interpolation (guide 3.7.7.5).
4. **Missing values stay missing.** A NaN is written as AERMET's missing code; AERMET's own substitution (one- and
   two-hour gaps in temperature and cloud cover) and its missing-hour handling apply. Nothing is filled here.
5. **Hour convention.** Input times are UTC and, by default, the end of the hour; they are written in local
   standard time, hour-ending, 1-24, AERMET's convention (an hour 0 LST is hour 24 of the day before).
6. **Precipitation type** is AERMET's own for ONSITE data: liquid above 0 °C, frozen below (`mod_pbl.f90`,
   `precip`). AERMOD's wet deposition uses it.
7. **Surface characteristics** can be given three ways: AERSURFACE's output file (AERMET's `AERSURF` keyword), the
   values themselves (annual, seasonal or monthly, by sector), or land use fractions mixed with the guide's Tables
   3-1 to 3-5 (Paine, 1987) as AERSURFACE mixes land cover: albedo by arithmetic mean, Bowen ratio and roughness by
   geometric mean.

## Decisions for Andrew

**A. Upper air: soundings or mixing heights.** Without a morning sounding AERMET can't compute convective mixing
heights, and AERMOD skips those hours (guide 3.7.7.7). The writer takes either, or both:

| | IGRA morning sounding (`upper_air`) | Mixing height (`mixing_height` column, `MHGT`) |
|---|---|---|
| Convective height | AERMET's own: the study's heat flux, integrated from sunrise against the sounding's morning θ profile | the value given, capped at AERMET's convective maximum |
| Stable (mechanical) height | AERMET's own, 2400 u*^1.5, smoothed | the value given, smoothed (`mod_pbl.f90`, `mech_ht`) |
| Lapse rate above the CBL (`VPTG`) | from the sounding | 0.005 K/m fixed, unless a sounding is also given |
| Added source | a radiosonde station (for the Saline, Detroit/White Lake, MI, IGRA `USM00072632`, 42.699 N 83.471 W, 330 m, records 1994-2026 in IGRA's station list; ~60 km) | the record's mixing height, e.g. ERA5 boundary layer height |

*Recommendation:* **IGRA soundings.** The convective heights then come from the study's own surface energy balance
and AERMET's own physics, and the sounding adds only the morning stratification. ERA5's boundary layer height is a
Richardson-number diagnosis inside a different model: taking it replaces both AERMET's convective and its stable
heights, and the lapse rate above the mixed layer becomes a constant, which matters for plumes that reach the top
of the mixed layer (the Monroe stacks). If the study's forcing is ERA5, mixing heights from the same record keep to
one forcing more strictly, and "both" (ERA5 heights, sounding lapse rate) is available. Either way the source is
declared in the study's methods.

**B. Cloud cover for a record without it (AORC).** Stable hours need cloud cover; without it AERMET skips them
(`mod_pbl.f90:4509-4515`). ERA5 has total cloud cover. AORC has none. With `INSO`, AERMET derives daytime cloud
from the study's shortwave by itself, so only night cloud is needed. `cloud_cover_from_longwave` estimates it from
AORC's downward longwave, temperature and humidity (Crawford and Duchon, 1999, with Brutsaert's 1975 clear-sky
emissivity). *Recommendation:* use it for an AORC study, and check it against a nearby ASOS station's sky cover
(Ann Arbor, Detroit Metro) for the study period before AERMOD's results are used. The alternative is to take night
cloud cover from ERA5 or the ASOS station, an added source.

**C. Calm threshold.** `Site.threshold` defaults to 0 m/s, EPA's recommendation for prognostic data, where there is
no anemometer: a gridded wind is never calm. AERMOD computes nothing for calm hours, and NWS records report calms
below about 0.5 m/s, so a gridded record gives AERMOD more low-wind hours to model than an airport would. Keep 0
(recommended: the record's wind is the study's wind) or set a nominal anemometer threshold.

**D. Low-wind u\* adjustment.** `METHOD STABLEBL ADJ_U*` is on by default (`Options.adjust_ustar`), as EPA's
regulatory default option for NWS data since 2017; with no turbulence data in the record it is allowed for ONSITE
data too. Keep on (recommended) or turn off.

**E. Surface characteristics.** *Recommendation:* run AERSURFACE (EPA) on NLCD 2021 around the record's grid cell
and pass its file; the land-use tables are a planning-level stand-in. The Bowen ratio's moisture class (dry,
average, wet) is set per year from precipitation against its 30-year normal, as AERSURFACE does.

## What is checked

`tests/test_aermet.py`, on EPA's AERMET test case EX01 (Albany, NY, 1-10 March 1988: CD-144 surface observations and a
6201 sounding; `tests/aermet/ex01`, from EPA's `aermet_test_cases.zip` on SCRAM, case set `aermet_def_testcases_26135`):

- **Our AERMET build is EPA's.** EX01 run as EPA ran it gives EPA's `EX01_MP.SFC` and `EX01_MP.PFL` exactly.
- **The ONSITE path reproduces an NWS-station run.** A reference stage 2 runs EX01's NWS data over all ten days with
  wind directions as reported (`METHOD WIND_DIR NORAND`; AERMET randomizes NWS directions to the degree, and doesn't
  touch ONSITE ones). AERMET's extracted surface observations (`EX01_SF.OQA`, LST) become a weather table in UTC
  and SI units, with cloud cover chosen as AERMET chooses it for NWS data (opaque, then total, then ASOS sky), and
  go through `write_inputs` and the ONSITE path with the same sounding and surface characteristics. On all 240
  hours every SFC column is identical, to the last digit AERMET writes, but one: where precipitation is missing
  (every hour of EX01) AERMET writes precipitation code 0 for NWS data and 99 for ONSITE data (`precip`). The
  profile file holds the same values; the ONSITE one has two levels (temperature at 2 m, wind at 6.1 m) where the NWS
  one has one, and a calm hour's wind is missing in it where the NWS one has 0 (AERMET's `winds`).
- **AERMOD gives the same answer.** EPA's `aertest` source and receptors, run by stock AERMOD 26135 on each pair of
  files: identical hourly concentrations at all 144 receptors for all 240 hours.
- **IGRA soundings.** A week of White Lake's IGRA 2 record (30 June-7 July 2026, `tests/aermet/igra`, cut from NCEI's
  `USM00072632-data-beg2026.txt.zip`) read by AERMET's IGRA reader: every sounding matched to the station, each
  day's 12 UTC sounding used, convective heights computed every convective hour and growing through the day, and
  the lapse rate above them from the sounding. AERMET compares IGRA station IDs as 8 characters of text, so
  IGRA's own `USM00072632` matches nothing and draws a warning on every sounding; the writer passes `00072632`.
- **Mixing heights.** With `mixing_height` and no sounding, every convective hour's height is the value given and the
  lapse rate above it is AERMET's 0.005 K/m; precipitation comes through with AERMET's liquid and frozen codes.
- **Units, hours and land use.** The data file's values and hours against hand-computed ones, through the UTC to
  LST change at a day's end; wind from components; specific humidity; the longwave cloud estimate's limits; the
  land use mixing.

What is not checked here, and belongs to the study: whether the forcing's wind is good enough for dispersion
(calms, night-time stable hours) against a nearby ASOS station, and cloud cover estimated from longwave.
