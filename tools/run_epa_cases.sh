#!/usr/bin/env bash
# Run EPA's AERMOD test cases with a given aermod binary, in a copy of the test tree.
# Usage: tools/run_epa_cases.sh <aermod-binary> <epa-case-dir> <work-dir>
# Writes <work-dir>/times.tsv (case, seconds, exit status).
set -u
exe=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
src=$2
work=$3
rm -rf "$work"
mkdir -p "$work"
cp -R "$src/inputs" "$src/meteorology" "$work/"
mkdir -p "$work/Outputs" "$work/postfiles" "$work/plotfiles"
cd "$work/inputs"
printf "case\tseconds\tstatus\n" > ../times.tsv
for f in ./*.inp; do
  b=$(basename "$f" .inp)
  t0=$(python3 -c 'import time;print(time.time())')
  "$exe" "$f" "../Outputs/$b.out" > "../Outputs/$b.screen" 2>&1
  st=$?
  t1=$(python3 -c 'import time;print(time.time())')
  printf "%s\t%.2f\t%s\n" "$b" "$(python3 -c "print($t1-$t0)")" "$st" >> ../times.tsv
done
