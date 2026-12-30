"""
TEC is the integral from 0 km to the higher end of the altitude range, for a range in ascending and
in descending order.
"""

import os
import subprocess
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

import iri2026
from iri2026 import base
from iri2026.base import SIMOUT

# (time, glat, glon): seasons, high and low solar activity, a storm, high latitudes, west longitudes
POINTS = [
    ("2014-11-21T12", 0.0, 0.0),
    ("2003-10-30T00:15:30", 65.1, -147.5),
    ("2009-01-15T06", -76.8, 166.7),
    ("2010-03-21T02", 0.0, -60.0),
    ("1996-09-22T03", 35.2, 137.0),
]
# in ascending order, and whether the top is above hmF2 at all POINTS (otherwise below at all)
RANGES = [((100, 200, 50), False), ((80, 600, 130), True), ((90, 1000, 70), True)]

TIME, LAT, LON = POINTS[0]
POINT = "2014 11 21 12 0 0 0 0"  # the same for the driver


def descending(alt):
    start, stop, step = alt
    return (stop, start, -step)


def tec(alt, time=TIME, glat=LAT, glon=LON) -> float:
    return iri2026.IRI(time, alt, glat, glon).TEC.item()


@pytest.fixture(scope="module")
def driver():
    """driver(args, text) runs the driver without Python in between"""
    pkg = Path(iri2026.__file__).parent
    exe = pkg / ("iri2026_driver.exe" if os.name == "nt" else "iri2026_driver")
    iri2026.IRI(TIME, (300, 300, 1), LAT, LON, tec=False)  # builds it

    def run(args, text=None):
        return subprocess.run(
            [str(exe), *args], input=text, capture_output=True, text=True, cwd=pkg / "data"
        )

    return run


def run_range(driver, batch: bool, alt: str) -> str:
    """output of the driver for one altitude range at POINT"""
    if batch:
        ret = driver(["--batch"], f"{POINT} {alt}\n")
    else:
        ret = driver([*POINT.split(), *alt.split()])
    assert ret.returncode == 0, ret.stderr
    return ret.stdout


def tec_fields(output: str) -> list[str]:
    """OARR(37), TEC, and OARR(38), its percentage above hmF2, as printed"""
    oarr = output.splitlines()[-1].split()
    assert len(oarr) == 100
    return oarr[36:38]


@pytest.mark.parametrize("time, glat, glon", POINTS)
@pytest.mark.parametrize("alt, above", RANGES)
def test_descending_equals_ascending(alt, above, time, glat, glon):
    up = iri2026.IRI(time, alt, glat, glon)
    assert (up.hmF2.item() < alt[1]) == above
    assert up.TEC.item() > 0
    assert tec(descending(alt), time, glat, glon) == up.TEC.item()


def test_step_not_exact():
    """
    The heights are sums of steps in single precision. With this step the last one of the ascending
    profile is 109.99954 km, below the end of the range (printed as 110.000), and the last one of
    the descending profile is above 80 km. TEC is that of the end of the range, 110 km: up to the
    last height it would be that of 109.9 km.
    """
    alt = (80, 110, 0.1)
    assert tec(descending(alt)) == tec(alt) == tec((110, 110, 1))
    assert tec(alt) > tec((109.9, 109.9, 1))


@pytest.mark.parametrize("time, glat, glon", POINTS)
@pytest.mark.parametrize("alt, above", RANGES)
def test_descending_order_kept(alt, above, time, glat, glon):
    """the same profile in the order of the request, and the same parameters; TEC is tested above"""
    up = iri2026.IRI(time, alt, glat, glon)
    down = iri2026.IRI(time, descending(alt), glat, glon)

    assert down.alt_km.values.tolist() == list(range(alt[1], alt[0] - 1, -alt[2]))
    assert set(down.variables) == set(up.variables)
    for k in ["alt_km", *SIMOUT]:
        assert down[k].dims == ("alt_km",)
        assert np.array_equal(down[k].values, up[k].values[::-1]), k
    for k in set(up.data_vars) - {*SIMOUT, "TEC"}:
        assert np.array_equal(down[k].values, up[k].values, equal_nan=True), k
    assert down.attrs == up.attrs


@pytest.mark.parametrize(
    "alt, heights",
    [((100, 220, 50), [100, 150, 200]), ((220, 100, -50), [220, 170, 120])],
)
def test_step_does_not_divide_span(alt, heights):
    """TEC up to the end of the range, 220 km, not to the highest height of the profile"""
    iono = iri2026.IRI(TIME, alt, LAT, LON)
    assert iono.alt_km.values.tolist() == heights
    assert iono.TEC.item() == tec((220, 220, 1))
    assert iono.TEC.item() > tec((200, 200, 1))


@pytest.mark.parametrize(
    "alt, height, top",
    [
        ((300, 300, 1), 300, 300),
        ((300, 300, -1), 300, 300),
        ((300, 300.5, 1.0), 300, 300.5),
        ((300.5, 300, -1.0), 300.5, 300.5),
        ((500, 500, 1), 500, 500),  # above hmF2
        ((500, 500.5, 1.0), 500, 500.5),
    ],
)
def test_one_height(alt, height, top):
    """TEC up to the top of the range, as for a profile that ends there and for that height alone"""
    iono = iri2026.IRI(TIME, alt, LAT, LON)
    assert iono.alt_km.values.tolist() == [height]
    assert iono.TEC.item() == tec((100, top, 50)) == tec((top, top, 1))
    assert tec((300, 300, 1)) < tec((300, 300.5, 1.0))  # the half kilometre counts


@pytest.mark.parametrize("alt", [(200, 100, -50), (600, 80, -130)])
def test_without_tec(alt):
    with_tec = iri2026.IRI(TIME, alt, LAT, LON)
    without = iri2026.IRI(TIME, alt, LAT, LON, tec=False)
    assert without.TEC.isnull().all()
    assert with_tec.TEC.notnull().all()
    assert without.drop_vars("TEC").identical(with_tec.drop_vars("TEC"))


@pytest.mark.parametrize("workers", [1, 2])
def test_points(workers):
    alt = (100, 500, 100)
    time, glat, glon = zip(*POINTS)
    up = iri2026.points(time, glat, glon, altkmrange=alt, workers=workers)
    down = iri2026.points(time, glat, glon, altkmrange=descending(alt), workers=workers)
    assert down.alt_km.values.tolist() == [500, 400, 300, 200, 100]
    assert np.array_equal(down.TEC, up.TEC)
    assert down.TEC.values.tolist() == [tec(descending(alt), *p) for p in POINTS]


@pytest.mark.parametrize("workers", [1, 2])
def test_grid(workers):
    alt = (100, 500, 100)
    args = ["2014-11-21T00", "2014-11-21T12"], [-30, 45.5], [-120, 10]
    up = iri2026.grid(*args, altkmrange=alt, workers=workers)
    down = iri2026.grid(*args, altkmrange=descending(alt), workers=workers)
    assert down.TEC.shape == (2, 2, 2)
    assert down.alt_km.values.tolist() == [500, 400, 300, 200, 100]
    assert np.array_equal(down.TEC, up.TEC)


def test_timeprofile():
    args = ("2014-11-21T00", "2014-11-21T12"), timedelta(hours=6)
    up = iri2026.timeprofile(*args, (100, 500, 100), LAT, LON)
    down = iri2026.timeprofile(*args, (500, 100, -100), LAT, LON)
    assert np.array_equal(down.TEC, up.TEC)


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(
    "up, down, above",
    [
        ("100 200 50", "200 100 -50", False),
        ("100 220 50", "220 100 -50", False),
        ("80 600 130", "600 80 -130", True),
    ],
)
def test_driver_descending(driver, batch, up, down, above):
    """as text: also the part of TEC above hmF2, which Python does not return"""
    ref = tec_fields(run_range(driver, batch, up))
    assert (float(ref[1]) > 0) == above
    assert tec_fields(run_range(driver, batch, down)) == ref


def test_driver_mixed_batch(driver):
    """the range of a point has no effect on the points after it"""
    ranges = ["80 600 130", "600 80 -130", "300 300 1", "200 100 -50", "100 200 50", "220 100 -50"]
    ranges += ["300 300.5 1", *ranges[:2]]
    ret = driver(["--batch"], "".join(f"{POINT} {alt}\n" for alt in ranges))
    assert ret.returncode == 0, ret.stderr
    assert ret.stdout == "".join(run_range(driver, False, alt) for alt in ranges)


def test_driver_without_tec(driver):
    lines = [f"{POINT} {alt} scotto 0\n" for alt in ("600 80 -130", "200 100 -50")]
    for text in lines:
        ret = driver(["--batch"], text)
        assert ret.returncode == 0, ret.stderr
        assert [float(v) for v in tec_fields(ret.stdout)] == [-1, -1]


@pytest.mark.parametrize(
    "alt", [(200, 100, 50), (100, 200, -50), (200, 101, 100), (100, 200, 0), (200, 100, 0)]
)
def test_invalid_step_refused(driver, alt):
    """a descending range still needs a negative step"""
    with pytest.raises(ValueError, match="gives no heights|altitude step must"):
        iri2026.IRI(TIME, alt, LAT, LON)

    args = [*POINT.split(), *map(str, alt)]
    for ret in (driver(args), driver(["--batch"], " ".join(args) + "\n")):
        assert ret.returncode == base._HEIGHTS_STATUS == 3
        assert ret.stdout == ""


@pytest.mark.parametrize(
    "alt, value, above",
    [
        ("100 200 50", 2.20280347e16, 0),
        ("200 200 1", 2.20280347e16, 0),
        ("100 220 50", 2.80654423e16, 0),
        ("80 600 130", 4.44858281e17, 47.2648010),
    ],
)
def test_ascending_unchanged(driver, alt, value, above):
    """
    Values of version 2026.2.0, ifx build; other compilers differ by about 1e-4. hmF2 is close to
    an integration step, which can move 0.04 % of TEC to the other side of it.
    """
    fields = [float(v) for v in tec_fields(run_range(driver, False, alt))]
    assert fields[0] == pytest.approx(value, rel=1e-3)
    assert fields[1] == pytest.approx(above, abs=0.2)
    assert tec([float(v) for v in alt.split()]) == fields[0]
