"""Build AERMOD with the exchange mode: the ``aermod-bmi`` command.

    aermod-bmi build            # download EPA's AERMOD 26135 source, check it, patch it, build the exchange executable
    aermod-bmi build --stock    # also the unpatched build, for comparisons
    aermod-bmi build --aermet   # also stock AERMET 26135, to make AERMOD's meteorology (aermod_bmi.aermet)
    aermod-bmi where            # where the exchange executable is

The patch, the exchange module and the build script ship inside the package; the build goes to a folder of your own
(``AERMOD_BMI_HOME``, or by default ``~/Library/Application Support/aermod-bmi`` on macOS, ``%LOCALAPPDATA%``
on Windows and ``~/.local/share/aermod-bmi`` elsewhere). Needs bash, curl, git, gcc and gfortran, and unzip or
Python's zipfile (the interpreter it runs in) to unpack EPA's zip; on Windows, an MSYS2 or Git bash with gfortran and
gcc on the PATH.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "26135"
EXE = ".exe" if sys.platform == "win32" else ""


def assets() -> Path:
    """The folder with tools/build_aermod.sh, patches/ and fortran/: inside the installed package, or the
    repository root in a source checkout."""
    inside = Path(__file__).resolve().parent / "_assets"
    if (inside / "tools" / "build_aermod.sh").exists():
        return inside
    repo = Path(__file__).resolve().parents[2]
    if (repo / "tools" / "build_aermod.sh").exists():
        return repo
    raise FileNotFoundError("aermod-bmi's build files are missing from this installation")


def home() -> Path:
    """Where builds go."""
    if os.environ.get("AERMOD_BMI_HOME"):
        return Path(os.environ["AERMOD_BMI_HOME"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "aermod-bmi"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "aermod-bmi"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "aermod-bmi"


def bash() -> str:
    """The bash to run the build script with: $AERMOD_BMI_BASH, or the first on PATH. On Windows, System32's
    (WSL's launcher) and the WindowsApps alias are passed over for MSYS2's or Git's."""
    if os.environ.get("AERMOD_BMI_BASH"):
        return os.environ["AERMOD_BMI_BASH"]
    if sys.platform != "win32":
        return shutil.which("bash") or "bash"
    root = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows"))
    for d in os.environ.get("PATH", "").split(os.pathsep):
        exe = Path(d) / "bash.exe"
        where = os.path.normcase(str(exe))
        if not d or not exe.is_file() or where.startswith(root) or "windowsapps" in where:
            continue
        return str(exe)
    raise FileNotFoundError("bash not found (WSL's is passed over): run aermod-bmi build from an MSYS2 or Git bash, "
                            "or set AERMOD_BMI_BASH to its bash.exe")


def build(stock: bool = False, aermet: bool = False) -> Path:
    """Build AERMOD with the exchange mode (and the stock build and AERMET, if asked); returns the exchange
    executable."""
    for tool in ("curl", "git", "gcc", "gfortran"):
        if shutil.which(tool) is None:
            raise FileNotFoundError(f"{tool} not found: aermod-bmi build needs bash, curl, git, gcc and gfortran")
    out = home()
    fwd = lambda p: Path(p).as_posix()   # noqa: E731  (bash takes D:/a/b on Windows, not D:\\a\\b)
    # Python unpacks EPA's zip where there is no unzip
    env = dict(os.environ, AERMOD_BMI_VENDOR=fwd(out / "vendor"), AERMOD_BMI_PYTHON=fwd(sys.executable))
    script = fwd(assets() / "tools" / "build_aermod.sh")
    subprocess.run([bash(), script, "--exchange", fwd(out / "exchange")], env=env, check=True)
    if stock:
        subprocess.run([bash(), script, fwd(out / "stock")], env=env, check=True)
    if aermet:
        met = fwd(assets() / "tools" / "build_aermet.sh")
        subprocess.run([bash(), met, fwd(out / "aermet")], env=env, check=True)
    return out / "exchange" / f"aermod{EXE}"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aermod-bmi", description="Build AERMOD with the exchange mode.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help=f"download, check, patch and build AERMOD {VERSION}")
    b.add_argument("--stock", action="store_true", help="also build unpatched AERMOD")
    b.add_argument("--aermet", action="store_true", help="also build AERMET, for aermod_bmi.aermet")
    sub.add_parser("where", help="print where the exchange executable is")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        print(f"AERMOD with the exchange mode: {build(a.stock, a.aermet)}")
    else:
        from .bmi import find_executable
        try:
            print(find_executable())
        except FileNotFoundError as e:
            print(e, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
