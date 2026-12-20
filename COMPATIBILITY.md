# AERMOD versions

aermod-bmi patches EPA's AERMOD source and steps its hour loop, so it depends on exactly where that loop reads its
inputs and holds its results. A version is supported only when its source has been read for that, the patch applies,
and the tests pass on it. The build script pins EPA's source zip by checksum.

| AERMOD | AERMET | Status | Tested on |
|---|---|---|---|
| 26135 | 26135 | **Exchange mode** (docs/exchange.md), `AermodBmi` and branching (not on Windows) | macOS 14 arm64, gfortran 16.1: all 61 EPA test cases run, 164 of 205 reference files identical, the rest within 0.2% of each file's peak. Exchange mode, same machine, `tools/check_exchange.py` on EPA's 53 input files: output identical to the stock build's with and without `--exchange` (46 stepped hour by hour; the 7 `MAXDCONT` cases refused as documented); 81 post files' 14.5 million hourly lines reproduced exactly from the exchange's values. `AermodBmi` run to the end on the same 46 cases (389,004 hours): every end time counted right, output identical to stock. Branched at each run's middle hour (the branch run to the end first, then its parent): both identical to stock, on all 46. Background ozone and NOx inputs (protocol 2): `check_exchange.py` on all 53 EPA input files with the new build, every check passed (46 stepped, 389,004 hours; output identical to stock with nothing set); EPA's OLM, PVMRM and GRSM cases cut to ten days, stepped over wrong hourly files with the right values set, identical to stock on the right files. CI: Ubuntu, macOS 15 and Windows, gfortran 13, two small EPA cases, stock, exchange and the Python package |
| 26135 (AERMET) | | **Meteorology from a study's weather** (`aermod_bmi.aermet`, docs/aermet.md): stock AERMET, ONSITE inputs written from an hourly table | macOS 14 arm64, gfortran 16.1: EPA's AERMET test case EX01 reproduced exactly (SFC and PFL); its NWS observations through the ONSITE path give the NWS run's SFC on all 240 hours (precipitation code aside, an AERMET convention where precipitation is missing), and stock AERMOD gives identical hourly concentrations from both (34,560 receptor-hours) |
| 24142 and earlier | | Not supported: not read | — |

## Policy

- A new AERMOD release is added when its hour loop, hourly-emissions path and result arrays have been read against
  the patch, the patch applies, and EPA's test cases pass on all three platforms. Then the pinned checksum moves.
- EPA's reference outputs come from EPA's own build. Ours differ from them in the last digits on some cases because
  of the compiler and maths library, not the code (turning off fused multiply-add on Apple silicon changes very
  little). The wrapper is held to our own stock build byte for byte; EPA's references are a platform check with the
  stated tolerance.
- EPA sometimes replaces a file at the same address. A checksum mismatch stops the build until the new source has
  been read.

## Platforms

AERMOD is Fortran 90 with fixed-form source and builds with gfortran on Linux, macOS (Apple silicon and Intel) and
Windows. EPA's build script links statically (`-static`), which macOS doesn't support; ours links normally.
