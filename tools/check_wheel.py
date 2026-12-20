"""Build the wheel and check it the way a user gets it: installed with nothing else into a new environment, away
from the source checkout, AERMOD and AERMET built by the installed package's own `aermod-bmi build --aermet`, and
the whole test suite run against them.

    uv run python tools/check_wheel.py --stock build/stock/aermod [--out dist]

The tests are copied to a folder outside the checkout and run there with the new environment's Python, so
`import aermod_bmi` can only find the installed wheel; `--stock` is the stock AERMOD the tests compare with
(tools/build_aermod.sh). Prints the wheel's path.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock", type=Path, required=True, help="stock AERMOD, for the tests' comparisons")
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    a = ap.parse_args(argv)
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv not found")
    stock = a.stock.resolve()
    if not stock.exists() and stock.with_suffix(".exe").exists():
        stock = stock.with_suffix(".exe")

    a.out.mkdir(parents=True, exist_ok=True)
    before = set(a.out.glob("*.whl"))
    subprocess.run([uv, "build", "--wheel", "-o", str(a.out), str(ROOT)], check=True)
    wheel, = set(a.out.glob("*.whl")) - before
    print(f"built {wheel.name}")

    with tempfile.TemporaryDirectory(prefix="aermod-bmi-wheel-", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        venv = tmp / "venv"
        subprocess.run([uv, "venv", "-q", "--python", f"{sys.version_info.major}.{sys.version_info.minor}", str(venv)],
                       check=True)
        bindir = venv / ("Scripts" if sys.platform == "win32" else "bin")
        py = bindir / ("python.exe" if sys.platform == "win32" else "python")
        subprocess.run([uv, "pip", "install", "-q", "--python", str(py), str(wheel), "pytest"], check=True)

        env = dict(os.environ, AERMOD_BMI_HOME=str(tmp / "home"), AERMOD_BMI_REQUIRE="1", AERMOD_STOCK=str(stock))
        env.pop("AERMOD_EXCHANGE", None)
        env.pop("AERMET", None)
        cli = bindir / ("aermod-bmi.exe" if sys.platform == "win32" else "aermod-bmi")
        subprocess.run([str(cli), "build", "--aermet"], cwd=tmp, env=env, check=True)
        exe = subprocess.run([str(cli), "where"], cwd=tmp, env=env, capture_output=True, text=True,
                             check=True).stdout.strip()
        if not Path(exe).is_relative_to(tmp / "home"):
            print(f"the tests would use {exe}, not the installed package's build", file=sys.stderr)
            return 1
        met = subprocess.run([str(py), "-c", "from aermod_bmi.aermet import find_aermet; print(find_aermet())"],
                             cwd=tmp, env=env, capture_output=True, text=True, check=True).stdout.strip()
        if not Path(met).is_relative_to(tmp / "home"):
            print(f"the tests would use AERMET {met}, not the installed package's build", file=sys.stderr)
            return 1

        shutil.copytree(ROOT / "tests", tmp / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([str(py), "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], cwd=tmp, env=env)
        if r.returncode:
            return r.returncode
        where = subprocess.run([str(py), "-c", "import aermod_bmi; print(aermod_bmi.__file__)"],
                               cwd=tmp, capture_output=True, text=True, check=True).stdout.strip()
        if str(ROOT) in where:
            print(f"the tests imported the checkout, not the wheel: {where}", file=sys.stderr)
            return 1
        print(f"the tests ran on the installed wheel ({where}) with AERMOD ({exe}) and AERMET ({met}) built by it")
    print(wheel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
