"""What the BMI needs from an AERMOD input file that AERMOD doesn't report through the exchange: the surface
meteorology file (to know how many hours the run has before it starts) and the output units' labels."""

from __future__ import annotations

import re
from pathlib import Path

from .exchange import NO_END

# emission rate units by AERMOD source type (AERMOD User's Guide, SRCPARAM)
EMISSION_UNITS = {"POINT": "g s-1", "POINTCAP": "g s-1", "POINTHOR": "g s-1", "VOLUME": "g s-1",
                  "BUOYLINE": "g s-1", "SWPOINT": "g s-1",
                  "AREA": "g s-1 m-2", "AREAPOLY": "g s-1 m-2", "AREACIRC": "g s-1 m-2", "OPENPIT": "g s-1 m-2",
                  "LINE": "g s-1 m-2", "RLINE": "g s-1 m-1", "RLINEXT": "g s-1 m-1"}

# a field: in double quotes (a file name with spaces), or up to the next blank; backslashes kept
WORD = re.compile(r'"([^"]*)"|(\S+)')

# AERMOD's output unit labels, as units strings
LABELS = {"MICROGRAMS/M**3": "ug m-3", "MILLIGRAMS/M**3": "mg m-3", "GRAMS/M**3": "g m-3",
          "GRAMS/M**2": "g m-2", "MILLIGRAMS/M**2": "mg m-2", "MICROGRAMS/M**2": "ug m-2"}


def records(input_file: Path) -> list[tuple[str, str, list[str]]]:
    """(pathway, keyword, fields) for every statement, with INCLUDED files read in place. Field case is kept
    (AERMOD keeps file names' case); pathway and keyword are upper case."""
    out = []
    path = None
    for ln in Path(input_file).read_text(errors="replace").splitlines():
        if not ln.strip() or ln.lstrip().startswith("**"):
            continue
        if ln[:2].strip():
            path = ln[:2].upper()
        words = [q if q else w for q, w in WORD.findall(ln[2:])]
        if not words:
            continue
        key, fields = words[0].upper(), words[1:]
        if key == "INCLUDED" and fields:
            out += records(Path(input_file).parent / fields[0])
            continue
        out.append((path, key, fields))
    return out


def surface_file(input_file: Path) -> Path:
    """The ME SURFFILE named in the input (relative to the input file's folder)."""
    for path, key, fields in records(input_file):
        if path == "ME" and key == "SURFFILE" and fields:
            return (Path(input_file).parent / fields[0]).resolve()
    raise ValueError(f"no ME SURFFILE in {input_file}")


def _full_year(yr: int) -> int:
    """A surface file's year with AERMOD's default window: 50-99 are 19xx, 00-49 20xx."""
    if yr >= 100:
        return yr
    return 1900 + yr if yr >= 50 else 2000 + yr


def met_hours(surface: Path, end_date: int = NO_END) -> int:
    """The hours AERMOD's hour loop goes through: every record of the surface file from the first, up to the
    STARTEND end (YYYYMMDDHH) if given. AERMOD reads (and the exchange pauses at) records before a STARTEND
    start too; their values are zero."""
    n = 0
    with open(surface, errors="replace") as fh:
        next(fh, None)                       # header
        for ln in fh:
            f = ln.split()
            if len(f) < 5:
                continue
            if end_date != NO_END:
                yr, mo, dy, hr = _full_year(int(f[0])), int(f[1]), int(f[2]), int(f[4])
                if yr * 1000000 + mo * 10000 + dy * 100 + hr > end_date:
                    break
            n += 1
    return n


def output_units(input_file: Path, types: list[str]) -> dict[str, str]:
    """Units of each output type: AERMOD's defaults (ug m-3 for concentration, g m-2 over the hour for deposition)
    or the labels of SO EMISUNIT, CONCUNIT and DEPOUNIT."""
    conc, dep, emis = None, None, None
    for path, key, fields in records(input_file):
        if path != "SO" or len(fields) < 3:
            continue
        if key == "CONCUNIT":
            conc = fields[2]
        elif key == "DEPOUNIT":
            dep = fields[2]
        elif key == "EMISUNIT":
            emis = fields[2]
    deposition = [t for t in types if t != "CONC"]
    if emis is not None:                     # EMISUNIT goes with a single output type
        if "CONC" in types:
            conc = conc or emis
        elif len(deposition) == 1:
            dep = dep or emis
    conc = conc or "MICROGRAMS/M**3"
    dep = dep or "GRAMS/M**2"
    return {t: LABELS.get((conc if t == "CONC" else dep).upper(), conc if t == "CONC" else dep) for t in types}


def emission_label(input_file: Path) -> str | None:
    """The emission units' label of SO EMISUNIT, CONCUNIT or DEPOUNIT when it isn't grams per second (AERMOD takes
    emission rates in the units the input gives and only scales them), else None."""
    for path, key, fields in records(input_file):
        if path == "SO" and key in ("EMISUNIT", "CONCUNIT", "DEPOUNIT") and len(fields) >= 2:
            if fields[1].upper() not in ("GRAMS/SEC", "GRAM/SEC", "G/S"):
                return fields[1]
    return None
