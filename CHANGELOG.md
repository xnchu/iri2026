# Changelog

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
