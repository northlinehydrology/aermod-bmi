"""The protocol between Python and an AERMOD process in exchange mode (docs/exchange.md).

AERMOD is started as ``aermod <input> <output> --exchange`` in its input file's folder. It pauses at the top of every
hour and answers commands on standard input. Every reply line starts with ``@``; AERMOD's console messages go to
``exchange.log`` in that folder (a line that doesn't start with ``@`` is appended there too).

Arrays cross as raw 8-byte little-endian reals right after the line that gives their length: AERMOD sends
``@bin n`` and the values; for an array going to AERMOD, the command gives the count, AERMOD answers ``@send`` (or
refuses with ``@error``, and then nothing is sent) and the bytes follow. A value crosses exactly as AERMOD holds it.

This module knows nothing about BMI; ``aermod_bmi.bmi`` builds on it.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
from pathlib import Path

import numpy as np

PROTOCOL = 1
NO_END = 2147123124            # AERMOD's IEDATE when STARTEND isn't given


class ExchangeError(RuntimeError):
    """AERMOD refused a command or stopped unexpectedly."""


@dataclasses.dataclass
class Info:
    protocol: int
    sources: list[str]          # source IDs, in AERMOD's order
    source_types: list[str]     # POINT, VOLUME, AREA, ...
    receptors: int
    groups: list[str]           # source group IDs
    types: list[str]            # output types: CONC, DEPOS, DDEP, WDEP
    start_date: int             # STARTEND start, YYYYMMDDHH (0 when not given)
    end_date: int               # STARTEND end, YYYYMMDDHH (NO_END when not given)


class Exchange:
    """One AERMOD process in exchange mode.

    ``hours_done`` counts completed hours (meteorology records). Between commands AERMOD is paused before hour
    ``hours_done + 1``, or has ended once ``ended`` is true. ``date`` is the last hour's YYYYMMDDHH (0 before the
    first).
    """

    def __init__(self, executable: str | os.PathLike, input_file: str | os.PathLike,
                 output_file: str | os.PathLike | None = None):
        inp = Path(input_file).resolve()
        self.run_dir = inp.parent
        self.input_file = inp
        # passed to AERMOD as given: AERMOD writes the name into its output file
        self._out_arg = str(output_file) if output_file else inp.with_suffix(".out").name
        self.output_file = (self.run_dir / self._out_arg).resolve()
        self.executable = Path(executable).resolve()
        self.hours_done = 0
        self.date = 0
        self.ended = False
        self.run_error = False
        self._log = self.run_dir / "exchange.log"
        self._err = open(self.run_dir / "exchange.err", "wb")
        self.proc = subprocess.Popen(
            [str(self.executable), inp.name, self._out_arg, "--exchange"], cwd=self.run_dir,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err)
        self._in, self._out = self.proc.stdin, self.proc.stdout
        word, *rest = self._line().split()
        if word != "@start":
            raise ExchangeError(f"expected @start, got: {word} {' '.join(rest)}")
        if int(rest[0]) != PROTOCOL:
            self.stop()
            raise ExchangeError(f"AERMOD speaks exchange protocol {rest[0]}, this wrapper {PROTOCOL}")
        self._paused()
        self.info = self._read_info()

    # -- low level ------------------------------------------------------

    def _send(self, line: str) -> None:
        self._write((line + "\n").encode())

    def _write(self, data: bytes) -> None:
        try:
            self._in.write(data)
            self._in.flush()
        except (BrokenPipeError, OSError):
            raise ExchangeError(self._died("AERMOD closed its input")) from None

    def _line(self) -> str:
        while True:
            raw = self._out.readline()
            if not raw:
                raise ExchangeError(self._died("AERMOD stopped"))
            line = raw.decode(errors="replace").rstrip("\r\n")
            if line.startswith("@"):
                if line.startswith("@error"):
                    raise ExchangeError(line[len("@error"):].strip())
                return line
            with open(self._log, "a") as f:
                f.write(line + "\n")

    def _expect(self, tag: str) -> list[str]:
        line = self._line()
        word, *rest = line.split()
        if word != tag:
            raise ExchangeError(f"expected {tag}, got: {line}")
        return rest

    def _array(self) -> np.ndarray:
        n = int(self._expect("@bin")[0])
        data = b""
        while len(data) < 8 * n:
            chunk = self._out.read(8 * n - len(data))
            if not chunk:
                raise ExchangeError(self._died(f"AERMOD stopped partway through {n} values"))
            data += chunk
        return np.frombuffer(data, dtype="<f8").astype(np.float64)

    def _died(self, what: str) -> str:
        try:
            code = self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = "still running"
        msg = f"{what} (exit code {code})"
        err = self.run_dir / "exchange.err"
        if err.exists() and err.stat().st_size:
            msg += ":\n" + err.read_text(errors="replace")[-2000:]
        if self._log.exists():
            msg += "\nlast lines of exchange.log:\n" + "".join(
                self._log.read_text(errors="replace").splitlines(True)[-15:])
        msg += f"\nAERMOD's messages are in {self.output_file} and its error file"
        return msg

    def _paused(self) -> None:
        word, *rest = self._line().split()
        if word == "@paused":
            self.hours_done, self.date = int(rest[0]), int(rest[1])
        elif word == "@ended":
            self.hours_done, self.date = int(rest[0]), int(rest[1])
            self.ended = True
            self.run_error = rest[2:3] == ["error"]
        else:
            raise ExchangeError(f"expected @paused or @ended, got: {word} {' '.join(rest)}")

    def _names(self, kind: str) -> list[str]:
        self._send(f"names {kind}")
        rest = self._expect("@names")
        return rest[1:1 + int(rest[0])]

    def _read_info(self) -> Info:
        self._send("info")
        p, nsrc, nrec, ngrp, ntyp, isdate, iedate = map(int, self._expect("@info"))
        info = Info(protocol=p, sources=self._names("sources"), source_types=self._names("source_types"),
                    receptors=nrec, groups=self._names("groups"), types=self._names("types"),
                    start_date=isdate, end_date=iedate)
        if (len(info.sources), len(info.groups), len(info.types)) != (nsrc, ngrp, ntyp):
            raise ExchangeError(f"names don't match the sizes in @info: {info}")
        return info

    # -- commands -------------------------------------------------------

    def run(self, hours: int = 1) -> None:
        """Run ``hours`` hours, then pause again (or end)."""
        if self.ended:
            raise ExchangeError("the hour loop has ended")
        self._send(f"run {int(hours)}")
        self._paused()

    def get(self, name: str) -> np.ndarray:
        """A variable's values (docs/exchange.md, Variables)."""
        self._send(f"get {name}")
        return self._array()

    def set(self, name: str, source: int, value: float) -> None:
        """Set one source's value (0-based) for the next hour only."""
        v = float(value)
        if not np.isfinite(v):
            raise ExchangeError(f"{name}: a value must be a finite number, not {v}")
        self._send(f"set {name} {int(source) + 1} {v!r}")
        self._expect("@ok")

    def set_all(self, name: str, values) -> None:
        """One value per source for the next hour; NaN leaves a source as it is (AERMOD's own, or a value already
        set while paused). All or nothing: if AERMOD refuses any value, it keeps none."""
        v = np.ascontiguousarray(values, dtype="<f8").ravel()
        self._send(f"setv {name} {len(v)}")
        self._expect("@send")
        self._write(v.tobytes())
        self._expect("@ok")

    def echo(self, values) -> np.ndarray:
        """``values`` sent to AERMOD and back: a check of the channel."""
        v = np.ascontiguousarray(values, dtype="<f8").ravel()
        self._send(f"echo {len(v)}")
        self._expect("@send")
        self._write(v.tobytes())
        return self._array()

    def ping(self) -> None:
        self._send("ping")
        self._expect("@ok")

    def finish(self, timeout: float | None = None) -> int:
        """Run to the end without pausing; AERMOD writes its tables and files and exits."""
        if self.proc.poll() is not None:
            return self._close(self.proc.returncode)
        self._send("finish")
        return self._wait(timeout)

    def stop(self, timeout: float | None = 60) -> int:
        """Stop AERMOD where it is, without its tables."""
        if self.proc.poll() is not None:
            return self._close(self.proc.returncode)
        self._send("stop")
        self._expect("@bye")
        return self._wait(timeout)

    def _wait(self, timeout):
        while self._out.readline():      # anything left, so AERMOD never blocks on a full pipe
            pass
        return self._close(self.proc.wait(timeout=timeout))

    def _close(self, code: int) -> int:
        for f in (self._in, self._out, self._err):
            try:
                f.close()
            except OSError:
                pass
        return code

    def __del__(self):
        try:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=10)
        except Exception:
            pass
