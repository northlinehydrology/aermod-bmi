# AERMOD's exchange mode

The exchange mode lets something outside AERMOD step it one hour at a time: set the next hour's emissions, run the
hour, read what it computed. It is a patch to EPA's source (`patches/26135/`) and a Fortran module
(`fortran/aermod_exchange.f90`, with C helpers in `fortran/exchange_io.c`), built by
`tools/build_aermod.sh --exchange`. Without `--exchange` on its command line, the patched AERMOD is stock AERMOD:
its output files are identical, line for line, to an unpatched build's (`tools/check_exchange.py`).

The protocol follows swatplus-bmi's, so one Python client pattern serves both; the client is
`src/aermod_bmi/exchange.py`, and `AermodBmi` (`src/aermod_bmi/bmi.py`) is the BMI face of it.

## Starting

```
aermod <input.inp> <output.out> --exchange
```

`--exchange` must be the last argument; AERMOD's own arguments are unchanged. Commands go to AERMOD's standard
input as lines. Replies come on its standard output, one per line, each starting with `@`. AERMOD's console messages
(the "Now Processing" lines) go to `exchange.log` in the folder it runs in.

## Where AERMOD pauses

AERMOD's hour loop (`HRLOOP` in `aermod.f`) reads one hour of meteorology, then the hour's emissions, background,
ozone and NOx, computes the hour and adds it to its averages. The patch adds:

| Hook | Where | What it does |
|---|---|---|
| `EXCH_PAUSE` | top of the hour loop, before `METEXT` | puts AERMOD's own source values back, replies `@paused`, serves commands |
| `EXCH_APPLY` | after the hour's emissions, background, ozone and NOx are read, before the hour is computed | records the hour, puts values set while paused in place for this hour, clears the hour's values |
| `EXCH_END` | after the hour loop, before AERMOD writes its tables | replies `@ended`, serves commands until `finish` |
| sums | `SUMVAL`, `SUMBACK`, `SUMBACK_NO2`, `SUMVALPSD` in `calc2.f` | adds each hour's value where AERMOD adds it to its averages |

The hour's values are summed in the same routines and the same order as AERMOD's own averages, so they are AERMOD's
1-hour values to the bit: written with AERMOD's post file format they give its lines exactly. They are in AERMOD's
output units (by default µg/m³ for concentration and g/m² for deposition over the hour; `EMISUNIT` and `DEPOUNIT`
change them), and include background for groups that have it.

Values read while paused are those of the hour just done. A value set while paused applies to the next hour only;
after it, AERMOD goes back to its own inputs (the source parameters or the hourly emissions file).

An "hour" is one record of the meteorology file. AERMOD reads every record, including those outside a `STARTEND`
or `DAYRANGE` and those `SCIM` skips; for those the hour's values are zero. It learns the loop is over only when it
tries to read past the last record (or the `STARTEND` end): after the last hour it pauses once more, and the next
`run` gives `@ended`. `AermodBmi` counts the hours from the surface file before the run, so it knows its end time
and collects that `@ended` itself.

## Replies

| Reply | Meaning |
|---|---|
| `@start <protocol> <sources> <receptors> <groups> <types>` | sent once, at the first pause |
| `@paused <hours> <date>` | paused after `<hours>` hours; `<date>` is the last hour's YYYYMMDDHH (0 before the first) |
| `@ended <hours> <date> [error]` | the hour loop has ended; `error` if AERMOD stopped it with a run-time error |
| `@ok` | done |
| `@bin <n>` | `<n>` 8-byte reals follow, little-endian on every supported platform |
| `@send` | send the array now |
| `@names <n> <id> ...` | identifiers (AERMOD's never hold spaces) |
| `@info <protocol> <sources> <receptors> <groups> <types> <start date> <end date>` | sizes, and `STARTEND` dates (0 and 2147123124 when not set) |
| `@error <text>` | refused; nothing changed |
| `@bye` | stopping |

If AERMOD stops (a fatal setup error, an unsupported option), the channel closes; its reasons are in
`exchange.log` and AERMOD's error file.

## Commands

| Command | Reply |
|---|---|
| `run [n]` | runs `n` hours (default 1), then `@paused` or `@ended` |
| `finish` | runs to the end without pausing and lets AERMOD write its tables and files and exit |
| `stop` | `@bye`, and AERMOD stops without writing its tables |
| `info` | `@info ...` |
| `names sources`, `source_types`, `groups`, `types` | `@names ...`, in AERMOD's order |
| `get <variable>` | `@bin n` and the values |
| `set <variable> <source> <value>` | `@ok`; source is 1-based |
| `setv <variable> <n>` | `@send`, then the caller sends `n` reals, then `@ok`; one per source, NaN leaves a source to AERMOD; all or nothing |
| `ping` | `@ok` |
| `echo <n>` | `@send`, then sends the `n` reals back: a check of the channel |

## Variables

Read with `get`:

| Variable | Size | Units | |
|---|---|---|---|
| `hourly_value` | receptors × groups × types | AERMOD's output units | receptor fastest, then group, then type (`names types`: `CONC`, `DEPOS`, `DDEP`, `WDEP`) |
| `hour` | 3 | | the last hour's date (YYYYMMDDHH), calm (1 or 0), missing (1 or 0) |
| `receptor_x`, `receptor_y` | receptors | m | |
| `receptor_elevation`, `receptor_hill_height`, `receptor_flagpole` | receptors | m | |
| `source_x`, `source_y` | sources | m | |
| `emission_rate` | sources | g/s (g/s/m² for area sources) | used in the last hour |
| `exit_temperature` | sources | K | used in the last hour; NaN for sources that aren't stacks |
| `exit_velocity` | sources | m/s | used in the last hour; NaN for sources that aren't stacks |

Set with `set` or `setv`, for the next hour:

| Variable | Sources | |
|---|---|---|
| `emission_rate` | all | AERMOD applies its `EMISFACT` factors on top, as it does to `SRCPARAM` |
| `exit_temperature` | `POINT` | 0 means ambient, and a negative value a fixed difference from ambient, as in AERMOD's inputs |
| `exit_velocity` | `POINT` | below 1e-5 m/s is taken as 1e-5, as AERMOD does |

Exit temperature and velocity can't be set for capped and horizontal stacks (`POINTCAP`, `POINTHOR`), whose
parameters AERMOD adjusts at setup. Set values are treated as AERMOD treats an hourly emissions file's (`HRQEXT`),
and a test shows the same numbers given both ways give identical output.

## Not supported

- `MAXDCONT`, which saves each hour's emissions before a set value could replace them, and the TTRM comparison
  option (`TTRM2`). AERMOD replies `@error` at the first pause and stops.
- Event runs (inputs with an `EV` pathway), which AERMOD processes in `EVLOOP`, not the hour loop.
- Branching. It comes next, by `fork` as in swatplus-bmi.
