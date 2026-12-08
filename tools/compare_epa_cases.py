"""Compare AERMOD plot and post files from a run against EPA's reference files.

Usage: python3 -I tools/compare_epa_cases.py <reference-case-dir> <run-dir> <out.tsv>

Header lines (starting with '*') are skipped. For each file: whether the data lines are
identical as text, how many differ, and the largest absolute and relative difference in
any numeric field.
"""

import sys
from pathlib import Path


def data_lines(path):
    with open(path, errors="replace") as fh:
        return [ln.rstrip("\n") for ln in fh if not ln.startswith("*")]


def numbers(line):
    out = []
    for tok in line.split():
        try:
            out.append(float(tok))
        except ValueError:
            out.append(tok)
    return out


def compare(ref, new):
    a, b = data_lines(ref), data_lines(new)
    if len(a) != len(b):
        return dict(identical=False, n=len(a), n_new=len(b), differ=None, max_abs=None, max_rel=None)
    differ = 0
    max_abs = max_rel = 0.0
    for la, lb in zip(a, b):
        if la == lb:
            continue
        differ += 1
        for x, y in zip(numbers(la), numbers(lb)):
            if isinstance(x, float) and isinstance(y, float):
                d = abs(x - y)
                max_abs = max(max_abs, d)
                if max(abs(x), abs(y)) > 0:
                    max_rel = max(max_rel, d / max(abs(x), abs(y)))
            elif x != y:
                max_rel = float("inf")
    return dict(identical=differ == 0, n=len(a), n_new=len(b), differ=differ, max_abs=max_abs, max_rel=max_rel)


def main():
    ref_root, run_root, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    rows = []
    for sub in ("plotfiles", "postfiles"):
        for ref in sorted((ref_root / sub).iterdir()):
            new = run_root / sub / ref.name
            if not new.exists():
                rows.append((sub, ref.name, "missing", "", "", "", ""))
                continue
            r = compare(ref, new)
            rows.append((sub, ref.name, "identical" if r["identical"] else "differs",
                         r["n"], r["differ"], r["max_abs"], r["max_rel"]))
    with open(out, "w") as fh:
        fh.write("dir\tfile\tresult\tlines\tlines_differing\tmax_abs\tmax_rel\n")
        for row in rows:
            fh.write("\t".join(str(x) for x in row) + "\n")
    counts = {}
    for row in rows:
        counts[row[2]] = counts.get(row[2], 0) + 1
    print(counts)


if __name__ == "__main__":
    main()
