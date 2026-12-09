# Contributing

aermod-bmi is meant to be a standalone BMI for EPA's AERMOD: any BMI framework or driver can use it. It is being
written so that a facility's air emissions can be stepped hour by hour with the other models of a basin study, as
[Basin Ledger](https://github.com/northlinehydrology/basinledger) does. So the one promise it makes is: **stepped
through the wrapper, AERMOD gives the same output as stock AERMOD on the same machine.** The rules below follow from
that.

AERMOD's side, the exchange mode ([docs/exchange.md](docs/exchange.md)), the Python BMI class and branching exist;
background ozone and NOx as inputs are next. Issues and discussion are welcome now.

## Ways to contribute

- **Report a problem** with the build or the test scripts: your platform, compiler and version, what you ran and
  what happened.
- **Share results on another platform.** EPA's full test suite run with `tools/run_epa_cases.sh` and compared with
  `tools/compare_epa_cases.py` on a platform or compiler not in [COMPATIBILITY.md](COMPATIBILITY.md).
- **Comment on the design.** Especially from people who run AERMOD for permits or research: which inputs and outputs
  a coupled run needs, and which AERMOD options it has to support.

## Rules for changes

1. **AERMOD's numbers, not ours.** The wrapper changes when AERMOD reads its inputs, never how it computes. With
   the exchange mode on and nothing set, output matches the stock build byte for byte.
2. **A patch, not a fork.** AERMOD's source comes from EPA at a pinned checksum; changes to it live in `patches/`
   as small patches that do nothing unless AERMOD is started with `--exchange`.
3. **Inputs through AERMOD's own paths.** A value set from outside goes where AERMOD would have read it (the hourly
   emissions, ozone and background routines), and a test shows the same numbers given as a file and through
   `set_value` give identical output.
4. **AERMOD's behaviour is written down.** Anything AERMOD does that a coupling has to know about (units, clocks,
   options, stops) goes in the docs with the source line it comes from.
5. **Plain writing.** Documentation and comments say what the code does and why, plainly.

## Running the checks

```bash
tools/build_aermod.sh
tools/build_aermod.sh --exchange
tools/run_epa_cases.sh build/stock/aermod tests/epa build/epa
python3 -I tools/compare_epa_cases.py tests/epa/reference build/epa build/epa/compare.tsv --fail-above 0.002
python3 -I tools/check_exchange.py build/stock/aermod build/exchange/aermod tests/epa build/check_exchange
uv sync && uv run pytest
```

On EPA's full test suite (README, Build AERMOD), `check_exchange.py --short` is the check after any change to the
patch or the exchange module, and the long form (no `--short`) is run before every release, on the release
commit's builds:

```bash
python3 -I tools/check_exchange.py build/stock/aermod build/exchange/aermod <suite> build/check_short --short
python3 -I tools/check_exchange.py build/stock/aermod build/exchange/aermod <suite> build/check_long
```

CI runs the same on Linux, macOS and Windows (`.github/workflows/test.yml`). A release is a tag `v*` with the
version in `pyproject.toml`, `src/aermod_bmi/__init__.py`, `CITATION.cff` and a `CHANGELOG.md` heading
(`.github/workflows/publish.yml`; `uv run python tools/check_wheel.py --stock build/stock/aermod` is its wheel check).

## Conduct

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## License of contributions

Everything here is under the BSD 3-Clause license. By opening a pull request you agree to license your
contribution that way.
