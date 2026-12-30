"""
Building the driver: upgrade from a version with an incompatible driver, a build directory left
by an earlier build, a driver that cannot be run, and processes that start at the same time.
The tests that compile the Fortran code do so in a temporary copy of the package and do not
touch the installed driver.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import iri2026
import iri2026.build
from iri2026.build import DriverError, ensure_driver, is_current

from test_session import wait_until

EXE_NAME = "iri2026_driver.exe" if os.name == "nt" else "iri2026_driver"

BUILD = "from iri2026.build import build; build()"

RUN = """
import os, sys
import iri2026
assert os.path.samefile(os.path.dirname(iri2026.__file__), sys.argv[1])
iono = iri2026.IRI("2014-11-21T16", (100, 1000, 100), -11.95, -76.77)
assert iono.NmF2.item() > 0
"""

# like RUN, and writes one line to builds.log for each build that the process starts
RUN_LOGGED = """
import os, sys
import iri2026
import iri2026.build
assert os.path.samefile(os.path.dirname(iri2026.__file__), sys.argv[1])
build = iri2026.build.build
def logged_build():
    with open(os.path.join(os.path.dirname(sys.argv[1]), "builds.log"), "a") as f:
        f.write(str(os.getpid()) + "\\n")
    build()
iri2026.build.build = logged_build
iono = iri2026.IRI("2014-11-21T16", (100, 1000, 100), -11.95, -76.77)
assert iono.NmF2.item() > 0
"""


def copy_package(tmp_path: Path) -> tuple[Path, Path]:
    """copy of the installed package without driver and build directory; package dir, driver"""
    pkg = tmp_path / "iri2026"
    shutil.copytree(
        Path(iri2026.__file__).parent,
        pkg,
        ignore=shutil.ignore_patterns("build", "iri2026_driver*", "__pycache__", "tests"),
    )
    return pkg, pkg / EXE_NAME


def start_python(tmp_path: Path, pkg: Path, code: str) -> subprocess.Popen:
    """run code in a new interpreter that imports the copy of the package"""
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    return subprocess.Popen([sys.executable, "-c", code, str(pkg)], cwd=tmp_path, env=env)


def test_stale_driver_rebuilt_once(tmp_path, monkeypatch, capfd):
    pkg, exe = copy_package(tmp_path)
    assert not is_current(exe)

    def python(code):
        assert start_python(tmp_path, pkg, code).wait() == 0

    # a driver like that of 2026.0.0, which accepts exactly 11 arguments and no --version
    source = pkg / "src" / "iri_driver.f90"
    current = source.read_text(encoding="utf-8")
    old = current
    for new_text, old_text in [
        ("nargs == 1)", "nargs == -1)"),
        ("nargs /= 11 .and. nargs /= 12", "nargs /= 11"),
    ]:
        assert new_text in old
        old = old.replace(new_text, old_text)
    source.write_text(old, encoding="utf-8")
    python(BUILD)

    ret = subprocess.run([str(exe), "--version"], capture_output=True, text=True)
    assert ret.returncode != 0
    assert "need input parameters" in ret.stderr

    # the probe rejects this driver without showing its error message
    capfd.readouterr()
    assert not is_current(exe)
    assert capfd.readouterr().err == ""

    # upgrade the source with a timestamp older than the cached object files
    source.write_text(current, encoding="utf-8")
    mtime = exe.stat().st_mtime - 3600
    os.utime(source, (mtime, mtime))

    python(RUN)
    # this process has cached the result for the old driver and must check the new one
    assert is_current(exe)

    # the next run uses the same driver
    built = exe.stat().st_mtime_ns
    python(RUN)
    assert exe.stat().st_mtime_ns == built

    # an unchanged driver is not probed again, a changed one is
    def probe(*args, **kwargs):
        raise RuntimeError("driver probed")

    monkeypatch.setattr(subprocess, "run", probe)
    assert is_current(exe)
    os.utime(exe, (mtime, mtime))
    with pytest.raises(RuntimeError, match="driver probed"):
        is_current(exe)


def test_parallel_first_calls_build_once(tmp_path):
    """processes that find no driver at the same time: one builds, the others wait and use it"""
    pkg, exe = copy_package(tmp_path)

    procs = [start_python(tmp_path, pkg, RUN_LOGGED) for _ in range(4)]
    assert [p.wait() for p in procs] == [0, 0, 0, 0]

    assert len((tmp_path / "builds.log").read_text().split()) == 1
    assert is_current(exe)


def test_build_directory_of_earlier_build(tmp_path):
    """a build directory whose cached compiler no longer exists does not stop the rebuild"""
    pkg, exe = copy_package(tmp_path)

    def python(code):
        assert start_python(tmp_path, pkg, code).wait() == 0

    python(BUILD)

    # the compiler recorded by the earlier build has been removed from the system
    cache = pkg / "build" / "CMakeCache.txt"
    lines = cache.read_text(encoding="utf-8").splitlines()
    key = "CMAKE_Fortran_COMPILER:"
    compiler = [ln for ln in lines if ln.startswith(key)][0].split("=", 1)[1]
    missing = str(tmp_path / "removed" / "gfortran")
    files = [cache, *(pkg / "build" / "CMakeFiles").glob("*/CMakeFortranCompiler.cmake")]
    assert len(files) > 1
    for f in files:
        f.write_text(f.read_text(encoding="utf-8").replace(compiler, missing), encoding="utf-8")

    exe.unlink()
    python(RUN)
    assert is_current(exe)


def test_driver_that_cannot_run_is_kept(tmp_path, monkeypatch):
    """a file that cannot be executed is reported, not rebuilt"""

    def build():
        raise AssertionError("build started")

    monkeypatch.setattr(iri2026.build, "build", build)

    exe = tmp_path / EXE_NAME
    exe.write_bytes(b"not a program\n")
    exe.chmod(0o755)

    with pytest.raises(DriverError, match="cannot run the driver"):
        is_current(exe)
    with pytest.raises(DriverError, match="Delete this file"):
        ensure_driver(exe)
    assert exe.read_bytes() == b"not a program\n"


@pytest.mark.skipif(os.name == "nt", reason="uses a shell script as driver")
def test_driver_that_fails_is_kept(tmp_path, monkeypatch):
    """a driver that starts and fails for another reason than its version is reported"""

    def build():
        raise AssertionError("build started")

    monkeypatch.setattr(iri2026.build, "build", build)

    script = "#!/bin/sh\necho 'error while loading shared libraries' >&2\nexit 127\n"
    exe = tmp_path / EXE_NAME
    exe.write_text(script)
    exe.chmod(0o755)

    with pytest.raises(DriverError, match="exit status 127: error while loading shared"):
        ensure_driver(exe)
    assert exe.read_text() == script


@pytest.mark.skipif(os.name == "nt", reason="uses a shell script as driver and the change time")
def test_driver_rewritten_in_place_is_probed(tmp_path):
    """a driver with the same inode, size and modification time: only the change time differs"""
    exe = tmp_path / EXE_NAME

    def write(version):
        with open(exe, "r+") as f:
            f.write(f"#!/bin/sh\necho '{version}'\n")
        os.utime(exe, (1, 1))
        return exe.stat()

    exe.touch(mode=0o755)
    old = write(iri2026.build.DRIVER_VERSION)
    assert is_current(exe)

    other = iri2026.build.DRIVER_VERSION[:-1] + "x"
    # the change time has the resolution of the file system or of the clock of the kernel
    wait_until(lambda: write(other).st_ctime_ns != old.st_ctime_ns)
    new = exe.stat()
    assert (new.st_ino, new.st_size, new.st_mtime_ns) == (old.st_ino, old.st_size, old.st_mtime_ns)
    assert not is_current(exe)
