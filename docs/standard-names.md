# Standard names

Every variable name follows the CSDMS Standard Names rules: an object, `__`, then a quantity. Words are joined with
`_`, `-` bundles a multi-word term and `~` adds an adjective after a noun. Units are never in a name. The registry
(csdms/standard_names_registry, `names.txt`) was last updated on 2016-08-03 and has few air quality names, so most
names here are new, built by the rules.

The receptor outputs of each output type come once per source group, named `<name>:<group>` (for example
`air_pollutant__mass_concentration:ALL`). The `:<group>` suffix is not part of the standard name. Which variables a
run has depends on its input file: its output types, source types and hourly background files.

Status is `registry` for a name in the registry at its last commit (pinned in `tests/data/csdms_names.txt`) and
`new` for a name built by the rules. `tests/test_standard_names.py` holds this table to the names the BMI returns
and to the registry. Every input can also be read back, so inputs are listed as `in, out`.

| BMI name | in/out | units | status | closest registry name | model variable | meaning |
|---|---|---|---|---|---|---|
| `air_pollutant__mass_concentration:<group>` | out | AERMOD's concentration units (`ug m-3` by default; `CONCUNIT`) | new | | `HRVAL` for `CONC`, summed over the group's sources into `XCH_HR` | the hour's concentration at each receptor from the group's sources, with background for groups that have it |
| `land_surface_pollutant__deposition_mass_per_area:<group>` | out | AERMOD's deposition units (`g m-2` by default; `DEPOUNIT`) | new | | `HRVAL` for `DEPOS`, summed as above | total (dry plus wet) deposition at each receptor over the hour |
| `land_surface_pollutant__dry_deposition_mass_per_area:<group>` | out | as total deposition | new | | `HRVAL` for `DDEP`, summed as above | dry deposition at each receptor over the hour |
| `land_surface_pollutant__wet_deposition_mass_per_area:<group>` | out | as total deposition | new | | `HRVAL` for `WDEP`, summed as above | wet deposition at each receptor over the hour |
| `land_surface__elevation` | out | m | registry | | `AZELEV` | terrain elevation at each receptor (`RE` pathway) |
| `receptor__hill_height_scale` | out | m | new | | `AZHILL` | each receptor's hill height scale, the terrain height that controls flow near it |
| `receptor__flagpole_height` | out | m | new | `automobile_bumper_bottom__above-ground_height` | `AZFLAG` | each receptor's height above ground |
| `source_pollutant__emission_rate` | in, out | g s-1 (or the `EMISUNIT` label's) | new | `automobile_carbon-dioxide__emission_rate` | `AQS` | emission rate of each point, volume and buoyant line source (grid 4) |
| `source_pollutant__emission_rate_per_area` | in, out | g s-1 m-2 (or the `EMISUNIT` label's) | new | | `AQS` | emission rate per unit area of each area, polygon, circular, open pit and `LINE` source (grid 5) |
| `source_pollutant__emission_rate_per_length` | in, out | g s-1 m-1 (or the `EMISUNIT` label's) | new | | `AQS` | emission rate per unit length of each `RLINE` and `RLINEXT` source (grid 6) |
| `source_flue_gas__exit_temperature` | in, out | K | new | | `ATS` | stack gas exit temperature of each `POINT` source (NaN for other sources) |
| `source_flue_gas__exit_speed` | in, out | m s-1 | new | | `AVS` | stack gas exit velocity of each `POINT` source (NaN for other sources) |
| `atmosphere_ozone__background_concentration` | in, out | the hourly ozone file's (ppb, ppm or ug m-3) | new | | `O3CONC` as read in `O3EXT` | hourly background ozone by sector, as read from `OZONEFIL` or set, before AERMOD's checks (OLM, PVMRM, TTRM, GRSM) |
| `atmosphere_nitrogen~oxides__background_concentration` | in, out | the hourly NOx file's (ppb, ppm or ug m-3, as NO2) | new | `atmosphere_air-column_nox-as-nitrogen__mass-per-area_density` | `NOXBGCONC` as read in `NOXEXT` | hourly background NOx by sector, as read from `NOX_FILE` or set, before AERMOD's checks (GRSM) |
