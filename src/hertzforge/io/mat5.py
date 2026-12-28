"""Read a `.mat` file of version 4 or 5 without trusting what it says of itself.

scipy's version 5 reader is compiled code that looks a type up by the
number the file gives and does not check the number: one wrong byte is a
segmentation fault, which no exception handler sees and which takes the
whole service with it. A sparse matrix whose row numbers lie outside it
is the same fault one step later. So every tag of a variable is walked
here first, in Python, in the order scipy reads them: each type is one
the format defines, each element ends inside the one that holds it, and
each count agrees with the size beside it. Only a variable that passes
is handed on.

A compressed variable is inflated once, here, and scipy is given the
inflated bytes, so what it reads is exactly what was checked. Variables
are handed over one at a time, which keeps the extra memory to the
largest of them.
"""

from __future__ import annotations

import io
import mmap
import os
import struct
import zlib
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from typing import Any

import numpy as np

from .atomic import once_free
from .refusals import DamagedFile

#: the bytes of each data type the format defines, by its number
_WIDTH = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8, 16: 1, 17: 2, 18: 4}
_INTEGERS = {1: 'i1', 2: 'u1', 3: 'i2', 4: 'u2', 5: 'i4', 6: 'u4', 12: 'i8', 13: 'u8'}
_INT32 = (5, 6)
_MATRIX, _COMPRESSED = 14, 15
_CELL, _STRUCT, _OBJECT, _CHAR, _SPARSE = 1, 2, 3, 4, 5
_FUNCTION, _OPAQUE = 16, 17
#: the array classes by number, as `whosmat` names them
CLASSES = {_CELL: 'cell', _STRUCT: 'struct', _OBJECT: 'object', _CHAR: 'char',
           _SPARSE: 'sparse', 6: 'double', 7: 'single', 8: 'int8', 9: 'uint8', 10: 'int16',
           11: 'uint16', 12: 'int32', 13: 'uint32', 14: 'int64', 15: 'uint64',
           _FUNCTION: 'function', _OPAQUE: 'opaque'}
#: cells inside cells, past any workspace and far short of the stack
_DEEPEST = 100
_MOST_DIMENSIONS = 32
#: entries an array may claim with no bytes behind them (a struct with no
#: fields, text of no bytes)
_MOST_EMPTY = 1_000_000
_HEADER = 128
#: bytes of a variable that hold its class, dimensions and name
_HEAD = 4096


@dataclass(frozen=True)
class _Head:
    """What a version 5 variable says of itself before its values."""

    kind: int
    logical: bool
    complex: bool
    shape: tuple[int, ...]
    name: str


class _Walk:
    """One variable's bytes, walked tag by tag as scipy reads them."""

    def __init__(self, data: Any, order: str, where: str) -> None:
        self.data, self.order, self.where = data, order, where
        self.at: int = 0
        self._two = struct.Struct(f'{order}II')

    def _refuse(self, said: str) -> DamagedFile:
        return DamagedFile(f'{self.where}: {said}')

    def _pair(self, end: int) -> tuple[int, int]:
        if self.at + 8 > end:
            raise self._refuse('it ends inside a tag')
        pair = self._two.unpack_from(self.data, self.at)
        self.at += 8
        return pair

    def element(self, end: int) -> tuple[int, int, int]:
        """(type, first byte, length) of the next plain element."""
        kind, length = self._pair(end)
        if kind >> 16:                               # up to four bytes held in the tag
            kind, length, first = kind & 0xFFFF, kind >> 16, self.at - 4
            if length > 4:
                raise self._refuse(f'a short element claims {length} bytes of its four')
        else:
            first = self.at
            if length > end - first:
                raise self._refuse(f'an element claims {length} bytes where {end - first} '
                                   'are left')
            self.at = min(first + length + -length % 8, end)
        if kind not in _WIDTH:
            raise self._refuse(f'it names data type {kind}, which the format does not define')
        if length % _WIDTH[kind]:
            raise self._refuse(f'{length} bytes are not a whole number of values')
        return kind, first, length

    def int32s(self, end: int, what: str) -> tuple[int, ...]:
        kind, first, length = self.element(end)
        if kind not in _INT32:
            raise self._refuse(f'its {what} are not whole numbers')
        return struct.unpack_from(f'{self.order}{length // 4}i', self.data, first)

    def text(self, end: int) -> bytes:
        _kind, first, length = self.element(end)
        return bytes(self.data[first:first + length])

    def head(self, end: int) -> _Head:
        self._pair(end)                              # the tag of the flags, which scipy passes
        flags, _nonzeros = self._pair(end)
        kind = flags & 0xFF
        if kind not in CLASSES:
            raise self._refuse(f'it names array class {kind}, which the format does not define')
        logical, is_complex = bool(flags & 0x200), bool(flags & 0x800)
        if kind == _OPAQUE:                          # no dimensions and no name
            return _Head(kind, logical, is_complex, (), '')
        shape = self.int32s(end, 'dimensions')
        if not 2 <= len(shape) <= _MOST_DIMENSIONS or min(shape) < 0:
            raise self._refuse(f'its dimensions are {" x ".join(map(str, shape)) or "missing"}')
        return _Head(kind, logical, is_complex, shape, self.text(end).decode('latin-1'))

    def values(self, end: int, count: int) -> None:
        kind, _first, length = self.element(end)
        if length // _WIDTH[kind] != count:
            raise self._refuse(f'it holds {length // _WIDTH[kind]} values where its '
                               f'dimensions call for {count}')

    def _whole(self, end: int, what: str) -> np.ndarray:
        kind, first, length = self.element(end)
        if kind not in _INTEGERS:
            raise self._refuse(f'the {what} of a sparse matrix are not whole numbers')
        return np.frombuffer(self.data, f'{self.order}{_INTEGERS[kind]}',
                             length // _WIDTH[kind], first)

    def sparse(self, end: int, head: _Head) -> None:
        rows, columns = head.shape[:2]
        if len(head.shape) != 2:
            raise self._refuse('a sparse matrix has two dimensions')
        row = self._whole(end, 'row numbers')
        starts = self._whole(end, 'column starts')[:columns + 1]
        if (len(starts) != columns + 1 or starts[0] != 0
                or (starts[1:] < starts[:-1]).any() or starts[-1] > len(row)):
            raise self._refuse('the column starts of a sparse matrix do not fit its values')
        filled = int(starts[-1])
        row = row[:filled]
        if filled and (row.min() < 0 or row.max() >= rows):
            raise self._refuse('a sparse matrix has values outside its rows')
        for _part in range(2 if head.complex else 1):
            kind, _first, length = self.element(end)
            if length // _WIDTH[kind] < filled:
                raise self._refuse('a sparse matrix has fewer values than row numbers')

    def matrix(self, end: int, depth: int) -> None:
        """An array held in another: its tag, then what it holds."""
        kind, length = self._pair(end)
        if kind != _MATRIX:
            raise self._refuse(f'data type {kind} stands where an array belongs')
        if length > end - self.at:
            raise self._refuse(f'an array claims {length} bytes where {end - self.at} are left')
        if length:
            inside = self.at + length
            self.array(inside, self.head(inside), depth)

    def _several(self, end: int, count: int, depth: int) -> None:
        if count * 8 > end - self.at:
            raise self._refuse(f'it claims {count} arrays in {end - self.at} bytes')
        for _ in range(count):
            self.matrix(end, depth + 1)

    def array(self, end: int, head: _Head, depth: int = 0) -> None:
        if depth > _DEEPEST:
            raise self._refuse(f'its cells or structs are more than {_DEEPEST} deep')
        count = int(np.prod(head.shape, dtype=object)) if head.shape else 1
        kind = head.kind
        if kind == _CELL:
            self._several(end, count, depth)
        elif kind in (_STRUCT, _OBJECT):
            if kind == _OBJECT:
                self.text(end)
            width = self.int32s(end, 'field name lengths')
            if len(width) != 1 or width[0] < 1:
                raise self._refuse('its field names have no length')
            fields = len(self.text(end)) // width[0]
            if not fields and count > _MOST_EMPTY:
                raise self._refuse(f'it claims {count} structs with nothing in them')
            self._several(end, count * fields, depth)
        elif kind == _CHAR:
            _type, _first, length = self.element(end)
            if count > (length or _MOST_EMPTY):
                raise self._refuse(f'it claims {count} characters in {length} bytes')
        elif kind == _SPARSE:
            self.sparse(end, head)
        elif kind == _FUNCTION:
            self.matrix(end, depth + 1)
        elif kind == _OPAQUE:
            for _ in range(3):
                self.text(end)
            self.matrix(end, depth + 1)
        else:
            for _part in range(2 if head.complex else 1):
                self.values(end, count)


def _inflated(packed: Any, where: str, most: int | None) -> bytes:
    """A compressed variable's bytes, all of them or the first `most`. No
    more is inflated than the variable's own tag calls for."""
    unpack = zlib.decompressobj()
    try:
        if most is not None:
            return unpack.decompress(packed, most)
        tag = unpack.decompress(packed, 8)
        if len(tag) < 8:
            raise DamagedFile(f'{where}: it ends inside a tag')
        length = max(struct.unpack('<I', tag[4:])[0], struct.unpack('>I', tag[4:])[0])
        parts, held = [tag], 8
        while held < length + 8 and not unpack.eof:
            part = unpack.decompress(unpack.unconsumed_tail, length + 8 - held)
            if not part:
                break
            parts.append(part)
            held += len(part)
        # to its end, where zlib compares its checksum
        while not unpack.eof:
            tail = unpack.decompress(unpack.unconsumed_tail, 1 << 16)
            if not tail and not unpack.unconsumed_tail and not unpack.eof:
                raise DamagedFile(f'{where}: its compressed data are cut short')
            if tail.strip(b'\0'):
                raise DamagedFile(f'{where}: it unpacks to more than it says it holds')
    except zlib.error:
        raise DamagedFile(f'{where}: its compressed data do not unpack') from None
    return b''.join(parts)


def _version(data: Any, base: str) -> tuple[int, str]:
    """(4 or 5, byte order), as scipy tells them apart."""
    if len(data) < 4:
        raise DamagedFile(f'the file is empty: a .mat begins with a header, and {base} has none'
                          if not len(data) else 'the file ends inside its header')
    if 0 in data[:4]:
        first = struct.unpack('<i', data[:4])[0]
        return 4, '<' if 0 <= first <= 5000 else '>'
    if len(data) < _HEADER:
        raise DamagedFile(f'the file ends inside its {_HEADER}-byte header')
    order = {b'IM': '<', b'MI': '>'}.get(bytes(data[126:128]))
    if order is None:
        raise DamagedFile('its header does not say how its numbers are written, so it is not a '
                          'MATLAB file or its header is damaged')
    major = data[125] if order == '<' else data[124]
    if major != 1:
        raise DamagedFile(f'its header gives file version {major}, and versions 4 and 5 are read')
    return 5, order


def _elements(data: Any, order: str) -> Iterator[tuple[int, int, int, str]]:
    """(type, first byte, length, what to call it) of each variable."""
    at, number = _HEADER, 0
    while at < len(data):
        number += 1
        where = f'variable {number}'
        if at + 8 > len(data):
            raise DamagedFile(f'the file ends inside the tag of {where}')
        kind, length = struct.unpack_from(f'{order}II', data, at)
        at += 8
        if kind not in (_MATRIX, _COMPRESSED):
            raise DamagedFile(f'{where} begins with data type {kind}, which no variable does')
        if length > len(data) - at:
            raise DamagedFile(f'the file ends inside {where}, which claims {length} bytes '
                              f'where {len(data) - at} are left')
        yield kind, at, length, where
        at += length


def _variable(data: Any, order: str, element: tuple[int, int, int, str],
              most: int | None = None) -> tuple[Any, _Walk, int]:
    """(the variable's bytes with their tag, a walk at its head, its end)."""
    kind, at, length, where = element
    whole = (_inflated(data[at:at + length], where, most) if kind == _COMPRESSED
             else data[at - 8:at + (length if most is None else min(length, most))])
    walk = _Walk(whole, order, where)
    inner, size = walk._pair(len(whole))
    if inner != _MATRIX:
        raise DamagedFile(f'{where} does not hold an array')
    if most is None and size > len(whole) - 8:
        raise DamagedFile(f'{where} claims {size} bytes and holds {len(whole) - 8}')
    return whole, walk, min(size + 8, len(whole))


def _check_4(data: Any, order: str) -> None:
    """A version 4 file's variables end inside it, each where it says."""
    widths = {0: 8, 1: 4, 2: 4, 3: 2, 4: 2, 5: 1}
    at, number = 0, 0
    while at < len(data):
        number += 1
        if at + 20 > len(data):
            raise DamagedFile(f'the file ends inside the header of variable {number}')
        kind, rows, columns, imaginary, name = struct.unpack_from(f'{order}5i', data, at)
        width = widths.get(kind // 10 % 10)
        if (not 0 <= kind <= 5000 or width is None or kind % 10 > 2 or min(rows, columns) < 0
                or imaginary not in (0, 1) or not 0 < name <= 4096):
            raise DamagedFile(f'variable {number} does not begin as a MATLAB variable does')
        # a sparse matrix has its imaginary part as a column
        parts = 1 if kind % 10 == 2 else 1 + imaginary
        at += 20 + name + rows * columns * width * parts
        if at > len(data):
            raise DamagedFile(f'the file ends inside variable {number}, which claims '
                              f'{rows} x {columns} values')


class _Mapped:
    """A file's bytes, mapped, or nothing for a file that holds nothing."""

    def __init__(self, path: str | os.PathLike) -> None:
        self._path = path

    def __enter__(self) -> Any:
        with once_free(open, self._path, 'rb') as f:
            empty = not os.fstat(f.fileno()).st_size
            self._data = b'' if empty else mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        return self._data

    def __exit__(self, *_exc: object) -> None:
        if isinstance(self._data, mmap.mmap):
            self._data.close()


def loadmat(path: str | os.PathLike, variable_names: Collection[str] | None = None,
            **options: Any) -> dict[str, Any]:
    """`scipy.io.loadmat`, for a file that may be damaged: DamagedFile, a
    ValueError, where the file does not hold what it says it does."""
    import scipy.io

    base = os.path.basename(str(path))
    with _Mapped(path) as data:
        version, order = _version(data, base)
        if version == 4:
            _check_4(data, order)
            return scipy.io.loadmat(io.BytesIO(data[:]), variable_names=variable_names,
                                    **options)
        header = data[:_HEADER]
        out = scipy.io.loadmat(io.BytesIO(header), **options)
        for element in _elements(data, order):
            whole, walk, end = _variable(data, order, element)
            head = walk.head(end)
            if variable_names is not None and head.name not in variable_names:
                continue
            if head.name:
                walk.where = head.name
            walk.array(end, head)
            read = scipy.io.loadmat(io.BytesIO(header + whole), **options)
            globals_too = out['__globals__'] + read.pop('__globals__')
            out |= read
            out['__globals__'] = globals_too
        return out


def whosmat(path: str | os.PathLike) -> list[tuple[str, tuple[int, ...], str]]:
    """(name, shape, class) of each variable, as `scipy.io.whosmat` gives
    them, from the head of each alone."""
    import scipy.io

    base = os.path.basename(str(path))
    with _Mapped(path) as data:
        version, order = _version(data, base)
        if version == 4:
            _check_4(data, order)
            return scipy.io.whosmat(io.BytesIO(data[:]))
        out = []
        for element in _elements(data, order):
            _whole, walk, end = _variable(data, order, element, _HEAD)
            head = walk.head(end)
            kind = CLASSES[head.kind]
            # a row of characters is one string, and its length no dimension
            shape = head.shape[:-1] if kind == 'char' else head.shape
            out.append((head.name or '__function_workspace__', shape,
                        'logical' if head.logical else kind))
        return out
