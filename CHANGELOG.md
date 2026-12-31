# Changelog

## Unreleased

* `TEC` of a descending altitude range, such as `(200, 100, -50)`, was too small. The driver
  integrated the electron density from 0 km to the second number of the range, which is the lower end
  of a descending range. It now integrates to the higher end, so both orders give the same TEC. For
  2014-11-21 12 UT at 0 N, 0 E (ifx build, m^-2):

  | Altitude range | Before | Now | Ascending range |
  |---|---:|---:|---:|
  | `(200, 100, -50)` | 9.35e14 | 2.20e16 | 2.20e16 |
  | `(600, 80, -130)` | 8.96e12 | 4.45e17 | 4.45e17 |

  Only TEC of descending ranges changes, and in the raw driver output also `OARR(38)`, the percentage
  of TEC above hmF2. All other values, and all values for ascending ranges and single heights, are
  the same as in 2026.2.0. All earlier versions have this error, and so has iri2020.
  The new values are those of the unmodified IRI-2026 code, to the last printed digit when it is
  built with the compiler of the driver: `scripts/check_tec_upstream.py` compares them.
* A driver built by an earlier version is rebuilt on the next `iri2026.IRI()` call.

## 2026.2.0 - 2026-12-30

### Faster, with the same values

The driver output is byte-identical to that of 2026.1.1 for the same compiler and flags, and the
Datasets of the three examples in the README are identical to those of 2026.1.1. Time to compute
the data of these examples (ifx build, one core of a login node, best of three runs):

| Example | Points | 2026.1.1 | 2026.2.0 |
|---|---:|---:|---:|
| `iri2026.altitude` | 1 | 0.19 s | 0.02 s |
| `iri2026.latitude` | 60 | 7.0 s | 0.10 s |
| `iri2026.times` | 24 | 2.3 s | 0.09 s |

* The driver has a batch mode, `iri2026_driver --batch [f1_model]`. It reads one point per line from
  stdin (`year month day hour minute second glat glon alt_min alt_max alt_step`) and prints for
  each point the same output as the form with 11 or 12 arguments, which still works. A line can also
  give the F1 model of the point and `1` or `0` for TEC computed or not.
* A driver process stays alive between calls and is used again by all functions, until the Python
  interpreter exits. In a loop, an `IRI()` call for one height at 400 km takes about 5 ms, and 23 ms
  with a new process for each call. The results are the same. The environment variable
  `IRI2026_PERSISTENT=0` gives a new process for each call. Threads and forked or spawned child
  processes have driver processes of their own. A new process is started when the driver,
  `apf107.dat` or `ig_rz.dat` change, and after an error. A file that is replaced or rewritten
  with the same size and modification time counts as changed (rewritten in place: not on Windows).
* `timeprofile()` and `geoprofile()` send all points to one driver process and build the Dataset
  directly. Before, they started one process per point and concatenated the Datasets one by one.
  The `FutureWarning` of `xarray.concat` no longer appears.
* The TEC integration calls IRI with the switches of the quantities it does not use turned off
  (temperatures, ions, ion drift, spread F, plasma bubbles, sporadic E). It uses only the electron
  density.
* The driver reads `apf107.dat` in one step. It uses the upstream routine `readapf107` if the file
  is not in the expected format.

### Added

* `iri2026.points()` runs the model for a list of points with individual times, latitudes,
  longitudes and heights, and `iri2026.grid()` for all combinations of times, latitudes and
  longitudes. Both compute a single height or profiles and return the values of `IRI()`.
  Times with a time zone keep their clock time, as in `IRI()`, also in the time coordinate of a
  Dataset such as the one `timeprofile()` returns. A masked time raises `ValueError`.
* Keyword `tec` of `IRI()`, `timeprofile()`, `geoprofile()`, `points()` and `grid()`. With
  `tec=False` the TEC integration is left out and `TEC` is `NaN`; the other values are the same. One
  height at 30000 km then takes 2.5 ms instead of 0.40 s.
* Keyword `workers` of `timeprofile()`, `geoprofile()`, `points()` and `grid()`: the number of driver
  processes among which the points are divided (default 1). The result does not depend on it.
  With `tec=False`, 2000 points along a track at 400 km take 2.0 s with one process and 0.6 s with
  four.

### Local patches to the Fortran sources

The first two are needed so that a point in a batch does not depend on the points before it. In a
process that computes one point they do not change the output.

* `patch/iriflip.patch`: `PRIMPR` recomputed its solar flux factors only when F10.7 changed by more
  than 0.5 % and ignored changes of the 81-day mean F10.7A, so the ion densities depended on the
  previous call within the same process. It now recomputes them when either value changes.
* `patch/cira.patch`: `GLOBE7` kept `SW9` of the previous call when `SW(9)` is 0, which is the case
  before 1958-01-03 09 UT. `SW9` is now set to 1 there, its initial value.
* `patch/hmf2_speed.patch`: three caches in the Shubin hmF2 code (`model_hmF2`, `hmF2_med_SD`,
  `fun_Gk`), which return the same values as the computation.
* `patch/file_cache.patch`: the coefficients of `ccir%%.asc`, `ursi%%.asc` and `ibp_emp_coeffs.dat`
  are kept in memory after the first read. The released code read `ibp_emp_coeffs.dat` at every call
  that computes the bubble probability, and the CCIR and URSI files whenever the month or the year
  changed. The values are the same. With `tec=False`, 2000 points with random dates take 2.3 s.

### Other changes

* An altitude range with more than 1000 heights raises `ValueError`. IRI computes at most 1000
  heights per call, and the values above were not model results. An altitude range whose step has
  the wrong sign, such as `(200, 100, 10)`, has no heights and also raises `ValueError` with a clear
  message, also when the step is larger than the span, as in `(200, 101, 100)`. So does an empty
  time or latitude range.
* An altitude step that is zero, denormal in single precision or not finite is refused by Python
  with `ValueError` and by the driver with exit status 3, also when both ends of the range are equal.
* Altitude steps such as 0.1 km, for which the number of heights differs by one between single and
  double precision, no longer fail with a `ValueError` from `numpy.genfromtxt`. The number of heights
  is the one that the driver computes in single precision. The limit of 1000 heights applies to this
  number, so for example `(80, 180, 0.1)`, 1001 heights in the driver, raises `ValueError`, and
  `(80, 123, 0.043)`, 1000 heights in the driver, is computed. The driver makes the same check before
  it computes anything and stops with exit status 3, also when it is used without Python. Python
  raises `ValueError` for this status only if the driver has printed nothing.
* A latitude, longitude or altitude that is `NaN` or infinite, also in the single precision of the
  driver, raises `ValueError`. With a `NaN` latitude the model did not stop.
* Driver output that is incomplete or malformed raises `RuntimeError`.
* When the driver stops, for example at a date outside the index files, `CalledProcessError` is
  raised as before. The point at which it stopped is logged as an error and, with Python 3.11 or
  later, added to the exception as a note. The attribute `cmd` no longer contains the point.
* gfortran builds use `-O2` when neither a build type nor Fortran flags are given. Before, they were
  not optimised. In 8 of 1001 test points, profile values change by up to 6e-7 (relative); the peak
  parameters do not change. Other compilers keep their default flags.
* A driver built by an earlier version is rebuilt on the next `iri2026.IRI()` call.

## 2026.1.1 - 2026-12-29

* The foF2 storm correction no longer reads outside the table of ap indices from 1958-01-01 12 UT
  to just before 1958-01-02 12 UT. It needs 13 three-hourly ap values and `apf107.dat` starts on
  1958-01-01, but `APF` in `irifun.for` counted one day too many. The correction is now left out in
  these 24 hours (`OARR(45)` is -1), as it already was before 12 UT on the first day. The storm
  correction, NmF2, TEC and the density profile change there (NmF2 by about -6 % at 50 N, 0 E).
  Times from 1958-01-02 12 UT on are unchanged. The change is in `patch/apf.patch`.
* `APF` now returns every ap value that is in the table when the history is too short for the storm
  correction, and -1 for the others. Before, it returned none of them on 1958-01-01 before 12 UT
  and left the last five entries unset. The raw driver output for these 12 hours therefore changes:
  the ap of the current 3 hours `OARR(51)` was 0 and is now the value from `apf107.dat`, and Kp
  `OARR(83)` follows it. The Python interface does not return these two values.
* A driver built by an earlier version is rebuilt on the next `iri2026.IRI()` call.

## 2026.1.0 - 2026-12-28

### Changed: NmF1 and hmF1 follow the upstream IRI-2026 output

`NmF1` and `hmF1` are now returned exactly as the released IRI-2026 Fortran code writes them.
Version 2026.0.0 contained a local change in `irisub.for` that set both to -1 when no F1 layer
was included in the electron density profile. That change has been removed.

Example without an F1 layer in the profile (2014-11-21 12 UT, latitude -11.95, longitude -76.77):

| | 2026.0.0 | 2026.1.0 |
|---|---:|---:|
| `NmF1` (m^-3) | -1 | 2.429e11 |
| `hmF1` (km) | -1 | 0 |

At night without an F1 layer both values are now 0 instead of -1. Values are unchanged where an F1
layer is in the profile, and the profiles, TEC and the other parameters are unchanged everywhere.

Reason: the IRI developers confirmed that the upstream output is intended (IRI Working Group,
personal communication, October 2026). IRI uses two separate models, one for the critical
frequency foF1 (and so NmF1) and one for the existence of the F1 layer. `NmF1` is the foF1-model
value whether or not the layer is included in the profile.

**What to change in your code:** use `hmF1 > 0`, not `NmF1 > 0`, to test whether an F1 layer is
in the profile. To keep only the values that belong to a layer in the profile:

```python
in_profile = iono.hmF1 > 0
NmF1 = iono.NmF1.where(in_profile)  # NaN without F1 layer
NmF1 = iono.NmF1.where(in_profile, -1)  # -1 without F1 layer, as in 2026.0.0
```

The same applies to `hmF1`.

### Added

* Keyword `f1_model` of `iri2026.IRI()`, `timeprofile()`, `geoprofile()` and the `main()`
  functions of the `altitude`, `latitude` and `times` scripts, and the command-line option
  `--f1-model`. It selects the F1 layer model (IRI switches `jf(19)`, `jf(20)`): `scotto`
  (default, same as before), `ducharme`, `scotto_l` or `none`. With `none` there is no F1 layer
  in any profile, which avoids the sudden appearance of the layer between neighbouring times or
  locations, for example in ray tracing. The choice is stored in the dataset attribute `f1_model`.
* Output `F1Prob`, the F1 layer occurrence probability (0-1), from `OARR(40)`. It is `NaN` with
  `f1_model="none"`, where no probability is computed. `NmF1` is then -1 and `hmF1` is 0.
* The driver `iri2026_driver` accepts the F1 model name as an optional 12th argument. Calls with
  11 arguments work as before. `iri2026_driver --version` prints the driver version, which the
  Python code checks once per process and again if the file changes.

### Other changes

* The time and latitude plots show `NmF1` and `hmF1` only where `hmF1 > 0`.
* `scripts/compare_iri2020.py` counts F1 layers with `hmF1 > 0` for both packages.

* Python 3.10 or later is required (was 3.9). The CI tests run on Python 3.10 and 3.12.
* `irisub.for` sets `OARR(40)` to -1 when `jf(19)` and `jf(20)` are both false. The released code
  leaves it uninitialised in this case. The change is included in `patch/irisub.patch`.

A driver built from 2026.0.0 does not accept the new argument. The first `iri2026.IRI()` call after
the upgrade detects such a driver and rebuilds it once, which requires CMake, a Fortran compiler and
write access to the package directory. The old executable does not have to be deleted by hand.

* The build starts from an empty `build` directory, so a compiler path stored by an earlier build
  is not reused.
* Processes that call `iri2026.IRI()` at the same time while the driver is missing or old build it
  once. The others wait for the lock file `iri2026_driver.lock` in the package directory and then
  use the new driver.
* A driver that exists but cannot be started, for example because its runtime libraries are no
  longer available, is not rebuilt. `iri2026.IRI()` raises `iri2026.build.DriverError` with the
  message of the driver. Delete the executable to have it built again.

## 2026.0.0 - 2026-09-17

* Initial port of the iri2020 wrapper to the IRI-2026 Fortran release.
* `NmF1` and `hmF1` set to -1 when no F1 layer is in the profile, by a local `if(f1reg)` guard in
  `irisub.for` (commit b9534dd). Removed in 2026.1.0.
