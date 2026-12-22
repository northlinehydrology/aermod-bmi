"""BMI 2.0 for AERMOD, stepping AERMOD one hour at a time.

AERMOD runs as its own process in exchange mode (``exchange.py``, docs/exchange.md); this class is the BMI face of
that process. Time is in hours: one step is one record of the surface meteorology file, and the run's start (time 0)
is before its first record.

Grids of type ``points`` with x and y in AERMOD's own coordinates (m):

- grid 0, the receptors, in AERMOD's order;
- grid 1, the sources, in AERMOD's order (``source_names``, ``source_types``);
- grids 4, 5 and 6, the sources whose emissions AERMOD takes as a rate (g s-1: point, volume and buoyant line
  sources), per unit area (g s-1 m-2: area, polygon, circular, open pit and ``LINE`` sources) and per unit length
  (g s-1 m-1: ``RLINE`` and ``RLINEXT``), in AERMOD's order; each only when the run has sources of that kind.

and, in runs that read hourly background files for the NO2 options, grids of type ``vector`` with one node per
sector (``O3SECTOR``, ``NOXSECTR``; one sector when the input has none):

- grid 2, the ozone sectors, when AERMOD reads an hourly ozone file (``OZONEFIL``) for OLM, PVMRM, TTRM or GRSM;
- grid 3, the NOx sectors, when a GRSM run reads an hourly NOx file (``NOX_FILE``).

Outputs on the receptors are the hour's values for each output type and source group, one variable each, named
``<quantity>:<group>`` (for example ``atmosphere_air_pollutant__mass_concentration:ALL``). They are AERMOD's own
1-hour values to the bit, in AERMOD's output units, with background for groups that have it. Values read after an
update are those of the hour just done.

Inputs on the sources are their emissions, one variable for each of AERMOD's emission units, so that each has
one: ``source_pollutant__emission_rate`` on grid 4, ``source_pollutant__emission_mass_flux`` on grid 5 and
``source_pollutant__mass-per-length_emission_rate`` on grid 6;
and each ``POINT`` source's exit temperature and velocity, on grid 1.
A value set between updates applies to the next hour only; after it AERMOD goes back to its own inputs (its source
parameters or its hourly emissions file). NaN in a value set leaves that source as it is. Read back, these give the
values AERMOD used in the last hour (NaN for exit temperature and velocity of sources that aren't stacks).
``get_value_ptr`` is declined: the values live in the AERMOD process.

Background ozone and NOx are inputs on their sector grids, in the hourly file's own units. A value set stands in for
the file's value for that sector in the next hour only, as if the file had it: AERMOD then converts it and, for
ozone, applies its minimum on stable hours and keeps it for the past 24 hours' maximum, as it does a file's value.
Only sectors read from a file can be set. Read back, they give the hour's value as read or set, before AERMOD's
checks (a missing value shows as the file has it; NaN for a sector with no file).

``branch`` (not part of BMI 2.0) duplicates a paused model, so scenarios can go on from one run's hours.
"""

from __future__ import annotations

import copy
import dataclasses
import os
import tomllib
from pathlib import Path

import numpy as np
from bmipy import Bmi

from .exchange import Exchange, ExchangeError
from .inp import EMISSION_UNITS, emission_label, met_hours, output_units, surface_file

__all__ = ["AermodBmi", "find_executable"]

GRID_RECEPTORS = 0
GRID_SOURCES = 1
GRID_OZONE = 2
GRID_NOX = 3
GRID_RATE = 4             # the sources whose emissions AERMOD takes as a rate, g s-1
GRID_AREA = 5             # ... per unit area, g s-1 m-2
GRID_LENGTH = 6           # ... per unit length, g s-1 m-1

# AERMOD's output types (OUTTYP) and their quantities
OUTPUTS = {"CONC": "atmosphere_air_pollutant__mass_concentration",
           "DEPOS": "land_surface_pollutant__one-hour_time_integral_of_deposition_mass_flux",
           "DDEP": "land_surface_pollutant__one-hour_time_integral_of_dry_deposition_mass_flux",
           "WDEP": "land_surface_pollutant__one-hour_time_integral_of_wet_deposition_mass_flux"}

# source inputs: BMI name, exchange name
EMISSION = "source_pollutant__emission_rate"
EMISSION_AREA = "source_pollutant__emission_mass_flux"
EMISSION_LENGTH = "source_pollutant__mass-per-length_emission_rate"
EXIT_TEMPERATURE = "source_exit_flue-gas__temperature"
EXIT_SPEED = "source_exit_flue-gas_flow__speed"
SOURCE_INPUTS = {EMISSION: "emission_rate", EMISSION_AREA: "emission_rate", EMISSION_LENGTH: "emission_rate",
                 EXIT_TEMPERATURE: "exit_temperature", EXIT_SPEED: "exit_velocity"}
# AERMOD takes each source's emissions in one of three units by its type (inp.EMISSION_UNITS); one variable for
# each, on a grid of the sources of that kind, so every variable has one unit
EMISSION_KINDS = {"g s-1": (EMISSION, GRID_RATE), "g s-1 m-2": (EMISSION_AREA, GRID_AREA),
                  "g s-1 m-1": (EMISSION_LENGTH, GRID_LENGTH)}

# background inputs by sector: BMI name, exchange name, grid
OZONE = "atmosphere_air_ozone~background__concentration"
NOX = "atmosphere_air_nox-as-nitrogen-dioxide~background__concentration"
SECTOR_INPUTS = {OZONE: ("ozone", GRID_OZONE), NOX: ("nox", GRID_NOX)}
INPUTS = {**SOURCE_INPUTS, **{k: v[0] for k, v in SECTOR_INPUTS.items()}}
# AERMOD's labels for a background file's units
FILE_UNITS = {"PPB": "ppb", "PPM": "ppm", "UG/M3": "ug m-3"}

# receptor outputs that don't change: BMI name, exchange name, units
RECEPTOR_STATIC = {"land_surface__elevation": ("receptor_elevation", "m"),
                   "receptor__hill_height_scale": ("receptor_hill_height", "m"),
                   "receptor__above-ground_height": ("receptor_flagpole", "m")}


def find_executable(given: str | os.PathLike | None = None) -> Path:
    """The exchange-mode AERMOD executable: given, $AERMOD_EXCHANGE, build/exchange/ in a source checkout, or the
    folder ``aermod-bmi build`` writes to."""
    for cand in (given, os.environ.get("AERMOD_EXCHANGE")):
        if cand:
            return Path(cand).expanduser()
    from .build import EXE, home
    here = Path(__file__).resolve().parent
    for folder in (here.parents[1] / "build" / "exchange", home() / "exchange"):
        if (folder / f"aermod{EXE}").exists():
            return folder / f"aermod{EXE}"
    raise FileNotFoundError("no AERMOD exchange executable: run `aermod-bmi build` "
                            "(tools/build_aermod.sh --exchange in a source checkout), or set AERMOD_EXCHANGE")


@dataclasses.dataclass
class _Var:
    grid: int
    units: str
    get: str                  # exchange variable
    slot: tuple[int, int] | None = None    # (group, type) of hourly_value
    role: str = "out"         # "in" (settable, and readable) or "out"


class AermodBmi(Bmi):
    """AERMOD through BMI 2.0, one hour per step."""

    def __init__(self):
        self._x: Exchange | None = None
        self._vars: dict[str, _Var] = {}
        self._cache: dict[str, np.ndarray] = {}
        self._cache_hour = -1
        self._static: dict[str, np.ndarray] = {}
        self._subsets: dict[int, np.ndarray] = {}     # emission grid: the sources on it, as indices of grid 1
        self._end = 0

    # -- control --------------------------------------------------------

    def initialize(self, config_file: str | None = None) -> None:
        """Start AERMOD paused before its first hour.

        ``config_file`` is either an AERMOD input file (AERMOD runs in its folder and writes ``<name>.out`` there,
        and its other outputs where the input says) or a TOML file::

            input = "path/to/case.inp"
            output = "case.out"                   # optional, relative to the input's folder
            run_dir = "path/to"                   # optional: the folder a branch copies (default: the input's)
            executable = "path/to/aermod"         # optional

        ``run_dir`` must hold the input file and every file AERMOD writes; files it only reads (meteorology, hourly
        emissions) may be anywhere. Event runs (an ``EV`` pathway), ``MAXDCONT`` and ``TTRM2`` can't be stepped and
        are refused.
        """
        if config_file is None:
            raise ValueError("initialize needs an AERMOD input file or a TOML config file")
        path = Path(config_file).expanduser()
        if path.suffix.lower() == ".toml":
            cfg = tomllib.loads(path.read_text())
            base = path.parent
        else:
            cfg, base = {"input": str(path)}, Path.cwd()
        inp = (base / cfg["input"]).resolve()
        if not inp.is_file():
            raise FileNotFoundError(f"no AERMOD input file {inp}")
        exe = find_executable(cfg.get("executable") and (base / cfg["executable"]))
        sfc = surface_file(inp)
        root = (base / cfg["run_dir"]).resolve() if cfg.get("run_dir") else None
        self._x = Exchange(exe, inp, cfg.get("output"), root)
        info = self._x.info
        self._end = met_hours(sfc, info.end_date)
        units = output_units(inp, info.types)
        self._vars = {}
        for t, typ in enumerate(info.types):
            for g, grp in enumerate(info.groups):
                self._vars[f"{OUTPUTS.get(typ, typ.lower())}:{grp}"] = _Var(GRID_RECEPTORS, units[typ],
                                                                            "hourly_value", (g, t))
        for name, (get, u) in RECEPTOR_STATIC.items():
            self._vars[name] = _Var(GRID_RECEPTORS, u, get)
        kinds = [EMISSION_UNITS.get(s, "g s-1") for s in info.source_types]
        label = emission_label(inp)
        self._subsets = {}
        for unit, (name, grid) in EMISSION_KINDS.items():
            on = np.array([i for i, k in enumerate(kinds) if k == unit], dtype=int)
            if on.size:
                self._subsets[grid] = on
                # with SO EMISUNIT (or CONCUNIT, DEPOUNIT) AERMOD takes rates in the input's own units, and its
                # label is all there is to say what they are
                u = unit if not label else label + unit[len("g s-1"):]
                self._vars[name] = _Var(grid, u, "emission_rate", role="in")
        self._vars[EXIT_TEMPERATURE] = _Var(GRID_SOURCES, "K", "exit_temperature", role="in")
        self._vars[EXIT_SPEED] = _Var(GRID_SOURCES, "m s-1", "exit_velocity", role="in")
        for name, (get, grid) in SECTOR_INPUTS.items():
            labels = {u for u in self._sector_labels(grid) if u != "-"}
            if labels:
                u = FILE_UNITS.get(labels.pop(), "")
                # a units string BMI callers can parse (UDUNITS); NOx is as NO2, as AERMOD takes it (README)
                self._vars[name] = _Var(grid, u, get, role="in")
        self._static = {k: self._x.get(k) for k in ("receptor_x", "receptor_y", "source_x", "source_y")}
        for name, (get, _) in RECEPTOR_STATIC.items():
            self._static[get] = self._x.get(get)

    def update(self) -> None:
        if self._x.hours_done >= self._end:
            raise ValueError(f"the run has ended at hour {self._end}")
        self._x.run(1)
        self._at_end()

    def update_until(self, time: float) -> None:
        hours = time - self._x.hours_done
        if hours != int(hours):
            raise ValueError("AERMOD steps whole hours; update_until needs a whole number of hours")
        if hours < 0:
            raise ValueError(f"cannot go back from hour {self._x.hours_done} to {time}")
        if time > self._end:
            raise ValueError(f"{time} is past the end of the run ({self._end})")
        if hours > 0:
            self._x.run(int(hours))
            self._at_end()

    def _at_end(self) -> None:
        """AERMOD learns its hour loop is over only when it tries to read past the last hour: at the last hour,
        one more run collects its @ended. A pause there instead means the run has more hours than counted."""
        if self._x.hours_done == self._end and not self._x.ended:
            self._x.run(1)
        if self._x.ended != (self._x.hours_done >= self._end):
            raise ExchangeError(f"AERMOD {'ended' if self._x.ended else 'went on'} at hour {self._x.hours_done}; "
                                f"its surface file and STARTEND give {self._end} hours")

    def finalize(self) -> None:
        """Once the run has ended, let AERMOD write its tables and output files; before that, stop it (its tables
        are not written)."""
        if self._x is None:
            return
        x, self._x = self._x, None
        error = x.run_error
        code = x.finish() if x.ended else x.stop()
        if code != 0 or error:
            raise ExchangeError(f"AERMOD exited with code {code}" + (" after a run-time error" if error else "")
                                + f"; see {x.output_file}")

    # -- extensions -----------------------------------------------------

    @property
    def run_dir(self) -> Path:
        """The run folder: the one a branch copies (``run_dir`` in the config; by default the input file's)."""
        return self._x.root

    @property
    def input_file(self) -> Path:
        """AERMOD's input file; AERMOD runs in its folder."""
        return self._x.input_file

    def branch(self, run_dir: str | os.PathLike) -> "AermodBmi":
        """A second model that goes on from this one's current hour.

        The paused AERMOD is duplicated (fork): the new model runs in a copy of the run folder made now at
        ``run_dir`` and writes its outputs there, and both go on by themselves from the same state, averages and
        tables so far, and values already set for the next hour, included. So the hours before a choice are run
        once and every scenario goes on from them, each finishing with its own complete output. Refused if AERMOD
        writes a file outside the run folder, and on Windows, which has no fork. Not part of BMI 2.0.
        """
        other = copy.copy(self)
        other._x = self._x.branch(run_dir)
        other._cache, other._cache_hour = {}, -1
        return other

    @property
    def output_file(self) -> Path:
        """AERMOD's main output file."""
        return self._x.output_file

    @property
    def ended(self) -> bool:
        """True once AERMOD's hour loop has ended."""
        return self._x.ended

    @property
    def date(self) -> int:
        """The last hour's date and hour as AERMOD gives it (YYYYMMDDHH, hours 1-24); 0 before the first hour."""
        return self._x.date

    @property
    def calm(self) -> bool:
        """True if the last hour was calm (AERMOD computes no values for it)."""
        return bool(self._hour()[1])

    @property
    def missing(self) -> bool:
        """True if the last hour's meteorology was missing (no values computed)."""
        return bool(self._hour()[2])

    @property
    def source_names(self) -> list[str]:
        return list(self._x.info.sources)

    @property
    def source_types(self) -> list[str]:
        return list(self._x.info.source_types)

    @property
    def groups(self) -> list[str]:
        """Source group IDs."""
        return list(self._x.info.groups)

    @property
    def output_types(self) -> list[str]:
        """AERMOD's output types in this run: CONC, DEPOS, DDEP, WDEP."""
        return list(self._x.info.types)

    def get_grid_object_names(self, grid: int) -> list[str]:
        """Source IDs for the source grids; receptors have no names, so their indices as strings."""
        if grid == GRID_SOURCES:
            return self.source_names
        if grid in self._subsets:
            return [self.source_names[i] for i in self._subsets[grid]]
        if grid in (GRID_OZONE, GRID_NOX):
            return [f"SECT{i + 1}" for i in range(self.get_grid_size(grid))]
        return [str(i) for i in range(self.get_grid_size(grid))]

    def get_source_index(self, source_id: str) -> int:
        return self._x.info.sources.index(source_id)

    def _sector_labels(self, grid: int) -> list[str]:
        return self._x.info.ozone_sectors if grid == GRID_OZONE else self._x.info.nox_sectors

    def hourly_values(self) -> np.ndarray:
        """The last hour's values for every output type, group and receptor, shape (types, groups, receptors)."""
        info = self._x.info
        return self._fetch("hourly_value").reshape(len(info.types), len(info.groups), info.receptors)

    # -- internals ------------------------------------------------------

    def _var(self, name: str) -> _Var:
        try:
            return self._vars[name]
        except KeyError:
            raise KeyError(f"{name!r} isn't a variable of this run") from None

    def _fetch(self, get: str) -> np.ndarray:
        if self._cache_hour != self._x.hours_done:
            self._cache, self._cache_hour = {}, self._x.hours_done
        if get not in self._cache:
            self._cache[get] = self._x.get(get)
        return self._cache[get]

    def _hour(self) -> np.ndarray:
        return self._fetch("hour")

    def _values(self, name: str) -> np.ndarray:
        var = self._var(name)
        if var.get in self._static:
            return self._static[var.get]
        if var.slot is not None:
            g, t = var.slot
            return self.hourly_values()[t, g]
        if var.grid in self._subsets:
            return self._fetch(var.get)[self._subsets[var.grid]]
        return self._fetch(var.get)

    def _send(self, name: str, values: np.ndarray) -> None:
        """Values on the variable's grid to AERMOD, NaN for the sources (or sectors) left as they are."""
        grid = self._var(name).grid
        if grid in self._subsets:
            full = np.full(len(self._x.info.sources), np.nan)
            full[self._subsets[grid]] = values
            values = full
        self._x.set_all(INPUTS[name], values)

    # -- information ----------------------------------------------------

    def get_component_name(self) -> str:
        return "AERMOD 26135 (aermod-bmi)"

    def get_input_item_count(self) -> int:
        return len(self.get_input_var_names())

    def get_output_item_count(self) -> int:
        return len(self.get_output_var_names())

    def get_input_var_names(self) -> tuple[str, ...]:
        return tuple(n for n, v in self._vars.items() if v.role == "in")

    def get_output_var_names(self) -> tuple[str, ...]:
        return tuple(self._vars)

    # -- variables ------------------------------------------------------

    def get_var_grid(self, name: str) -> int:
        return self._var(name).grid

    def get_var_type(self, name: str) -> str:
        self._var(name)
        return "float64"

    def get_var_units(self, name: str) -> str:
        return self._var(name).units

    def get_var_itemsize(self, name: str) -> int:
        self._var(name)
        return 8

    def get_var_nbytes(self, name: str) -> int:
        return 8 * self.get_grid_size(self.get_var_grid(name))

    def get_var_location(self, name: str) -> str:
        self._var(name)
        return "node"

    # -- time -----------------------------------------------------------

    def get_current_time(self) -> float:
        return float(self._x.hours_done)

    def get_start_time(self) -> float:
        return 0.0

    def get_end_time(self) -> float:
        return float(self._end)

    def get_time_units(self) -> str:
        return "h"

    def get_time_step(self) -> float:
        return 1.0

    # -- values ---------------------------------------------------------

    def get_value(self, name: str, dest: np.ndarray) -> np.ndarray:
        dest[:] = self._values(name)
        return dest

    def get_value_ptr(self, name: str) -> np.ndarray:
        raise NotImplementedError("AERMOD's values live in the AERMOD process; use get_value")

    def get_value_at_indices(self, name: str, dest: np.ndarray, inds: np.ndarray) -> np.ndarray:
        dest[:] = self._values(name)[np.asarray(inds, dtype=int)]
        return dest

    def set_value(self, name: str, src: np.ndarray) -> None:
        """Set every source's (or sector's) value for the next hour; NaN leaves one as it is."""
        var = self._var(name)
        if var.role != "in":
            raise KeyError(f"{name!r} isn't an input; inputs are {self.get_input_var_names()}")
        src = np.asarray(src, dtype=np.float64).ravel()
        n = self.get_grid_size(var.grid)
        if src.size != n:
            raise ValueError(f"{name}: {src.size} values for {n} {self._items(var.grid)}")
        self._send(name, src)

    def set_value_at_indices(self, name: str, inds: np.ndarray, src: np.ndarray) -> None:
        """Set the sources (or sectors) at ``inds`` (0-based) for the next hour; the others stay as they are."""
        var = self._var(name)
        if var.role != "in":
            raise KeyError(f"{name!r} isn't an input; inputs are {self.get_input_var_names()}")
        inds = np.atleast_1d(np.asarray(inds, dtype=int))
        src = np.broadcast_to(np.asarray(src, dtype=np.float64), inds.shape)
        if not np.isfinite(src).all():
            raise ValueError(f"{name}: values must be finite")
        n = self.get_grid_size(var.grid)
        if inds.size and (inds.min() < 0 or inds.max() >= n):
            raise IndexError(f"{name}: indices must be 0..{n - 1}")
        full = np.full(n, np.nan)
        full[inds] = src
        self._send(name, full)

    @staticmethod
    def _items(grid: int) -> str:
        return "receptors" if grid == GRID_RECEPTORS else "sectors" if grid in (GRID_OZONE, GRID_NOX) else "sources"

    # -- grids ----------------------------------------------------------

    def get_grid_type(self, grid: int) -> str:
        self._grid(grid)
        return "vector" if grid in (GRID_OZONE, GRID_NOX) else "points"

    def get_grid_rank(self, grid: int) -> int:
        self._grid(grid)
        return 1 if grid in (GRID_OZONE, GRID_NOX) else 2

    def get_grid_size(self, grid: int) -> int:
        return self._grid(grid)

    def get_grid_node_count(self, grid: int) -> int:
        return self._grid(grid)

    def _grid(self, grid: int) -> int:
        if grid == GRID_RECEPTORS:
            return self._x.info.receptors
        if grid == GRID_SOURCES:
            return len(self._x.info.sources)
        if grid in (GRID_OZONE, GRID_NOX) and self._sector_labels(grid):
            return len(self._sector_labels(grid))
        if grid in self._subsets:
            return len(self._subsets[grid])
        raise KeyError(f"no grid {grid} in this run: 0 is the receptors, 1 the sources, 2 the ozone sectors and "
                       "3 the NOx sectors when AERMOD reads hourly background files for them, and 4, 5 and 6 the "
                       "sources whose emissions are a rate, per area and per length, when the run has them")

    def get_grid_x(self, grid: int, x: np.ndarray) -> np.ndarray:
        """x in AERMOD's coordinates, m."""
        x[:] = self._coordinate(grid, "x")
        return x

    def get_grid_y(self, grid: int, y: np.ndarray) -> np.ndarray:
        y[:] = self._coordinate(grid, "y")
        return y

    def _coordinate(self, grid: int, axis: str) -> np.ndarray:
        self._grid(grid)
        if grid in (GRID_OZONE, GRID_NOX):
            raise NotImplementedError("sectors are wind direction ranges, not points")
        if grid == GRID_RECEPTORS:
            return self._static[f"receptor_{axis}"]
        values = self._static[f"source_{axis}"]
        return values[self._subsets[grid]] if grid in self._subsets else values

    def get_grid_z(self, grid: int, z: np.ndarray) -> np.ndarray:
        raise NotImplementedError("the grids are 2-D; receptor heights are variables (land_surface__elevation, "
                                  "receptor__above-ground_height)")

    def get_grid_shape(self, grid, shape):
        raise NotImplementedError("unstructured points")

    def get_grid_spacing(self, grid, spacing):
        raise NotImplementedError("unstructured points")

    def get_grid_origin(self, grid, origin):
        raise NotImplementedError("unstructured points")

    def get_grid_edge_count(self, grid):
        raise NotImplementedError("points have no edges")

    def get_grid_face_count(self, grid):
        raise NotImplementedError("points have no faces")

    def get_grid_edge_nodes(self, grid, edge_nodes):
        raise NotImplementedError("points have no edges")

    def get_grid_face_edges(self, grid, face_edges):
        raise NotImplementedError("points have no faces")

    def get_grid_face_nodes(self, grid, face_nodes):
        raise NotImplementedError("points have no faces")

    def get_grid_nodes_per_face(self, grid, nodes_per_face):
        raise NotImplementedError("points have no faces")
