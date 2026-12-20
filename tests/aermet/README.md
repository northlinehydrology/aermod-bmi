# EPA's AERMET test case EX01

From EPA's AERMET test cases (`https://gaftp.epa.gov/Air/aqmg/SCRAM/models/met/aermet/aermet_test_cases.zip`, case set
`aermet_def_testcases_26135`, taken Dec 10, 2026), unchanged and with EPA's line endings: `ex01/` holds the case's
inputs (`EX01_S1.INP`, `EX01_S2.INP`, the CD-144 surface file `S1473588.144` and the 6201 sounding `14735-88.UA`,
Albany, NY, March 1988) and EPA's outputs for it (`EX01_MP.SFC`, `EX01_MP.PFL`, from `output_files/`). Used by
tests/test_aermet.py.

# IGRA 2 soundings, Detroit/White Lake, MI

`igra/USM00072632-2026-07.txt`: NCEI's Integrated Global Radiosonde Archive, version 2, station USM00072632, cut to
the soundings from 30 June to 7 July 2026 (15 soundings), unchanged, from
`https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-y2d/USM00072632-data-beg2026.txt.zip`
(taken Dec 10, 2026). Used by tests/test_aermet.py.
