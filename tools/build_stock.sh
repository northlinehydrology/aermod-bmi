#!/usr/bin/env bash
# Download EPA's AERMOD source, check its checksum, and build stock AERMOD with gfortran.
# Usage: tools/build_stock.sh [out-dir]   (default build/stock)
# Uses EPA's own compile order (gfortran-aermod.bat in the source), without -static.
set -euo pipefail

VERSION=26135
URL=https://gaftp.epa.gov/Air/aqmg/SCRAM/models/preferred/aermod/aermod_source.zip
SHA256=5092c1d68b77d9407c9f67d497b440a79d2ee746f9ed6515a63ad4a5b11cd8ed

root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-$root/build/stock}
dl=$root/vendor/download
src=$root/vendor/aermod_$VERSION/aermod_source_v$VERSION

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
mkdir -p "$root/vendor/aermod_$VERSION"
chmod -R u+w "$root/vendor/aermod_$VERSION"   # EPA's zip unpacks read-only
(cd "$root/vendor/aermod_$VERSION" && unzip -q -o "$dl/aermod_source.zip")
chmod -R u+w "$root/vendor/aermod_$VERSION"

cd "$out"
rm -f ./*.o ./*.mod
for f in modules grsm aermod setup coset soset reset meset ouset inpsum metext iblval siggrid tempgrid \
         windgrid calc1 calc2 prise arise prime sigmas pitarea uninam output evset evcalc evoutput rline bline; do
  gfortran -c -fbounds-check -O2 -J"$out" "$src/$f.f" -o "$f.o"
done
gfortran -O2 -o aermod ./*.o
echo "built $out/aermod (AERMOD $VERSION, $(gfortran --version | head -1))"
