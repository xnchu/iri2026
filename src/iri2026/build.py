"""
iri2026: IRI-2026 International Reference Ionosphere from Python.

Updated to IRI-2026 by Xiangning Chu, Laboratory for Atmospheric and Space Physics (LASP),
University of Colorado Boulder. Derived from iri2020 by Michael Hirsch / space-physics
(https://github.com/space-physics/iri2020, MIT). IRI model: D. Bilitza and the COSPAR/URSI
IRI Working Group, https://irimodel.org.
"""

import importlib.resources as impr
import shutil
import subprocess
import os
import sys
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

# Same text as driver_version in src/iri_driver.f90
DRIVER_VERSION = "iri2026_driver 5"


class DriverError(RuntimeError):
    """the driver exists but cannot be run, or the build did not produce a usable driver"""


def ensure_driver(exe: Path) -> None:
    """Build the driver if it is missing or from an incompatible version.

    Processes that find the same missing or old driver build it once: the others wait for the
    lock and then use the new driver.
    """
    try:
        if is_current(exe):
            return
    except DriverError:
        # another process may be writing the file; decide while holding the lock
        pass

    with _locked(exe.with_name(exe.name + ".lock")):
        if is_current(exe):
            return
        build()
        if not is_current(exe):
            raise DriverError(f"the build did not produce a compatible driver {exe}")


def is_current(exe: Path) -> bool:
    """True if the driver reports the expected version, False if it is missing or reports
    another version. Raises DriverError if the driver cannot be run."""
    try:
        s = exe.stat()
    except FileNotFoundError:
        return False
    return _probe(str(exe), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


@lru_cache
def _probe(exe: str, *file_identity: int) -> bool:
    """Run the driver with --version, once per process unless the file changes.

    Drivers of version 2026.0.0 reject the argument with the message "need input parameters"
    and exit status 1. Any other failure means that the driver cannot be run here (for example
    its runtime libraries are missing). That is not a reason to replace it, so it is reported
    and not cached.
    """
    hint = "Delete this file to have it built again on the next call."
    try:
        ret = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, errors="replace"
        )
    except OSError as e:
        raise DriverError(f"cannot run the driver {exe}: {e}. {hint}") from e

    out = ret.stdout.strip()
    if ret.returncode == 0 and out.startswith("iri2026_driver "):
        return out == DRIVER_VERSION
    if ret.returncode == 1 and "need input parameters" in ret.stderr:
        return False

    msg = ret.stderr.strip() or out or "no output"
    raise DriverError(
        f"the driver {exe} failed with exit status {ret.returncode}: {msg}. {hint}"
    )


@contextmanager
def _locked(path: Path):
    """Exclusive lock between processes. The system releases it if the process ends."""
    with open(path, "a+b") as f:
        if sys.platform == "win32":
            import msvcrt

            f.seek(0)
            while True:
                try:
                    # waits up to 10 s for the first byte of the file, then raises OSError
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    continue
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(f, fcntl.LOCK_EX)
            except OSError:  # file system without lock support: continue without the lock
                yield
                return
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


def build():
    exe = shutil.which("cmake")
    if not exe:
        raise FileNotFoundError("CMake not available")

    with impr.as_file(impr.files(__package__).joinpath("CMakeLists.txt")) as f:
        s = f.parent
        b = s / "build"
        # Start from an empty build directory. CMakeCache.txt of an earlier build stores the
        # path of the compiler used then, which may no longer exist, and an upgrade can install
        # sources with timestamps older than the object files of the earlier build.
        shutil.rmtree(b, ignore_errors=True)
        g = []
        if sys.platform == "win32" and not os.environ.get("CMAKE_GENERATOR"):
            g = ["-G", "MinGW Makefiles"]
        subprocess.check_call([exe, f"-S{s}", f"-B{b}"] + g)
        subprocess.check_call([exe, "--build", str(b), "--parallel"])
