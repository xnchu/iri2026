# IRI-2026 ionosphere model from Python

Python interface to the International Reference Ionosphere (IRI) **IRI-2026** model
(Fortran release from <https://irimodel.org/IRI-2026/>).
A Fortran compiler is required to build the IRI-2026 code.

This package is a port of the [iri2020](https://github.com/space-physics/iri2020) wrapper
to the IRI-2026 Fortran sources. The repository layout, the "build-on-run" CMake technique,
the command-line driver, the xarray API, the plotting scripts and the tests are kept;
the model, its data files and the tests' expected values are those of IRI-2026.
See [Authors and acknowledgements](#authors-and-acknowledgements).

The project home is <https://github.com/xnchu/iri2026> (this URL may change; it is
also set in `pyproject.toml` and `src/iri2026/CMakeLists.txt`).

Changes between versions are listed in [CHANGELOG.md](./CHANGELOG.md). Version 2026.1.0 changes the
values of `NmF1` and `hmF1` when no F1 layer is in the profile. Version 2026.1.1 leaves out the
foF2 storm correction before 1958-01-02 12 UT, where the ap history is too short. Version 2026.2.0
is faster and returns the same values as 2026.1.1 for the same compiler and flags.

## Install

Prerequisites

* Fortran compiler--any modern Fortran compiler will do. Here's how to get Gfortran:
  * Linux: `apt install gfortran`
  * Mac: `brew install gcc`
  * Windows Subsystem for Linux
* CMake >= 3.14

Install from a clone:

```sh
git clone https://github.com/xnchu/iri2026

pip install -e iri2026/
```

or with [uv](https://docs.astral.sh/uv/):

```sh
uv pip install -e "iri2026/[tests,lint]"
```

This Python wrapper of IRI-2026 uses the build-on-run technique of iri2020.
On the first `iri2026.IRI()` call the Fortran code is built into the executable
`iri2026_driver` next to the package. Later calls reuse it. After an upgrade, a driver from an
incompatible version is rebuilt automatically on the next call. Processes that start at the same
time build the driver once. On Windows, end other Python processes that have used iri2026 before the
driver is rebuilt or deleted, because a running driver locks its file.

If you have errors about building on the first run, ensure that your Fortran compiler is
specified in environment variable `FC`--this is what most build systems use to indicate the
desired Fortran compiler (name or full path).

If the driver exists but cannot be started (for example after the compiler's runtime libraries
have moved), `iri2026.IRI()` raises `iri2026.build.DriverError` with the message of the driver.
Delete `src/iri2026/iri2026_driver` (or the file named in the message) and it is built again on
the next call.

## Usage

* Altitude Profile: plot density and temperatures vs altitude

  ```sh
  python -m iri2026.altitude 2003-11-21T12 -11.95 -76.77
  ```

  ![image](./figures/iri_altitude.png)
* Latitude profile: plot densities and height at the peak of F2, F1, and E regions vs geographic latitude

  ```sh
  python -m iri2026.latitude 2004-11-21T17 -76.77
  ```

  ![image](./figures/iri_latitude.png)
* Time profile: plot densities and height at the peak of F2, F1, and E regions vs UTC

  ```sh
  python -m iri2026.times 2014-11-21 2014-11-22 1 -11.95 -76.77
  ```

  ![image](./figures/iri_time_plasma.png)

  ![image](./figures/iri_time_tec.png)

From Python:

```python
import iri2026

iono = iri2026.IRI("2015-12-13T10", (100, 1000, 10), 65.1, -147.5)
print(iono.NmF2.item(), iono.hmF2.item(), iono.foF2.item())
print(iono["ne"])  # electron density profile, m^-3
```

`iono` is an `xarray.Dataset` with the altitude profiles
`ne, Tn, Ti, Te, nO+, nH+, nHe+, nO2+, nNO+, nCI, nN+` (m^-3, K), the scalar parameters
`NmF2, hmF2, NmF1, hmF1, NmE, hmE, TEC, EqVertIonDrift, foF2`, the F1 layer occurrence
probability `F1Prob` (0-1, see [F1 layer](#f1-layer)) and, new in IRI-2026,
`EsProb` (sporadic-E occurrence probability, 0-1) and `BubbleProb` (IBP-2023 plasma
bubble occurrence probability, 0-1). `EsProb` and `BubbleProb` are `NaN` when the model does not
apply (bubbles: daytime local time or |latitude| > 45 deg). The attributes `f107` and
`ap` hold the daily F10.7 and daily ap actually used; `f1_model` holds the F1 layer model.
The altitude range `(min, max, step)` can have at most 1000 heights, the limit of IRI; a larger
number raises `ValueError`. The limit applies to the number of heights that the driver computes in
single precision, so `(80, 180, 0.1)` with 1001 heights also raises it. So does a step of zero or of
the wrong sign, such as `(200, 101, 100)`; a descending range needs a negative step. A latitude,
longitude or altitude that is `NaN` or infinite raises `ValueError` too.

`TEC` (m^-2) is the electron density integrated from 0 km to the higher end of the altitude range,
for ascending and descending ranges. The lower end and the step have no effect on it:
`(100, 220, 50)` gives the heights 100, 150 and 200 km and the TEC up to 220 km. For a single height
it is the electron content below that height. The integration has steps of 0.1 km, so the upper
limit is resolved to 0.1 km.

`iri2026.timeprofile()` computes a time series at one location and `iri2026.geoprofile()` a
latitude profile at one height, as in the scripts above.

### Lists of points and grids

`iri2026.points()` runs the model for a list of points, for example along a satellite track. `time`,
`glat`, `glon` and `alt_km` are sequences of the same length or single values, which are used for all
points:

```python
import numpy as np

time = np.datetime64("2014-11-21T00:00", "s") + 60 * np.arange(90)
glat = np.linspace(-80, 80, 90)
iono = iri2026.points(time, glat, 120.0, alt_km=450)
print(iono["ne"])  # dimension "point"
```

`iri2026.grid()` runs all combinations of times, latitudes and longitudes, for example for a map:

```python
iono = iri2026.grid(
    ["2014-11-21T00", "2014-11-21T12"], np.arange(-90, 91, 10), np.arange(-180, 180, 10), alt_km=300
)
iono["ne"].sel(time="2014-11-21T12").plot()  # dimensions (time, glat, glon)
```

Both take either `alt_km`, one height, or `altkmrange=(min, max, step)`, which gives profiles with
the additional dimension `alt_km`. The variables are those of `IRI()`, with the same values as
`IRI()` returns for each point. `f107` and `ap` are variables here, not attributes. Times are
`datetime` objects, ISO strings, `numpy.datetime64` or pandas Timestamps. As in `IRI()`, a time zone
is not converted: the clock time is used as UT. This also holds for a time coordinate with a time
zone, such as `prof.time` of a `timeprofile()` result. xarray removes the time zone from a single
element (`prof.time[0]`) and from `prof.time.values` and gives the time in UTC, so pass the
coordinate or a part of it (`prof.time[:1]`).

### Speed

* **`tec=False`** (all functions) leaves out the integration of the electron density for TEC, which
  is most of the work for high altitudes and for profiles. `TEC` is then `NaN`; all other values are
  the same.
* **`workers=N`** (`timeprofile`, `geoprofile`, `points`, `grid`) divides the points among N driver
  processes. The result is the same for any N. The default is 1.
* **The driver process stays alive.** The first call starts `iri2026_driver --batch` (described at
  the top of [iri_driver.f90](./src/iri2026/src/iri_driver.f90)), which reads the indices files once.
  Later calls send their points to the same process, so a loop over `IRI()` does not start a process
  for each call. The driver starts every point from the same state, so the results are the same as
  with a new process. The process stays until the Python interpreter exits. Threads and `workers`
  that run at the same time each have a process of their own, and so do the child processes of
  `multiprocessing`. A new process is started after an error, and when the driver or the indices files
  `apf107.dat` and `ig_rz.dat` change. Set the environment variable `IRI2026_PERSISTENT=0` to start a
  new process for each call and end it afterwards. The idle driver is a child process of Python: a
  program that calls `os.wait()` until no child process is left waits for it, which
  `IRI2026_PERSISTENT=0` avoids. With Python 3.11 or later on Linux and macOS the driver has its own
  process group, so a signal sent to the process group of Python does not reach it. It ends when
  Python ends.

Time with an ifx build on a shared login node, best of several runs:

| Request | default | `tec=False` | `tec=False, workers=4` |
|---|---:|---:|---:|
| `IRI()`, one height at 400 km, in a loop, per call | 4.9 ms | 2.6 ms | |
| the same with `IRI2026_PERSISTENT=0` | 23 ms | 19 ms | |
| `IRI()`, one height at 2000 km (night) | 33 ms | 1.9 ms | |
| `IRI()`, one height at 30000 km (night) | 0.40 s | 2.5 ms | |
| `points()`, 2000 points along a track at 400 km, one day | 6.3 s | 2.0 s | 0.6 s |
| `points()`, 2000 points at 400 km, random dates from 1990 to 2024 | 7.8 s | 2.3 s | 0.7 s |
| `points()`, 500 profiles from 80 to 1000 km, 93 heights | 8.2 s | 1.2 s | 0.4 s |
| `grid()`, 19 x 36 points at 300 km | 1.3 s | 0.8 s | 0.3 s |
| `timeprofile()`, 30 days hourly, 6 heights from 100 to 200 km | 0.75 s | 0.45 s | 0.16 s |

`IRI()` takes about 1 ms per call to build its Dataset, so `points()` is faster than a loop over
`IRI()`.

### F1 layer

IRI uses two separate models for the F1 layer: one for the critical frequency foF1, which gives
`NmF1`, and one that decides whether an F1 layer is included in the electron density profile.
The keyword `f1_model` selects the second one:

| `f1_model` | jf(19) | jf(20) | F1 layer model |
|---|---|---|---|
| `"scotto"` (default) | true | true | Scotto et al. 1997 occurrence probability |
| `"ducharme"` | false | true | Ducharme et al. 1973 |
| `"scotto_l"` | true | false | Scotto et al. 1997 with L condition |
| `"none"` | false | false | no F1 layer |

```python
iono = iri2026.IRI("2014-11-21T16", (100, 1000, 10), -11.95, -76.77, f1_model="none")
```

The command-line scripts have the same option:

```sh
python -m iri2026.altitude 2014-11-21T16 -11.95 -76.77 --f1-model none
```

**Use `hmF1 > 0` to test whether an F1 layer is in the profile.** `NmF1` and `hmF1` are returned
as the IRI Fortran code writes them:

| Case | `NmF1` | `hmF1` |
|---|---|---|
| F1 layer in the profile | peak density (m^-3) | peak height (km) |
| no F1 layer in the profile, solar zenith angle below 90 deg | foF1-model value, positive | 0 |
| no F1 layer in the profile, solar zenith angle above 90 deg | 0 | 0 |
| `f1_model="none"` | -1 | 0 |

`NmF1 > 0` is therefore not a test for the layer. `iono.NmF1.where(iono.hmF1 > 0)` keeps only the
values that belong to a layer in the profile; the plotting functions do the same.

`F1Prob` is the probability from the selected model (`OARR(40)`). A layer needs `F1Prob >= 0.5`,
but this alone is not sufficient: IRI also omits the layer if `NmF1 < 1.2 NmE`,
`NmF1 > 0.8 NmF2`, `NmF1` is below the density at the top of the E valley, or no height is found
for the peak. With `"ducharme"` the value is either 0 or 1. With `"none"` no
probability is computed. The driver then prints -1 for `OARR(40)` and `F1Prob` is `NaN`.

With the first three models the F1 layer can appear or disappear between neighbouring times or
locations, which changes the profile between the E and F2 peaks abruptly. `f1_model="none"` avoids
this and is the option for uses such as ray tracing that need a smooth variation.

### Setting JF flags

IRI has 50 [logical switches](https://irimodel.org/IRI-Switches-options.pdf) stored in the
array `JF`. The driver [iri_driver.f90](./src/iri2026/src/iri_driver.f90) uses the IRI-2026
recommended set from the comment block of `IRI_SUB` in `irisub.for`
(`jf(4,5,6,23,30,33,35,39,40,47) = .false.`, all others `.true.`) with two wrapper choices
inherited from iri2020: `jf(22) = .false.` (ion densities in m^-3 rather than percent) and
`jf(34) = .false.` (no console messages). The F1 layer switches `jf(19)` and `jf(20)` are set with
the keyword `f1_model` (see [F1 layer](#f1-layer)). To change another switch, edit the driver and delete
`src/iri2026/iri2026_driver` so that it is rebuilt on the next run. The IRI Working Group asks
that non-default switch settings be stated in publications.

## What's new in IRI-2026

Relative to the IRI-2020 code shipped with iri2020 (irisub.for version 2020.02), the IRI-2026
release (irisub.for 2026.04, irifun.for 2026.05) contains, from the change logs and headers
of the Fortran sources:

* **IBP-2023 plasma bubble probability model** (`IBPEMP, IBPFOU, IBPLOD`, coefficients in
  `ibp_emp_coeffs.dat`, switch `jf(38)`, output `OARR(92)` -> `BubbleProb`).
  Stolle, C., T. A. Siddiqui, L. Schreiter et al., An empirical model of the occurrence rate
  of low latitude post-sunset plasma irregularities derived from CHAMP and Swarm magnetic
  observations, Space Weather, 22, e2023SW003809, doi:10.1029/2023SW003809, 2023.
* **Sporadic-E occurrence probability** (`ESPROB`, switches `jf(45), jf(46)`, output
  `OARR(91)` -> `EsProb`): empirical spherical-harmonics model of Es occurrence from radio
  occultation data 2001-2023, optionally with F10.7 and Kp dependence.
* **New electron temperature model Te-TBPS-2026** (`ELTEO` and helpers; the IRI-2020 routine
  `ELTEIK` and its helpers were removed). Te at 310, 415, 580, 850, 1400 and 2000 km from
  satellite measurements with solar activity (PF10.7) dependence (`jf(42)`). Expect Te above
  about 350 km to differ from IRI-2020.
* **Hartley et al. (2023) plasmasphere model** (`HARDEN`, switch `jf(49)`: `.true.` = Ozhogin
  model (default), `.false.` = Hartley), plasmapause option `jf(50)`; the Ne upper boundary
  `HNEE` is now 30 000 km.
* **Ion temperature Truhlik-2021** (`jf(48)`): Truhlík, V., D. Bilitza, D. Kotov, M. Shulha,
  L. Třísková, A Global Empirical Model of the Ion Temperature in the Ionosphere for the
  International Reference Ionosphere, Atmosphere 12, 1081, doi:10.3390/atmos12081081, 2021.
* **IGRF-14 coefficients**: `dgrf2020.dat`, `igrf2025.dat`, `igrf2025s.dat` (`igrf.for`).
* Bottomside and F1 corrections in IRI-2020 versions 2020.24 / 2020.25 (Nov-Dec 2024):
  B1 limit 1.2, `HZ = 2(HF1+hst)/3`, F1 layer omitted if `NmF1 < 1.2 NmE` or
  `NmF1 > 0.8 NmF2` or `NmF1 < XE2(HEF)`, Ne(h) capped at NmF2 above hmF2. These change the
  electron density between the E and F2 peaks in some conditions.
* NmF1 and hmF1 (`OARR(3:4)`) are written even when no F1 layer is in the profile. NmF1 is then
  the foF1-model value (0 at night) and hmF1 is 0, whereas IRI-2020 returned -1 for both. The
  IRI developers confirmed that this is intended (IRI Working Group, personal communication,
  October 2026). See [F1 layer](#f1-layer). The fill value of most other unused `OARR` slots is -1.

The comparison of this package with iri2020 over 2000-2019 is documented in
[docs/comparison_iri2020.md](./docs/comparison_iri2020.md) and
[figures/compare_iri2020.png](./figures/compare_iri2020.png).

## Data files

`src/iri2026/data/` holds every file the Fortran code reads (CCIR and URSI coefficients,
Shubin hmF2 coefficients, IGRF coefficients, IBP-2023 coefficients, and the indices files).
[data/README.md](./src/iri2026/data/README.md) lists each group with its source and the
download date (2026-09-16).

`ig_rz.dat` and `apf107.dat`
([format](https://irimodel.org/indices/IRI-Format-indices-files.pdf)) are
[regularly updated](https://irimodel.org/indices/) by the IRI team. Refresh them with

```sh
python scripts/update_indices.py
```

which downloads from irimodel.org with a browser user agent (the site rejects the default
`urllib`/`curl` agent) and falls back to the daily-updated ECHAIM mirror. A date beyond the
range of `ig_rz.dat` raises `subprocess.CalledProcessError` from the driver's
`ERROR STOP IG_RZ.DAT out of date index range`. The point at which the driver stopped is logged as
an error and, with Python 3.11 or later, added to the exception as a note.

## Local modifications of the Fortran sources

`patch/irisub.patch` stores foF2 in `OARR(100)` (as iri2020 did) and sets two probabilities to -1
when they are not computed. These are the bubble probability when the IBP model is skipped and the
F1 layer probability when `jf(19)` and `jf(20)` are both false. `patch/stop.patch` replaces
silent messages on missing data files or an out-of-range date with `error stop`, and sends
messages to stderr. `patch/apf.patch` corrects the check for sufficient ap history in `APF`, which
read outside the index table on 1958-01-01 and 1958-01-02, and makes `APF` return the ap values
that are in the table when the history is too short.

Two patches make the result of a point independent of the points computed before it in the same
process. `patch/iriflip.patch` makes `PRIMPR` recompute its solar flux factors whenever F10.7 or its
81-day mean changes; the released code did so only when F10.7 changed by more than 0.5 %.
`patch/cira.patch` sets `SW9` in `GLOBE7` when `SW(9)` is 0 (before 1958-01-03 09 UT), where the
released code kept the value of the previous call.

Two patches save time and return the same values as the released code. `patch/hmf2_speed.patch`
adds three caches to the Shubin hmF2 code. `patch/file_cache.patch` keeps the coefficients of
`ccir%%.asc`, `ursi%%.asc` and `ibp_emp_coeffs.dat` in memory after the first read; the released
code read `ibp_emp_coeffs.dat` again at every call that computes the bubble probability, and the
CCIR and URSI files whenever the month or the year changed. A process therefore does not notice a
change of these files after it has read them. The output for a single point is the same with and
without these four patches.

Everything else is the pristine IRI-2026 release; `irirtam.for` (real-time IRI) is not
included because nothing in the model calls it.

## Authors and acknowledgements

* This package was updated to IRI-2026 by **Xiangning Chu, Laboratory for Atmospheric and
  Space Physics (LASP), University of Colorado Boulder** (<xiangning.chu@lasp.colorado.edu>).
* It is derived from the [iri2020](https://github.com/space-physics/iri2020) Python/Matlab
  wrapper by Michael Hirsch and the space-physics organisation (MIT licensed,
  doi:10.5281/zenodo.240895). The wrapper design, build-on-run technique, driver, xarray API,
  plots and tests are theirs.
* The IRI model itself is developed by Dieter Bilitza and the COSPAR/URSI IRI Working Group
  (<https://irimodel.org>). Please cite Bilitza, D., M. Pezzopane, V. Truhlik, D. Altadill,
  B. W. Reinisch, A. Pignalberi, The International Reference Ionosphere model: A review and
  description of an ionospheric benchmark, Reviews of Geophysics, 60, e2022RG000792,
  doi:10.1029/2022RG000792, 2022, and the IRI-2026 release (<https://irimodel.org/IRI-2026/>),
  and follow the IRI request to state any non-default JF switches in publications.

## License

The Python wrapper, driver and build files are MIT licensed ([LICENSE](./LICENSE)).
The IRI Fortran sources and coefficient files are distributed under the IRI license,
reproduced verbatim in [LICENSE-IRI.txt](./LICENSE-IRI.txt), which requires acknowledging
the IRI Working Group and citing the paper describing the model version used.
