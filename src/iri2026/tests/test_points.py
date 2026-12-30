"""points() and grid(): the values of IRI() for each point, and the structure of the Dataset"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pytest
import xarray

import iri2026
from iri2026 import base
from iri2026.base import SIMOUT

ALT = (100, 500, 100.0)
PARAMETERS = [
    "NmF2",
    "hmF2",
    "NmF1",
    "hmF1",
    "NmE",
    "hmE",
    "TEC",
    "EqVertIonDrift",
    "foF2",
    "F1Prob",
    "EsProb",
    "BubbleProb",
]

TIMES = ["2014-11-21T16:00:00", "2014-12-21T23:30:15", "2003-10-30T00:15:30", "1958-01-02T00:00"]
LAT = [-11.95, -30.0, 65.1, 50.0]
LON = [-76.77, -76.77, -147.5, 0.0]
HEIGHT = [300.0, 450.5, 120.25, 2000.0]


def as_datetime(times):
    return [datetime.fromisoformat(t) for t in times]


def as_datetime64(times):
    return np.array(times, dtype="datetime64[s]")


def as_timestamps(times):
    return pytest.importorskip("pandas").to_datetime(times, format="ISO8601")


def assert_values(new: xarray.Dataset, one: xarray.Dataset):
    """new is the selection of one point: the same values as in the Dataset of IRI()"""
    for k in [*SIMOUT, *PARAMETERS]:
        assert np.array_equal(np.atleast_1d(new[k]), one[k], equal_nan=True), k
    assert new.f107.item() == one.attrs["f107"]
    assert new.ap.item() == one.attrs["ap"]
    assert np.array_equal(np.atleast_1d(new.alt_km), one.alt_km)
    assert new.glat.item() == one.glat.item()
    assert new.glon.item() == one.glon.item()
    assert new.time.item() == one.time.astype("M8[ns]").item()


@pytest.mark.parametrize("times", [list, as_datetime, as_datetime64, as_timestamps])
@pytest.mark.parametrize("f1_model", ["scotto", "none"])
def test_points_one_height(times, f1_model):
    iono = iri2026.points(times(TIMES), LAT, LON, alt_km=HEIGHT, f1_model=f1_model)

    assert dict(iono.sizes) == {"point": 4}
    assert list(iono.data_vars) == [*SIMOUT, *PARAMETERS, "f107", "ap"]
    assert set(iono.coords) == {"time", "glat", "glon", "alt_km"}
    assert iono.time.dtype == "datetime64[ns]"
    for v in iono.variables.values():
        assert v.dims == ("point",)
    for k in [*iono.data_vars, "glat", "glon", "alt_km"]:
        assert iono[k].dtype == np.float64
    assert iono.attrs == {"f1_model": f1_model}
    assert iono.glat.values.tolist() == LAT
    assert iono.alt_km.values.tolist() == HEIGHT

    for i, (t, h) in enumerate(zip(TIMES, HEIGHT)):
        one = iri2026.IRI(t, (h, h, 1.0), LAT[i], LON[i], f1_model=f1_model)
        assert_values(iono.isel(point=i), one)


def test_points_profiles():
    iono = iri2026.points(TIMES, np.array(LAT), tuple(LON), altkmrange=ALT, f1_model="ducharme")

    assert dict(iono.sizes) == {"point": 4, "alt_km": 5}
    assert list(iono.data_vars) == [*SIMOUT, *PARAMETERS, "f107", "ap"]
    for k in SIMOUT:
        assert iono[k].dims == ("point", "alt_km")
    for k in [*PARAMETERS, "f107", "ap", "time", "glat", "glon"]:
        assert iono[k].dims == ("point",)
    assert iono.alt_km.dims == ("alt_km",)
    assert "alt_km" in iono.indexes
    assert iono.attrs == {"f1_model": "ducharme"}

    for i, t in enumerate(TIMES):
        one = iri2026.IRI(t, ALT, LAT[i], LON[i], "ducharme")
        assert_values(iono.isel(point=i), one)


@pytest.mark.parametrize(
    "args, alt",
    [
        ((TIMES, 10, 20), 300),
        ((TIMES[0], LAT, 20.0), 300),
        ((TIMES[0], 10, 20.0), HEIGHT),
        ((np.datetime64(TIMES[0]), np.float32(10), np.int64(20)), 300),
        ((datetime.fromisoformat(TIMES[1]), 10, np.array([20])), np.array(300)),
    ],
)
def test_points_broadcast(args, alt):
    """scalars are used for all points"""
    iono = iri2026.points(*args, alt_km=alt)
    n = max(np.size(a) for a in (*args, alt))
    assert dict(iono.sizes) == {"point": n}

    t, lat, lon, h = (np.broadcast_to(np.array(a, dtype=object), n) for a in (*args, alt))
    for i in range(n):
        time = np.datetime64(t[i]).astype("M8[us]").item()
        one = iri2026.IRI(time, (h[i], h[i], 1), float(lat[i]), float(lon[i]))
        assert_values(iono.isel(point=i), one)


def test_grid():
    times, lats, lons = [TIMES[0], TIMES[2]], [-30, 0.0, 45.5], [350.0, 10]
    iono = iri2026.grid(times, lats, lons, alt_km=300, f1_model="none")
    prof = iri2026.grid(as_datetime(times), lats, lons, altkmrange=ALT)

    dims = ("time", "glat", "glon")
    assert dict(iono.sizes) == {"time": 2, "glat": 3, "glon": 2}
    assert dict(prof.sizes) == {"time": 2, "glat": 3, "glon": 2, "alt_km": 5}
    for ds in (iono, prof):
        assert list(ds.data_vars) == [*SIMOUT, *PARAMETERS, "f107", "ap"]
        assert set(ds.coords) == {"time", "glat", "glon", "alt_km"}
        assert ds.time.dtype == "datetime64[ns]"
        assert ds.f107.dims == ds.ap.dims == ("time",)
        assert all(ds[k].dims == dims for k in PARAMETERS)
        assert all(ds[k].dtype == np.float64 for k in ds.data_vars)
    assert all(iono[k].dims == dims for k in SIMOUT)
    assert all(prof[k].dims == (*dims, "alt_km") for k in SIMOUT)
    assert iono.alt_km.dims == () and iono.alt_km.item() == 300
    assert iono.attrs == {"f1_model": "none"}
    assert prof.attrs == {"f1_model": "scotto"}

    for i, t in enumerate(times):
        for j, lat in enumerate(lats):
            for k, lon in enumerate(lons):
                at = {"time": i, "glat": j, "glon": k}
                one = iri2026.IRI(t, (300, 300, 1), lat, lon, "none")
                assert_values(iono.isel(at), one)
                assert_values(prof.isel(at), iri2026.IRI(t, ALT, lat, lon))


def test_grid_of_scalars():
    iono = iri2026.grid(TIMES[0], 10, 20, alt_km=300)
    assert dict(iono.sizes) == {"time": 1, "glat": 1, "glon": 1}
    one = iri2026.IRI(TIMES[0], (300, 300, 1), 10, 20)
    assert_values(iono.isel(time=0, glat=0, glon=0), one)


def test_time_zone_and_fractions():
    """clock fields are used as UT, as in IRI()"""
    zone = timezone(timedelta(hours=-7))
    time = datetime(2014, 11, 21, 16, 5, 6, 789, tzinfo=zone)
    ref = iri2026.points(time.replace(tzinfo=None), 0, 0, alt_km=300)
    assert ref.time.values[0] == np.datetime64("2014-11-21T16:05:06.000789")
    xarray.testing.assert_identical(iri2026.points([time], 0, 0, alt_km=300), ref)
    xarray.testing.assert_identical(iri2026.points(time.isoformat(), 0, 0, alt_km=300), ref)

    one = iri2026.IRI(time, (300, 300, 1), 0, 0)
    assert one.ne.item() == ref.ne.item()

    # an xarray coordinate, and nanoseconds
    xarray.testing.assert_identical(iri2026.points(ref.time, 0, 0, alt_km=300), ref)
    ns = np.datetime64("2014-11-21T16:05:06.000789123")
    xarray.testing.assert_identical(iri2026.points(ns, 0, 0, alt_km=300), ref)


@pytest.mark.parametrize("hours", [1, 3])
def test_time_coordinate_with_time_zone(hours):
    """the time coordinate of a Dataset has the clock time of its time zone, 16 h stays 16 h"""
    start = datetime(2014, 11, 21, 16, tzinfo=ZoneInfo("America/Denver"))
    hour = timedelta(hours=1)
    prof = iri2026.timeprofile((start, start + hours * hour), hour, (300, 300, 1), 0, 0)
    clock = np.datetime64("2014-11-21T16", "ns") + np.arange(hours) * np.timedelta64(1, "h")

    for time in (prof.time, prof.time.variable, prof.indexes["time"]):
        iono = iri2026.points(time, 0, 0, alt_km=300)
        assert np.array_equal(iono.time.values, clock)
        assert np.array_equal(iono.NmF2.values, prof.NmF2.values)
        maps = iri2026.grid(time, 0, 0, alt_km=300)
        assert np.array_equal(maps.time.values, clock)
        assert np.array_equal(maps.NmF2.values.ravel(), prof.NmF2.values)


@pytest.mark.parametrize("make", [iri2026.points, iri2026.grid])
def test_masked_times(no_driver, make):
    """a masked time is an error, not the value behind the mask"""
    days = ["2014-11-21", "2014-11-22"]
    for values in (
        np.array(days, "M8[s]"),
        np.array([datetime.fromisoformat(d) for d in days], object),
        np.array(days),
    ):
        masked = np.ma.array(values, mask=[False, True])
        scalar = np.ma.array(values[0], mask=True)
        for time in (masked, masked[1:], masked[1], list(masked), scalar):
            with pytest.raises(ValueError, match="time must"):
                make(time, 0, 0, alt_km=300)


def test_masked_array_without_masked_times():
    times = np.array(TIMES[:2], "M8[s]")
    ref = iri2026.points(times, 0, 0, alt_km=300)
    for mask in (False, [False, False]):
        iono = iri2026.points(np.ma.array(times, mask=mask), 0, 0, alt_km=300)
        xarray.testing.assert_identical(iono, ref)


@pytest.fixture
def no_driver(monkeypatch):
    def run(*args, **kwargs):
        raise AssertionError("driver used")

    monkeypatch.setattr(base.pool, "run", run)


T = "2014-11-21"
NAN = float("nan")
INF = float("inf")


@pytest.mark.parametrize("make", [iri2026.points, iri2026.grid])
@pytest.mark.parametrize(
    "args, kwargs, match",
    [
        ((T, 0, 0), {}, "alt_km or altkmrange"),
        ((T, 0, 0), {"alt_km": 300, "altkmrange": ALT}, "alt_km or altkmrange"),
        ((T, [], 0), {"alt_km": 300}, "no points"),
        (([], 0, 0), {"alt_km": 300}, "no points"),
        ((T, [[0, 1]], 0), {"alt_km": 300}, "glat must be a number or"),
        (([[T]], 0, 0), {"alt_km": 300}, "time must be"),
        ((np.array([["2014"]], "M8[s]"), 0, 0), {"alt_km": 300}, "time must be"),
        ((np.datetime64("NaT", "s"), 0, 0), {"alt_km": 300}, "time must be"),
        ((20141121, 0, 0), {"alt_km": 300}, "time must be"),
        ((T, 0, 0), {"alt_km": 300, "f1_model": "x"}, "f1_model must be one of"),
        ((T, 0, 0), {"alt_km": 300, "workers": 0}, "workers"),
        ((T, 0, 0), {"altkmrange": (0, 1000, 1)}, "1 to 1000 heights"),
        ((T, [0, NAN], 0), {"alt_km": 300}, "glat must be finite; got nan"),
        ((T, 0, [0, -INF]), {"alt_km": 300}, "glon must be finite; got -inf"),
        ((T, 0, 0), {"alt_km": NAN}, "alt_km must be finite"),
        ((T, 0, 0), {"altkmrange": (100, INF, 1)}, "altkmrange must be finite"),
        ((T, np.ma.masked_values([0, 1e31], 1e31), 0), {"alt_km": 300}, "glat must be finite"),
    ],
)
def test_input_errors(no_driver, make, args, kwargs, match):
    with pytest.raises(ValueError, match=match):
        make(*args, **kwargs)


def test_lengths(no_driver):
    with pytest.raises(ValueError, match="differ in length"):
        iri2026.points([T, T, T], [0, 1], 0, alt_km=300)
    with pytest.raises(ValueError, match="differ in length"):
        iri2026.points(T, [0, 1], 0, alt_km=[300])
    with pytest.raises(ValueError, match="single height"):
        iri2026.grid(T, 0, 0, alt_km=[300, 400])


@pytest.mark.parametrize("bad", [NAN, INF, -INF, np.float64("nan"), 1e39])
def test_not_finite(no_driver, bad):
    """the model would not stop with a NaN latitude; 1e39 is infinite in single precision"""
    tlim = ("2014-11-21", "2014-11-22")
    hour = timedelta(hours=1)
    for match, call in [
        ("glat", lambda: iri2026.IRI(T, ALT, bad, 0.0)),
        ("glon", lambda: iri2026.IRI(T, ALT, 0.0, bad)),
        ("altkmrange", lambda: iri2026.IRI(T, (bad, 500, 100), 0.0, 0.0)),
        ("altkmrange", lambda: iri2026.IRI(T, (100, bad, 100), 0.0, 0.0)),
        ("altkmrange", lambda: iri2026.IRI(T, (100, 500, bad), 0.0, 0.0)),
        ("glat", lambda: iri2026.timeprofile(tlim, hour, ALT, bad, 0.0)),
        ("glon", lambda: iri2026.geoprofile((-10, 10, 5.0), bad, 300, T)),
        ("altkm", lambda: iri2026.geoprofile((-10, 10, 5.0), 0.0, bad, T)),
        ("latrange", lambda: iri2026.geoprofile((-10, bad, 5.0), 0.0, 300, T)),
    ]:
        with pytest.raises(ValueError, match=f"^{match} must be finite"):
            call()


def test_unusual_positions_are_accepted():
    """no range check: latitude 95 and longitude 400 ran before"""
    assert iri2026.IRI(T, (300, 300, 1), 95.0, 400.0).NmF2.item() > 0
