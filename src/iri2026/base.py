"""
iri2026: IRI-2026 International Reference Ionosphere from Python.

Updated to IRI-2026 by Xiangning Chu, Laboratory for Atmospheric and Space Physics (LASP),
University of Colorado Boulder. Derived from iri2020 by Michael Hirsch / space-physics
(https://github.com/space-physics/iri2020, MIT). IRI model: D. Bilitza and the COSPAR/URSI
IRI Working Group, https://irimodel.org.
"""

from __future__ import annotations
import subprocess
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dateutil.parser import parse
from datetime import datetime
from functools import partial
import operator
import xarray
import os
import numpy as np
import importlib.resources as impr

from ._session import Stopper, pool
from .build import DriverError, ensure_driver, is_current

SIMOUT = ["ne", "Tn", "Ti", "Te", "nO+", "nH+", "nHe+", "nO2+", "nNO+", "nCI", "nN+"]

# F1 layer models, mapped to jf(19), jf(20) in src/iri_driver.f90
F1_MODELS = ("scotto", "ducharme", "scotto_l", "none")

# IRI_SUB computes at most this number of heights per call
_MAX_HEIGHTS = 1000

# exit status of the driver for an altitude range with another number of heights
_HEIGHTS_STATUS = 3

# largest number that is finite in the single precision of the driver
_MAX_SINGLE = float(np.finfo(np.float32).max)

# smallest positive number that is not denormal in single precision; an ifx build takes smaller
# ones as 0
_MIN_SINGLE = float(np.finfo(np.float32).tiny)

__all__ = ["IRI", "F1_MODELS"]


def IRI(
    time: str | datetime,
    altkmrange: list[float],
    glat: float,
    glon: float,
    f1_model: str = "scotto",
    tec: bool = True,
) -> xarray.Dataset:
    """
    Run IRI-2026 for one time and location.

    f1_model selects the F1 layer model (IRI switches jf(19), jf(20)):

    * "scotto": Scotto et al. 1997 occurrence probability (IRI default)
    * "ducharme": Ducharme et al. 1973
    * "scotto_l": Scotto et al. 1997 with L condition
    * "none": no F1 layer

    NmF1 is the value of the foF1 model, whether or not an F1 layer is included in the
    electron density profile. The layer is in the profile where hmF1 > 0.
    With "none", NmF1 is -1, hmF1 is 0 and F1Prob is NaN.

    TEC is the integral of the electron density from 0 km to the higher end of the altitude range,
    in ascending or descending order.

    With tec=False the integration of the electron density for TEC, which can take most of the
    time, is left out and TEC is NaN. All other values are the same.

    For many times and locations see also points(), grid(), timeprofile() and geoprofile().
    """
    if isinstance(time, str):
        time = parse(time)

    profiles, oarr = _run([(time, glat, glon)], altkmrange, f1_model, tec)

    return _point_dataset(profiles[0], oarr[0], time, glat, glon, f1_model)


def _run(
    points: Sequence[tuple[datetime, float, float]],
    altkmrange: Sequence[float] | None,
    f1_model: str,
    tec: bool = True,
    workers: int = 1,
    heights: Sequence[float] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Run the driver for all points (time, glat, glon), with the same altitudes, or for
    altkmrange=None with one height for each point.

    Returns the profiles [point, height, 12] (altitude and the quantities of SIMOUT) and
    OARR [point, 100]. With tec=False the TEC in OARR is NaN.
    """
    if f1_model not in F1_MODELS:
        raise ValueError(f"f1_model must be one of {', '.join(F1_MODELS)}; got {f1_model!r}")
    if operator.index(workers) < 1:
        raise ValueError(f"workers must be at least 1; got {workers}")
    if not points:
        raise ValueError("no points to compute: the time or latitude range is empty")

    ranges: Sequence[Sequence[float]]
    if altkmrange is not None:
        assert len(altkmrange) == 3, "altitude (km) min, max, step"
        _check_finite("altkmrange", *altkmrange)
        _check_heights(altkmrange)
        ranges = [altkmrange] * len(points)
    else:
        assert heights is not None and len(heights) == len(points)
        _check_finite("alt_km", *heights)
        ranges = [(h, h, 1.0) for h in heights]

    lines = []
    for (time, glat, glon), alt in zip(points, ranges):
        assert isinstance(glat, (int, float)) and isinstance(
            glon, (int, float)
        ), "glat, glon is scalar"
        _check_finite("glat", glat)
        _check_finite("glon", glon)
        values = (time.year, time.month, time.day, time.hour, time.minute, time.second)
        lines.append(" ".join(str(v) for v in (*values, glat, glon, *alt)))

    try:
        profiles, oarr = _run_driver(lines, f" {f1_model} {int(bool(tec))}\n", workers)
    except subprocess.CalledProcessError as e:
        # The check above gives the same count, unless a compiler rounds in another way. The
        # driver makes its check at the first point, before it prints anything: after output
        # the status has another cause, for example an error in the runtime library.
        if altkmrange is None or e.returncode != _HEIGHTS_STATUS or (e.output or "").strip():
            raise
        raise ValueError(_heights_message(altkmrange, "none or too many")) from e
    if not tec:
        oarr[:, 36] = np.nan  # OARR(37), -1 in the output

    return profiles, oarr


def _run_driver(lines: list[str], options: str, workers: int) -> tuple[np.ndarray, np.ndarray]:
    """
    Send the points (11 numbers, see _failed_point) with the same options to the driver, in
    contiguous parts to that many processes, and return profiles and OARR, see _run().
    """
    iri_name = "iri2026_driver"
    if os.name == "nt":
        iri_name += ".exe"

    npoint = len(lines)
    workers = min(workers, npoint)
    bounds = [npoint * i // workers for i in range(workers + 1)]
    parts = list(zip(bounds[:-1], bounds[1:]))
    stopper = Stopper()

    with (
        impr.as_file(impr.files(__package__).joinpath(iri_name)) as exe,
        impr.as_file(impr.files(__package__).joinpath("data")) as data_path,
    ):
        # build the driver if it is missing or from an incompatible version
        if not _is_current(exe):
            # Windows does not replace the file of a running program
            pool.close_idle()
        ensure_driver(exe)

        text = [line + options for line in lines]
        logging.info("%s --batch\n%s", exe, "".join(text))

        def run(first: int, last: int) -> tuple[np.ndarray, np.ndarray]:
            return pool.run(exe, data_path, text[first:last], _parse_reply, stopper)

        def collect(results) -> list[tuple[np.ndarray, np.ndarray]]:
            """the first error in the order of the points is raised, for any number of workers"""
            out = []
            for (first, last), result in zip(parts, results):
                try:
                    out.append(result())
                except subprocess.CalledProcessError as e:
                    note = _failed_point(e, lines[first:last], first, npoint)
                    logging.error(note)
                    if hasattr(e, "add_note"):  # Python 3.11
                        e.add_note(note)
                    raise
            return out

        if workers == 1:
            out = collect([partial(run, 0, npoint)])
        else:
            with ThreadPoolExecutor(workers) as executor:
                try:
                    out = collect([executor.submit(run, *part).result for part in parts])
                except BaseException:
                    # the other parts are not needed, do not wait for them
                    stopper.stop()
                    raise

    if workers == 1:
        return out[0]
    if len({p.shape[1] for p, _ in out}) != 1:
        raise RuntimeError("the IRI driver returned different numbers of heights")
    return np.concatenate([p for p, _ in out]), np.concatenate([o for _, o in out])


def _is_current(exe) -> bool:
    try:
        return is_current(exe)
    except DriverError:  # ensure_driver() decides
        return False


def _parse_reply(output: list[str], npoint: int) -> tuple[np.ndarray, np.ndarray]:
    if logging.getLogger().isEnabledFor(logging.DEBUG):
        logging.debug("%s", "".join(output))
    if not any(output):
        raise RuntimeError("IRI failed to run correctly--gave empty text output")

    return _parse_output(output, npoint)


def _check_finite(name: str, *values: float) -> None:
    """With NaN the model does not stop, and a number that is infinite for the driver is as bad"""
    for v in values:
        if not abs(v) <= _MAX_SINGLE:
            raise ValueError(f"{name} must be finite; got {v}")


def _check_heights(altkmrange: Sequence[float]) -> None:
    """The number of heights as computed by run_point in src/iri_driver.f90, in single precision"""
    start, stop, step = (np.float32(v) for v in altkmrange)
    if not _MIN_SINGLE <= abs(step) <= _MAX_SINGLE:
        raise ValueError(
            "altitude step must be finite, and not zero or too small in single precision; "
            f"got {altkmrange[2]}"
        )
    with np.errstate(over="ignore", under="ignore"):
        span = stop - start
        steps = float(span / step)
    # The signs are compared, not only the quotient: that of a small span and a very large step of
    # the other sign is -0.
    wrong_sign = bool(span != 0 and (span > 0) != (step > 0))
    if wrong_sign or not 0 <= steps < _MAX_HEIGHTS:
        nalt: int | str = "too many"
        if wrong_sign or steps < 0:
            nalt = "no"
        elif np.isfinite(steps):
            nalt = int(steps) + 1
        raise ValueError(_heights_message(altkmrange, nalt))


def _heights_message(altkmrange: Sequence[float], nalt: int | str) -> str:
    return (
        f"altitude (km) min, max, step {', '.join(map(str, altkmrange))} gives {nalt} heights; "
        f"IRI computes 1 to {_MAX_HEIGHTS} heights per call"
    )


def _failed_point(
    e: subprocess.CalledProcessError, lines: list[str], first: int, npoint: int
) -> str:
    """
    Message with the input line where the model stopped. The driver has printed the complete
    output of the points before it. The lines are those of the points from number first (from 0)
    on, of npoint points.
    """
    msg = f"the IRI driver stopped with exit status {e.returncode}"
    # A negative status is a signal, which can lose output
    if e.output is None or e.returncode < 0:
        return msg
    rows = [len(line.split()) for line in e.output.splitlines() if line.strip()]
    done = rows.count(100)
    if done >= len(lines) or (rows and rows[-1] != 100):
        return msg
    return (
        f"{msg} at point {first + done + 1} of "
        f"{npoint} (year month day hour minute second glat glon alt_min alt_max alt_step): "
        f"{lines[done].strip()}"
    )


def _parse_output(text: str | list[str], npoint: int) -> tuple[np.ndarray, np.ndarray]:
    """
    Driver output to arrays, see _run(). For each point the driver prints one row with 12 values
    per height, an empty line and one row with the 100 values of OARR. The text can be in pieces
    that end after a point.
    """
    msg = "bad text data output format from the IRI driver: "
    # one array per point: lists of all values would need several times the memory
    profiles: list[np.ndarray] = []
    oarr: list[np.ndarray] = []
    rows: list[list[float]] = []

    pieces = [text] if isinstance(text, str) else text
    for line in (line for piece in pieces for line in piece.splitlines()):
        try:
            row = [float(x) for x in line.split()]
        except ValueError as e:
            raise RuntimeError(f"{msg}{e}") from e

        if len(row) == 12:
            rows.append(row)
        elif len(row) == 100:
            profiles.append(np.array(rows))
            oarr.append(np.array(row))
            rows = []
        elif row:
            raise RuntimeError(f"{msg}row with {len(row)} values")

    if rows or len(oarr) != npoint:
        raise RuntimeError(f"{msg}{len(oarr)} complete points instead of {npoint}")
    nalt = {len(p) for p in profiles}
    if len(nalt) != 1 or 0 in nalt:
        raise RuntimeError(f"{msg}number of heights per point {sorted(nalt)}")

    return np.stack(profiles), np.stack(oarr)


def _variables(
    profiles: np.ndarray, oarr: np.ndarray, profile_dims: tuple, parameter_dims: tuple
) -> tuple[dict, dict]:
    """
    Dataset variables of the profiles [..., 12] and of the parameters from OARR [..., 100].

    OARR indices below are 0-based (Fortran OARR(n) -> oarr[..., n-1]); see the OARR
    table at the top of IRI_SUB in src/irisub.for (IRI-2026).
    """

    def prob(x: np.ndarray) -> np.ndarray:
        """occurrence probability in [0, 1]; negative means not computed -> NaN"""
        return np.where(x >= 0, x, np.nan)

    # OARR(1:6), as returned by the Fortran code. NmF1 is the foF1-model value even when no F1
    # layer is in the profile (-1 with f1_model "none"); hmF1 > 0 tells whether the layer is in
    # the profile.
    names = ["NmF2", "hmF2", "NmF1", "hmF1", "NmE", "hmE"]
    par = {p: oarr[..., i].copy() for i, p in enumerate(names)}

    par["TEC"] = oarr[..., 36].copy()  # OARR(37), filled by IRITEC in the driver
    par["EqVertIonDrift"] = oarr[..., 43].copy()  # OARR(44) m/s
    par["foF2"] = oarr[..., 99].copy()  # OARR(100), local patch in irisub.for
    # OARR(40) F1 layer probability, -1 with f1_model "none" (local patch in irisub.for)
    par["F1Prob"] = prob(oarr[..., 39])
    # new in IRI-2026: occurrence probabilities in [0, 1]; the Fortran code returns
    # -1 when the model is not applicable (e.g. bubbles: daytime or |glat| > 45),
    # which is reported as NaN here.
    par["EsProb"] = prob(oarr[..., 90])  # OARR(91) sporadic-E probability
    par["BubbleProb"] = prob(oarr[..., 91])  # OARR(92) IBP-2023 bubble probability

    return (
        {k: (profile_dims, profiles[..., i].copy()) for i, k in enumerate(SIMOUT, start=1)},
        {k: (parameter_dims, v) for k, v in par.items()},
    )


def _point_dataset(
    profile: np.ndarray, oarr: np.ndarray, time: datetime, glat: float, glon: float, f1_model: str
) -> xarray.Dataset:
    """Dataset of one point"""
    prof, par = _variables(profile, oarr[np.newaxis], ("alt_km",), ("time",))
    iono = xarray.Dataset(
        prof,
        coords={"time": [time], "alt_km": profile[:, 0], "glat": glat, "glon": glon},
        # OARR(41) F10.7 daily, OARR(52) daily ap
        attrs={"f107": oarr[40], "ap": oarr[51], "f1_model": f1_model},
    )
    return iono.assign(par)
