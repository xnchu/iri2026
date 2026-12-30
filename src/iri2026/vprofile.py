"""
iri2026: IRI-2026 International Reference Ionosphere from Python.

Updated to IRI-2026 by Xiangning Chu, Laboratory for Atmospheric and Space Physics (LASP),
University of Colorado Boulder. Derived from iri2020 by Michael Hirsch / space-physics
(https://github.com/space-physics/iri2020, MIT). IRI model: D. Bilitza and the COSPAR/URSI
IRI Working Group, https://irimodel.org.
"""

from __future__ import annotations
import xarray
from dateutil.parser import parse
from datetime import datetime, timedelta
import numpy as np

from .base import _check_finite, _point_dataset, _run, _variables

__all__ = ["datetimerange", "timeprofile", "geoprofile"]


def datetimerange(start: datetime, end: datetime, step: timedelta) -> list[datetime]:
    """like range() for datetime"""
    if isinstance(start, str):
        start = parse(start)

    if isinstance(end, str):
        end = parse(end)

    assert isinstance(start, datetime)
    assert isinstance(end, datetime)
    assert isinstance(step, timedelta)

    return [start + i * step for i in range((end - start) // step)]


def _attrs(oarr: np.ndarray, f1_model: str) -> dict:
    """attributes of several points: lists of daily F10.7 OARR(41) and daily ap OARR(52)"""
    return {"f107": list(oarr[:, 40]), "ap": list(oarr[:, 51]), "f1_model": f1_model}


def timeprofile(
    tlim: tuple,
    dt: timedelta,
    altkmrange: list[float],
    glat,
    glon,
    f1_model: str = "scotto",
    tec: bool = True,
    workers: int = 1,
) -> xarray.Dataset:
    """
    compute IRI altitude profile over time range for fixed lat/lon

    f1_model and tec as in IRI(). With workers > 1 the times are divided among that number of
    driver processes; the result is the same.
    """

    times = datetimerange(tlim[0], tlim[1], dt)

    profiles, oarr = _run([(t, glat, glon) for t in times], altkmrange, f1_model, tec, workers)

    if len(times) == 1:
        # without a time dimension in the profiles, as returned by IRI()
        iono = _point_dataset(profiles[0], oarr[0], times[0], glat, glon, f1_model)
        return iono.assign_attrs(_attrs(oarr, f1_model))

    if times[0].tzinfo is not None:
        # xarray.concat makes a DatetimeIndex with the time zone, a list of these times does not.
        # The options are the defaults of version 2026.1.1; without them xarray gives a
        # FutureWarning.
        iono = xarray.concat(
            [
                _point_dataset(p, o, time, glat, glon, f1_model)
                for p, o, time in zip(profiles, oarr, times)
            ],
            dim="time",
            data_vars="all",
            coords="different",
            compat="equals",
            join="outer",
        )
        return iono.assign_attrs(_attrs(oarr, f1_model))

    prof, par = _variables(profiles, oarr, ("time", "alt_km"), ("time",))
    return xarray.Dataset(
        {**prof, **par},
        coords={"time": times, "alt_km": profiles[0, :, 0], "glat": glat, "glon": glon},
        attrs=_attrs(oarr, f1_model),
    )


def geoprofile(
    latrange,
    glon,
    altkm,
    time: str | datetime,
    f1_model: str = "scotto",
    tec: bool = True,
    workers: int = 1,
) -> xarray.Dataset:
    """
    compute IRI altitude profiles at time, over lat or lon range

    f1_model and tec as in IRI(). With workers > 1 the latitudes are divided among that number of
    driver processes; the result is the same.
    """

    if isinstance(time, str):
        time = parse(time)

    _check_finite("latrange", *latrange)
    _check_finite("altkm", altkm)
    glat = np.arange(*latrange)

    profiles, oarr = _run([(time, lt, glon) for lt in glat], [altkm] * 3, f1_model, tec, workers)

    if len(glat) == 1:
        # without a latitude dimension, as returned by IRI()
        iono = _point_dataset(profiles[0], oarr[0], time, glat[0], glon, f1_model)
        return iono.assign_attrs(_attrs(oarr, f1_model))

    prof, par = _variables(profiles, oarr[:, np.newaxis], ("glat", "alt_km"), ("glat", "time"))
    return xarray.Dataset(
        {**prof, **par},
        coords={"time": [time], "alt_km": profiles[0, :, 0], "glat": glat, "glon": glon},
        attrs=_attrs(oarr, f1_model),
    )
