#!/usr/bin/env python3
"""
Compare TEC of the iri2026 driver with the unmodified IRI-2026 Fortran code, for altitude ranges
in ascending and descending order.

    python scripts/check_tec_upstream.py /path/to/IRI-2026

The directory is the unpacked IRI-2026 archive of https://irimodel.org (irisub.for, irifun.for,
...). scripts/tec_upstream.f90 is compiled with these sources and run in the data directory of the
package, so both use the same index files. Each case runs in a new process.

Two references:

* IRI_SUB and IRITEC from 0 km to the higher end of the altitude range in steps of 0.1 km, which
  is what the driver computes. With the compiler and flags of the driver, OARR(37) (TEC) and
  OARR(38) (percentage above hmF2) are the same to the last printed digit.
* IRI_WEB, the interface of iritest.for. It takes the TEC limits as separate inputs and integrates
  in steps of 1 km, so the driver agrees with it to about 1 %.

The exit status is 1 if a value of the driver differs from the first reference by more than
--rtol, or with --exact if the printed values are not the same.

Part of iri2026 (IRI-2026 update by Xiangning Chu, LASP, University of Colorado Boulder).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import iri2026
from iri2026.build import ensure_driver

ROOT = Path(__file__).resolve().parents[1]
PKG = Path(iri2026.__file__).parent
SOURCES = ["irisub", "irifun", "iritec", "iridreg", "iriflip", "igrf", "cira", "rocdrift"]

# year month day hour minute second glat glon
POINTS = [
    "2014 11 21 12 0 0 0 0",
    "2003 10 30 0 15 30 65.1 -147.5",
    "2009 1 15 6 0 0 -76.8 166.7",
    "2010 3 21 2 0 0 0 -60",
    "1996 9 22 3 0 0 35.2 137",
    "2021 6 21 18 30 0 -33.9 18.4",
]
# begin end step, km
RANGES = [
    "100 200 50",
    "200 100 -50",
    "100 220 50",
    "220 100 -50",
    "80 600 130",
    "600 80 -130",
    "90 1000 70",
    "1000 90 -70",
    "300 300 1",
]


def driver_compiler() -> str:
    """the compiler of the package driver, from its build directory; else FC, else gfortran"""
    cache = PKG / "build" / "CMakeCache.txt"
    if cache.is_file():
        m = re.search(r"^CMAKE_Fortran_COMPILER:\w+=(.+)$", cache.read_text(), re.MULTILINE)
        if m:
            return m.group(1)
    return os.environ.get("FC", "gfortran")


def build_reference(upstream: Path, fc: str, out: Path) -> Path:
    missing = [f for f in SOURCES if not (upstream / f"{f}.for").is_file()]
    if missing:
        raise SystemExit(f"{upstream} has no {', '.join(f + '.for' for f in missing)}")

    version = subprocess.run([fc, "--version"], capture_output=True, text=True).stdout
    # as the package build: gfortran with -O2, other compilers with their default flags
    flags = ["-O2", "-std=legacy", "-w"] if "GNU Fortran" in version else []
    exe = out / "tec_upstream"
    cmd = [fc, *flags, "-o", str(exe), str(ROOT / "scripts" / "tec_upstream.f90")]
    cmd += [str(upstream / f"{f}.for") for f in SOURCES]
    ret = subprocess.run(cmd, capture_output=True, text=True, cwd=out)
    if ret.returncode != 0:
        raise SystemExit(f"{' '.join(cmd)}\n{ret.stdout}{ret.stderr}")
    return exe


def run(cmd: list[str]) -> list[str]:
    """the values of the last line of output"""
    ret = subprocess.run(cmd, capture_output=True, text=True, cwd=PKG / "data", check=True)
    return ret.stdout.splitlines()[-1].split()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("upstream", type=Path, help="directory of the unpacked IRI-2026 archive")
    p.add_argument("--fc", help="Fortran compiler (default: the one of the package driver)")
    p.add_argument("--driver", type=Path, help="driver to check (default: the package driver)")
    p.add_argument("--rtol", type=float, default=1e-4, help="allowed relative difference of TEC")
    p.add_argument("--exact", action="store_true", help="require the same printed values")
    a = p.parse_args()

    driver = a.driver
    if driver is None:
        driver = PKG / ("iri2026_driver.exe" if os.name == "nt" else "iri2026_driver")
        ensure_driver(driver)
    fc = a.fc or driver_compiler()
    print(f"driver {driver}\nupstream sources {a.upstream.resolve()}\ncompiler {fc}\n")

    same = total = 0
    worst_sub = worst_web = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        ref = build_reference(a.upstream.resolve(), fc, Path(tmp))
        head = ("driver", "IRITEC 0.1 km", "IRI_WEB 1 km")
        print(f"{'point':32s}{'range':14s}" + "".join(f"{h:>16s}" for h in head))
        for point in POINTS:
            for alt in RANGES:
                args = [*point.split(), *alt.split()]
                oarr = run([str(driver.resolve()), *args])
                assert len(oarr) == 100, "driver output"
                sub = run([str(ref), "sub", *args])
                web = run([str(ref), "web", *args])

                total += 1
                same += oarr[36:38] == sub[:2]
                tec = float(oarr[36])
                worst_sub = max(worst_sub, abs(tec / float(sub[0]) - 1))
                worst_web = max(worst_web, abs(tec / float(web[0]) - 1))
                print(f"{point:32s}{alt:14s}{oarr[36]:>16s}{sub[0]:>16s}{web[0]:>16s}")

    print(
        f"\nOARR(37) and OARR(38) as printed are those of upstream IRITEC in {same} of {total} "
        f"cases\nlargest relative difference of TEC: {worst_sub:.1e} to upstream IRITEC "
        f"(0.1 km steps), {worst_web:.1e} to upstream IRI_WEB (1 km steps)"
    )
    failed = worst_sub > a.rtol or (a.exact and same != total)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
