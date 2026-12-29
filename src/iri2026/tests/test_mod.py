"""
iri2026 tests (IRI-2026 update by Xiangning Chu, LASP; derived from iri2020 tests by M. Hirsch).

Expected values come from iri2026 runs on 2026-09-16/17 with gfortran 12.5 after the
comparison with iri2020 (docs/comparison_iri2020.md) showed agreement of the peak parameters.
"""

import math
import os
import subprocess
from pathlib import Path

import pytest
from pytest import approx

import iri2026


def test_altitude_profile():
    """same case as iri2020's test; NmF2, hmF2, foF2 agree with iri2020 to < 0.01 %,
    ne at 200 km differs from iri2020 (2.4408e10) because of the IRI-2026 bottomside changes"""
    time = "2015-12-13T10"
    altkmrange = (100, 1000, 10.0)
    glat = 65.1
    glon = -147.5

    iri = iri2026.IRI(time, altkmrange, glat, glon)

    # .item() necessary for stability across OS, pytest versions, etc.
    assert iri["ne"][10].item() == approx(21691295700.0, rel=0.001)
    assert iri.NmF2.item() == approx(77149519900.0, rel=0.001)
    assert iri.hmF2.item() == approx(265.248932, rel=0.001)
    assert iri.foF2.item() == approx(2.49434066, rel=0.001)
    assert iri.TEC.item() == approx(2.09175945e16, rel=0.001)
    assert iri.EsProb.item() == approx(0.115254752, rel=0.001)
    # IBP bubble model not applicable at 65 N -> NaN
    assert math.isnan(iri.BubbleProb.item())


def test_equatorial_probabilities():
    """new IRI-2026 outputs: sporadic-E and plasma bubble occurrence probabilities"""
    iri = iri2026.IRI("2010-03-21T20", (100, 1000, 50.0), 0.0, -60.0)

    es = iri.EsProb.item()
    assert 0.0 <= es <= 1.0
    # 20 UT at 60 W is 16 LT: bubble model (18-06 LT) not applicable -> NaN or in [0, 1]
    bp = iri.BubbleProb.item()
    assert math.isnan(bp) or 0.0 <= bp <= 1.0

    # 02 UT at 60 W is 22 LT: bubble model applies
    iri = iri2026.IRI("2010-03-21T02", (100, 1000, 50.0), 0.0, -60.0)
    bp = iri.BubbleProb.item()
    assert 0.0 <= bp <= 1.0
    assert bp == approx(0.315841824, rel=0.001)
    assert 0.0 <= iri.EsProb.item() <= 1.0


def test_date_beyond_indices():
    """a date beyond the ig_rz.dat range must fail loudly (error stop in irifun.for)"""
    with pytest.raises((subprocess.CalledProcessError, RuntimeError)):
        iri2026.IRI("2035-01-01T00", (100, 1000, 50.0), 0.0, -60.0)


# F1 layer tests: Jicamarca 2014-11-21. NmF1 and hmF1 of the default model agree with a
# separate run of the unmodified upstream IRI-2026 Fortran code.
F1_ALT = (100, 1000, 20.0)
F1_LATLON = (-11.95, -76.77)


def test_f1_layer_absent():
    """daytime without F1 layer: NmF1 is the foF1-model value, hmF1 is not positive"""
    iri = iri2026.IRI("2014-11-21T12", F1_ALT, *F1_LATLON)

    assert iri.NmF1.item() == approx(2.42920243e11, rel=0.001)
    assert iri.hmF1.item() <= 0
    assert iri.F1Prob.item() == approx(0.0272783786, rel=0.001)


def test_f1_layer_present():
    iri = iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON)

    assert iri.NmF1.item() == approx(3.08633534e11, rel=0.001)
    assert iri.hmF1.item() == approx(201.223557, rel=0.001)
    assert iri.F1Prob.item() == approx(0.855960608, rel=0.001)


def test_f1_model_default():
    """the default is the Scotto et al. 1997 probability, jf(19)=jf(20)=.true."""
    default = iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON)
    scotto = iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON, f1_model="scotto")

    assert default.identical(scotto)
    assert default.attrs["f1_model"] == "scotto"


def test_f1_model_none():
    """no F1 layer: F2 peak unchanged, Ne between the E and F2 peaks differs"""
    default = iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON)
    no_f1 = iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON, f1_model="none")

    assert no_f1.attrs["f1_model"] == "none"
    assert no_f1.hmF1.item() <= 0
    assert no_f1.NmF1.item() == -1
    # OARR(40) is -1 in this mode, see test_raw_driver
    assert math.isnan(no_f1.F1Prob.item())
    assert no_f1.NmF2.item() == approx(default.NmF2.item(), rel=1e-6)
    assert no_f1.hmF2.item() == approx(default.hmF2.item(), rel=1e-6)

    # 200 km is next to hmF1 = 201 km of the default run
    assert default["ne"].sel(alt_km=200).item() == approx(3.07462636e+11, rel=0.001)
    assert no_f1["ne"].sel(alt_km=200).item() == approx(3.48621341e+11, rel=0.001)
    # above the F2 peak (401 km) the profile does not depend on the F1 layer
    top = slice(420, None)
    assert no_f1["ne"].sel(alt_km=top).values == approx(
        default["ne"].sel(alt_km=top).values, rel=1e-6
    )


@pytest.mark.parametrize("f1_model, prob", [("ducharme", 1.0), ("scotto_l", 0.959660888)])
def test_f1_model_alternatives(f1_model, prob):
    iri = iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON, f1_model=f1_model)

    assert math.isfinite(iri.NmF2.item())
    assert iri.attrs["f1_model"] == f1_model
    assert iri.F1Prob.item() == approx(prob, rel=0.001)


def test_raw_driver():
    """OARR as printed by the driver, without the NaN conversion of iri2026.IRI()"""
    iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON)  # builds the driver if needed

    pkg = Path(iri2026.__file__).parent
    exe = pkg / ("iri2026_driver.exe" if os.name == "nt" else "iri2026_driver")
    args = "2014 11 21 16 0 0 -11.95 -76.77 100 1000 20".split()

    def oarr(*f1_model):
        cmd = [str(exe), *args, *f1_model]
        out = subprocess.check_output(cmd, text=True, cwd=pkg / "data")
        return [float(x) for x in out.split()[-100:]]

    # NmF1, hmF1 and F1 probability are OARR(3), OARR(4) and OARR(40)
    none = oarr("none")
    assert (none[2], none[3], none[39]) == (-1, 0, -1)

    # the F1 model argument is optional
    default = oarr()
    assert default == oarr("scotto")
    assert default[39] == approx(0.855960608, rel=0.001)

    # a single argument other than --version is an input error
    ret = subprocess.run([str(exe), "2014"], capture_output=True, text=True)
    assert ret.returncode != 0
    assert "need input parameters" in ret.stderr


def test_storm_correction_at_start_of_ap_indices():
    """The storm model needs 13 three-hourly ap values and apf107.dat starts on 1958-01-01, so
    the correction OARR(45) is available from 1958-01-02 12 UT on and is -1 before. The ap of
    the current 3 hours OARR(51) is in the table at all of these times"""
    iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON)  # builds the driver if needed

    pkg = Path(iri2026.__file__).parent
    exe = pkg / ("iri2026_driver.exe" if os.name == "nt" else "iri2026_driver")

    def storm_correction_and_ap(day, hour):
        cmd = [str(exe), *f"1958 1 {day} {hour} 0 0 50 0 100 1000 50".split()]
        out = subprocess.check_output(cmd, text=True, cwd=pkg / "data")
        oarr = out.split()[-100:]
        return float(oarr[44]), float(oarr[50])

    # ap from the first two lines of apf107.dat
    too_early = [(1, 0, 80), (1, 11, 27), (1, 12, 18), (1, 23, 27), (2, 0, 32), (2, 11, 27)]
    for day, hour, ap in too_early:
        assert storm_correction_and_ap(day, hour) == (-1, ap), (day, hour)
    for day, hour, ap in [(2, 12, 22), (2, 23, 6), (3, 0, 7)]:
        corr, ap_now = storm_correction_and_ap(day, hour)
        assert corr > 0, (day, hour)
        assert ap_now == ap, (day, hour)


def test_f1_model_invalid():
    with pytest.raises(ValueError, match="scotto, ducharme, scotto_l, none"):
        iri2026.IRI("2014-11-21T16", F1_ALT, *F1_LATLON, f1_model="Scotto")
