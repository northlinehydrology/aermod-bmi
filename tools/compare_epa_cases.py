"""Compare AERMOD plot and post files from a run against EPA's reference files.

Usage: python3 -I tools/compare_epa_cases.py <reference-case-dir> <run-dir> <out.tsv> [--fail-above F]

Header lines (starting with '*') are skipped. For each file: whether the data lines are
identical as text, how many differ, the largest absolute and relative difference in any
numeric field, and the largest difference in the value column (the third) as a share of
the file's peak value. With --fail-above, exit 1 if any file is missing, has a different
number of lines, or has a peak share above F.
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
        return dict(identical=False, n=len(a), n_new=len(b), differ=None, max_abs=None, max_rel=None, peak_share=None)
    differ = 0
    max_abs = max_rel = 0.0
    peak = max((abs(v[2]) for v in map(numbers, a) if len(v) > 2 and isinstance(v[2], float)), default=0.0)
    worst_value = 0.0
    for la, lb in zip(a, b):
        if la == lb:
            continue
        va, vb = numbers(la), numbers(lb)
        if len(va) > 2 and len(vb) > 2 and isinstance(va[2], float) and isinstance(vb[2], float):
            worst_value = max(worst_value, abs(va[2] - vb[2]))
        differ += 1
        for x, y in zip(numbers(la), numbers(lb)):
            if isinstance(x, float) and isinstance(y, float):
                d = abs(x - y)
                max_abs = max(max_abs, d)
                if max(abs(x), abs(y)) > 0:
                    max_rel = max(max_rel, d / max(abs(x), abs(y)))
            elif x != y:
                max_rel = float("inf")
    peak_share = worst_value / peak if peak > 0 else (0.0 if worst_value == 0 else float("inf"))
    return dict(identical=differ == 0, n=len(a), n_new=len(b), differ=differ, max_abs=max_abs, max_rel=max_rel,
                peak_share=peak_share)


def main():
    args = sys.argv[1:]
    fail_above = None
    if "--fail-above" in args:
        i = args.index("--fail-above")
        fail_above = float(args[i + 1])
        del args[i:i + 2]
    ref_root, run_root, out = Path(args[0]), Path(args[1]), Path(args[2])
    rows = []
    failed = []
    for sub in ("plotfiles", "postfiles"):
        if not (ref_root / sub).is_dir():
            continue
        for ref in sorted((ref_root / sub).iterdir()):
            new = run_root / sub / ref.name
            if not new.exists():
                rows.append((sub, ref.name, "missing", "", "", "", "", ""))
                failed.append(ref.name)
                continue
            r = compare(ref, new)
            rows.append((sub, ref.name, "identical" if r["identical"] else "differs",
                         r["n"], r["differ"], r["max_abs"], r["max_rel"], r["peak_share"]))
            if fail_above is not None and (r["peak_share"] is None or r["peak_share"] > fail_above):
                failed.append(ref.name)
    with open(out, "w") as fh:
        fh.write("dir\tfile\tresult\tlines\tlines_differing\tmax_abs\tmax_rel\tpeak_share\n")
        for row in rows:
            fh.write("\t".join(str(x) for x in row) + "\n")
    counts = {}
    for row in rows:
        counts[row[2]] = counts.get(row[2], 0) + 1
    print(counts)
    if failed:
        print("outside tolerance or missing:", ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
