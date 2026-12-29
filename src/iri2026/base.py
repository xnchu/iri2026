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
from dateutil.parser import parse
from datetime import datetime
import xarray
import io
import os
import numpy as np
import importlib.resources as impr

from .build import build

SIMOUT = ["ne", "Tn", "Ti", "Te", "nO+", "nH+", "nHe+", "nO2+", "nNO+", "nCI", "nN+"]

# F1 layer models, mapped to jf(19), jf(20) in src/iri_driver.f90
F1_MODELS = ("scotto", "ducharme", "scotto_l", "none")

__all__ = ["IRI", "F1_MODELS"]


def IRI(
    time: str | datetime,
    altkmrange: list[float],
    glat: float,
    glon: float,
    f1_model: str = "scotto",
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
    """
    if f1_model not in F1_MODELS:
        raise ValueError(f"f1_model must be one of {', '.join(F1_MODELS)}; got {f1_model!r}")

    if isinstance(time, str):
        time = parse(time)

    assert len(altkmrange) == 3, "altitude (km) min, max, step"
    assert isinstance(glat, (int, float)) and isinstance(
        glon, (int, float)
    ), "glat, glon is scalar"
    # %% build IRI executable if needed
    iri_name = "iri2026_driver"
    if os.name == "nt":
        iri_name += ".exe"

    # %% run IRI
    with (
        impr.as_file(impr.files(__package__).joinpath(iri_name)) as exe,
        impr.as_file(impr.files(__package__).joinpath("data")) as data_path,
    ):

        if not exe.is_file():
            build()

        cmd = [
            str(exe),
            str(time.year),
            str(time.month),
            str(time.day),
            str(time.hour),
            str(time.minute),
            str(time.second),
            str(glat),
            str(glon),
            str(altkmrange[0]),
            str(altkmrange[1]),
            str(altkmrange[2]),
            f1_model,
        ]

        logging.info(" ".join(cmd))
        ret = subprocess.check_output(cmd, text=True, cwd=data_path)

    logging.debug(ret)
    if not ret:
        raise RuntimeError("IRI failed to run correctly--gave empty text output")
    # %% get altitude profile data
    Nalt = int((altkmrange[1] - altkmrange[0]) // altkmrange[2]) + 1

    arr = np.genfromtxt(io.StringIO(ret), max_rows=Nalt)
    arr = np.atleast_2d(arr)

    assert arr.ndim == 2 and arr.shape[1] == 12, f"bad text data output format, shape {arr.shape}"

    dsf = {k: (("alt_km"), v) for (k, v) in zip(SIMOUT, arr[:, 1:].T)}
    altkm = arr[:, 0]
    # %% get parameter data
    arr = np.genfromtxt(io.StringIO(ret), skip_header=Nalt)
    assert arr.ndim == 1 and arr.size == 100, "bad text data output format"
    # %% assemble output
    # OARR indices below are 0-based (Fortran OARR(n) -> arr[n-1]); see the OARR
    # table at the top of IRI_SUB in src/irisub.for (IRI-2026).
    iono = xarray.Dataset(
        dsf,
        coords={"time": [time], "alt_km": altkm, "glat": glat, "glon": glon},
        # OARR(41) F10.7 daily, OARR(52) daily ap
        attrs={"f107": arr[40], "ap": arr[51], "f1_model": f1_model},
    )

    # OARR(1:6), as returned by the Fortran code. NmF1 is the foF1-model value even when no F1
    # layer is in the profile (-1 with f1_model "none"); hmF1 > 0 tells whether the layer is in
    # the profile.
    for i, p in enumerate(["NmF2", "hmF2", "NmF1", "hmF1", "NmE", "hmE"]):
        iono[p] = (("time"), [arr[i]])

    iono["TEC"] = (("time"), [arr[36]])  # OARR(37), filled by IRITEC in the driver
    iono["EqVertIonDrift"] = (("time"), [arr[43]])  # OARR(44) m/s
    iono["foF2"] = (("time"), [arr[99]])  # OARR(100), local patch in irisub.for
    # OARR(40) F1 layer probability. With jf(19)=jf(20)=.false. ("none") irisub.for never
    # assigns f1pb, so OARR(40) holds an unset variable: reported as NaN, not computed.
    f1prob = float("nan") if f1_model == "none" else _prob(arr[39])
    iono["F1Prob"] = (("time"), [f1prob])
    # new in IRI-2026: occurrence probabilities in [0, 1]; the Fortran code returns
    # -1 when the model is not applicable (e.g. bubbles: daytime or |glat| > 45),
    # which is reported as NaN here.
    iono["EsProb"] = (("time"), [_prob(arr[90])])  # OARR(91) sporadic-E probability
    iono["BubbleProb"] = (("time"), [_prob(arr[91])])  # OARR(92) IBP-2023 bubble probability

    return iono


def _prob(x: float) -> float:
    """occurrence probability in [0, 1]; negative means not computed -> NaN"""
    return float(x) if x >= 0 else float("nan")
