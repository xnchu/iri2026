"""
iri2026: IRI-2026 International Reference Ionosphere from Python.

Updated to IRI-2026 by Xiangning Chu, Laboratory for Atmospheric and Space Physics (LASP),
University of Colorado Boulder. Derived from iri2020 by Michael Hirsch / space-physics
(https://github.com/space-physics/iri2020, MIT). IRI model: D. Bilitza and the COSPAR/URSI
IRI Working Group, https://irimodel.org.
"""

from __future__ import annotations
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from dateutil.parser import parse
import numpy as np
import xarray

from .base import _run, _variables

__all__ = ["points", "grid"]


def points(
    time,
    glat,
    glon,
    *,
    alt_km=None,
    altkmrange: Sequence[float] | None = None,
    f1_model: str = "scotto",
    tec: bool = True,
    workers: int = 1,
) -> xarray.Dataset:
    """
    Run IRI-2026 for a list of points, for example along a satellite track.

    time, glat, glon
        One value or a sequence of N values each. A single value is used for all points. Times are
        datetime, ISO strings, numpy.datetime64 or pandas Timestamps. As in IRI(), year to second
        are used as UT: a time zone is not converted, and the time coordinate of the result has
        none. The model ignores fractions of a second.
    alt_km
        One height for each point (km), a single value or a sequence of N values.
    altkmrange
        Altitude min, max, step (km) of a profile, the same for all points. Exactly one of alt_km
        and altkmrange must be given.
    f1_model, tec
        See IRI().
    workers
        Number of driver processes among which the points are divided. The result is the same.

    Returns a Dataset with the variables of IRI(), F10.7 (f107) and daily ap (ap) along the
    dimension "point". With altkmrange the profile variables also have the dimension "alt_km". The
    values are those of IRI() for the same point; a single height is the range (h, h, 1).
    alt_km is the altitude as printed by the driver, with three decimals.
    """
    _one_altitude(alt_km, altkmrange)
    args = {"time": _times(time), "glat": _numbers("glat", glat), "glon": _numbers("glon", glon)}
    if alt_km is not None:
        args["alt_km"] = _numbers("alt_km", alt_km)

    length = {k: v.size for k, v in args.items() if v.ndim == 1}
    if len(set(length.values())) > 1:
        raise ValueError(f"time, positions and altitudes differ in length: {length}")
    n = next(iter(length.values()), 1)
    if n == 0:
        raise ValueError("no points to compute: the input is empty")
    t, lat, lon, *heights = (np.broadcast_to(v, n).tolist() for v in args.values())

    profiles, oarr = _run(
        list(zip(t, lat, lon)), altkmrange, f1_model, tec, workers, *(heights or [None])
    )

    coords: dict[str, Any] = {
        "time": ("point", _datetime64(t)),
        "glat": ("point", lat),
        "glon": ("point", lon),
    }
    if altkmrange is None:
        coords["alt_km"] = ("point", profiles[:, 0, 0])
        prof, par = _variables(profiles[:, 0], oarr, ("point",), ("point",))
    else:
        coords["alt_km"] = profiles[0, :, 0]
        prof, par = _variables(profiles, oarr, ("point", "alt_km"), ("point",))

    # OARR(41) F10.7 daily, OARR(52) daily ap
    indices = {"f107": ("point", oarr[:, 40].copy()), "ap": ("point", oarr[:, 51].copy())}
    return xarray.Dataset({**prof, **par, **indices}, coords, {"f1_model": f1_model})


def grid(
    time,
    glat,
    glon,
    *,
    alt_km: float | None = None,
    altkmrange: Sequence[float] | None = None,
    f1_model: str = "scotto",
    tec: bool = True,
    workers: int = 1,
) -> xarray.Dataset:
    """
    Run IRI-2026 for all combinations of times, latitudes and longitudes, for example for a map.

    time, glat and glon are one value or a sequence each; the times are as in points().
    alt_km is one height (km), altkmrange the altitude min, max, step (km) of a profile. Exactly
    one of them must be given. f1_model, tec and workers are as in points().

    Returns a Dataset with the variables of IRI() and the dimensions (time, glat, glon), also if
    there is only one value. With altkmrange the profile variables have the additional dimension
    "alt_km", with alt_km this is a scalar coordinate. F10.7 (f107) and daily ap (ap) have the
    dimension "time". The values are those of IRI() for the same point.
    """
    _one_altitude(alt_km, altkmrange)
    t = np.atleast_1d(_times(time)).tolist()
    lat = np.atleast_1d(_numbers("glat", glat)).tolist()
    lon = np.atleast_1d(_numbers("glon", glon)).tolist()
    shape = (len(t), len(lat), len(lon))
    if 0 in shape:
        raise ValueError(
            "no points to compute: {} times, {} latitudes, {} longitudes".format(*shape)
        )
    heights = None
    if alt_km is not None:
        h = _numbers("alt_km", alt_km)
        if h.ndim != 0:
            raise ValueError("alt_km of grid() is a single height; use altkmrange for several")
        heights = [h.item()] * (shape[0] * shape[1] * shape[2])

    profiles, oarr = _run(
        [(i, j, k) for i in t for j in lat for k in lon],
        altkmrange,
        f1_model,
        tec,
        workers,
        heights,
    )
    profiles = profiles.reshape(*shape, *profiles.shape[1:])
    oarr = oarr.reshape(*shape, -1)

    dims = ("time", "glat", "glon")
    coords: dict[str, Any] = {"time": _datetime64(t), "glat": lat, "glon": lon}
    if altkmrange is None:
        coords["alt_km"] = profiles[0, 0, 0, 0, 0]
        prof, par = _variables(profiles[:, :, :, 0], oarr, dims, dims)
    else:
        coords["alt_km"] = profiles[0, 0, 0, :, 0]
        prof, par = _variables(profiles, oarr, (*dims, "alt_km"), dims)

    # OARR(41) F10.7 daily, OARR(52) daily ap: the same at all locations
    indices = {
        "f107": ("time", oarr[:, 0, 0, 40].copy()),
        "ap": ("time", oarr[:, 0, 0, 51].copy()),
    }
    return xarray.Dataset({**prof, **par, **indices}, coords, {"f1_model": f1_model})


def _one_altitude(alt_km, altkmrange) -> None:
    if (alt_km is None) == (altkmrange is None):
        raise ValueError("give either alt_km or altkmrange")


def _numbers(name: str, values) -> np.ndarray:
    """float array with 0 or 1 dimensions"""
    if isinstance(values, np.ma.MaskedArray):
        # as not finite, which is an error, instead of the fill value
        values = np.ma.filled(values.astype(float), np.nan)
    a = np.asarray(values, dtype=float)
    if a.ndim > 1:
        raise ValueError(f"{name} must be a number or a one-dimensional sequence")
    return a


def _times(time) -> np.ndarray:
    """array of datetime objects without time zone, with 0 or 1 dimensions"""
    if isinstance(time, (str, datetime, np.datetime64)):
        return np.array(_datetime(time), dtype=object)
    if not isinstance(time, (list, tuple)):
        if isinstance(time, (xarray.DataArray, xarray.Variable)):
            # numpy.asarray of the xarray object converts times with a time zone to UTC, or to
            # integers with older versions of xarray. That of its pandas index does not.
            time = time.to_index() if time.ndim == 1 else time.data
        if np.ma.is_masked(time):  # numpy.asarray would give the values behind the mask
            raise ValueError("time must not have masked values")
        a = np.asarray(time)  # also pandas objects
        if a.ndim == 0:
            return np.array(_datetime(a[()]), dtype=object)
        if a.ndim > 1:
            raise ValueError("time must be one time or a one-dimensional sequence")
        time = a
    return np.array([_datetime(t) for t in time], dtype=object)


def _datetime(time) -> datetime:
    if isinstance(time, str):
        time = parse(time)
    elif isinstance(time, np.datetime64):
        time = time.astype("datetime64[us]").item()
    if not isinstance(time, datetime) or time != time:  # None and pandas.NaT: not a time
        raise ValueError(f"time must be a datetime, an ISO string or a datetime64; got {time!r}")
    return datetime(
        time.year, time.month, time.day, time.hour, time.minute, time.second, time.microsecond
    )


def _datetime64(times: list[datetime]) -> np.ndarray:
    return np.array(times, dtype="datetime64[ns]")
