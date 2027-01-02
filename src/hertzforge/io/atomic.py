"""Writing a file so that a save stopped at any point leaves the old one whole.

Every project format goes through `replacing`: the new file is written beside
the old one, flushed to the disk and put in its place with one rename. Until
that rename the old file is untouched, and after it the new one is complete.
What a killed save leaves behind is a partial file beside the target, which the
next open or save of that path finds and removes (`clean`).

The last check and the rename are one step for every process that saves the path (`only_here`), so
of two that save at once the second finds the first one's file and is refused.

The second half is about whose file it is. `held` notes the file a project was
read from or last saved to, and `check` refuses a save when the file on the
disk is no longer that one, so one window never silently writes over what
another saved.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import errno
import hashlib
import itertools
import os
import re
import socket
import stat
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

#: up to what size a file is told apart by its content as well as its size and
#: time: the size a project's arrays are mapped from rather than read, past
#: which hashing would read what opening does not
HASHED_TO_BYTES = 64 * 2**20

#: how old a partial file another computer began has to be before it is taken
#: for one that was stopped: whether that computer still writes it cannot be seen
#: from here
OTHER_HOST_S = 24 * 3600.0

#: how long a save waits for another program's check and rename of the same file
LOCK_WAIT_S = 30.0

#: how long a step waits for a file that another program has open. Windows neither replaces nor
#: opens such a file, and a virus scanner, an indexer or another window reading it is soon done.
#: Other systems do both at any time, so a refusal there is one of rights, and is told at once
OPEN_WAIT_S = 2.0 if os.name == 'nt' else 0.0

#: the longest file name, in bytes, a partial file's name repeats whole
_NAME_BYTES = 180

_HOST = hashlib.sha256(socket.gethostname().encode('utf-8', 'replace')).hexdigest()[:8]
_numbers = itertools.count(1)
_guard = threading.Lock()
#: what is asked once a file is finished and before it takes its place, which stops it by raising:
#: whether whoever asked for it may still write (the analysis service's agents)
ASKED_FIRST: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    'asked_before_a_file_is_replaced', default=None)
#: what is asked of the path of such a file as it is written, every ending on it, which stops it by
#: raising: whether whoever asked for it may write there (`service.agent_paths.check_written`)
ASKED_WHERE: contextvars.ContextVar[Callable[[str], None] | None] = contextvars.ContextVar(
    'asked_where_a_file_is_written', default=None)
#: the partial files being written by this process now
_writing: set[str] = set()
_locks: dict[str, threading.RLock] = {}
#: who last saved each file from this process, and what it was then
_savers: dict[str, tuple[Held, str]] = {}


class FileChanged(ValueError):
    """A save over a file that is no longer the one the project was opened from
    or last saved to. `when` is the time of the file there now and `who` saved
    it, where that is known ('' otherwise). `now` is the file there."""

    def __init__(self, path: str, when: dt.datetime | None = None, who: str = '',
                 before: str = 'since this project opened or last saved it',
                 now: Held | None = None) -> None:
        self.path: str = path
        self.when: dt.datetime | None = when
        self.who: str = who
        self.now: Held | None = now
        at = f' on {when:%Y-%m-%d} at {when:%H:%M:%S}' if when else ''
        by = f' by {who}' if who else ''
        super().__init__(
            f'{os.path.basename(path)} was changed{by}{at}, {before}. Saving here would erase '
            'that work, so nothing was written. Save under another name to keep both, open '
            'the file again to go on from what is there, or save over it on purpose.')


class FileBusy(ValueError):
    """A save of a file that another program has been saving for longer than a save waits."""

    def __init__(self, path: str, process: str = '') -> None:
        self.path: str = path
        super().__init__(
            f'{os.path.basename(path)} is being saved by another program'
            f'{f" (process {process})" if process else ""}, so this save did not happen and nothing '
            'was written. Save again when that one is done, or save under another name.')


@dataclass(frozen=True)
class Held:
    """The file a project was read from or saved to, as it was then."""

    size: int
    modified_ns: int
    #: of a file up to `HASHED_TO_BYTES`; '' past it, where the time and size speak
    sha256: str = ''

    def is_same(self, other: Held) -> bool:
        """Whether `other` is this file: by content where both were hashed,
        and by size and time otherwise."""
        if self.sha256 and other.sha256:
            return self.sha256 == other.sha256
        return (self.size, self.modified_ns) == (other.size, other.modified_ns)

    @property
    def said(self) -> str:
        """This file in one word, for a front end to send back with an answer about it."""
        return f'{self.size}-{self.modified_ns}-{self.sha256}'

    @classmethod
    def of(cls, said: str) -> Held:
        """The file `said` names. ValueError where it is no such word."""
        size, modified, sha256 = said.split('-')
        return cls(int(size), int(modified), sha256)


def key_of(path: str | os.PathLike) -> str:
    """One name for the file at `path`, whichever link or spelling leads there.

    Whether two spellings of a name are one file is the disk's to say, and one computer has disks
    that answer differently, so it is asked of each folder and name on the way: the name in other
    letter case, and with its accents written the other way. What is not there yet is as the folder
    it goes in, and what cannot be asked is as this system's own disk usually is."""
    drive, rest = os.path.splitdrive(os.path.realpath(os.fspath(path)))
    folds, composes = sys.platform in ('darwin', 'win32'), sys.platform == 'darwin'
    at, out = drive + os.sep, []
    for name in filter(None, rest.split(os.sep)):
        there = os.path.join(at, name)
        folds = _is_one(there, os.path.join(at, _other_case(name)), folds)
        composes = _is_one(there, os.path.join(at, _other_form(name)), composes)
        at = there
        if composes:
            name = unicodedata.normalize('NFD', name)
        if folds:
            name = _folded(name)
        out.append(unicodedata.normalize('NFC', name) if composes else name)
    # the drive alone: each name is in one letter case already where its folder takes two for one
    return os.path.normcase(drive) + os.sep + os.sep.join(out)


def _folded(name: str) -> str:
    """`name` in the one letter case that stands for all of them. Windows changes case a letter at
    a time, so there `ß` and `ss` are two names, which `casefold` would make one."""
    return os.path.normcase(name) if os.name == 'nt' else name.casefold()


def _other_case(name: str) -> str:
    """`name` in other letter case; as it is where it has no letter with one."""
    swapped = ''.join(other if len(other := each.swapcase()) == 1 and other.swapcase() == each
                      else each for each in name)
    return swapped if swapped != name else name.casefold()


def _other_form(name: str) -> str:
    """`name` with its accents apart from their letters, or composed where they are apart."""
    apart = unicodedata.normalize('NFD', name)
    return apart if apart != name else unicodedata.normalize('NFC', name)


def _is_one(there: str, other: str, usual: bool) -> bool:
    """Whether the disk takes two spellings for one file; `usual` where there is nothing to ask
    of: one spelling, no such file, or a folder this user may not read."""
    if there == other:
        return usual
    try:
        first = os.stat(there)
    except (OSError, ValueError):
        return usual
    try:
        return os.path.samestat(first, os.stat(other))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return usual


def held(path: str | os.PathLike) -> Held | None:
    """The file at `path` as it is now; None where there is no file."""
    try:
        found = once_free(os.stat, path)
        if not stat.S_ISREG(found.st_mode):
            return None
        said = ''
        if found.st_size <= HASHED_TO_BYTES:
            with once_free(open, path, 'rb') as f:
                said = hashlib.file_digest(f, 'sha256').hexdigest()
        return Held(found.st_size, found.st_mtime_ns, said)
    except FileNotFoundError:
        return None


def gone(path: str | os.PathLike) -> bool:
    """Whether the file at `path` was renamed, moved or deleted: it is not there, and its folder
    can be read. A folder that cannot be, as on a drive that is not connected, says nothing."""
    try:
        os.listdir(os.path.dirname(os.path.abspath(path)))
    except OSError:
        return False
    return not os.path.lexists(path)


@contextlib.contextmanager
def in_turn(path: str | os.PathLike) -> Iterator[None]:
    """Saves of one path from this process, one after the other."""
    with _guard:
        lock = _locks.setdefault(key_of(path), threading.RLock())
    with lock:
        yield


def check(path: str, known: Held | None,
          before: str = 'since this project opened or last saved it') -> None:
    """Refuse (`FileChanged`) when the file at `path` is not the one `known`.
    A file that is gone holds nobody's work, and is written again."""
    now = held(path)
    if now is None or known is not None and now.is_same(known):
        return
    saved, who = _savers.get(key_of(path), (None, ''))
    if saved is None or not now.is_same(saved):
        who = _owner(path)
    raise FileChanged(path, dt.datetime.fromtimestamp(now.modified_ns / 1e9), who, before,
                      now)


def saved_by(path: str, file: Held, who: str) -> None:
    """Note who saved `path`, for the refusal of the next one to save over it."""
    _savers[key_of(path)] = (file, who)


def _owner(path: str) -> str:
    """The user a file belongs to, where that is somebody else."""
    with contextlib.suppress(ImportError, KeyError, OSError, AttributeError):
        import pwd

        owner = os.stat(path).st_uid
        if owner != os.getuid():
            return pwd.getpwuid(owner).pw_name
    return ''


def _locked(file: int) -> bool:
    """Whether this process now holds the open lock file. The system lets go of it when the process
    ends, however it ends, so a lock is held only while its owner runs. A file system that keeps no
    locks holds nobody back."""
    try:
        if os.name == 'nt':
            import msvcrt

            os.lseek(file, 1024, os.SEEK_SET)          # past the number, which others read
            msvcrt.locking(file, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        return error.errno in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS, errno.EINVAL)
    return True


def once_free[T](call: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """`call(*args, **kwargs)`, asked again for up to `OPEN_WAIT_S` while the system refuses it.

    For each read and rename of a file that another process may be replacing or reading at that
    moment. What is refused still is the PermissionError of the last try, since a file held open
    and one this user has no right to are refused alike. A missing file is told at once."""
    until = time.monotonic() + OPEN_WAIT_S
    while True:
        try:
            return call(*args, **kwargs)
        except PermissionError:
            if time.monotonic() >= until:
                raise
        time.sleep(0.01)


def _opened(lock: str) -> int:
    """The lock file at `lock` open, made where there is none, and open only to read where it is
    another user's. One that another process is removing is there and refused at one moment and gone
    at the next, so a refusal is asked about again, once at least and for up to `OPEN_WAIT_S`. What
    is refused still, as in a folder not to write in, is a PermissionError."""
    until, again = time.monotonic() + OPEN_WAIT_S, False
    while True:
        try:
            return os.open(lock, os.O_RDWR | os.O_CREAT, 0o666)
        except PermissionError:
            with contextlib.suppress(PermissionError, FileNotFoundError):
                return os.open(lock, os.O_RDONLY)
            if again and time.monotonic() >= until:
                raise
        again = True
        time.sleep(0.01)


def _taken(lock: str) -> int | None:
    """The lock file at `lock` opened and held by this process; None while another holds it. One
    that was removed while it was being taken is no lock any more, and is left."""
    file = _opened(lock)
    try:
        if _locked(file) and os.path.samestat(os.fstat(file), os.stat(lock)):
            return file
    except FileNotFoundError:
        pass
    except BaseException:
        os.close(file)
        raise
    os.close(file)
    return None


def _let_go(lock: str, file: int) -> None:
    if os.name == 'nt':                                # an open file cannot be removed there
        os.close(file)
        file = -1
    with contextlib.suppress(OSError):
        os.remove(lock)
    if file >= 0:
        os.close(file)


@contextlib.contextmanager
def only_here(path: str) -> Iterator[None]:
    """Hold the file at `path` against every other process that saves it, by a lock file beside it.
    One left by a process that ended is taken over. Waits `LOCK_WAIT_S`, then `FileBusy`."""
    lock = _lock_of(path)
    until = time.monotonic() + LOCK_WAIT_S
    while (file := _taken(lock)) is None:
        if time.monotonic() >= until:
            process = ''
            # the number's own bytes and no more: Windows refuses a read that reaches the byte
            # `_locked` holds, and a buffered one asks for thousands
            with contextlib.suppress(OSError, ValueError), \
                    open(lock, 'rb', buffering=0) as held_by:
                process = str(int(held_by.read(16)))
            raise FileBusy(path, process)
        time.sleep(0.01)
    try:
        with contextlib.suppress(OSError):             # who holds it, for the words of another
            os.lseek(file, 0, os.SEEK_SET)
            os.ftruncate(file, 0)
            os.write(file, str(os.getpid()).encode())
        yield
    finally:
        _let_go(lock, file)


def _lock_of(path: str) -> str:
    """The lock file of the file at `path`: one, however the path is spelled. A long name is in it
    by a digest, which would tell two spellings apart that the disk does not."""
    folder, name = os.path.split(path)
    if len(os.fsencode(name)) > _NAME_BYTES:
        name = os.path.basename(key_of(path))
    return os.path.join(folder, f'{_begins(name)}lock')


def _begins(name: str) -> str:
    """What a partial file of `name` begins with."""
    if len(os.fsencode(name)) <= _NAME_BYTES:
        return f'.{name}.'
    return f'.{name[:40]}~{hashlib.sha256(os.fsencode(name)).hexdigest()[:12]}.'


def running(process: int) -> bool:
    """Whether the process of this number runs on this computer. One that cannot be asked, as
    another user's, is taken to run."""
    if process == os.getpid():
        return True
    if os.name == 'nt':
        return _running_on_windows(process)
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):
        return True
    return True


def _running_on_windows(process: int) -> bool:
    """Whether a process is running, asked of Windows itself: there `os.kill(process, 0)` does
    not ask, it ends the process."""
    if process >= 2**32:                               # no process there has such a number
        return False
    import ctypes

    kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel.OpenProcess(0x1000, False, process)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        # no such process, or one this user may not ask about (ERROR_ACCESS_DENIED), left alone
        return kernel.GetLastError() == 5
    try:
        code = ctypes.c_ulong()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def clean(path: str | os.PathLike, ended: bool = False) -> list[str]:
    """Remove the partial files that stopped saves of `path` left beside it, and
    say so, one sentence, or none. One still being written is left alone; with `ended`, the
    caller knows that every other process that wrote one has ended, whatever program has its
    number now."""
    path = os.path.realpath(os.fspath(path))
    folder, name = os.path.split(path)
    form = re.compile(re.escape(_begins(name)) + r'(?:([0-9a-f]{8})\.)?(\d{1,10})(?:-\d+)?\.partial')
    # by name, which no other partial file of this process has: the folder may be spelled otherwise
    now = {os.path.basename(each) for each in tuple(_writing)}
    removed, freed = 0, 0
    with contextlib.suppress(OSError):
        lock = _lock_of(path)
        if os.path.exists(lock) and (left := _taken(lock)) is not None:
            _let_go(lock, left)
    try:
        beside = os.listdir(folder)
    except OSError:
        return []
    for each in beside:
        found = form.fullmatch(each)
        where = os.path.join(folder, each)
        if found is None or each in now:
            continue
        host, process = found.group(1), int(found.group(2))
        try:
            state = os.lstat(where)
            if not stat.S_ISREG(state.st_mode):
                continue
            if ended:
                pass
            elif host not in (None, _HOST):
                if time.time() - state.st_mtime < OTHER_HOST_S:
                    continue
            elif process != os.getpid() and running(process):
                continue
            os.remove(where)
        except OSError:
            continue
        removed, freed = removed + 1, freed + state.st_size
    if not removed:
        return []
    many = removed != 1
    return [(f'{removed} earlier save{"s" if many else ""} of {name} {"were" if many else "was"} '
            f'stopped before the end. What {"they" if many else "it"} left beside the file '
            f'({bytes_said(freed)}) was removed; the file itself is whole.')]


def bytes_said(count: int) -> str:
    """A size in words, in the largest unit it is one or more of: '2.52 GB'."""
    size = float(count)
    for unit in ('bytes', 'KB', 'MB'):
        if size < 1000:
            return f'{size:.4g} {unit}'
        size /= 1000
    return f'{size:.4g} GB'


def _flushed(path: str) -> None:
    """The file's bytes on the disk before a name points at them."""
    with open(path, 'rb+') as f:
        try:
            os.fsync(f.fileno())
        except OSError as error:
            # a file system that has no such call; a disk that failed or is full is told
            if error.errno not in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
                raise


def _folder_flushed(folder: str) -> None:
    if os.name == 'nt':
        return
    with contextlib.suppress(OSError):
        at = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(at)
        finally:
            os.close(at)


def asked_first(*paths: str | os.PathLike) -> None:
    """Ask whether whoever this is written for may write at `paths` (`ASKED_WHERE`), the files or the
    folder as they are written and not as they were asked for, and may still write (`ASKED_FIRST`).
    Either stops it by raising. A writer that chose the place itself names no path. `replacing` asks for itself; a writer that does not use it calls this once its content
    is ready and before the first of its files takes its place, so that what it writes is whole or
    not there (`tests/service/test_seat_asked_at_the_write.py` finds one that does neither)."""
    where = ASKED_WHERE.get()
    if where is not None:
        for path in paths:
            where(os.fspath(path))
    asked = ASKED_FIRST.get()
    if asked is not None:
        asked()


@contextlib.contextmanager
def replacing(path: str | os.PathLike,
              before: Callable[[str], None] | None = None) -> Iterator[str]:
    """A path beside `path` to write the file to. When the block ends it is
    flushed to the disk and takes the place of `path` in one rename; when the
    block raises it is removed and `path` is as it was. `before`, when given, is
    called with the finished file just before the rename, and stops it by raising; no other process
    puts a file there in between.

    A link is followed, so the file it points at is replaced and the link stays.
    A file this user may not write, and anything that is not a file, is refused
    before anything is written, since a rename would ask neither."""
    given = os.fspath(path)
    path = os.path.realpath(given)
    folder, name = os.path.split(path)
    try:
        there = os.stat(path)
    except FileNotFoundError:
        there = None
        if not os.path.isdir(folder):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), given) from None
    if there is not None:
        if stat.S_ISDIR(there.st_mode):
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), path)
        if not stat.S_ISREG(there.st_mode):
            raise ValueError(f'{name} is not a file: it is a pipe or a device, and nothing is '
                             'saved over one')
        if not os.access(path, os.W_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
    partial = os.path.join(folder, f'{_begins(name)}{_HOST}.{os.getpid()}-{next(_numbers)}.partial')
    with in_turn(path):
        _writing.add(partial)
        try:
            yield partial
            _flushed(partial)
            if there is not None:
                with contextlib.suppress(OSError):
                    os.chmod(partial, stat.S_IMODE(there.st_mode))
            asked_first(given)
            with only_here(path):
                if before is not None:
                    before(partial)
                once_free(os.replace, partial, path)
            _folder_flushed(folder)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(partial)
            _writing.discard(partial)
