"""What a classic netCDF file (an Exodus file, mostly) says it holds, against its size.

The classic format is a header of counted lists and then the values, neither packed: every byte
a variable claims is in the file. The library that reads one believes the header: a file of a
kilobyte whose one damaged byte says a mesh of half a billion nodes had the reader set aside
14.7 GB. So the header is read here first, by the format's own description, and a claim larger
than the file is refused before anything is made to hold it."""

from __future__ import annotations

import math
import os
from typing import IO

from .refusals import DamagedFile

#: bytes a value of each type takes, by the format's code
_WIDTH = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8, 7: 1, 8: 2, 9: 4, 10: 8, 11: 8}
#: the lists a header holds
_DIMENSIONS, _VARIABLES, _ATTRIBUTES = 10, 11, 12


class _Header:
    """The header, read a field at a time and never past the end of the file."""

    def __init__(self, stream: IO[bytes], size: int) -> None:
        self.stream, self.size = stream, size
        self.version: int = self.take(4)[3]
        if self.version not in (1, 2, 5):
            raise DamagedFile('its header names a version of the format there is none of')

    def take(self, count: int) -> bytes:
        """`count` bytes, and what pads them to a multiple of four."""
        whole = count + -count % 4
        if whole > self.size - self.stream.tell():
            raise DamagedFile('its header runs past the end of the file')
        return self.stream.read(whole)[:count]

    def number(self, wide: bool) -> int:
        return int.from_bytes(self.take(8 if wide else 4), 'big')

    def count(self) -> int:
        return self.number(self.version == 5)

    def name(self) -> str:
        return self.take(self.count()).decode('utf-8', 'replace')

    def listed(self, kind: int) -> int:
        """How many entries the list here has. Each takes bytes of the file, so a count it has
        not the bytes for meets the end of the file."""
        tag, count = self.number(False), self.count()
        if tag not in (0, kind) or (tag == 0 and count):
            raise DamagedFile('a list of its header is not where the format has it')
        return count

    def width(self) -> int:
        code = self.number(False)
        if code not in _WIDTH:
            raise DamagedFile('its header names a kind of value there is none of')
        return _WIDTH[code]

    def attributes(self) -> None:
        for _ in range(self.listed(_ATTRIBUTES)):
            self.name()
            width = self.width()
            self.take(self.count() * width)


def check(path: str | os.PathLike) -> None:
    """DamagedFile where the variables of a classic netCDF file claim more than the file holds.
    What it takes to find that is the size of the header, whatever the header says."""
    size = os.path.getsize(path)
    with open(path, 'rb') as stream:
        header = _Header(stream, size)
        records = header.count()
        dimensions = []
        for _ in range(header.listed(_DIMENSIONS)):
            header.name()
            dimensions.append(header.count())
        header.attributes()
        whole, a_record, one, held_records = 0, 0, 0, 0
        first: int | None = None
        for _ in range(header.listed(_VARIABLES)):
            name = header.name()
            shape = [header.count() for _ in range(header.count())]
            if any(at >= len(dimensions) for at in shape):
                raise DamagedFile(f'{name} is laid out on a dimension the file does not have')
            lengths = [dimensions[at] for at in shape]
            header.attributes()
            width = header.width()
            header.count()                                # the size again, which nothing reads
            start = header.number(header.version != 1)
            # a length of none is the one that grows, and only the first can be
            grows = bool(lengths) and lengths[0] == 0
            if 0 in lengths[1:]:
                raise DamagedFile(f'{name} has a dimension of no length')
            claimed = math.prod(lengths[grows:]) * width
            if claimed > size:
                raise DamagedFile(f'{name} claims {claimed:.3g} bytes and the file is {size}')
            if grows:
                a_record += claimed + -claimed % 4
                one, held_records = claimed, held_records + 1
                first = start if first is None else min(first, start)
            else:
                whole += claimed
                if start + claimed > size:
                    raise DamagedFile(f'the values of {name} run past the end of the file')
        # one variable alone on the growing dimension is written without padding
        a_record = one if held_records == 1 else a_record
        if records != (1 << (64 if header.version == 5 else 32)) - 1:       # all ones: not said
            whole += records * a_record
            if records and first is not None and first >= size:
                raise DamagedFile('its records start past the end of the file')
        if whole > size:
            raise DamagedFile(f'its variables claim {whole:.3g} bytes and the file is {size}')
