# Changelog

## Unreleased

- Feasibility note for a faithful BMI wrapper of AERMOD 26135 (docs/feasibility.md): where the hour loop splits,
  settable inputs and outputs, stops and global state, AERMET's onsite path for a gridded weather record, run-time
  rates, and the two limits that come from AERMOD (no NOx-to-nitrate chemistry; gas deposition only under `ALPHA`).
- Build of stock AERMOD from EPA's source at a pinned checksum, and scripts to run EPA's test cases and compare them
  with EPA's reference files.
