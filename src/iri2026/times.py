"""
iri2026: IRI-2026 International Reference Ionosphere from Python.

Updated to IRI-2026 by Xiangning Chu, Laboratory for Atmospheric and Space Physics (LASP),
University of Colorado Boulder. Derived from iri2020 by Michael Hirsch / space-physics
(https://github.com/space-physics/iri2020, MIT). IRI model: D. Bilitza and the COSPAR/URSI
IRI Working Group, https://irimodel.org.
"""

from __future__ import annotations
from argparse import ArgumentParser
from datetime import timedelta
import logging


from .base import F1_MODELS
from .vprofile import timeprofile


def main(time: list[str], alt_km: list[float], glat: float, glon: float, f1_model: str = "scotto"):
    """IRI time profile"""
    return timeprofile(
        (time[0], time[1]),
        timedelta(hours=float(time[2])),
        alt_km,
        glat,
        glon,
        f1_model=f1_model,
    )


def cli():
    p = ArgumentParser()
    p.add_argument("time", help="start yy-mm-dd, stop yy-mm-dd, step_hour", nargs=3)
    p.add_argument("latlon", help="geodetic latitude, longitude (degrees)", nargs=2, type=float)
    p.add_argument(
        "-alt_km",
        help="altitude START STOP STEP (km)",
        type=float,
        nargs=3,
        default=(100, 200, 20),
    )
    p.add_argument(
        "--f1-model",
        help="F1 layer model, IRI switches jf(19), jf(20) (default: %(default)s)",
        choices=F1_MODELS,
        default="scotto",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    P = p.parse_args()

    if P.verbose:
        logging.basicConfig(level=logging.DEBUG)

    iono = main(P.time, P.alt_km, *P.latlon, f1_model=P.f1_model)

    try:
        from matplotlib.pyplot import show
        from .plots import timeprofile as plot_time

        plot_time(iono)
        show()
    except ImportError as e:
        raise SystemExit(f"Skipped plotting tests {e}")


if __name__ == "__main__":
    cli()
