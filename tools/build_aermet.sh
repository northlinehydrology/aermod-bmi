#!/usr/bin/env bash
# Download EPA's AERMET source, check its checksum, and build stock AERMET with gfortran.
# Usage: tools/build_aermet.sh [out-dir]   (default build/aermet)
# Uses EPA's own compile order and flags (gfortran-aermet_allwarn.bat in the source) without -static and the warning
# flags. AERMET is not patched: aermod-bmi only writes its inputs (aermod_bmi.aermet). EPA's zip is downloaded to and
# unpacked in $AERMOD_BMI_VENDOR (default vendor/ beside tools/).
set -euo pipefail

VERSION=26135
URL=https://gaftp.epa.gov/Air/aqmg/SCRAM/models/met/aermet/aermet_source.zip
SHA256=11b0f7efaaa384fe20651d6553aed6c3604803f0a3e8bd103b925e88f7088686

root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-$root/build/aermet}
vendor=${AERMOD_BMI_VENDOR:-$root/vendor}
dl=$vendor/download
src=$vendor/aermet_$VERSION

mkdir -p "$dl" "$out" "$src"
out=$(cd "$out" && pwd)
if [ ! -f "$dl/aermet_source.zip" ]; then
  curl -sSLf -o "$dl/aermet_source.zip" "$URL"
fi
if command -v sha256sum >/dev/null; then
  got=$(sha256sum "$dl/aermet_source.zip" | cut -d' ' -f1)
else
  got=$(shasum -a 256 "$dl/aermet_source.zip" | cut -d' ' -f1)
fi
if [ "$got" != "$SHA256" ]; then
  echo "aermet_source.zip checksum $got does not match $SHA256 (EPA may have replaced the file)" >&2
  exit 1
fi
chmod -R u+w "$src"
if command -v unzip >/dev/null 2>&1; then
  (cd "$src" && unzip -q -o "$dl/aermet_source.zip")
else
  py=
  for cand in "${AERMOD_BMI_PYTHON:-}" python3 python; do
    if [ -n "$cand" ] && "$cand" -c "import zipfile" >/dev/null 2>&1; then py=$cand; break; fi
  done
  if [ -z "$py" ]; then
    echo "neither unzip nor Python found to unpack aermet_source.zip" >&2
    exit 1
  fi
  "$py" -m zipfile -e "$dl/aermet_source.zip" "$src"
fi
chmod -R u+w "$src"
# the zip may hold the files at its top or in one folder
if [ ! -f "$src/aermet.f90" ]; then
  inner=$(dirname "$(find "$src" -name aermet.f90 | head -1)")
  src=$inner
fi

cd "$out"
rm -f ./*.o ./*.mod
for f in mod_file_units mod_main1 mod_upperair mod_surface mod_onsite mod_pbl mod_read_input mod_reports mod_misc \
         aermet; do
  gfortran -c -fcheck=all -O2 -std=f2008 -ffree-form -J"$out" "$src/$f.f90" -o "$f.o"
done
gfortran -O2 -o aermet mod_file_units.o mod_main1.o mod_upperair.o mod_surface.o mod_onsite.o mod_pbl.o \
  mod_read_input.o mod_reports.o mod_misc.o aermet.o
echo "built $out/aermet (AERMET $VERSION, $(gfortran --version | head -1))"
