#!/usr/bin/env bash
# Download EPA's AERMOD source, check its checksum, and build AERMOD with gfortran: stock, or with the exchange mode.
# Usage: tools/build_aermod.sh [--exchange] [out-dir]   (default build/stock, or build/exchange with --exchange)
# Uses EPA's own compile order (gfortran-aermod.bat in the source), without -static. The exchange build applies
# patches/26135 to a copy of the source and adds fortran/aermod_exchange.f90 and fortran/exchange_io.c; without
# --exchange on its command line it behaves as stock AERMOD. EPA's zip is downloaded to and unpacked in
# $AERMOD_BMI_VENDOR (default vendor/ beside tools/).
set -euo pipefail

VERSION=26135
URL=https://gaftp.epa.gov/Air/aqmg/SCRAM/models/preferred/aermod/aermod_source.zip
SHA256=5092c1d68b77d9407c9f67d497b440a79d2ee746f9ed6515a63ad4a5b11cd8ed

exchange=0
if [ "${1:-}" = "--exchange" ]; then
  exchange=1
  shift
fi

root=$(cd "$(dirname "$0")/.." && pwd)
if [ $exchange = 1 ]; then
  out=${1:-$root/build/exchange}
else
  out=${1:-$root/build/stock}
fi
vendor=${AERMOD_BMI_VENDOR:-$root/vendor}
dl=$vendor/download
src=$vendor/aermod_$VERSION/aermod_source_v$VERSION

mkdir -p "$dl" "$out"
out=$(cd "$out" && pwd)
if [ ! -f "$dl/aermod_source.zip" ]; then
  curl -sSLf -o "$dl/aermod_source.zip" "$URL"
fi
if command -v sha256sum >/dev/null; then
  got=$(sha256sum "$dl/aermod_source.zip" | cut -d' ' -f1)
else
  got=$(shasum -a 256 "$dl/aermod_source.zip" | cut -d' ' -f1)
fi
if [ "$got" != "$SHA256" ]; then
  echo "aermod_source.zip checksum $got does not match $SHA256 (EPA may have replaced the file)" >&2
  exit 1
fi
mkdir -p "$vendor/aermod_$VERSION"
chmod -R u+w "$vendor/aermod_$VERSION"   # EPA's zip unpacks read-only
# unzip where there is one; otherwise Python's zipfile (some Windows images have no unzip, and Git bash's tar is
# GNU tar, which can't read a zip). AERMOD_BMI_PYTHON is the interpreter aermod-bmi build runs in.
if command -v unzip >/dev/null 2>&1; then
  (cd "$vendor/aermod_$VERSION" && unzip -q -o "$dl/aermod_source.zip")
else
  py=
  for cand in "${AERMOD_BMI_PYTHON:-}" python3 python; do
    if [ -n "$cand" ] && "$cand" -c "import zipfile" >/dev/null 2>&1; then py=$cand; break; fi
  done
  if [ -z "$py" ]; then
    echo "neither unzip nor Python found to unpack aermod_source.zip" >&2
    exit 1
  fi
  "$py" -m zipfile -e "$dl/aermod_source.zip" "$vendor/aermod_$VERSION"
fi
chmod -R u+w "$vendor/aermod_$VERSION"

cd "$out"
rm -f ./*.o ./*.mod
if [ $exchange = 1 ]; then
  rm -rf "$out/src"
  cp -R "$src" "$out/src"
  for p in "$root"/patches/$VERSION/*.patch; do
    (cd "$out/src" && git apply --whitespace=nowarn -p1 "$p")
  done
  src=$out/src
fi

for f in modules grsm aermod setup coset soset reset meset ouset inpsum metext iblval siggrid tempgrid \
         windgrid calc1 calc2 prise arise prime sigmas pitarea uninam output evset evcalc evoutput rline bline; do
  gfortran -c -fbounds-check -O2 -J"$out" "$src/$f.f" -o "$f.o"
  if [ $exchange = 1 ] && [ $f = modules ]; then
    gfortran -c -fbounds-check -O2 -J"$out" "$root/fortran/aermod_exchange.f90" -o aermod_exchange.o
    gcc -c -O2 "$root/fortran/exchange_io.c" -o exchange_io.o
  fi
done
gfortran -O2 -o aermod ./*.o
if [ $exchange = 1 ]; then
  echo "built $out/aermod (AERMOD $VERSION with the exchange mode, $(gfortran --version | head -1))"
else
  echo "built $out/aermod (AERMOD $VERSION, $(gfortran --version | head -1))"
fi
