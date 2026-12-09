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
| `EXCH_O3`, `EXCH_NOX` | in `O3EXT` and `NOXEXT`, right after each sector's hourly ozone or NOx record is read | a value set while paused stands in for the record's value, before AERMOD checks, converts and keeps it |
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
| `@branched <pid>` | the branch was made; it is process `<pid>` |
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
| `names ozone_sectors`, `nox_sectors` | `@names <n> ...`: per sector, its hourly file's units (`PPB`, `PPM`, `UG/M3`) or `-` for none; `n` is 0 when AERMOD reads no hourly ozone (NOx) values in this run |
| `get <variable>` | `@bin n` and the values |
| `set <variable> <index> <value>` | `@ok`; index is the 1-based source, or sector for `ozone` and `nox` |
| `setv <variable> <n>` | `@send`, then the caller sends `n` reals, then `@ok`; one per source (sector), NaN leaves one to AERMOD; all or nothing |
| `flush` | `@ok` once everything AERMOD has written is on disk |
| `branch "<old root>" "<new root>" "<command fifo>" "<reply fifo>"` | `@branched <pid>`; the branch replies on its own pipe (Branching) |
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
| `ozone` | ozone sectors | the hourly file's | the last hour's value as read or set, before AERMOD's checks; NaN for a sector with no file |
| `nox` | NOx sectors | the hourly file's, as NO2 | the same, for GRSM's NOx background |

Set with `set` or `setv`, for the next hour:

| Variable | Sources | |
|---|---|---|
| `emission_rate` | all | AERMOD applies its `EMISFACT` factors on top, as it does to `SRCPARAM` |
| `exit_temperature` | `POINT` | 0 means ambient, and a negative value a fixed difference from ambient, as in AERMOD's inputs |
| `exit_velocity` | `POINT` | below 1e-5 m/s is taken as 1e-5, as AERMOD does |

Exit temperature and velocity can't be set for capped and horizontal stacks (`POINTCAP`, `POINTHOR`), whose
parameters AERMOD adjusts at setup. Set values are treated as AERMOD treats an hourly emissions file's (`HRQEXT`),
and a test shows the same numbers given both ways give identical output.

Background ozone and NOx, by sector, for the next hour:

| Variable | Runs | |
|---|---|---|
| `ozone` | OLM, PVMRM, TTRM or GRSM with an hourly ozone file (`OZONEFIL`) | 0 or more and under 900, in the file's units |
| `nox` | GRSM with an hourly NOx file (`NOX_FILE`) | 0 or more, in the file's units, as NO2 |

A value set stands in for the value AERMOD reads from that sector's file for the next hour, before AERMOD does
anything with it, so it is treated exactly as the file's would be: converted to µg/m³, raised to AERMOD's minimum
on stable hours (unless `NOMINO3`), and kept for the past 24 hours' maximum that minimum comes from. Only sectors
read from a file can be set; values that AERMOD would read as missing (negative, or 900 and over for ozone) are
refused rather than passed on. A test steps EPA's OLM, PVMRM and GRSM cases over files with the wrong values, sets
the right ones each hour, and gets output identical to stock AERMOD's on the right files.

## Branching

A paused AERMOD can be duplicated, so the hours before a choice are run once and each scenario goes on from them:

1. The caller sends `flush`, so everything AERMOD has written is on disk, and copies the run folder (`<old root>`,
   which must hold every file AERMOD writes) to `<new root>`.
2. It makes two named pipes and sends `branch`, with the paths in double quotes.
3. AERMOD checks that every file it writes is inside `<old root>` (or replies `@error`), then forks. The parent
   replies `@branched <pid>` and carries on as before.
4. The child gives up the parent's channels and moves to its working folder's place in `<new root>`. Then:
   - **Files it reads hour by hour** (`ACTION='READ'`: meteorology, hourly emissions, background, ozone, NOx) get a
     descriptor of their own at the same offset (`axc_remap_read`). A forked process shares its open files'
     offsets with its parent, so without this one process's reads would move the other's. gfortran's read buffer
     was copied by the fork and stays valid.
   - **Files it writes** are closed and opened again, at their end, in `<new root>`, so gfortran records the new
     file. AERMOD asks whether its error file is open by name at the end (`INQUIRE (FILE=MSGFIL, ...)`), and
     gfortran answers by the file's device and inode.
5. The child opens the command pipe as its standard input and the reply pipe for its replies, in that order (the
   caller opens them in the same order), and replies there with the same `@paused` line.

Both then hold the same state: AERMOD's averages and tables so far, and any values set for the next hour. Each goes
on by itself and writes its own outputs. `tests/test_branch.py` checks that a branch, and the run it
came from, write exactly what the run would have written without branching. Branches of branches work the same
way.

## Not supported

- `MAXDCONT`, which saves each hour's emissions before a set value could replace them, and the TTRM comparison
  option (`TTRM2`). AERMOD replies `@error` at the first pause and stops.
- Event runs (inputs with an `EV` pathway), which AERMOD processes in `EVLOOP`, not the hour loop.
- Branching on Windows, which has no `fork`.
