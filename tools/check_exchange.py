"""Check AERMOD's exchange mode against stock AERMOD on EPA's test cases.

Usage: python3 -I tools/check_exchange.py <stock-aermod> <exchange-aermod> <epa-case-dir> <work-dir>
                                           [--short] [--keep] [case ...]

Two forms:

  long (the default)  every case in <epa-case-dir>/inputs: EPA's whole suite, about 400,000 hours;
  --short             the cases in SHORT below, chosen so that each source type and each place the patch touches
                      is run at least once; most are 97 hours or fewer, and it takes a few minutes.

With case names, only those cases (a MULTYEAR case needs the earlier years' cases in the list or already run in
<work-dir>).

Each case's folder (<work-dir>/<case>, seven runs of it) is removed once all its checks pass, so the work folder
holds about one case at a time rather than the whole suite's outputs (over 35 GB for the long form). Failed cases
stay for a look, and a MULTYEAR chain stays until its last year has run. --keep keeps everything.

For each case (*.inp in <epa-case-dir>/inputs) this runs:

  stock     the stock build;
  plain     the exchange build without --exchange;
  stepped   the exchange build with --exchange, paused every hour, reading the hour's values;
  doubled   (single point source cases) the exchange build with every other hour's emission rate set to twice
            the source's own, and every hour's exit temperature and velocity set to their own values;
  hourly_file, hourly_set  (single point source cases) varying hourly emissions, once from an hourly
            emissions file and once set through the exchange.

and checks that

  1. every output file of plain and stepped is identical to stock's, line for line, with only the run's date
     and time masked;
  2. the hours stepped match the hours in the meteorology, and the hourly values are AERMOD's own: written with
     each 1-hour post file's format they give its lines exactly, and their highest per receptor, group and output
     type gives the 1-hour first-highest plot files';
  3. a doubled hour's values change (exactly twice, when the case has no background or NO2 conversion), and every
     other hour's are the stepped run's exactly, so a set applies to the next hour only;
  4. (single point source cases) hourly emissions, exit temperatures and velocities given through setv give the
     same values, to the bit, as the same numbers in an hourly emissions file (HOUREMIS);
  5. the protocol answers as documented: info, names, echo, and errors for bad commands.

Exits 1 on any failure. Writes <work-dir>/check_exchange.txt.
"""

import os
import re
import shutil
from decimal import ROUND_HALF_EVEN, Decimal
import struct
import subprocess
import sys
from pathlib import Path

# the short form: one case for each source type and each place the patch touches, mostly short ones
SHORT = {
    "aertest": "POINT with building downwash; 1-hour plot file",
    "testgas": "gas dry and wet deposition (DDEP, WDEP)",
    "testpart": "particle dry and wet deposition",
    "allsrcs": "every source type in one run",
    "capped": "POINTCAP and POINTHOR (exit temperature and velocity refused)",
    "openpits": "OPENPIT, with depletion off",
    "multurb": "several urban areas",
    "in_urban": "an hourly emissions file (HOUREMIS) and urban sources",
    "Test1_Base_cart_3cond_SNC": "RLINE",
    "Test3_Base_cart_3cond_SNC_bar": "RLINEXT with barriers",
    "Test4_Base_cart_3cond_SNC_dep": "RLINEXT with a depressed roadway",
    "bg_no2_grsm_ppb": "GRSM with background concentrations (SUMBACK_NO2)",
    "bg_no2_ttrm_ppb": "TTRM with background",
    "blp_urban": "BUOYLINE, urban, a STARTEND inside the meteorology",
    "psdcred": "PSDCREDIT groups (SUMVALPSD), PVMRM and an hourly ozone file; a full year",
}

DATE = re.compile(r"\b\d\d/\d\d/\d\d\b")
TIME = re.compile(r"\b\d\d:\d\d:\d\d\b")


class Exchange:
    """A minimal client for the exchange protocol (the wrapper's own comes in the Python package)."""

    def __init__(self, exe, inp, out, cwd):
        self.p = subprocess.Popen([str(exe), inp, out, "--exchange"], cwd=cwd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)

    def line(self):
        s = self.p.stdout.readline()
        if not s:
            err = self.p.stderr.read().decode(errors="replace")
            raise RuntimeError(f"AERMOD closed the channel (exit {self.p.wait()}): {err.strip()}")
        return s.decode().rstrip("\n")

    def send(self, cmd):
        self.p.stdin.write((cmd + "\n").encode())
        self.p.stdin.flush()

    def ask(self, cmd):
        self.send(cmd)
        return self.line()

    def read_array(self, head):
        if not head.startswith("@bin "):
            raise RuntimeError(f"expected @bin, got {head!r}")
        n = int(head.split()[1])
        buf = b""
        while len(buf) < 8 * n:
            chunk = self.p.stdout.read(8 * n - len(buf))
            if not chunk:
                raise RuntimeError("AERMOD closed the channel inside an array")
            buf += chunk
        return list(struct.unpack(f"<{n}d", buf))

    def get(self, name):
        return self.read_array(self.ask(f"get {name}"))

    def setv(self, name, values):
        r = self.ask(f"setv {name} {len(values)}")
        if r != "@send":
            return r
        self.p.stdin.write(struct.pack(f"<{len(values)}d", *values))
        self.p.stdin.flush()
        return self.line()

    def finish(self):
        self.send("finish")
        out, err = self.p.communicate(timeout=600)
        return self.p.returncode


def copy_case(src, work):
    """A fresh copy of the case tree at work (<work-dir>/<case>/<mode>). A MULTYEAR case that starts from an
    earlier year's save file gets the earlier case's outputs, which it continues, from its run in the same mode
    (or the stock run's)."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    shutil.copytree(src / "inputs", work / "inputs")
    shutil.copytree(src / "meteorology", work / "meteorology")
    for d in ("Outputs", "postfiles", "plotfiles"):
        (work / d).mkdir()
    name, mode = work.parent.name, work.name
    for ln in (work / "inputs" / f"{name}.inp").read_text(errors="replace").splitlines():
        tok = ln.split()
        if tok[:1] == ["MULTYEAR"] or tok[1:2] == ["MULTYEAR"]:
            args = tok[tok.index("MULTYEAR") + 1:]
            if len(args) >= 2:
                rel = Path(os.path.normpath(Path("inputs") / args[1]))
                # the protocol run stops at its first pause, so its files are never whole
                for m in ((mode, "stock") if mode != "protocol" else ("stock",)):
                    found = [c for c in sorted(work.parent.parent.glob(f"*/{m}/{rel.as_posix()}"))
                             if c.parent.parent.parent.name != name]
                    if found:
                        # the earlier year's outputs, which the run continues (save file, post files)
                        prior = found[-1]
                        for _ in rel.parts:
                            prior = prior.parent
                        for d in ("Outputs", "postfiles", "plotfiles"):
                            for f in (prior / d).iterdir():
                                if f.suffix.lower() != ".screen":
                                    shutil.copy(f, work / d / f.name)
                        break


def run_plain(exe, src, work, name):
    copy_case(src, work)
    with open(work / "Outputs" / f"{name}.screen", "w") as fh:
        r = subprocess.run([str(exe), f"{name}.inp", f"../Outputs/{name}.out"], cwd=work / "inputs",
                           stdout=fh, stderr=subprocess.STDOUT)
    return r.returncode


def outputs(work):
    files = {}
    for d in ("Outputs", "postfiles", "plotfiles"):
        for f in sorted((work / d).iterdir()):
            if f.suffix.lower() == ".screen":
                continue
            files[f"{d}/{f.name}"] = f
    return files


def masked(path):
    with open(path, "rb") as fh:
        text = fh.read().decode("latin-1")
    return [TIME.sub("hh:mm:ss", DATE.sub("mm/dd/yy", ln)) for ln in text.splitlines()]


def same_outputs(a, b):
    fa, fb = outputs(a), outputs(b)
    problems = []
    if sorted(fa) != sorted(fb):
        problems.append(f"files differ: {sorted(set(fa) ^ set(fb))}")
    for k in sorted(set(fa) & set(fb)):
        la, lb = masked(fa[k]), masked(fb[k])
        if la != lb:
            n = sum(1 for x, y in zip(la, lb) if x != y) + abs(len(la) - len(lb))
            first = next((i for i, (x, y) in enumerate(zip(la, lb)) if x != y), min(len(la), len(lb)))
            problems.append(f"{k}: {n} lines differ, first at line {first + 1}")
    return len(fa), problems


def fortran_e(v, w=13, d=6):
    """v as Fortran's Ew.d writes it (0.dddddddE+xx), from v's exact binary value, rounded to nearest."""
    if v == 0:
        return ("0." + "0" * d + "E+00").rjust(w)
    x = Decimal(v)
    sign = "-" if x < 0 else ""
    x = abs(x)
    e = x.adjusted() + 1
    q = Decimal(1).scaleb(-d)
    m = x.scaleb(-e).quantize(q, rounding=ROUND_HALF_EVEN)
    if m >= 1:
        e += 1
        m = x.scaleb(-e).quantize(q, rounding=ROUND_HALF_EVEN)
    return f"{sign}{m}E{'+' if e >= 0 else '-'}{abs(e):02d}".rjust(w)


def written(vals, fields):
    """vals as a post or plot file line writes them: each field F13.5, or E13.6 where AERMOD wrote exponents
    (its header's FORMAT doesn't always say)."""
    out = ""
    for i, v in enumerate(vals):
        out += " " + fortran_e(v) if "E" in fields[14 * i:14 * (i + 1)] else f" {v:13.5f}"
    return out


def input_words(inp):
    words = set()
    for ln in inp.read_text(errors="replace").splitlines():
        if not ln.lstrip().startswith("**"):
            words.update(ln.upper().split())
    return words


def linear_in_emissions(inp):
    """True if doubling every emission doubles every value: no background, no NO2 conversion."""
    return not input_words(inp) & {"BACKGRND", "OLM", "PVMRM", "ARM2", "GRSM", "TTRM", "PSDCREDIT", "OLMGROUP"}


def met_dates(sfc):
    """The surface file's hours as YYMMDDHH (year, month, day, Julian day, hour lead each record)."""
    out = []
    with open(sfc) as fh:
        next(fh)
        for ln in fh:
            yr, mo, dy, _, hr = (int(v) for v in ln.split()[:5])
            out.append((yr % 100) * 1000000 + mo * 10000 + dy * 100 + hr)
    return out


def step(exe, src, work, name, before=None, prepare=None):
    """Run a case paused every hour, reading the hour's values at each pause.

    before(k, x, first) is called at each pause before the run goes on, with k the hours done and first the
    first hour's record (None before it); prepare(inputs_dir) may change the case's inputs first.
    """
    copy_case(src, work)
    if prepare:
        prepare(work / "inputs")
    x = Exchange(exe, f"{name}.inp", f"../Outputs/{name}.out", work / "inputs")
    start = x.line()
    assert start.startswith("@start "), start
    _, proto, nsrc, nrec, ngrp, ntyp = start.split()
    nsrc, nrec, ngrp, ntyp = int(nsrc), int(nrec), int(ngrp), int(ntyp)
    first = x.line()
    assert first == "@paused 0 0", first
    info = x.ask("info")
    names = {k: x.ask(f"names {k}").split()[2:] for k in ("sources", "source_types", "groups", "types")}
    hours = []
    k = 0
    while True:
        if before:
            before(k, x, hours[0] if hours else None)
        r = x.ask("run")
        if r.startswith("@ended"):
            break
        assert r.startswith("@paused "), r
        k += 1
        _, done, date = r.split()
        assert int(done) == k, (done, k)
        hour = x.get("hour")
        assert int(hour[0]) == int(date), (hour, date)
        vals = x.get("hourly_value")
        assert len(vals) == nrec * ngrp * ntyp
        rec = dict(date=int(date), calm=hour[1], missing=hour[2], values=vals)
        for v in ("emission_rate", "exit_temperature", "exit_velocity"):
            rec[v] = x.get(v)
        hours.append(rec)
    ended = r
    rc = x.finish()
    assert rc == 0, f"exit {rc}"
    return dict(hours=hours, ended=ended, info=info, names=names, n=(nsrc, nrec, ngrp, ntyp))


def doubled_every_other(base):
    """before(): hours 2, 4, ...: twice the base run's emission rate for that hour; every hour: the base run's
    exit temperature and velocity for that hour, set back as they were read."""
    def before(k, x, first):
        if k >= len(base):
            return
        h = base[k]
        if k % 2 == 1:
            r = x.setv("emission_rate", [2.0 * v for v in h["emission_rate"]])
            assert r == "@ok", r
        for var in ("exit_temperature", "exit_velocity"):
            r = x.setv(var, h[var])
            assert r == "@ok", (var, r)
    return before


def hourly_params(k):
    """Emission rate, exit temperature and velocity for hour k, whole numbers (AERMOD's own number parser
    builds decimals digit by digit, which is not this test's subject)."""
    return 100.0 + 10.0 * (k % 7), 420.0 + 5.0 * (k % 5), 10.0 + (k % 3)


def hourly_file_inputs(name, srcid, dates):
    """prepare(): give srcid an hourly emissions file with hourly_params, one line per met hour, in place of any
    the case has."""
    def prepare(inputs):
        lines = []
        for k, d in enumerate(dates, start=1):
            q, ts, vs = hourly_params(k)
            yr, mo, dy, hr = (d // 1000000) % 100, (d // 10000) % 100, (d // 100) % 100, d % 100
            lines.append(f"SO HOUREMIS {yr:02d} {mo:02d} {dy:02d} {hr:02d} {srcid} {q:.1f} {ts:.1f} {vs:.1f}")
        (inputs / f"{name}.hre").write_text("\n".join(lines) + "\n")
        inp = inputs / f"{name}.inp"
        text = inp.read_bytes().decode("latin-1").splitlines(keepends=True)
        text = [ln for ln in text if "HOUREMIS" not in ln.upper().split()[:2]]
        i = next(j for j, ln in enumerate(text) if "SRCGROUP" in ln.upper().split()[:2])
        text.insert(i, f"   HOUREMIS  {name}.hre  {srcid}\n")
        inp.write_bytes("".join(text).encode("latin-1"))
    return prepare


def set_like_file(k, x, first):
    """before(): set the next hour's values as hourly_file_inputs writes them."""
    q, ts, vs = hourly_params(k + 1)
    for var, v in (("emission_rate", q), ("exit_temperature", ts), ("exit_velocity", vs)):
        r = x.setv(var, [v])
        assert r == "@ok", (var, r)


def data_lines(path):
    return [ln for ln in masked(path) if not ln.startswith("*")]


def protocol_checks(exe, src, work, name):
    """Answers to good and bad commands, at the first pause."""
    copy_case(src, work)
    x = Exchange(exe, f"{name}.inp", f"../Outputs/{name}.out", work / "inputs")
    x.line()
    x.line()
    problems = []

    def expect(cmd, prefix):
        r = x.ask(cmd)
        if not r.startswith(prefix):
            problems.append(f"{cmd!r} gave {r!r}, expected {prefix!r}")

    expect("ping", "@ok")
    expect("frobnicate", "@error unknown command")
    expect("get nothing_here", "@error unknown variable")
    expect("names nothing_here", "@error unknown names")
    expect("set emission_rate 0 1.0", "@error source index 0")
    expect("set emission_rate 99999 1.0", "@error source index 99999")
    expect("set emission_rate 1 nan", "@error")
    expect("set receptor_x 1 1.0", "@error receptor_x can't be set")
    expect("setv emission_rate 99999", "@error setv emission_rate needs one value per source")
    expect("run 0", "@error run needs")
    # an array refused after it arrived is refused whole
    r = x.setv("emission_rate", [float("inf")])
    if not r.startswith("@error"):
        problems.append(f"setv with inf gave {r!r}")
    vals = [1.5, -2.25, 1e300, 0.0]
    r = x.ask(f"echo {len(vals)}")
    if r != "@send":
        problems.append(f"echo gave {r!r}")
    else:
        x.p.stdin.write(struct.pack("<4d", *vals))
        x.p.stdin.flush()
        back = x.read_array(x.line())
        if back != vals:
            problems.append(f"echo sent back {back}")
    x.send("stop")
    if x.line() != "@bye":
        problems.append("stop did not answer @bye")
    x.p.wait(timeout=60)
    return problems


def size(path):
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())


def main():
    args = sys.argv[1:]
    short, keep = "--short" in args, "--keep" in args
    args = [a for a in args if a not in ("--short", "--keep")]
    if len(args) < 4 or any(a.startswith("--") for a in args):
        sys.exit(__doc__)
    stock, exch, src, work = (Path(a).resolve() for a in args[:4])
    # gfortran on Windows writes aermod.exe for -o aermod
    stock, exch = (e if e.exists() or not e.with_suffix(".exe").exists() else e.with_suffix(".exe")
                   for e in (stock, exch))
    work.mkdir(parents=True, exist_ok=True)
    report = []
    fails = 0

    def note(ok, text):
        nonlocal fails
        fails += not ok
        report.append(("ok   " if ok else "FAIL ") + text)
        print(report[-1], flush=True)

    only = set(args[4:]) or (set(SHORT) if short else set())
    cases = [inp for inp in sorted((src / "inputs").glob("*.inp")) if not only or inp.stem in only]
    missing = only - {inp.stem for inp in cases}
    if missing:
        sys.exit(f"no such cases in {src / 'inputs'}: {', '.join(sorted(missing))}")
    chain = [inp.stem for inp in cases if "MULTYEAR" in input_words(inp)]
    held = []           # MULTYEAR cases that passed, kept until the chain's last year has run
    peak = 0
    for inp in cases:
        name = inp.stem
        before = fails
        try:
            check_case(stock, exch, src, work, inp, name, note, report)
        finally:
            here = size(work / name) if (work / name).exists() else 0
            peak = max(peak, size(work))
            if keep or fails > before:
                pass
            elif name in chain and name != chain[-1]:
                held.append(name)
            else:
                for gone in held + [name]:
                    shutil.rmtree(work / gone, ignore_errors=True)
                print(f"      removed {', '.join(held + [name])} ({here / 1e9:.2f} GB for {name})", flush=True)
                held = []

    form = "named cases" if args[4:] else ("short" if short else "long")
    note(True, f"{form} form: {len(cases)} cases; work folder at most {peak / 1e9:.1f} GB"
         + ("" if keep else ", each case removed once it passed"))
    (work / "check_exchange.txt").write_text("\n".join(report) + "\n")
    sys.exit(1 if fails else 0)


def check_case(stock, exch, src, work, inp, name, note, report):
    """Every check for one case, in its folder <work>/<name>."""
    if True:
        rc = run_plain(stock, src, work / name / "stock", name)
        note(rc == 0, f"{name}: stock run exit {rc}")
        rc = run_plain(exch, src, work / name / "plain", name)
        note(rc == 0, f"{name}: exchange build without --exchange, exit {rc}")
        n, problems = same_outputs(work / name / "stock", work / name / "plain")
        note(not problems, f"{name}: without --exchange, {n} output files identical to stock" +
             ("" if not problems else ": " + "; ".join(problems)))

        refused = input_words(inp) & {"MAXDCONT"}
        try:
            s = step(exch, src, work / name / "stepped", name)
        except Exception as e:  # noqa: BLE001 - reported, not raised
            if refused and "@error exchange mode does not support" in str(e):
                note(True, f"{name}: refused as documented ({', '.join(sorted(refused))}): {e}")
            else:
                note(False, f"{name}: stepped run failed: {e}")
            return
        if refused:
            note(False, f"{name}: uses {', '.join(sorted(refused))} but was not refused")
            return
        n, problems = same_outputs(work / name / "stock", work / name / "stepped")
        note(not problems, f"{name}: stepped hour by hour, {n} output files identical to stock" +
             ("" if not problems else ": " + "; ".join(problems)))

        nsrc, nrec, ngrp, ntyp = s["n"]
        sfc = next(p for p in (work / name / "stock" / "meteorology").glob("*.sfc")
                   if p.name in inp.read_text(errors="replace"))
        met = met_dates(sfc)
        got = [h["date"] % 100000000 for h in s["hours"]]
        i0 = met.index(got[0]) if got and got[0] in met else -1
        iedate = int(s["info"].split()[7])
        to_end = i0 >= 0 and (i0 + len(got) == len(met) or
                              (iedate != 2147123124 and met[i0 + len(got)] > iedate % 100000000))
        note(i0 >= 0 and met[i0:i0 + len(got)] == got and to_end and (i0 == 0 or s["info"].split()[6] != "0")
             and s["ended"].split()[1] == str(len(got)),
             f"{name}: {len(got)} hours stepped, consecutive records {i0 + 1}..{i0 + len(got)} of {len(met)} in "
             f"{sfc.name} (STARTEND {' '.join(s['info'].split()[6:8])}), end reply {s['ended']!r}")
        note(len(s["names"]["sources"]) == nsrc and len(s["names"]["groups"]) == ngrp
             and len(s["names"]["types"]) == ntyp,
             f"{name}: names {s['names']}; info {s['info']!r}")

        # hourly values against the 1-hour post files, written in their format
        for post in sorted((work / name / "stock" / "postfiles").glob("*01H*.PST")):
            # X, Y, one value per output type, ZELEV, ZHILL, ZFLAG, AVE (1-HR), GRP, DATE, NET ID; only the hours
            # this run computes (a MULTYEAR run's post file also holds the earlier years')
            isdate, iedate = (int(v) % 100000000 for v in s["info"].split()[6:8])
            lines = []
            by_date = {}
            for ln in open(post, errors="replace"):
                if ln.startswith("*"):
                    continue
                ln = ln.rstrip("\n")
                tok = ln.split()
                i = tok.index("1-HR")
                d = int(tok[i + 2])
                if s["info"].split()[6] != "0" and not isdate <= d <= iedate:
                    continue
                lines.append(ln)
                by_date.setdefault((tok[i + 1], d), []).append(ln)
            mismatch = checked = 0
            for h in s["hours"]:
                kurdat = h["date"] % 100000000
                for gi, grp in enumerate(s["names"]["groups"]):
                    rows = by_date.get((grp, kurdat))
                    if rows is None:
                        continue
                    for r, ln in enumerate(rows):
                        vals = [h["values"][r + nrec * (gi + ngrp * t)] for t in range(ntyp)]
                        want = ln[28:28 + 14 * ntyp]
                        got = written(vals, want)
                        checked += 1
                        if want != got:
                            mismatch += 1
                            if mismatch <= 3:
                                report.append(f"      {post.name} {grp} {kurdat} receptor {r + 1}: "
                                              f"file {want!r}, exchange {got!r}")
            note(mismatch == 0 and checked == len(lines),
                 f"{name}: hourly values written as {post.name}: {checked} of {len(lines)} lines checked, "
                 f"{mismatch} differ")

        # highest hourly value per receptor, group and output type against the 1-hour first-highest plot files
        for plt in sorted((work / name / "stock" / "plotfiles").glob("*01H*.PLT")):
            if "1ST HIGH" not in open(plt, errors="replace").read(2000):
                continue
            rows = [ln.rstrip("\n") for ln in open(plt, errors="replace") if not ln.startswith("*")]
            mismatch = 0
            for r, ln in enumerate(rows):
                tok = ln.split()
                gi = s["names"]["groups"].index(tok[tok.index("1-HR") + 1])
                want = ln[28:28 + 14 * ntyp]
                got = written([max(h["values"][r % nrec + nrec * (gi + ngrp * t)] for h in s["hours"])
                               for t in range(ntyp)], want)
                if want != got:
                    mismatch += 1
                    if mismatch <= 3:
                        report.append(f"      {plt.name} receptor {r + 1}: file {want!r}, exchange {got!r}")
            note(mismatch == 0 and len(rows) % nrec == 0,
                 f"{name}: highest hourly value per receptor matches {plt.name} ({len(rows)} rows, "
                 f"{mismatch} differ)")

        if nsrc == 1 and s["names"]["source_types"] == ["POINT"]:
            try:
                d = step(exch, src, work / name / "doubled", name, before=doubled_every_other(s["hours"]))
            except Exception as e:  # noqa: BLE001
                note(False, f"{name}: doubled run failed: {e}")
                return
            # hours left to AERMOD equal the base run's; set hours use the set rate, and change the values:
            # exactly twice when the case is linear in its emissions (no background, no NO2 conversion)
            linear = linear_in_emissions(inp)
            bad = changed = 0
            for k, (a, b) in enumerate(zip(s["hours"], d["hours"]), start=1):
                if k % 2 == 1:
                    bad += a["values"] != b["values"] or b["emission_rate"] != a["emission_rate"]
                    continue
                bad += b["emission_rate"][0] != 2.0 * a["emission_rate"][0]
                if linear:
                    bad += any(y != 2.0 * x for x, y in zip(a["values"], b["values"]))
                changed += a["values"] != b["values"]
            note(bad == 0 and changed > 0 and len(d["hours"]) == len(s["hours"]),
                 f"{name}: emission rate doubled every other hour ({'linear: values exactly twice' if linear else 'background or NO2 conversion: values changed'} "
                 f"on {changed} of those hours); the rest unchanged; {bad} hours wrong")

            # the same hourly emissions from a HOUREMIS file and through setv (set over the case's own hourly
            # emissions file, if it has one)
            dates = [h["date"] for h in s["hours"]]
            srcid = s["names"]["sources"][0]
            try:
                f_run = step(exch, src, work / name / "hourly_file", name,
                             prepare=hourly_file_inputs(name, srcid, dates))
                v_run = step(exch, src, work / name / "hourly_set", name, before=set_like_file)
            except Exception as e:  # noqa: BLE001
                note(False, f"{name}: hourly file and set runs failed: {e}")
                return
            bad = sum(1 for a, b in zip(f_run["hours"], v_run["hours"])
                      if a["values"] != b["values"] or a["emission_rate"] != b["emission_rate"]
                      or a["exit_temperature"] != b["exit_temperature"] or a["exit_velocity"] != b["exit_velocity"])
            varied = len({h["emission_rate"][0] for h in f_run["hours"]})
            changed = sum(1 for a, b in zip(s["hours"], f_run["hours"]) if a["values"] != b["values"])
            files = [f"{dd}/{ff.name}" for dd in ("postfiles", "plotfiles")
                     for ff in sorted((work / name / "hourly_file" / dd).iterdir())]
            differ = [ff for ff in files if data_lines(work / name / "hourly_file" / ff)
                      != data_lines(work / name / "hourly_set" / ff)]
            note(bad == 0 and not differ and len(f_run["hours"]) == len(v_run["hours"]) == len(dates)
                 and varied > 1 and changed > 0,
                 f"{name}: hourly emissions from a HOUREMIS file and through setv: {bad} of {len(dates)} hours "
                 f"differ ({varied} emission rates, {changed} hours changed from the base run); "
                 f"post and plot file data lines differ in {differ or 'none'}")

        try:
            problems = protocol_checks(exch, src, work / name / "protocol", name)
        except Exception as e:  # noqa: BLE001
            problems = [f"failed: {e}"]
        note(not problems, f"{name}: protocol answers" + ("" if not problems else ": " + "; ".join(problems)))


if __name__ == "__main__":
    main()
