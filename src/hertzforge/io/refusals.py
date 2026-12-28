"""What a reader says of a file it could not read.

Every importer rests on something that raises in its own words: numpy, scipy,
HDF5, a zip or XML parser, Python itself on a list that is too short. Those
words are for whoever wrote the call, not for whoever holds the file, and
the exception's type is whatever the fault happened to trip. `reading` turns
all of it into one kind of refusal, a `DamagedFile` that names the file, what
it was taken for and what was wrong where that is known. A refusal this
package wrote itself already says what is wrong and passes as it is.
"""

from __future__ import annotations

import contextlib
import dis
import errno
import json
import os
import re
import stat
import struct
import zipfile
import zlib
from collections.abc import Iterator
from types import TracebackType
from typing import Any
from xml.etree.ElementTree import ParseError

_PACKAGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_RAISE = dis.opmap['RAISE_VARARGS']
#: what the system refuses a file for that is no fault in the file
_SYSTEM = frozenset(getattr(errno, name) for name in (
    'ENOENT', 'EACCES', 'EPERM', 'EIO', 'EBUSY', 'EMFILE', 'ENFILE', 'ENOSPC', 'EROFS',
    'EISDIR', 'ENOTDIR', 'ETIMEDOUT', 'ESTALE', 'ENODEV', 'ENXIO', 'EAGAIN', 'EDEADLK',
    'ELOOP', 'ENAMETOOLONG') if hasattr(errno, name))
#: HDF5 puts the system's own error inside its message
_SYSTEM_ERROR = re.compile(r'errno = (\d+)')


class DamagedFile(ValueError):
    """A file that does not hold what a file of its kind holds."""


class UncheckedFile(DamagedFile):
    """A file refused because the check made before it is read (`apart`) did
    not finish. It is refused wherever a damaged file is, but nothing is
    known of the file: the next try checks it again."""


def own_words(error: BaseException) -> bool:
    """Whether this package raised `error` itself, by a `raise` in its own
    source, so its text was written for a person. An exception out of a
    library, or out of a call into C such as `float('x')`, was not. One that
    was never raised was made here, to be handed on."""
    at: TracebackType | None = error.__traceback__
    if at is None:
        return True
    while at.tb_next is not None:
        at = at.tb_next
    code = at.tb_frame.f_code
    return (os.path.abspath(code.co_filename).startswith(_PACKAGE + os.sep)
            and at.tb_lasti >= 0 and code.co_code[at.tb_lasti] == _RAISE)


def fault(error: BaseException) -> str:
    """What was wrong with the file, in plain words, from the kind of
    exception a library raised over it."""
    said = str(error)
    lowered = said.lower()
    if isinstance(error, MemoryError):
        return 'it says it holds more than this computer has memory for'
    if isinstance(error, RecursionError):
        return 'its parts are nested without end'
    if isinstance(error, zlib.error) or 'bad crc' in lowered:
        return 'a compressed part of it does not unpack'
    if (isinstance(error, EOFError) or 'truncated' in lowered or 'end of file' in lowered
            or 'end-of-file' in lowered):
        return 'the file ends before what it says it holds'
    if isinstance(error, zipfile.BadZipFile):
        return 'it is not a whole zip archive, which a file of this kind is'
    if isinstance(error, ParseError):
        line, column = error.position
        return f'its XML breaks off at line {line}, column {column + 1}'
    if isinstance(error, UnicodeError):
        return 'it holds bytes that are not text where text belongs'
    if isinstance(error, struct.error):
        return 'the file ends inside one of its records'
    if 'could not convert string to float' in lowered or 'invalid literal for int' in lowered:
        found = re.search(r"'([^']*)'", said)
        text = f' ({found.group(1)[:40]!r})' if found else ''
        return f'there is text{text} where a number belongs'
    if isinstance(error, IndexError):
        return 'one of its records is shorter than the format calls for'
    if isinstance(error, KeyError):
        return 'a part the format calls for is missing'
    return 'what it holds does not have the form of this kind of file'


def held_text(value: str) -> str:
    """Why no file can hold `value`, or be called it, in words; '' where one can:
    a zero character ends a text, and half of a surrogate pair has no form."""
    if '\0' in value:
        return 'a text with a zero character in it'
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as error:
        return (f'a text with half of a character in it, {value[error.start]!a}, which no file '
                'holds')
    return ''


def not_a_file(path: str | os.PathLike) -> str:
    """Why nothing is read at `path`, in words; '' where it may be a file, a folder
    or nothing at all. A pipe or a device may never end, so it is not opened."""
    text = os.fsdecode(path)
    wrong = held_text(text)
    if wrong and '\0' not in text:
        # a name that is not UTF-8 reaches Python as halves the system takes back
        with contextlib.suppress(UnicodeEncodeError):
            os.fsencode(text)
            wrong = ''
    if wrong:
        return f'{text[:80]!a} cannot be the path of a file: it is {wrong}'
    try:
        mode = os.stat(text).st_mode
    except OSError:                                      # whoever opens it says why
        return ''
    if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
        return ''
    return (f'{os.path.basename(os.path.normpath(text)) or text} is not a file: it is a pipe or a '
            'device, and is not read')


def words(error: BaseException) -> str:
    """`error`'s own text where this package wrote it, and `fault` otherwise:
    what a reader that refuses in its own sentence puts at the end of it."""
    return str(error) if own_words(error) else fault(error)


def json_words(error: Exception, data: bytes) -> str:
    """Why `data` did not read as JSON, and at which line, in plain words:
    what follows 'is not JSON: '."""
    if not data.strip():
        return 'it is empty'
    if isinstance(error, RecursionError):
        return 'its parts are nested without end'
    if isinstance(error, UnicodeDecodeError):
        line = data[:error.start].count(b'\n') + 1
        return f'line {line} holds bytes that are not text'
    if isinstance(error, json.JSONDecodeError):
        if not error.doc[error.pos:].strip():
            return f'it breaks off at line {error.lineno}, before it is complete'
        if error.msg.startswith('Unterminated string'):
            return f'a quote opened on line {error.lineno} is not closed'
        return (f'what stands at line {error.lineno}, column {error.colno}, does not belong '
                'there')
    if own_words(error):
        return str(error)
    return 'it holds a number too long to read'


def read_json(path: str | os.PathLike, what: str, error: type[ValueError] = DamagedFile) -> Any:
    """The JSON the file at `path` holds; `error`, starting with `what`, for
    one that is not JSON. The operating system's own refusal passes."""
    with open(path, 'rb') as f:
        data = f.read()
    try:
        return json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError) as failed:
        raise error(f'{what} is not JSON: {json_words(failed, data)}') from None


def form_words(error: Exception, what: str, missing: str = 'a part') -> str:
    """Why `what`, read as JSON, is not of its form: this package's own words
    where they are, and otherwise the part that is missing, or that one is
    not what it should be."""
    if isinstance(error, ValueError) and own_words(error):
        return str(error)
    if isinstance(error, KeyError) and error.args and isinstance(error.args[0], str):
        return f'{what} lacks {missing}: it has no {error.args[0]!r}'
    if isinstance(error, ValueError) and 'could not convert' in str(error):
        return f'{what} has a part in another form: {fault(error)}'
    return (f'{what} has a part in another form: a number, a text, a list or a group of parts '
            'stands where another of these belongs')


def refusal(error: Exception, path: str | os.PathLike, kind: str = '') -> Exception:
    """The refusal to raise in place of `error`. This package's own refusal
    is itself, with the file's name put before it where it lacks one; so is
    the operating system's (no permission, a disk that failed). Anything
    else becomes a `DamagedFile`."""
    base = os.path.basename(str(path))
    if isinstance(error, OSError):
        # a library calls its own refusal of a file an OSError too, some with
        # a number the system has for something else
        if error.errno in _SYSTEM and error.strerror:
            return error
        system = _SYSTEM_ERROR.search(str(error))
        if system and int(system.group(1)) in _SYSTEM:
            return OSError(f'{base} could not be opened: {os.strerror(int(system.group(1)))}')
    if own_words(error) and error.args and isinstance(error.args[0], str):
        said = error.args[0]
        if base not in said:
            said = f'{base} ({kind}): {said}' if kind else f'{base}: {said}'
        if isinstance(error, (ValueError, OSError)):
            # the same object, whose class a caller may be waiting for
            error.args = (said, *error.args[1:])
            return error
        return DamagedFile(said)
    with contextlib.suppress(OSError):
        if os.path.isfile(path) and not os.path.getsize(path):
            return DamagedFile(f'{base} is empty: it holds no bytes to read; copy or write it '
                               'again from where it came from')
    return DamagedFile(
        f'{base} could not be read{f" as its kind, {kind}" if kind else ""}: {fault(error)}. '
        'It is damaged, cut short or another kind of file; copy or write it again from '
        'where it came from.')


@contextlib.contextmanager
def reading(path: str | os.PathLike, kind: str = '',
            damaged: type[ValueError] = DamagedFile) -> Iterator[None]:
    """Whatever goes wrong inside, refused in words: see the module's own.
    `kind` is what the file was taken for, as a person says it, and `damaged`
    the class a damaged file is refused with, where a caller waits for its
    own. A read the person stopped (`Cancelled`) is not the file's fault and
    passes."""
    from ..core.progress import Cancelled

    wrong = not_a_file(path)
    if wrong:
        raise damaged(wrong)
    try:
        yield
    except Cancelled:
        raise
    except Exception as error:
        said = refusal(error, path, kind)
        if isinstance(said, DamagedFile) and not isinstance(said, damaged):
            raise damaged(str(said)) from None
        if said is error:
            raise
        raise said from None
