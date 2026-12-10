"""AERMOD's meteorology from a study's own hourly weather, through stock AERMET.

AERMOD reads AERMET's two hourly files, the surface file (``.sfc``) and the profile file (``.pfl``). This module
writes AERMET's inputs for its ONSITE pathway from a generic hourly weather table, the kind a coupled study's
forcing gives (AORC, ERA5 or a model grid cell: temperature, wind, humidity, pressure, precipitation, cloud cover,
shortwave radiation and, if wanted, mixing height), runs AERMET and reads what it writes. AERMET itself is EPA's,
unchanged; ``tools/build_aermet.sh`` builds it from EPA's source at a pinned checksum. Design and choices:
docs/aermet.md.

    from aermod_bmi.aermet import Site, Surface, UpperAir, write_inputs, run_aermet, read_sfc

    site = Site(latitude=42.17, longitude=-83.78, elevation=240.0, utc_offset=-5)
    surface = Surface.from_land_use({"cultivated": 0.6, "deciduous_forest": 0.25, "urban": 0.15})
    inputs = write_inputs(weather, site, surface, "met", upper_air=UpperAir("igra.txt", "IGRA", ...))
    result = run_aermet(inputs)          # result.sfc, result.pfl: what AERMOD's ME SURFFILE and PROFFILE read
    sfc = read_sfc(result.sfc)

The weather table is anything indexed by column name (a dict of arrays, a pandas DataFrame): ``time`` (UTC, the end
of each hour by default) and the columns in ``COLUMNS``, in SI units.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from dataclasses import dataclass, field
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

EXE = ".exe" if sys.platform == "win32" else ""

# the weather table's columns: name -> (units, what AERMET gets)
COLUMNS = {
    "time": ("UTC; the end of the hour unless hour_ending=False", "OSYR OSMO OSDY OSHR, in LST"),
    "air_temperature": ("K", "TT at the temperature height"),
    "wind_speed": ("m s-1", "WS at the wind height"),
    "wind_direction": ("degrees, from which the wind blows", "WD at the wind height"),
    "eastward_wind": ("m s-1", "with northward_wind, instead of wind_speed and wind_direction"),
    "northward_wind": ("m s-1", ""),
    "relative_humidity": ("%", "RH at the temperature height"),
    "specific_humidity": ("kg kg-1", "RH, with air_temperature and surface_air_pressure"),
    "surface_air_pressure": ("Pa", "PRES (station pressure)"),
    "precipitation": ("mm over the hour", "PRCP"),
    "cloud_cover": ("fraction, 0 to 1", "TSKC (tenths)"),
    "downward_shortwave": ("W m-2", "INSO (insolation)"),
    "mixing_height": ("m", "MHGT"),
}

# AERMET's missing value indicators for what the writer writes (AERMET user guide, Tables B-3 and B-4)
MISSING = {"TT": 99, "WS": 99, "WD": 999, "RH": 999, "PRES": 99999, "PRCP": -9, "TSKC": 99, "INSO": 9999,
           "MHGT": 9999}

# Surface characteristics by land use and season, from the AERMET user guide (EPA, AERMET 26135), Tables 3-1 to 3-5
# (after Paine, 1987). Seasons in AERMET's order: winter, spring, summer, autumn.
_SEASONS = ("winter", "spring", "summer", "autumn")
LAND_USE_ALBEDO = {
    "water": (0.20, 0.12, 0.10, 0.14),
    "deciduous_forest": (0.50, 0.12, 0.12, 0.12),
    "coniferous_forest": (0.35, 0.12, 0.12, 0.12),
    "swamp": (0.30, 0.12, 0.14, 0.16),
    "cultivated": (0.60, 0.14, 0.20, 0.18),
    "grassland": (0.60, 0.18, 0.18, 0.20),
    "urban": (0.35, 0.14, 0.16, 0.18),
    "desert_shrubland": (0.45, 0.30, 0.28, 0.28),
}
LAND_USE_BOWEN = {
    "dry": {
        "water": (2.0, 0.1, 0.1, 0.1),
        "deciduous_forest": (2.0, 1.5, 0.6, 2.0),
        "coniferous_forest": (2.0, 1.5, 0.6, 1.5),
        "swamp": (2.0, 0.2, 0.2, 0.2),
        "cultivated": (2.0, 1.0, 1.5, 2.0),
        "grassland": (2.0, 1.0, 2.0, 2.0),
        "urban": (2.0, 2.0, 4.0, 4.0),
        "desert_shrubland": (10.0, 5.0, 6.0, 10.0),
    },
    "average": {
        "water": (1.5, 0.1, 0.1, 0.1),
        "deciduous_forest": (1.5, 0.7, 0.3, 1.0),
        "coniferous_forest": (1.5, 0.7, 0.3, 0.8),
        "swamp": (1.5, 0.1, 0.1, 0.1),
        "cultivated": (1.5, 0.3, 0.5, 0.7),
        "grassland": (1.5, 0.4, 0.8, 1.0),
        "urban": (1.5, 1.0, 2.0, 2.0),
        "desert_shrubland": (6.0, 3.0, 4.0, 6.0),
    },
    "wet": {
        "water": (0.3, 0.1, 0.1, 0.1),
        "deciduous_forest": (0.5, 0.3, 0.2, 0.4),
        "coniferous_forest": (0.3, 0.3, 0.2, 0.3),
        "swamp": (0.5, 0.1, 0.1, 0.1),
        "cultivated": (0.5, 0.2, 0.3, 0.4),
        "grassland": (0.5, 0.3, 0.4, 0.5),
        "urban": (0.5, 0.5, 1.0, 1.0),
        "desert_shrubland": (2.0, 1.0, 1.5, 2.0),
    },
}
LAND_USE_ROUGHNESS = {
    "water": (0.0001, 0.0001, 0.0001, 0.0001),
    "deciduous_forest": (0.50, 1.00, 1.30, 0.80),
    "coniferous_forest": (1.30, 1.30, 1.30, 1.30),
    "swamp": (0.05, 0.20, 0.20, 0.20),
    "cultivated": (0.01, 0.03, 0.20, 0.05),
    "grassland": (0.001, 0.05, 0.10, 0.01),
    "urban": (1.00, 1.00, 1.00, 1.00),
    "desert_shrubland": (0.15, 0.30, 0.30, 0.30),
}


@dataclass
class Site:
    """Where the weather is: the grid cell or point whose record feeds AERMET.

    ``utc_offset`` is local standard time minus UTC in hours (-5 for Eastern). The wind and temperature heights are
    those the record's values stand for (10 m and 2 m for AORC and ERA5). ``threshold`` is AERMET's ONSITE
    THRESHOLD, the lowest wind speed counted as not calm (m/s); 0 follows EPA's guidance for prognostic data, where
    there is no anemometer.
    """

    latitude: float
    longitude: float
    elevation: float
    utc_offset: int
    id: str = "99999"
    wind_height: float = 10.0
    temperature_height: float = 2.0
    threshold: float = 0.0


@dataclass
class Surface:
    """Surface characteristics for AERMET's METPREP: albedo, daytime Bowen ratio and roughness length (m).

    ``values`` has shape (periods, sectors, 3): one period for ANNUAL, 4 for SEASONAL (winter, spring, summer,
    autumn), 12 for MONTHLY. ``sectors`` are (start, end) wind directions, clockwise, covering the circle. Or
    ``aersurface``: the path of an AERSURFACE output file, read by AERMET's AERSURF keyword instead.
    """

    frequency: str = "ANNUAL"
    sectors: Sequence[tuple[float, float]] = ((0.0, 360.0),)
    values: np.ndarray | None = None
    aersurface: str | os.PathLike | None = None

    @classmethod
    def annual(cls, albedo: float, bowen: float, roughness: float) -> "Surface":
        return cls("ANNUAL", ((0.0, 360.0),), np.array([[[albedo, bowen, roughness]]], float))

    @classmethod
    def from_aersurface(cls, path) -> "Surface":
        return cls(aersurface=path)

    @classmethod
    def from_land_use(cls, fractions: Mapping[str, float] | Sequence[Mapping[str, float]], moisture: str = "average",
                      sectors: Sequence[tuple[float, float]] | None = None) -> "Surface":
        """Seasonal values from land use fractions, with the AERMET user guide's tables by land use and season
        (``LAND_USE_*``; keys as there, e.g. ``cultivated``, ``deciduous_forest``, ``urban``). Fractions are
        normalized. Mixed as AERSURFACE mixes land cover: albedo by arithmetic mean, Bowen ratio and roughness by
        geometric mean, each weighted by fraction. One mapping per sector when ``sectors`` is given.

        AERSURFACE (EPA) on NLCD is the standard way to get these for a site; this is a planning-level stand-in.
        """
        if moisture not in LAND_USE_BOWEN:
            raise ValueError(f"moisture is one of {sorted(LAND_USE_BOWEN)}, not {moisture!r}")
        per_sector = [fractions] if isinstance(fractions, Mapping) else list(fractions)
        sectors = tuple(sectors) if sectors is not None else ((0.0, 360.0),)
        if len(per_sector) != len(sectors):
            raise ValueError(f"{len(per_sector)} sets of fractions for {len(sectors)} sectors")
        values = np.empty((4, len(sectors), 3))
        for k, fr in enumerate(per_sector):
            unknown = set(fr) - set(LAND_USE_ALBEDO)
            if unknown:
                raise ValueError(f"unknown land use {sorted(unknown)}; known: {sorted(LAND_USE_ALBEDO)}")
            names = [n for n, f in fr.items() if f > 0]
            w = np.array([fr[n] for n in names], float)
            if w.sum() <= 0:
                raise ValueError("land use fractions sum to zero")
            w /= w.sum()
            for s in range(4):
                alb = np.array([LAND_USE_ALBEDO[n][s] for n in names])
                bow = np.array([LAND_USE_BOWEN[moisture][n][s] for n in names])
                z0 = np.array([LAND_USE_ROUGHNESS[n][s] for n in names])
                values[s, k] = (w @ alb, math.exp(w @ np.log(bow)), math.exp(w @ np.log(z0)))
        return cls("SEASONAL", sectors, values)

    def lines(self) -> list[str]:
        if self.aersurface is not None:
            return [f"   AERSURF    {_path(self.aersurface)}"]
        freq = self.frequency.upper()
        n = {"ANNUAL": 1, "SEASONAL": 4, "MONTHLY": 12}.get(freq)
        if n is None:
            raise ValueError(f"frequency is ANNUAL, SEASONAL or MONTHLY, not {self.frequency!r}")
        v = np.asarray(self.values, float)
        if v.shape != (n, len(self.sectors), 3):
            raise ValueError(f"values have shape {v.shape}, not {(n, len(self.sectors), 3)}")
        out = [f"   FREQ_SECT  {freq} {len(self.sectors)}"]
        for k, (a, b) in enumerate(self.sectors, 1):
            out.append(f"   SECTOR     {k} {a:g} {b:g}")
        for p in range(n):
            for k in range(len(self.sectors)):
                alb, bow, z0 = v[p, k]
                out.append(f"   SITE_CHAR  {p + 1} {k + 1} {alb:.4f} {bow:.4f} {z0:.5f}")
        return out


@dataclass
class UpperAir:
    """A radiosonde record for AERMET's UPPERAIR pathway: ``fmt`` is IGRA (NCEI's IGRA 2 station file), 6201FB,
    FSL or EXTRACT, as AERMET's UPPERAIR DATA keyword takes it; times in the file are UTC. ``elevation`` is the
    station's, in m (AERMET's UPPERAIR LOCATION needs it).

    For IGRA, ``id`` may be IGRA 2's own 11-character ID (``USM00072632``): AERMET keeps 8 characters of the ID it
    is given and compares them, as text, with the 8 after IGRA's country and network letters (``00072632``), so
    the writer passes those (``location_id``)."""

    path: str | os.PathLike
    fmt: str
    id: str
    latitude: float
    longitude: float
    elevation: float

    @property
    def location_id(self) -> str:
        """The ID written on AERMET's UPPERAIR LOCATION."""
        if self.fmt.upper() == "IGRA" and len(self.id) == 11 and self.id[:3].isalpha() and self.id[3:].isdigit():
            return self.id[3:]
        return self.id


@dataclass
class Options:
    """AERMET choices beyond the data (docs/aermet.md has the reasons).

    ``adjust_ustar``: METHOD STABLEBL ADJ_U*, the low-wind u* adjustment EPA made a regulatory default option for
    NWS data in 2017. ``extra_metprep``: more METPREP lines, as written (e.g. ``METHOD WIND_DIR NORAND``).
    """

    adjust_ustar: bool = True
    extra_metprep: Sequence[str] = ()
    extra_onsite: Sequence[str] = ()


@dataclass
class AermetInputs:
    folder: Path
    control: Path
    data: Path
    sfc: Path
    pfl: Path
    first: str  # first LST date written, YYYY/MM/DD
    last: str


@dataclass
class AermetResult:
    inputs: AermetInputs
    sfc: Path
    pfl: Path
    report: Path
    messages: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _path(p) -> str:
    s = str(Path(p))
    if " " in s:
        raise ValueError(f"AERMET reads file names up to the first space: {s!r} has one")
    return s


def _col(weather, name):
    try:
        v = weather[name]
    except (KeyError, IndexError):
        return None
    return np.asarray(v, float)


def _times(weather, hour_ending: bool) -> np.ndarray:
    try:
        t = weather["time"]
    except (KeyError, IndexError):
        t = getattr(weather, "index", None)
        if t is None:
            raise KeyError("the weather table has no time column") from None
    t = np.asarray(t)
    if np.issubdtype(t.dtype, np.datetime64):
        t = t.astype("datetime64[s]")
    else:
        t = np.array([np.datetime64(x, "s") for x in t])
    if not hour_ending:
        t = t + np.timedelta64(1, "h")
    return t


def saturation_vapor_pressure(t_kelvin):
    """hPa over water, Bolton (1980): 6.112 exp(17.67 T / (T + 243.5)), T in degrees C."""
    tc = np.asarray(t_kelvin, float) - 273.15
    return 6.112 * np.exp(17.67 * tc / (tc + 243.5))


def relative_humidity_from_specific(q, pressure_pa, t_kelvin):
    """Relative humidity (%) from specific humidity (kg/kg), pressure (Pa) and temperature (K): vapor pressure
    e = q p / (0.622 + 0.378 q), over Bolton's saturation vapor pressure; capped at 100."""
    q = np.asarray(q, float)
    e = q * np.asarray(pressure_pa, float) / 100.0 / (0.622 + 0.378 * q)
    return np.minimum(100.0 * e / saturation_vapor_pressure(t_kelvin), 100.0)


def cloud_cover_from_longwave(longwave, t_kelvin, relative_humidity):
    """Cloud fraction (0-1) from downward longwave (W/m2), screen temperature (K) and relative humidity (%), for a
    record with no cloud cover (AORC): Crawford and Duchon's (1999) cloudy-sky longwave,
    L = [c + (1 - c) e_clr] sigma T^4, solved for c, with Brutsaert's (1975) clear-sky emissivity
    e_clr = 1.24 (e / T)^(1/7), e in hPa. An estimate: check it against a nearby station's sky cover before use."""
    t = np.asarray(t_kelvin, float)
    e = np.asarray(relative_humidity, float) / 100.0 * saturation_vapor_pressure(t)
    eps_clr = 1.24 * (e / t) ** (1.0 / 7.0)
    eps = np.asarray(longwave, float) / (5.670374419e-8 * t**4)
    return np.clip((eps - eps_clr) / (1.0 - eps_clr), 0.0, 1.0)


def _lat(x):
    return f"{abs(x):.3f}{'N' if x >= 0 else 'S'}"


def _lon(x):
    return f"{abs(x):.3f}{'E' if x >= 0 else 'W'}"


def write_inputs(weather, site: Site, surface: Surface, folder, *, upper_air: UpperAir | None = None,
                 hour_ending: bool = True, options: Options | None = None, name: str = "aermet") -> AermetInputs:
    """Write AERMET's control file and ONSITE data file in ``folder`` from an hourly weather table.

    Hours are converted to local standard time (``site.utc_offset``) and written hour-ending, 1 to 24, as AERMET
    counts them. A NaN is written as AERMET's missing value. Needs a sounding (``upper_air``), a ``mixing_height``
    column, or both: with both, AERMET takes the mixing heights given and the sounding's lapse rate above them.
    """
    options = options or Options()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    t = _times(weather, hour_ending)
    n = len(t)

    temp = _col(weather, "air_temperature")
    if temp is None:
        raise KeyError("the weather table needs air_temperature (K)")
    ws, wd = _col(weather, "wind_speed"), _col(weather, "wind_direction")
    if ws is None or wd is None:
        u, v = _col(weather, "eastward_wind"), _col(weather, "northward_wind")
        if u is None or v is None:
            raise KeyError("the weather table needs wind_speed and wind_direction, or eastward_wind and northward_wind")
        ws = np.hypot(u, v)
        wd = np.mod(270.0 - np.degrees(np.arctan2(v, u)), 360.0)
    pres = _col(weather, "surface_air_pressure")
    rh = _col(weather, "relative_humidity")
    if rh is None and _col(weather, "specific_humidity") is not None:
        if pres is None:
            raise KeyError("specific_humidity needs surface_air_pressure to give relative humidity")
        rh = relative_humidity_from_specific(_col(weather, "specific_humidity"), pres, temp)
    prcp = _col(weather, "precipitation")
    cloud = _col(weather, "cloud_cover")
    inso = _col(weather, "downward_shortwave")
    mhgt = _col(weather, "mixing_height")
    if upper_air is None and mhgt is None:
        raise ValueError("AERMET needs a morning sounding (upper_air) or a mixing_height column for convective hours")
    if cloud is None:
        # AERMET's ONSITE stable-hour calculations need cloud cover; without it, every stable hour is missing
        raise KeyError("the weather table needs cloud_cover (0-1); cloud_cover_from_longwave estimates it for AORC")

    # local standard time, hour-ending; AERMET's hour 24 is LST hour 0 of the next day
    lst = t + np.timedelta64(int(site.utc_offset), "h")
    if np.any((lst - lst.astype("datetime64[h]")) != np.timedelta64(0, "s")):
        raise ValueError("weather times must be on the hour")
    stamp = (lst - np.timedelta64(1, "h")).astype("datetime64[h]")  # the hour's start
    day = stamp.astype("datetime64[D]")
    hour = (stamp - day).astype(int) + 1
    if np.any(np.diff(stamp.astype(np.int64)) <= 0):
        raise ValueError("weather times must increase")

    two = abs(site.wind_height - site.temperature_height) > 1e-6
    tl, wl = ("01", "02") if two else ("01", "01")
    names = ["OSYR", "OSMO", "OSDY", "OSHR", f"TT{tl}"]
    cols = [temp - 273.15]
    fmts = ["{:.2f}"]
    miss = [MISSING["TT"]]
    if rh is not None:
        names.append(f"RH{tl}"), cols.append(rh), fmts.append("{:.1f}"), miss.append(MISSING["RH"])
    # north is 360 and a calm is speed 0 direction 0, as in NWS records
    wd_out = np.where(ws == 0, 0.0, np.where(np.round(wd, 1) == 0.0, 360.0, wd))
    names += [f"WS{wl}", f"WD{wl}"]
    cols += [ws, wd_out]
    fmts += ["{:.2f}", "{:.1f}"]
    miss += [MISSING["WS"], MISSING["WD"]]
    for key, arr, scale, fmt in (("PRES", pres, 0.1, "{:.0f}"),       # Pa -> mb*10
                                 ("PRCP", prcp, 100.0, "{:.0f}"),     # mm -> mm*100
                                 ("TSKC", cloud, 10.0, "{:.0f}"),     # fraction -> tenths
                                 ("INSO", inso, 1.0, "{:.1f}"),
                                 ("MHGT", mhgt, 1.0, "{:.1f}")):
        if arr is not None:
            names.append(key)
            cols.append(arr * scale)
            fmts.append(fmt)
            miss.append(MISSING[key])

    data = folder / f"{name}_onsite.dat"
    with open(data, "w") as f:
        ymd = [str(d).split("-") for d in day]
        for i in range(n):
            y, m, d = ymd[i]
            parts = [y, str(int(m)), str(int(d)), str(hour[i])]
            for c, fmt, ms in zip(cols, fmts, miss):
                x = c[i]
                parts.append(str(ms) if not np.isfinite(x) else fmt.format(x))
            f.write(" ".join(parts) + "\n")

    first = str(day[0]).replace("-", "/")
    last = str(day[-1]).replace("-", "/")
    sfc, pfl = folder / f"{name}.sfc", folder / f"{name}.pfl"
    lines = ["JOB",
             f"   REPORT     {name}.rpt",
             f"   MESSAGES   {name}.msg"]
    if upper_air is not None:
        lines += ["UPPERAIR",
                  f"   DATA       {_path(upper_air.path)} {upper_air.fmt}",
                  f"   XDATES     {first} TO {last}",
                  (f"   LOCATION   {upper_air.location_id} {_lat(upper_air.latitude)} {_lon(upper_air.longitude)} "
                   f"{-int(site.utc_offset)} {upper_air.elevation:g}")]
    heights = [site.temperature_height, site.wind_height] if two else [site.wind_height]
    lines += ["ONSITE",
              f"   DATA       {data.name}",
              f"   XDATES     {first} TO {last}",
              f"   LOCATION   {site.id} {_lat(site.latitude)} {_lon(site.longitude)} 0 {site.elevation:g}",
              f"   THRESHOLD  {site.threshold:g}",
              f"   OSHEIGHTS  {' '.join(f'{h:g}' for h in heights)}",
              f"   READ       1 {' '.join(names)}",
              "   FORMAT     1 FREE"]
    lines += [f"   {x}" for x in options.extra_onsite]
    lines += ["METPREP",
              f"   XDATES     {first} TO {last}"]
    if upper_air is None:
        # mixing heights alone: METPREP LOCATION gives the GMT to LST conversion (AERMET guide 3.7.4)
        lines.append(f"   LOCATION   {site.id} {_lat(site.latitude)} {_lon(site.longitude)} {-int(site.utc_offset)}")
    if options.adjust_ustar:
        lines.append("   METHOD     STABLEBL ADJ_U*")
    lines += [f"   {x}" for x in options.extra_metprep]
    lines += [f"   OUTPUT     {sfc.name}",
              f"   PROFILE    {pfl.name}"]
    lines += surface.lines()
    control = folder / f"{name}.inp"
    control.write_text("\n".join(lines) + "\n")
    return AermetInputs(folder, control, data, sfc, pfl, first, last)


def find_aermet() -> Path:
    """AERMET: $AERMET, build/aermet/ in a source checkout, or ``aermod-bmi build --aermet``'s folder."""
    if os.environ.get("AERMET"):
        return Path(os.environ["AERMET"])
    repo = Path(__file__).resolve().parents[2] / "build" / "aermet" / f"aermet{EXE}"
    if repo.exists():
        return repo
    from .build import home
    built = home() / "aermet" / f"aermet{EXE}"
    if built.exists():
        return built
    raise FileNotFoundError("AERMET not found: run `aermod-bmi build --aermet`, or set AERMET to its path")


def run_aermet(inputs: AermetInputs | str | os.PathLike, exe: str | os.PathLike | None = None,
               check: bool = True) -> AermetResult:
    """Run AERMET on a control file written by ``write_inputs`` (or any control file, run in its folder).

    With ``check``, an AERMET error message (an ``E`` code in the messages file) or a missing output raises
    RuntimeError naming the messages file.
    """
    if not isinstance(inputs, AermetInputs):
        control = Path(inputs).resolve()
        text = control.read_text()
        out = {k: None for k in ("OUTPUT", "PROFILE", "MESSAGES", "REPORT")}
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].upper() in out:
                out[parts[0].upper()] = control.parent / parts[1]
        inputs = AermetInputs(control.parent, control, Path(), out["OUTPUT"], out["PROFILE"], "", "")
        msg = out["MESSAGES"]
        rpt = out["REPORT"]
    else:
        msg = inputs.folder / f"{inputs.control.stem}.msg"
        rpt = inputs.folder / f"{inputs.control.stem}.rpt"
    exe = Path(exe) if exe else find_aermet()
    for p in (inputs.sfc, inputs.pfl, msg, rpt):
        if p is not None and p.exists():
            p.unlink()
    proc = subprocess.run([str(exe), inputs.control.name], cwd=inputs.folder, capture_output=True, text=True)
    errors, warnings = [], []
    if msg is not None and msg.exists():
        for line in msg.read_text(errors="replace").replace("\x00", "").splitlines():
            # "PATHWAY  E70  MODULE  TEXT": the first word that is a letter and two digits is the message's code
            tag = next((c for c in line.split()[:2] if len(c) == 3 and c[0] in "EIWQ" and c[1:].isdigit()), "")
            if tag.startswith("E"):
                errors.append(" ".join(line.split()))
            elif tag.startswith("W"):
                warnings.append(" ".join(line.split()))
    result = AermetResult(inputs, inputs.sfc, inputs.pfl, rpt, msg, errors, warnings)
    if check:
        missing = [p for p in (inputs.sfc, inputs.pfl) if p is None or not p.exists() or p.stat().st_size == 0]
        if proc.returncode != 0 or errors or missing:
            first = "; ".join(errors[:3]) or proc.stderr.strip()[-500:] or f"exit {proc.returncode}"
            raise RuntimeError(f"AERMET failed ({first}); messages: {msg}")
    return result


SFC_COLUMNS = ("year", "month", "day", "julian_day", "hour", "sensible_heat_flux", "friction_velocity",
               "convective_velocity", "lapse_rate_above_cbl", "convective_mixing_height", "mechanical_mixing_height",
               "monin_obukhov_length", "roughness_length", "bowen_ratio", "albedo", "wind_speed", "wind_direction",
               "wind_height", "air_temperature", "temperature_height", "precipitation_code", "precipitation",
               "relative_humidity", "station_pressure", "cloud_cover")


def read_sfc(path) -> dict:
    """AERMET's surface file as arrays, one per column (``SFC_COLUMNS``, AERMOD's names and AERMET's units and
    missing codes), plus ``header`` and ``codes`` (the wind adjustment and source code, and the substitution code)."""
    lines = Path(path).read_text().splitlines()
    rows, codes = [], []
    for line in lines[1:]:
        parts = line.split()
        if not parts:
            continue
        rows.append([float(x) for x in parts[:25]])
        codes.append(" ".join(parts[25:]))
    arr = np.array(rows, float).reshape(-1, 25)
    out = {name: arr[:, i] for i, name in enumerate(SFC_COLUMNS)}
    out["header"] = lines[0]
    out["codes"] = codes
    return out


def read_pfl(path) -> dict:
    """AERMET's profile file as arrays: year, month, day, hour, height (m), top (1 on an hour's last level),
    wind_direction, wind_speed, air_temperature (C), sigma_theta (deg), sigma_w (m/s)."""
    rows = [[float(x) for x in line.split()] for line in Path(path).read_text().splitlines() if line.strip()]
    arr = np.array(rows, float).reshape(-1, 11)
    names = ("year", "month", "day", "hour", "height", "top", "wind_direction", "wind_speed", "air_temperature",
             "sigma_theta", "sigma_w")
    return {name: arr[:, i] for i, name in enumerate(names)}
