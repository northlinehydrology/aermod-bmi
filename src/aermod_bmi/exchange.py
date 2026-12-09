"""The protocol between Python and an AERMOD process in exchange mode (docs/exchange.md).

AERMOD is started as ``aermod <input> <output> --exchange`` in its input file's folder. It pauses at the top of every
hour and answers commands on standard input. Every reply line starts with ``@``; AERMOD's console messages go to
``exchange.log`` in that folder (a line that doesn't start with ``@`` is appended there too).

Arrays cross as raw 8-byte little-endian reals right after the line that gives their length: AERMOD sends
``@bin n`` and the values; for an array going to AERMOD, the command gives the count, AERMOD answers ``@send`` (or
refuses with ``@error``, and then nothing is sent) and the bytes follow. A value crosses exactly as AERMOD holds it.

A paused AERMOD can be branched (``Exchange.branch``): the process is duplicated with fork, and the copy goes on in
a copy of the run folder, writing its own outputs. Not on Windows, which has no fork.

This module knows nothing about BMI; ``aermod_bmi.bmi`` builds on it.
"""

from __future__ import annotations

import copy
import dataclasses
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

PROTOCOL = 2
NO_END = 2147123124            # AERMOD's IEDATE when STARTEND isn't given


def _wait_gone(pid: int, timeout: float | None) -> None:
    """Wait until process pid has exited. A branch isn't this process's child (its parent AERMOD ignores SIGCHLD,
    so it is never left a zombie, but one shown as a zombie on Linux counts as gone)."""
    end = None if timeout is None else time.monotonic() + timeout
    stat = Path(f"/proc/{pid}/stat")
    while True:
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, PermissionError):
            return
        try:
            if stat.read_text().rsplit(") ", 1)[1].startswith("Z"):
                return
        except (OSError, IndexError):
            pass
        if end is not None and time.monotonic() > end:
            raise TimeoutError(f"AERMOD branch {pid} still running after {timeout} s")
        time.sleep(0.005)


def _q(p) -> str:
    """A path as a quoted field of a command line (AERMOD reads them list-directed)."""
    s = str(p)
    if '"' in s:
        raise ValueError(f"a path with a double quote can't be sent to AERMOD: {s}")
    return f'"{s}"'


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
    ozone_sectors: list[str] = dataclasses.field(default_factory=list)   # per sector, the hourly ozone file's
    #                             units (PPB, PPM, UG/M3), or "-" for none; empty when AERMOD reads no hourly ozone
    nox_sectors: list[str] = dataclasses.field(default_factory=list)     # the same for hourly NOx (GRSM)


class Exchange:
    """One AERMOD process in exchange mode.

    ``hours_done`` counts completed hours (meteorology records). Between commands AERMOD is paused before hour
    ``hours_done + 1``, or has ended once ``ended`` is true. ``date`` is the last hour's YYYYMMDDHH (0 before the
    first).

    ``root`` is the run folder: the folder a branch copies, which must hold every file AERMOD writes (by default the
    input file's folder). AERMOD runs in the input file's folder, ``run_dir``.
    """

    def __init__(self, executable: str | os.PathLike, input_file: str | os.PathLike,
                 output_file: str | os.PathLike | None = None, root: str | os.PathLike | None = None):
        inp = Path(input_file).resolve()
        self.run_dir = inp.parent
        self.root = Path(root).resolve() if root else self.run_dir
        if not inp.is_relative_to(self.root):
            raise ValueError(f"the input file {inp} isn't inside the run folder {self.root}")
        self.input_file = inp
        self.pid = None
        self._fifos = None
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
        self.pid = self.proc.pid
        self._in, self._out = self.proc.stdin, self.proc.stdout
        try:
            word, *rest = self._line().split()
        except ExchangeError as e:
            raise ExchangeError("AERMOD stopped before its first hour (a setup error in the input, or RUNORNOT NOT): "
                                + str(e)) from None
        if word != "@start":
            raise ExchangeError(f"expected @start, got: {word} {' '.join(rest)}")
        if int(rest[0]) != PROTOCOL:
            # another protocol: send it nothing, just end it
            self.proc.kill()
            self._close(self.proc.wait(timeout=60))
            raise ExchangeError(f"{self.executable} speaks exchange protocol {rest[0]}, this aermod-bmi {PROTOCOL}: "
                                "it was built by another version; build it again with `aermod-bmi build`")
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
            code = self.proc.wait(timeout=30) if self.proc else f"unknown: branch {self.pid}"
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
                    start_date=isdate, end_date=iedate, ozone_sectors=self._names("ozone_sectors"),
                    nox_sectors=self._names("nox_sectors"))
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
        """Set one source's (or, for ozone and nox, one sector's) value, 0-based, for the next hour only."""
        v = float(value)
        if not np.isfinite(v):
            raise ExchangeError(f"{name}: a value must be a finite number, not {v}")
        self._send(f"set {name} {int(source) + 1} {v!r}")
        self._expect("@ok")

    def set_all(self, name: str, values) -> None:
        """One value per source (per sector for ozone and nox) for the next hour; NaN leaves a source as it is (AERMOD's own, or a value already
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

    def flush(self) -> None:
        """Have AERMOD write out everything it has buffered, so its files on disk are whole up to this pause."""
        self._send("flush")
        self._expect("@ok")

    def branch(self, root: str | os.PathLike) -> "Exchange":
        """A copy of this paused AERMOD that goes on with the run folder copied to ``root``.

        AERMOD writes out its buffers, the run folder is copied to ``root``, and the process is duplicated with
        fork. Both are paused at the same hour with the same state, values set for the next hour included; each
        goes on by itself and writes its own outputs, the copy in ``root``. Refused when AERMOD writes a file
        outside the run folder, and on Windows, which has no fork.
        """
        if sys.platform == "win32":
            raise ExchangeError("branching needs fork, which Windows doesn't have")
        if self.ended:
            raise ExchangeError("the hour loop has ended; nothing left to branch")
        new = Path(root).resolve()
        if new.exists():
            raise FileExistsError(f"{new} already exists")
        self.flush()
        shutil.copytree(self.root, new, ignore=shutil.ignore_patterns("exchange.err"))
        new = new.resolve()
        fifo_dir = Path(tempfile.mkdtemp(prefix="aermod-branch-"))
        f_in, f_out = fifo_dir / "commands", fifo_dir / "replies"
        os.mkfifo(f_in)
        os.mkfifo(f_out)
        self._send(f"branch {_q(self.root)} {_q(new)} {_q(f_in)} {_q(f_out)}")
        try:
            pid = int(self._expect("@branched")[0])
        except ExchangeError:
            shutil.rmtree(new, ignore_errors=True)
            shutil.rmtree(fifo_dir, ignore_errors=True)
            raise
        b = copy.copy(self)
        moved = lambda p: new / Path(p).relative_to(self.root)      # noqa: E731
        b.root, b.run_dir, b.input_file = new, moved(self.run_dir), moved(self.input_file)
        b.output_file = moved(self.output_file)
        b.proc, b.pid, b._err, b._fifos = None, pid, None, fifo_dir
        b._log = b.run_dir / "exchange.log"
        b._in = open(f_in, "wb")             # in the order the branch opens them
        b._out = open(f_out, "rb")
        b._paused()
        return b

    def finish(self, timeout: float | None = None) -> int:
        """Run to the end without pausing; AERMOD writes its tables and files and exits."""
        if self.proc is not None and self.proc.poll() is not None:
            return self._close(self.proc.returncode)
        self._send("finish")
        return self._wait(timeout)

    def stop(self, timeout: float | None = 60) -> int:
        """Stop AERMOD where it is, without its tables."""
        if self.proc is not None and self.proc.poll() is not None:
            return self._close(self.proc.returncode)
        self._send("stop")
        self._expect("@bye")
        return self._wait(timeout)

    def _wait(self, timeout):
        while self._out.readline():      # anything left, so AERMOD never blocks on a full pipe
            pass
        if self.proc is not None:
            return self._close(self.proc.wait(timeout=timeout))
        _wait_gone(self.pid, timeout)    # a branch: not our child, so its exit code isn't ours to read
        return self._close(0)

    def _close(self, code: int) -> int:
        for f in (self._in, self._out, self._err):
            try:
                if f:
                    f.close()
            except OSError:
                pass
        if self._fifos is not None:
            shutil.rmtree(self._fifos, ignore_errors=True)
            self._fifos = None
        return code

    def __del__(self):
        try:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=10)
            if self._fifos is not None:      # a branch dropped unfinished: its commands close, and it stops
                self._close(-1)
        except Exception:
            pass
