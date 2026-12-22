# Test data

`csdms_names.txt` is the CSDMS Standard Names registry's `names.txt`, unchanged (3066 names, one per line), from
csdms/standard_names_registry at commit 7f971e5a003bf97d597f96cab04a3418c3037202 (2016-08-03, the registry's last
change):
https://raw.githubusercontent.com/csdms/standard_names_registry/7f971e5a003bf97d597f96cab04a3418c3037202/names.txt

MIT License, Copyright (c) 2016 Community Surface Dynamics Modeling System. `tests/test_standard_names.py` reads it
to check each name's status in `docs/standard-names.md`.
