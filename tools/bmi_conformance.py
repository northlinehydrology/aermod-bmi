"""CSDMS's BMI conformance tests (bmi-tester) on AermodBmi, run on one of EPA's small test cases (tests/epa).

    uv run python tools/bmi_conformance.py [aertest | testgas | olm | pvmrm | grsm]

Runs every stage of bmi-tester (bootstrap, then 1 to 3: info, time, variables, values and grids), nothing left
out, from CSDMS's main branch at the commit pinned in pyproject.toml: the latest release, 0.5.10, predates BMI 2.0's
`points` grid type, which the receptor and source grids are. The ozone and NOx grids of olm, pvmrm and grsm are
`vector` grids. The case is laid out as EPA's suite is (tests/conftest.py, make_case) in a new folder, with its main
output in Outputs/. Needs the exchange build, found as the package finds it (AERMOD_EXCHANGE, build/exchange/, or
`aermod-bmi build`'s folder). BMI_CONFORMANCE_ARGS adds arguments to pytest's.

bmi-tester checks each variable name against CSDMS Standard Names (standard_names 0.2.9), and warns on a name that
isn't one, as `<object>__<quantity>:<source group>` isn't. That check's regular expression backtracks exponentially
on a name it doesn't match (2 s at 30 characters, 109 s at 36), so a deposition name never finishes. It is swapped,
for the run, for one that accepts exactly the same names in linear time (`linear_standard_names`).
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def linear_standard_names() -> None:
    """standard_names' name pattern, written so a name it doesn't match fails in linear time.

    standard_names 0.2.9 writes each half of `<object>__<quantity>` as `[a-z]+(?:[-~_]?[a-zA-Z0-9]+)*`: with the
    separator optional, a run of letters splits between the groups in exponentially many ways, all tried before a
    name fails. `[a-z][a-zA-Z0-9]*(?:[-~_][a-zA-Z0-9]+)*` is the same set of strings (a lowercase letter, then
    letters and digits, any separator followed by at least one of them) with one way to match each. Checked equal on
    every string of up to seven characters over a-, Z, 1, _, -, ~ and : (960,799 strings).
    """
    import standard_names.regex
    import standard_names.standardname

    part = r"[a-z][a-zA-Z0-9]*(?:[-~_][a-zA-Z0-9]+)*"
    pattern = re.compile(rf"^{part}__{part}$")
    standard_names.regex.STANDARD_NAME_REGEX = pattern
    standard_names.standardname.STANDARD_NAME_REGEX = pattern


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    name = argv[0] if argv else "aertest"
    from bmi_tester import __version__
    from bmi_tester.api import check_bmi

    sys.path.insert(0, str(ROOT / "tests"))
    from conftest import make_case

    if not (ROOT / "tests" / "epa" / "inputs" / f"{name}.inp").exists():
        raise SystemExit(f"no EPA case {name!r} in tests/epa/inputs")
    linear_standard_names()
    args = ["-q", "-p", "no:cacheprovider", *os.environ.get("BMI_CONFORMANCE_ARGS", "").split()]
    with tempfile.TemporaryDirectory(prefix="aermod-bmi-conformance-", ignore_cleanup_errors=True) as tmp:
        work = make_case(Path(tmp) / "case")
        # bmi-tester copies the manifest (here the config alone) into a folder of its own for the tests that stage
        # inputs, so the config names the case's input by its full path; the output is relative to the input's folder
        (Path(tmp) / "aermod.toml").write_text(
            f"input = '{(work / 'inputs' / f'{name}.inp').as_posix()}'\noutput = '../Outputs/{name}.out'\n")
        print(f"bmi-tester {__version__}, every stage, {name}", flush=True)
        prev = os.getcwd()
        os.chdir(tmp)
        try:
            return int(check_bmi("aermod_bmi:AermodBmi", input_file="aermod.toml", extra_args=args))
        finally:
            os.chdir(prev)


if __name__ == "__main__":
    sys.exit(main())
