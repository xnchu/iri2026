"""
One driver process for many points: the same values as one process per point, and the Datasets
of timeprofile() and geoprofile() as built from single IRI() calls.
"""

import io
import logging
import os
import subprocess
import sys
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
import xarray

import iri2026
from iri2026 import _session, base
from iri2026.base import _failed_point, _parse_output, _point_dataset, _run
from iri2026.vprofile import datetimerange

ALT = (100, 600, 50.0)

# (time, glat, glon). Neighbouring points differ in what the Fortran code keeps between calls:
# month, F10.7 and its 81-day mean, ap history, location.
POINTS = [
    ("2014-11-21T16", -11.95, -76.77),
    ("2014-11-22T16", -11.95, -76.77),
    ("2014-11-21T16", -11.95, 283.23),
    ("2003-10-30T00:15:30", 65.1, -147.5),
    ("1958-01-02T00", 50, 0),
    ("1958-01-03T12", 50, 0),
    ("2009-01-15T06", -76.8, 166.7),
    ("2009-07-15T06", 76.8, 166.7),
    ("2010-03-21T02", 0.0, -60.0),
    ("2010-03-21T20", 0.0, -60.0),
    ("2020-02-29T12", 40.0, 105),
    ("2020-03-01T12", 40.0, 105),
    ("1989-03-13T22:07", -33.3, 18.4),
    ("2023-12-31T23:59:59", 90, 0),
]
POINTS_DUCHARME = [
    ("2014-11-21T16", -11.95, -76.77),
    ("2014-06-21T10", 51.5, 0.1),
    ("2001-06-21T18", 40.0, -105.3),
    ("2001-12-21T18", -40.0, -70),
    ("1996-09-22T03", 35.2, 137.0),
    ("1996-09-22T15", 35.2, 137.0),
]


def assert_same(new: xarray.Dataset, ref: xarray.Dataset):
    """identical, with the same order of variables and dimensions, dtypes, indexes, attributes"""
    xarray.testing.assert_identical(new, ref)
    assert list(new.variables) == list(ref.variables)
    assert list(new.sizes.items()) == list(ref.sizes.items())
    for k in ref.variables:
        assert new[k].dims == ref[k].dims
        assert new[k].dtype == ref[k].dtype
    for k in ref.indexes:
        assert type(new.indexes[k]) is type(ref.indexes[k])
        assert new.indexes[k].dtype == ref.indexes[k].dtype
    assert list(new.attrs) == list(ref.attrs)
    for k, v in ref.attrs.items():
        assert type(new.attrs[k]) is type(v)
        assert new.attrs[k] == v
        if isinstance(v, list):
            assert [type(x) for x in new.attrs[k]] == [type(x) for x in v]


def loop_and_concat(points, altkmrange, dim: str, f1_model: str) -> xarray.Dataset:
    """how timeprofile() and geoprofile() made their Dataset up to version 2026.1.1"""
    iono = xarray.Dataset()
    f107 = []
    ap = []
    for time, glat, glon in points:
        iri = iri2026.IRI(time, altkmrange, glat, glon, f1_model=f1_model)
        if not iono:
            iono = iri
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)
                iono = xarray.concat((iono, iri), dim=dim)
        f107.append(iri.f107)
        ap.append(iri.ap)

    iono.attrs = iri.attrs
    iono.attrs["f107"] = f107
    iono.attrs["ap"] = ap
    return iono


def single_form(time: datetime, altkmrange, glat, glon, f1_model: str) -> str:
    """text printed by the driver for one point given on its command line"""
    pkg = Path(iri2026.__file__).parent
    exe = pkg / ("iri2026_driver.exe" if os.name == "nt" else "iri2026_driver")
    args = [*time.timetuple()[:6], glat, glon, *altkmrange]
    cmd = [str(exe), *(str(a) for a in args), f1_model]
    return subprocess.check_output(cmd, text=True, cwd=pkg / "data")


# column of each quantity in the profile rows of the driver, from 1
COLUMNS = {
    "alt_km": 1,
    "ne": 2,
    "Tn": 3,
    "Ti": 4,
    "Te": 5,
    "nO+": 6,
    "nH+": 7,
    "nHe+": 8,
    "nO2+": 9,
    "nNO+": 10,
    "nCI": 11,
    "nN+": 12,
}
# Fortran index in OARR, from 1
OARR_INDEX = {
    "NmF2": 1,
    "hmF2": 2,
    "NmF1": 3,
    "hmF1": 4,
    "NmE": 5,
    "hmE": 6,
    "TEC": 37,
    "F1Prob": 40,
    "EqVertIonDrift": 44,
    "EsProb": 91,
    "BubbleProb": 92,
    "foF2": 100,
}
OARR_INDEX_ATTRS = {"f107": 41, "ap": 52}


@pytest.mark.parametrize(
    "time, glat, glon, f1_model, not_computed",
    [
        # F1 layer in the profile, no bubble probability in daytime
        ("2014-11-21T16:30", -11.95, -76.77, "scotto", {"BubbleProb"}),
        # all probabilities computed
        ("2014-12-21T23:30", -30.0, -76.77, "scotto", set()),
        ("2014-12-21T23:30", -30.0, -76.77, "none", {"F1Prob"}),
    ],
)
def test_variables_from_driver_output(time, glat, glon, f1_model, not_computed):
    """each variable and attribute has the value at its place in the driver output"""
    time = datetime.fromisoformat(time)
    iono = iri2026.IRI(time, ALT, glat, glon, f1_model=f1_model)

    rows = [line.split() for line in single_form(time, ALT, glat, glon, f1_model).splitlines()]
    oarr = [float(x) for x in rows[-1]]
    assert len(oarr) == 100
    profile = [[float(x) for x in row] for row in rows[:-1] if row]
    assert [len(row) for row in profile] == [12] * 11

    columns = {k: [row[i - 1] for row in profile] for k, i in COLUMNS.items()}
    values = {k: oarr[i - 1] for k, i in OARR_INDEX.items()}
    attrs = {k: oarr[i - 1] for k, i in OARR_INDEX_ATTRS.items()}
    # no two are equal, so that a swap cannot pass (without F1 model, NmF1 and F1Prob are both -1)
    assert len({tuple(c) for c in columns.values()}) == 12
    if f1_model != "none":
        assert len({*values.values(), *attrs.values()}) == 14

    assert {k for k in values if k.endswith("Prob") and values[k] < 0} == not_computed
    for k in not_computed:
        values[k] = float("nan")

    assert set(iono.variables) == {*columns, *values, "time", "glat", "glon"}
    for k, column in columns.items():
        assert iono[k].dims == ("alt_km",)
        assert np.array_equal(iono[k].values, column), k
    for k, value in values.items():
        assert iono[k].dims == ("time",)
        assert np.array_equal(iono[k].values, [value], equal_nan=True), k
    assert iono.attrs == {**attrs, "f1_model": f1_model}
    assert iono.time.values == [np.datetime64(time)]
    assert (iono.glat.item(), iono.glon.item()) == (glat, glon)


@pytest.mark.parametrize(
    "f1_model, points", [("scotto", POINTS), ("ducharme", POINTS_DUCHARME)]
)
def test_batch_equals_single_points(f1_model, points):
    points = [(datetime.fromisoformat(t), glat, glon) for t, glat, glon in points]
    profiles, oarr = _run(points, ALT, f1_model)
    assert profiles.shape == (len(points), 11, 12)
    assert oarr.shape == (len(points), 100)

    for (time, glat, glon), profile, par in zip(points, profiles, oarr):
        assert_same(
            _point_dataset(profile, par, time, glat, glon, f1_model),
            iri2026.IRI(time, ALT, glat, glon, f1_model),
        )

        # one process per point with the point on the command line, read as up to 2026.1.1
        out = single_form(time, ALT, glat, glon, f1_model)
        assert np.array_equal(np.genfromtxt(io.StringIO(out), max_rows=11), profile)
        assert np.array_equal(np.genfromtxt(io.StringIO(out), skip_header=11), par)


UTC = timezone.utc
MST = timezone(timedelta(hours=-7))
DENVER = ZoneInfo("America/Denver")


@pytest.mark.parametrize(
    "tlim, hours, altkmrange, f1_model",
    [
        (("2014-11-21T12", "2014-11-21T20"), 2, (100, 200, 20), "scotto"),
        (("2014-11-21T14:30", "2014-11-21T17:30"), 1, (300, 300, 1), "none"),
        # one point: no time dimension in the profiles
        (("2014-11-21", "2014-11-22"), 24, (100, 200, 20), "scotto"),
        # times with a time zone
        (
            (datetime(2014, 11, 30, 12, tzinfo=UTC), datetime(2014, 12, 2, tzinfo=UTC)),
            12,
            ALT,
            "scotto",
        ),
        (("2014-11-21T12-03:30", "2014-11-21T14-03:30"), 1, (300, 300, 1), "scotto"),
        # start of daylight saving time at 2 h on 2014-03-09, end on 2014-11-02
        (
            (datetime(2014, 3, 9, tzinfo=DENVER), datetime(2014, 3, 9, 5, tzinfo=DENVER)),
            1,
            (300, 300, 1),
            "scotto",
        ),
        (
            (datetime(2014, 11, 2, tzinfo=DENVER), datetime(2014, 11, 2, 4, tzinfo=DENVER)),
            1,
            (300, 300, 1),
            "scotto",
        ),
        # one point
        (
            (datetime(2014, 3, 9, tzinfo=MST), datetime(2014, 3, 9, 1, tzinfo=MST)),
            1,
            (300, 300, 1),
            "scotto",
        ),
    ],
)
def test_timeprofile_as_concat(tlim, hours, altkmrange, f1_model):
    dt = timedelta(hours=hours)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        iono = iri2026.timeprofile(tlim, dt, altkmrange, -11.95, -76.77, f1_model=f1_model)

    points = [(t, -11.95, -76.77) for t in datetimerange(*tlim, dt)]
    assert_same(iono, loop_and_concat(points, altkmrange, "time", f1_model))


@pytest.mark.parametrize(
    "latrange, f1_model",
    [((-60, 61, 24.0), "scotto"), ((50, -51, -50.0), "ducharme"), ((10.0, 11.0), "scotto")],
)
def test_geoprofile_as_concat(latrange, f1_model):
    time = "2004-11-21T17"
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        iono = iri2026.geoprofile(latrange, -76.77, 300, time, f1_model=f1_model)

    points = [(time, glat, -76.77) for glat in np.arange(*latrange)]
    assert_same(iono, loop_and_concat(points, [300] * 3, "glat", f1_model))


def test_date_beyond_indices_in_batch(caplog):
    """the exception and the log name the point where the driver stopped"""
    points = [(datetime(year, 1, 1), 0.0, -60.0) for year in (2014, 2013, 2035, 2015)]
    with pytest.raises(subprocess.CalledProcessError) as e:
        _run(points, ALT, "scotto")

    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(messages) == 1
    assert "point 3 of 4" in messages[0]
    assert messages[0].endswith(": 2035 1 1 0 0 0 0.0 -60.0 100 600 50.0")
    if hasattr(e.value, "add_note"):
        assert e.value.__notes__ == messages


def test_input_errors(monkeypatch):
    """raised before anything is sent to a driver"""

    def run(*args, **kwargs):
        raise AssertionError("driver used")

    monkeypatch.setattr(base.pool, "run", run)

    with pytest.raises(ValueError, match="1 to 1000 heights"):
        iri2026.IRI("2014-11-21", (0, 1000, 1), 0.0, 0.0)
    # the step has the wrong sign; it can be larger than the span
    wrong = [(200, 199, 1), (200, 100, 10), (200, 101, 100), (200, 199.5, 1), (100, 200, -300)]
    wrong += [(0, 1e-30, -1e30), (200, 200.00002, -1e38)]  # the quotient is -0 or denormal
    for alt in wrong:
        with pytest.raises(ValueError, match="gives no heights"):
            iri2026.IRI("2014-11-21", alt, 0.0, 0.0)
    for make in (iri2026.points, iri2026.grid):
        with pytest.raises(ValueError, match="gives no heights"):
            make("2014-11-21", 0.0, 0.0, altkmrange=(200, 101, 100))
    with pytest.raises(ValueError, match="empty"):
        iri2026.timeprofile(("2014-11-21", "2014-11-21"), timedelta(hours=1), ALT, 0.0, 0.0)
    with pytest.raises(ValueError, match="empty"):
        iri2026.geoprofile((10, -10, 1.0), 0.0, 300, "2014-11-21")
    with pytest.raises(ValueError, match="f1_model must be one of"):
        iri2026.geoprofile((-10, 10, 1.0), 0.0, 300, "2014-11-21", f1_model="Scotto")


def test_height_limit(monkeypatch):
    assert iri2026.IRI("2014-11-21", (1, 1000, 1), 0.0, 0.0).sizes["alt_km"] == 1000
    # 1001 heights in double precision, 1000 in the single precision of the driver
    assert (123.0 - 80.0) // 0.043 + 1 == 1001
    iono = iri2026.IRI("2014-11-21", (80.0, 123.0, 0.043), 0.0, 0.0)
    assert iono.sizes["alt_km"] == 1000
    assert (iono.ne[-1] > 0).all()

    # 1000 heights in double precision, 1001 in the driver
    assert (180.0 - 80.0) // 0.1 + 1 == 1000
    with pytest.raises(ValueError, match="gives 1001 heights"):
        iri2026.IRI("2014-11-21", (80.0, 180.0, 0.1), 0.0, 0.0)

    # the driver itself refuses it, if its count is not the one of the check
    monkeypatch.setattr(base, "_check_heights", lambda altkmrange: None)
    with pytest.raises(ValueError, match="1 to 1000 heights"):
        iri2026.IRI("2014-11-21", (80.0, 180.0, 0.1), 0.0, 0.0)


@pytest.mark.parametrize(
    "status, output, error",
    [
        (3, "", ValueError),
        (3, "\n", ValueError),
        (3, "1.0 " * 12 + "\n", subprocess.CalledProcessError),  # a row: stopped after its check
        (2, "", subprocess.CalledProcessError),
    ],
)
def test_height_status(monkeypatch, status, output, error):
    """the exit status of the height check counts only if the driver has printed nothing"""

    def stopped(*args):
        raise subprocess.CalledProcessError(status, ["iri2026_driver", "--batch"], output)

    monkeypatch.setattr(base, "_run_driver", stopped)
    point = [(datetime(2014, 11, 21), 0.0, 0.0)]
    with pytest.raises(error):
        _run(point, (100, 200, 10), "scotto")
    # one height for each point: the driver cannot refuse the range
    with pytest.raises(subprocess.CalledProcessError):
        _run(point, None, "scotto", heights=[300.0])


@pytest.mark.parametrize(
    "alt, heights",
    [
        ((300, 300.5, 1.0), [300]),  # a step larger than the span
        ((200, 100, -50), [200, 150, 100]),
    ],
)
def test_height_range_accepted(alt, heights):
    iono = iri2026.IRI("2014-11-21", alt, 0.0, 0.0, tec=False)
    assert iono.alt_km.values.tolist() == heights


@pytest.mark.parametrize("stop", [100, 200])
@pytest.mark.parametrize("step", [0, 0.0, 1e-50, 1e-40, -1e-40])
def test_height_step_too_small(stop, step):
    with pytest.raises(ValueError, match="altitude step must .* zero or too small"):
        iri2026.IRI("2014-11-21", (100, stop, step), 0.0, 0.0)


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(
    "alt, nalt",
    [
        ("80 180 0.1", None),  # 1001
        ("0 1000 1", None),
        ("0 1e30 1", None),  # more than an integer can hold
        ("200 199 1", None),  # 0
        ("200 199.5 1", None),  # wrong sign, step larger than the span
        ("200 101 100", None),
        ("100 200 -50", None),
        ("0 1e-30 -1e30", None),  # the quotient is -0 or denormal
        ("200 200.00002 -1e38", None),
        ("100 200 0", None),
        ("100 100 0", None),
        ("100 100 1e-40", None),  # denormal: 0 in an ifx build
        ("100 200 1e-40", None),
        ("100 200 inf", None),
        ("100 200 -inf", None),
        ("100 200 nan", None),
        ("nan 200 1", None),
        ("100 nan 1", None),
        ("100 inf 1", None),
        ("80 123 0.043", 1000),
        ("1 1000 1", 1000),
        ("200 100 -50", 3),
        ("300 300.5 1", 1),
        ("100 100 -1", 1),
        ("0 1e-30 1e30", 1),  # the quotient is 0
    ],
)
def test_driver_checks_heights(batch, alt, nalt):
    """without the checks in Python: nothing is printed for a point whose range is refused"""
    pkg = Path(iri2026.__file__).parent
    exe = pkg / ("iri2026_driver.exe" if os.name == "nt" else "iri2026_driver")
    _run([(datetime(2014, 11, 21), 0.0, 0.0)], (300, 300, 1), "scotto", False)  # builds it
    point = "2014 11 21 0 0 0 0 0"
    good = f"{point} 300 300 1 scotto 0\n"

    def run(args, text=None):
        return subprocess.run(
            [str(exe), *args], input=text, capture_output=True, text=True, cwd=pkg / "data"
        )

    if batch:
        ret = run(["--batch"], f"{good}{point} {alt} scotto 0\n{good}")
    else:
        ret = run([*point.split(), *alt.split()])
    rows = [len(line.split()) for line in ret.stdout.splitlines() if line.strip()]

    before = [12, 100] if batch else []
    if nalt is None:
        assert ret.returncode == base._HEIGHTS_STATUS
        assert "IRI computes 1 to 1000 heights per call" in ret.stderr
        assert rows == before
        with pytest.raises(ValueError):
            base._check_heights([float(v) for v in alt.split()])
    else:
        assert ret.returncode == 0, ret.stderr
        assert rows == [*before, *[12] * nalt, 100, *before]
        base._check_heights([float(v) for v in alt.split()])


ROW = " ".join(["1.0"] * 12) + "\n"
OARR = "\n" + " ".join(["2.0"] * 100) + "\n"


# reads two points, prints the content of a file and ends with a status, or by a signal if negative
FAKE_DRIVER = """
import os, sys, threading
timer = threading.Timer(30, os._exit, [99])  # if the points do not arrive
timer.daemon = True
timer.start()
sys.stdin.readline(), sys.stdin.readline()
with open(sys.argv[1]) as f:
    sys.stdout.write(f.read())
sys.stdout.flush()
status = int(sys.argv[2])
if status < 0:
    os.kill(os.getpid(), -status)
sys.exit(status)
"""


@pytest.fixture
def fake_driver(monkeypatch, tmp_path):
    """fake_driver(output, status) replaces the driver process"""
    pool = _session.SessionPool()
    monkeypatch.setattr(base, "pool", pool)

    def install(output, status):
        path = tmp_path / "output.txt"
        path.write_text(output)

        class FakeSession(_session.Session):
            def __init__(self, cmd, cwd, key):
                cmd = [sys.executable, "-c", FAKE_DRIVER, str(path), str(status)]
                super().__init__(cmd, cwd, key)

        monkeypatch.setattr(_session, "Session", FakeSession)

    yield install
    kept = list(pool._all)
    pool.close_all()
    assert not kept  # for the next request
    assert pool.started == 1


@pytest.mark.parametrize(
    "returncode, output",
    [
        (1, ROW * 3 + OARR + ROW),  # stopped while printing
        pytest.param(
            -9,  # ended by a signal
            ROW * 3 + OARR,
            marks=pytest.mark.skipif(os.name == "nt", reason="no signals"),
        ),
    ],
)
def test_failed_point_unknown(fake_driver, caplog, returncode, output):
    fake_driver(output, returncode)
    with pytest.raises(subprocess.CalledProcessError) as e:
        _run([(datetime(2014, 1, d), 0.0, 0.0) for d in (1, 2)], ALT, "scotto")
    assert e.value.returncode == returncode
    assert e.value.output == output
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        f"the IRI driver stopped with exit status {returncode}"
    ]


@pytest.mark.parametrize("output", [None, (ROW * 3 + OARR) * 2, ROW * 3 + OARR + ROW])
def test_failed_point_message(output):
    """no point is named if the output does not tell where the driver stopped"""
    e = subprocess.CalledProcessError(1, "driver", output)
    assert _failed_point(e, ["a", "b"], 0, 2) == "the IRI driver stopped with exit status 1"

    e.output = ROW * 3 + OARR
    assert _failed_point(e, ["a", "b"], 0, 2).endswith(": b")
    assert "at point 2 of 2" in _failed_point(e, ["a", "b"], 0, 2)
    # in a part of a larger request
    assert "at point 12 of 20" in _failed_point(e, ["a", "b"], 10, 20)


def test_parse_output():
    profiles, oarr = _parse_output((ROW * 3 + OARR) * 2, 2)
    assert profiles.shape == (2, 3, 12)
    assert oarr.shape == (2, 100)


@pytest.mark.parametrize(
    "output",
    [
        "",
        ROW * 3 + OARR,  # second point missing
        ROW * 3 + OARR + ROW * 3,  # OARR of the second point missing
        (ROW * 3 + OARR) * 3,  # one point too many
        (ROW * 3 + OARR) * 2 + ROW,  # rows after the last point
        ROW * 3 + OARR + ROW * 2 + OARR,  # different number of heights
        OARR * 2,  # no heights
        ROW * 3 + OARR + ROW * 3 + OARR[:-10],  # truncated row
        (ROW * 3 + OARR) * 2 + "message from the model\n",
        (ROW * 3 + OARR).replace("2.0", "****", 1) + ROW * 3 + OARR,
    ],
)
def test_malformed_output(fake_driver, output):
    fake_driver(output, 0)
    with pytest.raises(RuntimeError):
        iri2026.timeprofile(
            ("2014-11-21T00", "2014-11-21T02"), timedelta(hours=1), (100, 120, 10), 0.0, 0.0
        )
