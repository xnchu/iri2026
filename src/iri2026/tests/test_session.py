"""
The driver process that stays alive between calls: number of processes, failures, fork and spawn,
threads, end of the interpreter. Results must be those of a process of its own for each call.
"""

import logging
import multiprocessing
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import iri2026
from iri2026 import _session, base
from iri2026.vprofile import datetimerange

from test_batch import ALT, POINTS, assert_same

LIMA = (-11.95, -76.77)
HOUR = timedelta(hours=1)

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses Linux features")
posix = pytest.mark.skipif(os.name != "posix", reason="uses POSIX signals")


LIMIT = 30  # seconds after which something that a test waits for counts as failed


def wait_until(condition):
    end = time.monotonic() + LIMIT
    while not condition():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.001)


def start_thread(target, *args) -> threading.Thread:
    # daemon: a thread that never ends does not keep the interpreter alive
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def join(thread):
    thread.join(LIMIT)
    assert not thread.is_alive(), "the thread does not end"


@pytest.fixture
def pool(monkeypatch):
    """A pool without processes; nothing it started may run after the test. After the time limit
    the processes are killed, which ends requests that wait for them, and the test fails."""
    monkeypatch.delenv("IRI2026_PERSISTENT", raising=False)
    pool = _session.SessionPool()
    monkeypatch.setattr(base, "pool", pool)
    done = threading.Event()
    expired = []

    def watch():
        while not done.wait(1 if expired else LIMIT):
            expired.append(1)
            for s in list(pool._all):
                s.proc.kill()

    watchdog = start_thread(watch)
    yield pool
    sessions = list(pool._all)
    pool.close_all()
    done.set()
    join(watchdog)
    assert not expired, "the test took too long"
    assert not pool._all
    assert all(s.proc.returncode is not None for s in sessions)


def session(pool):
    """the only session of the pool"""
    (s,) = pool._idle
    assert pool._all == {s}
    return s


def one_call(i: int = 0):
    time, glat, glon = POINTS[i]
    return iri2026.IRI(time, ALT, glat, glon)


def many_points(n=60, **kwargs):
    """a request that is sent to the driver in several pieces"""
    start = datetime(2014, 11, 21)
    return iri2026.timeprofile((start, start + n * HOUR), HOUR, (300, 300, 1), *LIMA, **kwargs)


def test_one_process_for_many_calls(pool, monkeypatch):
    calls = [
        *(lambda i=i: one_call(i) for i in (0, 3, 4, 13, 0)),
        lambda: iri2026.IRI("2014-11-21T16", ALT, *LIMA, f1_model="none"),
        lambda: iri2026.IRI("2014-11-21T16", ALT, *LIMA, tec=False),
        lambda: iri2026.IRI("2014-11-21T16", ALT, *LIMA),
        lambda: iri2026.geoprofile((-60, 61, 30.0), -76.77, 300, "2014-11-21T16"),
        lambda: many_points(5),
        lambda: iri2026.points("2014-11-21T16", [0, 1], 0, alt_km=300),
        lambda: iri2026.grid("2014-11-21T16", [0, 1], [0, 10], alt_km=300),
    ]
    results = [calls[0]()]
    pid = session(pool).proc.pid
    results += [f() for f in calls[1:]]
    assert session(pool).proc.pid == pid
    assert pool.started == 1

    monkeypatch.setenv("IRI2026_PERSISTENT", "0")
    for n, (f, persistent) in enumerate(zip(calls, results), start=1):
        assert_same(f(), persistent)
        assert pool.started == 1 + n


def test_not_persistent_leaves_no_process(pool, monkeypatch):
    monkeypatch.setenv("IRI2026_PERSISTENT", "0")
    many_points(4, workers=2)
    assert pool.started == 2
    assert not pool._all


def test_request_in_pieces(pool):
    """many points in one request, in pieces that do not fill a pipe"""
    lines = [f"{i} " * 10 + "\n" for i in range(1000)]
    chunks = list(_session._chunks(lines))
    assert b"".join(c for c, _ in chunks) == "".join(lines).encode()
    assert sum(n for _, n in chunks) == len(lines)
    assert all(len(c) <= 2048 and c.count(b"\n") == n for c, n in chunks)
    assert list(_session._chunks(["x" * 5000])) == [(b"x" * 5000, 1)]

    iono = many_points()
    assert iono.sizes["time"] == 60
    for i in (0, 30, 59):
        one = iri2026.IRI(iono.time.values[i].astype("M8[us]").item(), (300, 300, 1), *LIMA)
        assert one.NmF2.item() == iono.NmF2[i].item()
    # replies larger than a pipe: 28 points of 1000 heights are more than 5 MB
    start = datetime(2014, 11, 21)
    iono = iri2026.timeprofile((start, start + 30 * HOUR), HOUR, (1, 1000, 1), *LIMA, tec=False)
    assert dict(iono.sizes) == {"time": 30, "alt_km": 1000}
    assert pool.started == 1


@pytest.mark.parametrize("workers", [1, 3])
def test_date_beyond_indices(pool, caplog, workers):
    """the error names the first failing point in the order of the request; the next call works"""
    ref = one_call()
    times = ["2014-11-21"] * 5 + ["2035-01-01"] * 3 + ["2014-11-21"]
    with pytest.raises(subprocess.CalledProcessError) as e:
        iri2026.points(times, 1.5, range(9), alt_km=300, workers=workers)

    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(messages) == 1
    assert "at point 6 of 9 " in messages[0]
    assert messages[0].endswith(": 2035 1 1 0 0 0 1.5 5.0 300.0 300.0 1.0")
    if hasattr(e.value, "add_note"):
        assert e.value.__notes__ == messages
    assert e.value.returncode > 0

    assert_same(one_call(), ref)


def test_failing_first_point_is_run_once(pool):
    """a point that stops the model is not taken for a driver that ended between two calls"""
    one_call()
    with pytest.raises(subprocess.CalledProcessError):
        iri2026.IRI("2035-01-01", ALT, 0.0, 0.0)
    assert pool.started == 1
    assert not pool._all
    one_call()
    assert pool.started == 2


def test_driver_ended_between_calls(pool):
    ref = one_call()
    old = session(pool).proc
    old.kill()
    old.wait()
    assert_same(one_call(), ref)
    assert pool.started == 2
    assert session(pool).proc.pid != old.pid


@linux
def test_driver_killed_just_before_call(pool):
    """The end of the driver is not visible yet when the request is written. The driver has not
    read the request, so it is sent to a new process."""
    ref = one_call()
    s = session(pool)
    os.kill(s.proc.pid, signal.SIGSTOP)
    result = []
    thread = start_thread(lambda: result.append(one_call()))
    wait_until(lambda: _session._unread(s.stdin.fileno()) > 0)
    os.kill(s.proc.pid, signal.SIGKILL)
    join(thread)
    assert_same(result[0], ref)
    assert pool.started == 2


def test_driver_killed_during_request(pool, monkeypatch, caplog):
    ref = many_points()
    s = session(pool)
    read = _session.Session._read

    def read_and_kill(self, npoint):
        result = read(self, npoint)
        s.proc.kill()
        s.proc.wait()
        return result

    monkeypatch.setattr(_session.Session, "_read", read_and_kill)
    with pytest.raises(subprocess.CalledProcessError) as e:
        many_points()
    assert e.value.returncode != 0
    assert e.value.output.count("\n") > 3
    assert "the IRI driver stopped with exit status" in caplog.text
    assert not pool._all

    monkeypatch.undo()
    monkeypatch.setattr(base, "pool", pool)
    assert_same(many_points(), ref)


@linux
def test_driver_killed_while_computing_first_point(pool):
    one_call()
    s = session(pool)
    error = []

    def slow_call():
        try:
            iri2026.IRI("2014-11-21", (30000, 30000, 1), *LIMA)  # TEC up to 30000 km
        except subprocess.CalledProcessError as e:
            error.append(e)

    thread = start_thread(slow_call)
    wait_until(lambda: s not in pool._idle and _session._unread(s.stdin.fileno()) == 0)
    time.sleep(0.02)
    os.kill(s.proc.pid, signal.SIGKILL)
    join(thread)
    assert [e.returncode for e in error] == [-signal.SIGKILL]
    assert pool.started == 1
    one_call()


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("exception", [KeyboardInterrupt, ValueError])
def test_interrupted_request(pool, monkeypatch, exception, workers):
    """replies of an interrupted request do not reach the next one"""
    ref = many_points()
    read = _session.Session._read
    calls = []

    def interrupted(self, npoint):
        calls.append(1)
        if len(calls) == 1:
            raise exception
        return read(self, npoint)

    monkeypatch.setattr(_session.Session, "_read", interrupted)
    before = session(pool)
    with pytest.raises(exception):
        many_points(workers=workers)
    assert before.proc.returncode is not None or workers == 2
    assert all(s.proc.returncode is None for s in pool._all)
    assert pool._all == set(pool._idle)

    assert_same(many_points(), ref)
    assert_same(one_call(), one_call())


@posix
@pytest.mark.parametrize("workers", [1, 3])
def test_signal_during_request(pool, workers):
    """Ctrl-C does not wait for the remaining points"""

    def handler(signum, frame):
        raise KeyboardInterrupt

    old = signal.signal(signal.SIGALRM, handler)
    try:
        t = time.monotonic()
        signal.setitimer(signal.ITIMER_REAL, 0.5)
        with pytest.raises(KeyboardInterrupt):
            # takes minutes
            iri2026.points("2014-11-21", 0, [0] * 2000, alt_km=30000, workers=workers)
        assert time.monotonic() - t < 15
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
    assert not pool._all
    one_call()


PROGRAM = f"""
import os, signal, sys, threading, time
timer = threading.Timer({LIMIT}, os._exit, [99])  # for a test that waits for its output
timer.daemon = True
timer.start()
"""


@pytest.fixture
def program(tmp_path):
    """a session with a Python program instead of the driver; it is killed after the test"""
    sessions = []

    def start(code):
        cmd = [sys.executable, "-c", PROGRAM + code]
        sessions.append(_session.Session(cmd, tmp_path, ()))
        return sessions[-1]

    yield start
    for s in sessions:
        s.proc.kill()
        s.proc.wait(LIMIT)
        s.close_pipes()


@pytest.mark.parametrize("ignore_terminate", [False, True])
def test_close_ends_a_driver_that_does_not_end(program, monkeypatch, ignore_terminate):
    """a process that ignores the end of its input is terminated, and then killed"""
    monkeypatch.setattr(_session, "_GRACE", 0.2)
    ignore = "signal.signal(signal.SIGTERM, signal.SIG_IGN)" if ignore_terminate else ""
    s = program(f"{ignore}\nprint('ready', flush=True)\ntime.sleep(600)")
    assert s.stdout.read(5) == b"ready"

    status = []
    join(start_thread(lambda: status.append(s.close())))
    assert status == [s.proc.returncode]
    if os.name == "posix":
        assert status == [-signal.SIGKILL if ignore_terminate else -signal.SIGTERM]


REPLY = "100. " * 12 + "\n\n" + "1. " * 100 + "\n"


def test_output_after_last_reply(program):
    """such a session is not used again, whether the output comes with the reply or later"""
    s = program(f"sys.stdout.write({REPLY!r} + 'message\\n'); sys.stdout.flush(); time.sleep(600)")
    time.sleep(0.1)
    with pytest.raises(RuntimeError, match="output after the last point"):
        s.request(["point\n"])

    code = f"""
for line in sys.stdin:
    sys.stdout.write({REPLY!r})
    sys.stdout.flush()
    if "late" in line:
        time.sleep(0.2)
        print("message", flush=True)
"""
    s = program(code)
    assert s.request(["point\n"]) == [REPLY]
    assert s.usable()
    assert s.request(["late\n"]) == [REPLY]
    if hasattr(_session.select, "poll"):
        wait_until(lambda: not s.usable())
        assert s.proc.poll() is None


def test_changed_files_restart_driver(pool, monkeypatch):
    ref = one_call()
    pid = session(pool).proc.pid
    signature = _session.signature
    monkeypatch.setattr(_session, "signature", lambda *args: (*signature(*args), "changed"))
    assert_same(one_call(), ref)
    assert pool.started == 2
    assert session(pool).proc.pid != pid
    one_call()
    assert pool.started == 2


def test_signature(tmp_path):
    exe = tmp_path / "driver"
    files = [exe, tmp_path / "apf107.dat", tmp_path / "ig_rz.dat"]
    for f in files:
        f.write_text("1")
    seen = {_session.signature(exe, tmp_path)}
    assert {_session.signature(exe, tmp_path)} == seen

    for f in files:
        os.utime(f, (1, 1))
        seen.add(_session.signature(exe, tmp_path))
        f.write_text("12")
        os.utime(f, (1, 1))
        seen.add(_session.signature(exe, tmp_path))
    assert len(seen) == 7

    # new files with the same size and time, as with a build or an update that replaces the file
    for f in files:
        new = tmp_path / "new"
        new.write_text("12")
        os.utime(new, (1, 1))
        os.replace(new, f)
        seen.add(_session.signature(exe, tmp_path))
    assert len(seen) == 10

    # written in place with the same size, and the time set back: only the change time differs
    def rewrite(f):
        with open(f, "r+") as h:
            h.write("34")
        os.utime(f, (1, 1))
        return f.stat()

    if os.name == "posix":
        for f in files:
            old = f.stat()
            # the change time has the resolution of the file system or of the clock of the kernel
            wait_until(lambda f=f, old=old: rewrite(f).st_ctime_ns != old.st_ctime_ns)
            new = f.stat()
            assert (new.st_ino, new.st_size, new.st_mtime_ns) == (
                old.st_ino,
                old.st_size,
                old.st_mtime_ns,
            )
            seen.add(_session.signature(exe, tmp_path))
        assert len(seen) == 13

    files[1].unlink()
    seen.add(_session.signature(exe, tmp_path))
    assert len(seen) == (14 if os.name == "posix" else 11)


@pytest.mark.parametrize("name", ["apf107.dat", "ig_rz.dat"])
def test_replaced_indices_file(pool, monkeypatch, tmp_path, name):
    """an indices file replaced by one of the same size and time is read by the next call"""
    data = tmp_path / "data"
    shutil.copytree(Path(iri2026.__file__).parent / "data", data)
    run = pool.run
    monkeypatch.setattr(pool, "run", lambda exe, _, *args: run(exe, data, *args))
    ref = one_call()
    assert_same(one_call(), ref)
    assert pool.started == 1

    path = data / name
    old = path.stat()
    text = path.read_bytes()
    if name == "apf107.dat":
        # F10.7 of all days, FORMAT(3I3,9I3,I3,3F5.1)
        lines = [line[:39] + b"123.4" + line[44:] for line in text.splitlines(keepends=True)]
        new_text = b"".join(lines)
    else:
        new_text = text
    assert len(new_text) == len(text)
    new = data / "new"
    new.write_bytes(new_text)
    os.utime(new, ns=(old.st_atime_ns, old.st_mtime_ns))
    os.replace(new, path)
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (old.st_size, old.st_mtime_ns)

    iono = one_call()
    assert pool.started == 2
    if name == "apf107.dat":
        assert ref.f107 != 123.4
        assert iono.f107 == pytest.approx(123.4)
    else:
        assert_same(iono, ref)


def test_threads(pool, monkeypatch):
    """each request has its own process; idle ones above the number of CPUs are ended"""
    ref = [one_call(i) for i in range(12)]
    monkeypatch.setattr(_session, "_usable_cpus", lambda: 2)
    start = threading.Barrier(4)
    results = {}

    def work(k):
        start.wait(LIMIT)
        for i in range(k, 12, 4):
            results[i] = one_call(i)

    threads = [start_thread(work, k) for k in range(4)]
    for t in threads:
        join(t)

    for i in range(12):
        assert_same(results[i], ref[i])
    assert len(pool._idle) <= 2
    assert pool._all == set(pool._idle)


@pytest.mark.parametrize(
    "make",
    [
        lambda **k: iri2026.timeprofile(
            ("2014-11-21", "2014-11-21T07"), HOUR, [100, 200, 20], *LIMA, **k
        ),
        lambda **k: iri2026.geoprofile((-60, 61, 20.0), -76.77, 300, "2014-11-21T16", **k),
        lambda **k: iri2026.points("2014-11-21T16", range(7), 0, alt_km=range(200, 900, 100), **k),
        lambda **k: iri2026.grid("2014-11-21T16", [0, 1], [0, 1, 2], altkmrange=ALT, **k),
    ],
)
def test_workers(pool, monkeypatch, make):
    ref = make()
    npoint = ref.NmF2.size
    run = pool.run
    parts = []

    def recorded(exe, data_path, lines, *args):
        parts.append(len(lines))
        return run(exe, data_path, lines, *args)

    monkeypatch.setattr(pool, "run", recorded)
    for workers in (1, 2, 4, 50):
        parts.clear()
        assert_same(make(workers=workers), ref)
        assert len(parts) == min(workers, npoint)
        assert sum(parts) == npoint and max(parts) - min(parts) <= 1
    for workers in (0, -1):
        with pytest.raises(ValueError, match="workers"):
            make(workers=workers)


def test_tec_false(pool):
    """only TEC differs, and it is computed again by later calls"""
    tlim = (datetime(2014, 11, 21), datetime(2014, 11, 21, 3))
    calls = [
        lambda **k: iri2026.IRI("2014-11-21T16", ALT, *LIMA, **k),
        lambda **k: iri2026.timeprofile(tlim, HOUR, ALT, *LIMA, **k),
        lambda **k: iri2026.geoprofile((-60, 61, 30.0), -76.77, 300, "2014-11-21T16", **k),
        lambda **k: iri2026.points(datetimerange(*tlim, HOUR), *LIMA, altkmrange=ALT, **k),
        lambda **k: iri2026.grid("2014-11-21T16", [0, 1], [0, 1], alt_km=300, **k),
    ]
    first = [f() for f in calls]
    for f, ref in zip(calls, first):
        without = f(tec=False)
        assert without.TEC.isnull().all()
        assert (ref.TEC > 0).all()
        assert without.TEC.dtype == ref.TEC.dtype
        assert_same(without.assign(TEC=ref.TEC), ref)
        assert_same(f(tec=True), ref)
    assert pool.started == 1


def test_tec_false_reaches_driver(pool, monkeypatch):
    """TEC is not computed: the driver returns -1 as OARR(37) and OARR(38), before TEC is NaN"""
    returned = []
    run_driver = base._run_driver

    def recorded(*args):
        profiles, oarr = run_driver(*args)
        returned.append(oarr[:, 36:38].copy())
        return profiles, oarr

    monkeypatch.setattr(base, "_run_driver", recorded)
    tlim = ("2014-11-21", "2014-11-21T02")
    for call in [
        lambda **k: iri2026.IRI("2014-11-21T16", ALT, *LIMA, **k),
        lambda **k: iri2026.timeprofile(tlim, HOUR, list(ALT), *LIMA, **k),
        lambda **k: iri2026.geoprofile((-60, 61, 60.0), -76.77, 300, "2014-11-21T16", **k),
        lambda **k: iri2026.points("2014-11-21T16", [0, 1], 0, alt_km=300, **k),
        lambda **k: iri2026.grid("2014-11-21T16", [0, 1], 0, altkmrange=ALT, **k),
    ]:
        returned.clear()
        call(tec=False)
        call(tec=True)
        call()
        without, with_tec, default = returned
        assert (without == -1).all()
        assert (with_tec[:, 0] > 0).all() and (with_tec[:, 1] >= 0).all()
        assert (default == with_tec).all()


# -- other interpreter processes


def processes(mark: str, name: str = "") -> list[int]:
    """Running processes with this value in the environment, which child processes inherit, and with
    the name in the command line. Empty on systems without /proc."""
    found = []
    for p in Path("/proc").iterdir() if Path("/proc/self/environ").exists() else ():
        try:
            if (
                p.name.isdigit()
                and mark.encode() in p.joinpath("environ").read_bytes()
                and name.encode() in p.joinpath("cmdline").read_bytes()
            ):
                found.append(int(p.name))
        except OSError:  # of another user, or ended
            pass
    return found


def run_script(
    tmp_path: Path, code: str, *args: str, wait: float = 0, env: dict | None = None
) -> subprocess.CompletedProcess:
    """
    Run a script and check that its drivers have ended. The driver of a child process that ends
    without the exit handlers of Python can take a moment (wait, in seconds).

    Nothing that the script started is left running. The output goes to files, because a child
    process that is still running would keep a pipe open.
    """
    script = tmp_path / "script.py"
    script.write_text(code)
    mark = f"iri2026-test-{uuid.uuid4()}"
    out, err = tmp_path / "stdout.txt", tmp_path / "stderr.txt"
    with open(out, "w") as fout, open(err, "w") as ferr:
        proc = subprocess.Popen(
            [sys.executable, str(script), *args],
            env={**os.environ, "IRI2026_TEST_MARK": mark, **(env or {})},
            stdout=fout,
            stderr=ferr,
        )
    try:
        status = proc.wait(2 * LIMIT)
        end = time.monotonic() + wait
        while processes(mark, "iri2026_driver") and time.monotonic() < end:
            time.sleep(0.01)
        assert processes(mark, "iri2026_driver") == [], err.read_text()
    finally:
        proc.kill()
        proc.wait(LIMIT)
        for pid in processes(mark):
            with suppress(ProcessLookupError):
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    return subprocess.CompletedProcess(script, status, out.read_text(), err.read_text())


POOL_SCRIPT = """
import multiprocessing, os, sys
import iri2026
from iri2026._session import pool

ARGS = [(f"2014-{m:02d}-21T16", (100, 600, 100), -11.95, 10.0 * m) for m in range(1, 7)]

def call(args):
    ds = iri2026.IRI(*args)
    return ds, os.getpid(), pool._idle[0].proc.pid, pool.started

if __name__ == "__main__":
    serial = [call(a) for a in ARGS]
    driver = serial[0][2]
    with multiprocessing.get_context(sys.argv[1]).Pool(2) as workers:
        parallel = workers.map(call, ARGS, chunksize=1)
        # the driver of the parent works while the children are alive
        assert call(ARGS[0])[0].identical(serial[0][0])
        parallel += workers.map(call, ARGS, chunksize=1)
    after = [call(a) for a in ARGS]
    for a, b in zip(serial * 2 + serial, parallel + after):
        assert a[0].identical(b[0])
    assert {r[2] for r in serial + after} == {driver}
    assert after[-1][3] == 1
    for ds, pid, child_driver, started in parallel:
        assert pid != os.getpid() and child_driver != driver and started == 1
    print("done")
"""


@pytest.mark.parametrize("method", ["fork", "spawn"])
def test_multiprocessing(tmp_path, method):
    if method not in multiprocessing.get_all_start_methods():
        pytest.skip(f"no start method {method}")
    ret = run_script(tmp_path, POOL_SCRIPT, method, wait=10)
    assert (ret.returncode, ret.stdout.strip(), ret.stderr) == (0, "done", "")


FORK_SCRIPT = """
import os, sys, threading, time
import iri2026
from iri2026._session import pool

def call(hour):
    return iri2026.IRI(f"2014-11-21T{hour:02d}", (300, 300, 1), 0.0, 0.0)

ref = [call(h) for h in range(3)]
driver = pool._idle[0].proc.pid

# fork while another thread waits for the driver
slow = []
thread = threading.Thread(
    target=lambda: slow.append(iri2026.IRI("2014-11-21T00", (300, 30000, 29700), 0.0, 0.0)),
    daemon=True,
)
thread.start()
end = time.monotonic() + 20
while not (pool._all and not pool._idle):
    assert time.monotonic() < end
    time.sleep(0.001)
time.sleep(0.02)

for how in ("_exit", "exit"):
    pid = os.fork()
    if pid == 0:
        assert not pool._all and not pool._idle
        if how == "_exit":
            os._exit(0 if call(1).identical(ref[1]) else 1)
        assert call(2).identical(ref[2])
        sys.exit()
    assert os.waitpid(pid, 0)[1] == 0, how

thread.join(30)
assert not thread.is_alive()
assert slow[0].ne[0] == ref[0].ne[0] and slow[0].NmF2.item() == ref[0].NmF2.item()
assert call(1).identical(ref[1])
assert pool._idle[0].proc.pid == driver and pool.started == 1

# the driver sees the end of its input while a child is alive, so the child has closed its copies
pid = os.fork()
if pid == 0:
    time.sleep(30)
    os._exit(0)
session = pool._idle[0]
status = session.close()
os.kill(pid, 9)
os.waitpid(pid, 0)
assert status == 0, status
print("done")
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no os.fork")
def test_fork(tmp_path):
    """children leave the driver of the parent alone, also one that is in use"""
    ret = run_script(tmp_path, FORK_SCRIPT, wait=10)
    assert (ret.returncode, ret.stdout.strip()) == (0, "done"), ret.stderr


FORK_START_SCRIPT = """
import os, subprocess, sys, threading, time
import iri2026
from iri2026 import _session

forking = threading.Event()

class SlowPopen(subprocess.Popen):
    # the pipes exist, the process does not yet
    def _execute_child(self, *args):
        forking.set()
        time.sleep(0.3)
        super()._execute_child(*args)

def call(year):
    try:
        result.append(iri2026.IRI(f"{year}-11-21", (300, 300, 1), 0.0, 0.0).NmF2.item())
    except subprocess.CalledProcessError as e:
        result.append(e.returncode)

iri2026.IRI("2014-11-21", (300, 300, 1), 0.0, 0.0)  # checks the version of the driver
_session.pool.close_idle()
_session.subprocess.Popen = SlowPopen

# The driver ends at a date outside the indices files. The end of its output is not seen as long as
# a child has the other end of the pipe. A process that is not used again ends with its input.
for year in (2035, 2014):
    result = []
    forking.clear()
    thread = threading.Thread(target=call, args=(year,), daemon=True)
    thread.start()
    assert forking.wait(20)
    t = time.monotonic()
    pid = os.fork()
    if pid == 0:
        time.sleep(15)
        os._exit(0)
    thread.join(8)
    ended = not thread.is_alive()
    statuses = [s.close() for s in list(_session.pool._idle)]
    os.kill(pid, 9)
    os.waitpid(pid, 0)
    assert ended, "the call waits for the child"
    assert result[0] > 0
    assert statuses == ([0] if year == 2014 else []), statuses

# a fork by the thread that has the lock, and the hooks run by subprocess with preexec_fn
_session.subprocess.Popen = subprocess.Popen = SlowPopen.__base__
with _session.pool._starting:
    pid = os.fork()
    if pid == 0:
        call(2014)
        os._exit(0 if result[-1] == result[0] else 1)
    assert os.waitpid(pid, 0)[1] == 0
    assert subprocess.run([sys.executable, "-c", ""], preexec_fn=int).returncode == 0
print("done")
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no os.fork")
def test_fork_while_driver_is_started(tmp_path):
    """a child forked by another thread at this moment does not keep the pipes of the driver"""
    ret = run_script(tmp_path, FORK_START_SCRIPT, wait=10)
    assert (ret.returncode, ret.stdout.strip()) == (0, "done"), ret.stderr


REBUILD_SCRIPT = """
import os, shutil
import iri2026
from iri2026 import base, build, _session

exe = [f for f in os.scandir(os.path.dirname(iri2026.__file__)) if f.name in (
    "iri2026_driver", "iri2026_driver.exe")][0].path
assert os.path.samefile(os.path.dirname(exe), "iri2026")

def call():
    return iri2026.IRI("2014-11-21", (300, 300, 1), 0.0, 0.0)

ref = call()
old = _session.pool._idle[0].proc
version = build.DRIVER_VERSION
running = []

def fake_build():
    running.append(old.returncode is None)
    # fails on Windows if a process uses the file
    shutil.copy2(exe, "new")
    os.replace("new", exe)
    build.DRIVER_VERSION = version
    build._probe.cache_clear()

build.build = fake_build
build.DRIVER_VERSION = "iri2026_driver 0"
build._probe.cache_clear()
assert call().identical(ref)
assert running == [False]
assert _session.pool.started == 2 and len(_session.pool._all) == 1
print("done")
"""


def test_rebuild_closes_idle_drivers(tmp_path):
    """Windows cannot replace the file of a running driver"""
    one_call()  # builds the driver if needed
    ignore = shutil.ignore_patterns("build", "tests", "__pycache__", "*.lock")
    shutil.copytree(Path(iri2026.__file__).parent, tmp_path / "iri2026", ignore=ignore)
    code = f"import os; os.chdir({str(tmp_path)!r})\n" + REBUILD_SCRIPT
    ret = run_script(tmp_path, code, env={"PYTHONPATH": str(tmp_path)})
    assert (ret.returncode, ret.stdout.strip()) == (0, "done"), ret.stderr


EXIT_SCRIPT = """
import atexit, os, sys, threading, time

def late():
    print(iri2026.IRI("2014-11-21", (300, 300, 1), 0.0, 0.0).NmF2.item() > 0)

if sys.argv[1] == "atexit":
    atexit.register(late)  # runs after the handler of the package

import iri2026
iri2026.IRI("2014-11-21", (300, 300, 1), 0.0, 0.0)
if sys.argv[1] == "exception":
    raise RuntimeError("stop")
if sys.argv[1] == "daemon":
    threading.Thread(
        target=lambda: iri2026.points("2014-11-21", 0, [0] * 500, alt_km=30000), daemon=True
    ).start()
    time.sleep(0.3)
if sys.argv[1] == "error":
    try:
        iri2026.IRI("2035-01-01", (300, 300, 1), 0.0, 0.0)
    except Exception:
        pass
    iri2026.timeprofile(
        ("2014-11-21", "2014-11-22"), __import__("datetime").timedelta(hours=6), (300, 300, 1),
        0.0, 0.0, workers=3
    )
if sys.argv[1] == "_exit":
    os._exit(0)
"""


@pytest.mark.parametrize("how", ["normal", "exception", "atexit", "daemon", "error", "_exit"])
def test_no_process_after_exit(tmp_path, how):
    # after os._exit, and in a daemon thread, the driver ends at its next read or write
    ret = run_script(tmp_path, EXIT_SCRIPT, how, wait=10 if how in ("_exit", "daemon") else 0)
    assert ret.returncode == (1 if how == "exception" else 0), ret.stderr
    if how in ("normal", "atexit"):
        assert ret.stderr == ""
    if how == "atexit":
        assert ret.stdout.strip() == "True"


@linux
def test_no_process_after_python_is_killed(tmp_path):
    code = """
import iri2026, os
iri2026.IRI("2014-11-21", (300, 300, 1), 0.0, 0.0)
os.kill(os.getpid(), 9)
"""
    assert run_script(tmp_path, code, wait=10).returncode == -9
