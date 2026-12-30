"""
Driver processes that stay alive between calls.

A session is one `iri2026_driver --batch` process. It reads one point per line from stdin and
writes the reply of a point before it reads the next one, see src/iri_driver.f90. The driver starts
every point from the same state, so a reply does not depend on the points computed before.

The process ends when its stdin is closed. This also happens when Python ends for any reason.

iri2026: IRI-2026 update by Xiangning Chu, LASP; see base.py.
"""

from __future__ import annotations

import atexit
import os
import select
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")

# Bytes of request lines sent before the replies are read. A pipe holds at least 4096 bytes on all
# systems, and it is empty when these are written, so the write never waits for the driver.
_CHUNK = 2048

# Seconds to wait for the end of a process before the next, stronger measure
_GRACE = 1.0


class _NotTaken(subprocess.CalledProcessError):
    """a driver that worked before ended between two requests, without reading the new one"""


class Session:
    """
    One driver process. Used by one request at a time, see SessionPool.

    The pipes are unbuffered and binary: a forked child can close its copies without writing
    anything, there is no lock that another thread could have held during the fork, and output
    after the last reply is noticed.
    """

    def __init__(self, cmd: list[str], cwd: Path, key: tuple):
        self.cmd = cmd
        self.key = key  # files that the process was started from, see signature()
        self.served = 0  # number of complete requests

        options: dict[str, Any] = {}
        if sys.version_info >= (3, 11) and os.name == "posix":
            # Ctrl-C goes to the process group of the terminal. An idle driver would end and the
            # one compiled with ifx print a traceback.
            options["process_group"] = 0
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0, cwd=cwd, **options
        )
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.stdin = self.proc.stdin
        self.stdout = self.proc.stdout

    def usable(self) -> bool:
        """False if the process has ended, or has written something that is not a reply"""
        if self.proc.poll() is not None:
            return False
        if sys.platform != "win32" and hasattr(select, "poll"):
            poll = select.poll()
            poll.register(self.stdout, select.POLLIN)
            return not poll.poll(0)
        return True

    def request(self, lines: list[str]) -> list[str]:
        """
        Send the input lines and return the output of the driver, in pieces that end after a point.

        If the driver ends with status 0 before the last reply, the output is incomplete.
        """
        output: list[str] = []
        for chunk, npoint in _chunks(lines):
            try:
                self._write(chunk)
                taken = True
            except OSError:  # BrokenPipeError, or EINVAL on Windows: the driver has ended
                taken = False
            text, complete = self._read(npoint) if taken else ("", False)
            output.append(text)
            if complete:
                continue

            taken = taken and _unread(self.stdin.fileno()) < len(chunk)
            status = self.close()
            if self.served and not taken and len(output) == 1:
                raise _NotTaken(status, self.cmd, "")
            if status != 0:
                raise subprocess.CalledProcessError(status, self.cmd, "".join(output))
            return output

        self.served += 1
        return output

    def _write(self, data: bytes) -> None:
        while data:
            n = self.stdin.write(data)
            data = data[n:]

    def _read(self, npoint: int) -> tuple[str, bool]:
        """
        Read the replies of npoint points. A reply ends with an empty line and one more line.

        Returns False with the text received so far if the output ends before.
        """
        # The first line break takes the place of the end of an earlier reply, so that an empty
        # line is always two line breaks.
        buf = bytearray(b"\n")
        start = 0
        for mark in (b"\n\n", b"\n") * npoint:
            while (i := buf.find(mark, start)) < 0:
                start = max(start, len(buf) - 1)
                data = os.read(self.stdout.fileno(), 65536)
                if not data:
                    return buf[1:].decode("utf-8", "replace"), False
                buf += data.replace(b"\r", b"")
            start = i + 2 if len(mark) == 2 else i
        if start + 1 != len(buf):
            raise RuntimeError(
                "bad text data output format from the IRI driver: output after the last point"
            )
        return buf[1:].decode("utf-8", "replace"), True

    def close_pipes(self) -> None:
        """the driver ends at the end of its input, or when it writes its next reply"""
        for pipe in (self.stdin, self.stdout):
            with suppress(OSError):
                pipe.close()

    def close(self) -> int:
        """End the process and return its exit status."""
        self.close_pipes()
        for stop in (lambda: None, self.proc.terminate):
            stop()
            with suppress(subprocess.TimeoutExpired):
                return self.proc.wait(_GRACE)
        self.proc.kill()
        return self.proc.wait()

    def abandon(self) -> None:
        """In a forked child: close the copies of the pipes; the process belongs to the parent."""
        self.close_pipes()
        self.proc.returncode = 0  # no ResourceWarning and no waitpid() when it is deleted


class Stopper:
    """Ends the driver processes that work for one request, from another thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[Session] = set()
        self.stopped = False

    @contextmanager
    def watch(self, session: Session) -> Iterator[None]:
        with self._lock:
            self._active.add(session)
            if self.stopped:
                session.proc.kill()
        try:
            yield
        finally:
            with self._lock:
                self._active.discard(session)

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            for session in self._active:
                session.proc.kill()


class SessionPool:
    """
    The sessions of this Python process. Every request has a session of its own while it runs.

    A session is used again only after a request that ended normally, and only while the driver and
    the indices files are the ones it was started from.
    """

    def __init__(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self._lock = threading.RLock()
        # Held from before the start of a process until it is in _all, and during a fork, see
        # before_fork(). Never taken by a thread that holds _lock.
        self._starting = threading.RLock()
        self._idle: list[Session] = []
        self._all: set[Session] = set()
        self._pid = os.getpid()
        self._exiting = False
        self.started = 0  # number of processes started, for the tests

    def run(
        self,
        exe: Path,
        data_path: Path,
        lines: list[str],
        parse: Callable[[list[str], int], T],
        stopper: Stopper,
    ) -> T:
        """
        Compute the points and return parse(output, number of points). A session whose output
        cannot be parsed is not used again.
        """

        def attempt(fresh: bool) -> T:
            with self._session(exe, data_path, fresh) as session, stopper.watch(session):
                return parse(session.request(lines), len(lines))

        try:
            return attempt(fresh=False)
        except _NotTaken:
            if stopper.stopped:
                raise
        return attempt(fresh=True)

    @contextmanager
    def _session(self, exe: Path, data_path: Path, fresh: bool) -> Iterator[Session]:
        session = self._acquire(exe, data_path, fresh)
        try:
            yield session
        except BaseException:
            self._close(session)
            raise
        self._release(session)

    def _acquire(self, exe: Path, data_path: Path, fresh: bool) -> Session:
        if self._pid != os.getpid():  # systems without os.register_at_fork
            self.after_fork_in_child()

        # before the start of the process: a file that changes later starts a new one next time
        key = signature(exe, data_path)
        session = None
        with self._lock:
            old = [s for s in self._idle if s.key != key]
            self._idle = [s for s in self._idle if s.key == key]
            while self._idle and session is None and not fresh and _persistent():
                s = self._idle.pop()
                if s.usable():
                    session = s
                else:
                    old.append(s)
        for s in old:
            self._close(s)
        if session is not None:
            return session

        with self._starting:
            session = Session([str(exe), "--batch"], data_path, key)
            with self._lock:
                self._all.add(session)
                self.started += 1
        return session

    def _release(self, session: Session) -> None:
        with self._lock:
            keep = _persistent() and not self._exiting and len(self._idle) < _usable_cpus()
            if keep:
                self._idle.append(session)
        if not keep:
            self._close(session)

    def _close(self, session: Session) -> None:
        session.close()
        with self._lock:
            self._all.discard(session)

    def close_all(self) -> None:
        """At interpreter exit. A call after this one gets a process for itself."""
        if self._pid != os.getpid():
            return
        with self._lock:
            self._exiting = True
        # A driver that a daemon thread uses at this moment is left alone. It ends at its next
        # read or write, when the interpreter and its pipes are gone. Ending it here would make
        # the thread raise and write to stderr while the interpreter shuts down, which can end
        # Python with a fatal error.
        self.close_idle()

    def close_idle(self) -> None:
        """End the processes that are not in use, also to release the driver file on Windows."""
        if self._pid != os.getpid():
            return
        with self._lock:
            idle, self._idle = self._idle, []
        for session in idle:
            session.close_pipes()
        for session in idle:
            self._close(session)

    def before_fork(self) -> None:
        """
        Wait until a process that another thread is starting is in _all. A child forked before
        would keep the pipes open, and this process would wait for the end of the child. The lock
        can be taken again by the same thread, so a fork by that thread does not wait for itself.
        """
        self._starting.acquire()

    def after_fork_in_parent(self) -> None:
        self._starting.release()

    def after_fork_in_child(self) -> None:
        """Leave the sessions of the parent alone. Its other threads do not exist here, so a lock
        that one of them held would never be released."""
        inherited = list(self._all)
        self._reset()
        for session in inherited:
            session.abandon()


def signature(exe: Path, data_path: Path) -> tuple:
    """
    Changes when the driver is built again or when an indices file is updated, also by a file of
    the same size and modification time: a new file has another inode, and a file written in place
    another change time (on Windows st_ctime_ns is the creation time, which does not show this).
    """
    s = exe.stat()
    key: list = [str(exe), *_identity(s), str(data_path)]
    for name in ("apf107.dat", "ig_rz.dat"):
        try:
            s = data_path.joinpath(name).stat()
            key.append(_identity(s))
        except FileNotFoundError:  # reported by the driver
            key.append(None)
    return tuple(key)


def _identity(s: os.stat_result) -> tuple[int, ...]:
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _chunks(lines: list[str]) -> Iterator[tuple[bytes, int]]:
    """input lines in pieces of at most _CHUNK bytes, with the number of lines"""
    chunk = bytearray()
    n = 0
    for line in lines:
        data = line.encode("ascii")
        if n and len(chunk) + len(data) > _CHUNK:
            yield bytes(chunk), n
            chunk.clear()
            n = 0
        chunk += data
        n += 1
    if n:
        yield bytes(chunk), n


def _unread(fd: int) -> int:
    """Bytes in a pipe that the other side has not read; 0 where the system cannot tell."""
    if sys.platform == "win32":
        return 0
    import fcntl
    import termios

    try:
        return int.from_bytes(fcntl.ioctl(fd, termios.FIONREAD, bytes(4)), sys.byteorder)
    except OSError:
        return 0


def _persistent() -> bool:
    return os.environ.get("IRI2026_PERSISTENT") != "0"


def _usable_cpus() -> int:
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


pool = SessionPool()
atexit.register(pool.close_all)
if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=pool.before_fork,
        after_in_parent=pool.after_fork_in_parent,
        after_in_child=pool.after_fork_in_child,
    )
