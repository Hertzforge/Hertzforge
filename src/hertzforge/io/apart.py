"""Open a damaged file somewhere it can do no harm.

Two of the libraries behind the importers are compiled code that a damaged
file can bring down or hold forever, and neither can be handed a file that
was checked first, because the checking is what they are. One wrong byte in
an HDF5 file can send the library around a loop with no end; one in a STEP
file is a segmentation fault in the CAD kernel. No exception handler sees
either, and both take the service and every open project with them.

So those files are opened first in a process of their own (`apart_worker`):

- An HDF5 or netCDF file is walked there, its structure and everything in it
  the library has to interpret, and is read here only once that came back
  (`check`). The samples of a long run are not read twice. The process is
  kept for the next file, so a check costs milliseconds, unless the file
  made it grow: the library keeps what a file with a great many small
  chunks took, a gigabyte for one of 20 MB, so a process that holds more
  than `_SPENT` is let go and the next file starts another.
- A STEP or IGES file is read there whole and its triangles sent back, since
  reading it twice would double a slow import. The kernel is large, so its
  process is let go a minute after the last file.

A process that dies, or that says nothing for `STALLED` seconds, is a
refusal in words, and only that process is lost. It is an `UncheckedFile`:
a damaged file does that, and so does a sound one on a busy computer or a
slow drive, so it is not remembered as damage is, and the next try checks
the file again. One import opens a file many times over, and `one_try` keeps
it from waiting each time for a file that has no end.
"""

from __future__ import annotations

import atexit
import contextlib
import os
import pickle
import queue
import struct
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

from . import classic_netcdf
from .atomic import once_free
from .refusals import DamagedFile, UncheckedFile

#: seconds without a sign of progress after which a check is given up. The
#: longest a sound file is quiet is while one piece of 16 MB is read, well
#: under a second from a disk, and 15 s allows a drive of about 1 MB/s. A
#: longer wait would be every other file's too, since one process checks
#: them all in turn, and a check given up too soon costs one more try
STALLED = 15.0
#: seconds a process may take to start and load its library, on a busy machine
STARTING = 120.0
#: files whose check is remembered, so one import does not check a file at
#: every step that opens it
_REMEMBERED = 64
#: seconds the CAD kernel's process is kept for another file
_KEPT = 60.0
#: bytes the walking process may hold and still be kept for the next file;
#: with its libraries loaded and nothing read it holds about 60 MB
_SPENT = 256 * 2**20
_HDF5 = b'\x89HDF\r\n\x1a\n'


class _Worker:
    """One process and the thread that hears it."""

    def __init__(self) -> None:
        self.owner: int = os.getpid()
        #: the most memory the process has said it held, in bytes
        self.held: int = 0
        paths = [p for p in sys.path if p]
        self._process = subprocess.Popen(
            # -P: the worker's own folder holds modules named like others'
            [sys.executable, '-P', os.path.join(os.path.dirname(__file__), 'apart_worker.py')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, 'PYTHONPATH': os.pathsep.join(paths)},
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._heard: queue.Queue[tuple | None] = queue.Queue()
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        out = self._process.stdout
        assert out is not None
        with contextlib.suppress(Exception):
            while size := out.read(8):
                body = out.read(struct.unpack('<Q', size)[0])
                self._heard.put(pickle.loads(body))
        self._heard.put(None)

    def ask(self, job: str, args: tuple, stalled: float) -> tuple | None:
        """The answer; None when the process died; TimeoutError when it
        went quiet."""
        sent = self._process.stdin
        assert sent is not None
        try:
            pickle.dump((job, args), sent)
            sent.flush()
        except OSError:
            return None
        patience = STARTING
        while True:
            try:
                said = self._heard.get(timeout=patience)
            except queue.Empty:
                raise TimeoutError from None
            if said is None or said[0] != 'tick':
                if said is not None and len(said) > 2 and said[2]:
                    self.held = max(self.held, int(said[2]))
                return said
            patience = stalled

    def close(self) -> None:
        if self.owner != os.getpid():
            return                                   # a fork's copy: not its process
        self._process.kill()
        self._process.wait()
        for pipe in (self._process.stdin, self._process.stdout):
            with contextlib.suppress(OSError):
                if pipe is not None:
                    pipe.close()


class _Lost(Exception):
    """The process died or went quiet over a file."""


class _Kept:
    """A worker kept from one file to the next, for `idle` seconds or, with
    None, as long as the program runs. One that was lost over a file is not
    used again."""

    def __init__(self, idle: float | None = None) -> None:
        self.lock: threading._RLock = threading.RLock()
        self._idle = idle
        self._worker: _Worker | None = None
        self._timer: threading.Timer | None = None

    def answer(self, base: str, job: str, args: tuple, stalled: float) -> Any:
        with self.lock:
            if self._timer is not None:
                self._timer.cancel()
            if self._worker is None or self._worker.owner != os.getpid():
                self._worker = _Worker()
            worker = self._worker
            try:
                return _answer(worker, base, job, args, stalled)
            except _Lost as lost:
                self.let_go()
                raise UncheckedFile(f'{base} was not read, because the check made first did not '
                                    f'finish: {lost}. Try again. If it keeps ending so, the file '
                                    'is likely damaged: copy or write it again from where it '
                                    'came from.') from None
            except DamagedFile:
                raise
            except BaseException:
                # stopped partway: an answer still to come is not the next file's
                self.let_go()
                raise
            finally:
                if worker.held > _SPENT:
                    # the library does not give back what a file made it take
                    self.let_go()
                elif self._idle is not None:
                    self._timer = threading.Timer(self._idle, self.let_go)
                    self._timer.daemon = True
                    self._timer.start()

    def let_go(self) -> None:
        with self.lock:
            worker, self._worker = self._worker, None
            if worker is not None:
                worker.close()


_walker = _Kept()
_kernel = _Kept(idle=_KEPT)
_checked: OrderedDict[tuple, str | None] = OrderedDict()
#: within `one_try`, why the check of a file did not finish, by its path
_unfinished: ContextVar[dict[str, str] | None] = ContextVar('_unfinished', default=None)
atexit.register(_walker.let_go)
atexit.register(_kernel.let_go)


def _answer(worker: _Worker, base: str, job: str, args: tuple, stalled: float) -> Any:
    try:
        said = worker.ask(job, args, stalled)
    except TimeoutError:
        raise _Lost('nothing more was heard from it, as on a busy computer or a slow drive, or '
                    'with a damaged file that has no end') from None
    if said is None:
        raise _Lost('its process ended early, as on a computer short of memory, or with a '
                    'damaged file that ends the program reading it')
    if said[0] == 'refused':
        raise DamagedFile(said[1] if base in said[1] else f'{base}: {said[1]}')
    return said[1]


@contextlib.contextmanager
def one_try() -> Iterator[None]:
    """One try at a file, which opens it many times: each importer that looks
    whether it is its kind, then the reader. A check that did not finish is
    not made again before the try ends, and `unfinished` says which it was,
    since an importer that looks says no more than yes or no. A try within
    another is part of it."""
    if _unfinished.get() is not None:
        yield
        return
    began = _unfinished.set({})
    try:
        yield
    finally:
        _unfinished.reset(began)


def unfinished(path: str | os.PathLike) -> UncheckedFile | None:
    """The refusal of a file whose check did not finish in this `one_try`."""
    said = (_unfinished.get() or {}).get(os.path.abspath(os.path.expanduser(str(path))))
    return None if said is None else UncheckedFile(said)


def check(path: str | os.PathLike, netcdf: bool = False) -> None:
    """DamagedFile where reading an HDF5 or netCDF file would end or hang
    the process that reads it. Any other file, and one that is not there,
    returns at once: what is wrong with it is its reader's to say. One the
    system refuses is a PermissionError, since its reader may be let in a
    moment later and would read a file nobody checked."""
    path = os.path.abspath(os.path.expanduser(str(path)))
    if os.path.isdir(path):                            # which Windows refuses to open as a file
        return
    try:
        with once_free(open, path, 'rb') as f:
            head = f.read(8)
            held = os.fstat(f.fileno())
            # a MATLAB 7.3 file has its own header before the HDF5 one, which
            # may begin at 512 bytes or any doubling of it
            if head[:3] != b'CDF':
                at = 0
                while head != _HDF5:
                    at = at * 2 or 512
                    if at > min(held.st_size, 1 << 20):
                        return
                    f.seek(at)
                    head = f.read(8)
    except PermissionError:
        raise
    except OSError:
        return
    if head[:3] == b'CDF':
        netcdf = True
    key = (path, held.st_size, held.st_mtime_ns, held.st_ino, netcdf)
    with _walker.lock:
        if key in _checked:
            _checked.move_to_end(key)
            said = _checked[key]
        elif (lost := unfinished(path)) is not None:
            raise lost
        else:
            said = None
            base = os.path.basename(path)
            try:
                if head[:3] == b'CDF':
                    # before the library is handed it: it believes the header
                    classic_netcdf.check(path)
                _walker.answer(base, 'sound', (path, netcdf), STALLED)
            except UncheckedFile as lost:
                tried = _unfinished.get()
                if tried is not None:
                    tried[path] = str(lost)
                raise
            except DamagedFile as refused:
                said = str(refused) if base in str(refused) else f'{base} is damaged: {refused}'
            _checked[key] = said
            while len(_checked) > _REMEMBERED:
                _checked.popitem(last=False)
    if said is not None:
        raise DamagedFile(said)


def step_parts(path: str | os.PathLike) -> Any:
    """`step.parts`, read in a process of its own."""
    path = os.path.abspath(str(path))
    # a large assembly is slow, and nothing is heard while the kernel
    # reads: the wait grows with the file, half a minute a megabyte
    return _kernel.answer(os.path.basename(path), 'step_parts', (path,),
                          STALLED + 30e-6 * os.path.getsize(path))


def open_hdf5(path: str | os.PathLike) -> Any:
    """`h5py.File(path, 'r')`, once `check` has passed the file."""
    import h5py

    check(path)
    return once_free(h5py.File, path, 'r')


def open_netcdf(path: str | os.PathLike) -> Any:
    """`netCDF4.Dataset(path)`, once `check` has passed the file."""
    import netCDF4

    check(path, netcdf=True)
    return netCDF4.Dataset(path)


def check_bytes(blob: bytes) -> None:
    """`check`, for an HDF5 file another file holds inside it."""
    with tempfile.TemporaryDirectory(prefix='hertzforge-') as folder:
        path = os.path.join(folder, 'attached copy')
        with open(path, 'wb') as f:
            f.write(blob)
        check(path)
