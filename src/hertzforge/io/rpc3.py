"""Time histories from RPC III files (.rsp, .drv, .tim), the format road
and durability test rigs keep their responses and drives in.

    found = hertzforge.import_file('course.rsp')

The layout is the published one:

- a header of 512-byte blocks, each four records of a 32-character key
  and a 96-character value, padded with NULs or spaces. The first three
  are ``FORMAT``, ``NUM_HEADER_BLOCKS`` and ``NUM_PARAMS``;
- the samples, in groups. A group holds ``PTS_PER_GROUP`` samples of the
  first channel, then as many of the second, through ``CHANNELS``; there
  are ``FRAMES`` x ``PTS_PER_FRAME`` samples a channel in all, and the last
  group is filled out where they do not fill it.

``DELTA_T`` is the step in seconds. ``DESC.CHAN_n`` and ``UNITS.CHAN_n``
name channel n and its unit. A sample is a 16-bit integer, and
``SCALE.CHAN_n`` times it is the value in the unit. The zeros that fill out
the last group are not data and are left off.

**Read**, all as ``DATA_TYPE`` ``SHORT_INTEGER``, which is also what a file
with no ``DATA_TYPE`` holds:

- ``FORMAT`` ``BINARY_IEEE_LITTLE_END``;
- ``FORMAT`` ``BINARY``, which the description processes the same way;
- ``FORMAT`` ``BINARY_IEEE_BIG_END``, from the description alone: no file
  from another writer has been tried.

**Refused**, each by name:

- any other ``FORMAT``;
- ``DATA_TYPE`` ``FLOATING_POINT``, in any byte order: the description does
  not say whether ``SCALE.CHAN_n`` applies to it, and gives no layout for
  an older machine's own floating point;
- ``HALF_FRAMES`` other than 0, and a ``FILE_TYPE`` other than
  ``TIME_HISTORY``;
- a last group that is not filled out, or any other number of bytes than
  the header says;
- a parameter that is missing or is not the number it should be.
"""

from __future__ import annotations

import os
from typing import Any

import numpy as np

from .channel_records import history_of, say, table_of
from .refusals import words

BLOCK = 512
KEY, VALUE = 32, 96
_ORDERS = {'BINARY_IEEE_LITTLE_END': '<', 'BINARY': '<', 'BINARY_IEEE_BIG_END': '>'}


def _text(raw: bytes) -> str:
    return raw.split(b'\0', 1)[0].decode('latin-1').strip()


def _records(raw: bytes) -> list[tuple[str, str]]:
    size = KEY + VALUE
    return [(_text(raw[at:at + KEY]), _text(raw[at + KEY:at + size]))
            for at in range(0, len(raw) - size + 1, size)]


def sniff(path: str | os.PathLike) -> bool:
    """Whether a file opens with an RPC III header: the keys `FORMAT` and
    `NUM_HEADER_BLOCKS` in its first two records."""
    try:
        with open(path, 'rb') as f:
            head = _records(f.read(BLOCK))
    except OSError:
        return False
    return [key for key, _ in head[:2]] == ['FORMAT', 'NUM_HEADER_BLOCKS']


class _Header:
    """The header's parameters, each refused by name where it is missing or
    not the number it should be."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values: dict[str, str] = values

    def text(self, key: str) -> str:
        if not self.values.get(key):
            raise ValueError(f'the header has no {key}')
        return self.values[key]

    def count(self, key: str, default: int | None = None) -> int:
        if default is not None and not self.values.get(key):
            return default
        text = self.text(key)
        try:
            number = float(text)
        except ValueError:
            number = float('nan')
        if number != np.floor(number) or not np.isfinite(number) or number < 0:
            raise ValueError(f'{key} is {text!r}, which is not a whole number')
        return int(number)

    def positive(self, key: str) -> int:
        number = self.count(key)
        if number < 1:
            raise ValueError(f'{key} is {number}; there is at least one')
        return number

    def number(self, key: str) -> float:
        text = self.text(key)
        try:
            number = float(text)
        except ValueError:
            number = float('nan')
        if not np.isfinite(number):
            raise ValueError(f'{key} is {text!r}, which is not a number')
        return number


def header(path: str | os.PathLike) -> dict[str, str]:
    """The header's parameters by name, as the file writes them. Refuses a
    file that ends inside its header, or whose count of blocks is not one."""
    base = os.path.basename(str(path))
    with open(path, 'rb') as f:
        first = f.read(BLOCK)
        if len(first) < BLOCK:
            raise ValueError(f'{base} is {len(first)} bytes, shorter than one header '
                             'block of 512')
        try:
            blocks = _Header(dict(_records(first))).positive('NUM_HEADER_BLOCKS')
        except ValueError as error:
            raise ValueError(f'{base}: {words(error)}') from None
        held = os.path.getsize(path)
        if held < BLOCK * blocks:
            raise ValueError(f'{base} ends inside its header: {blocks} blocks of 512 bytes '
                             f'are stated and it holds {held} bytes')
        raw = first + f.read(BLOCK * (blocks - 1))
    out: dict[str, str] = {}
    for key, value in _records(raw):
        if key:
            out.setdefault(key, value)
    return out


def _samples(path: str, head: _Header, blocks: int, dtype: np.dtype) -> np.ndarray:
    """(channels, samples) as the file stores them, the last group's filling
    left off."""
    channels = head.positive('CHANNELS')
    group = head.positive('PTS_PER_GROUP')
    samples = head.positive('FRAMES') * head.positive('PTS_PER_FRAME')
    start = BLOCK * blocks
    held = os.path.getsize(path) - start
    whole, rest = divmod(samples, group)
    unit = channels * dtype.itemsize
    filled = (whole + bool(rest)) * group * unit
    if held == samples * unit != filled:
        raise ValueError(f'the last group is not filled out to PTS_PER_GROUP, {group}: the '
                         f'file holds {held} bytes after its header where whole groups are '
                         f'{filled}, and a short last group is not read')
    if held != filled:
        raise ValueError(f'the header states {samples} samples of {channels} channels, '
                         f'which is {filled} bytes in groups of {group}, and the file '
                         f'holds {held} bytes after its header')
    raw = np.fromfile(path, dtype=dtype, offset=start)
    out = np.empty((channels, samples), dtype=np.float64)
    out[:, :whole * group] = (raw[:whole * group * channels]
                              .reshape(whole, channels, group)
                              .transpose(1, 0, 2).reshape(channels, whole * group))
    if rest:
        tail = raw[whole * group * channels:].reshape(channels, group)
        out[:, whole * group:] = tail[:, :rest]
    return out


def load(path: str | os.PathLike, names: Any = None, units: Any = None,
         quantities: Any = None) -> dict[str, Any]:
    """An RPC III time history file, read as a time history and its channel
    table.

    Parameters
    ----------
    path : str or os.PathLike
        The file.
    names, units, quantities
        As for `delimited.read_delimited`: a name for each channel in place
        of the file's, and a unit or a quantity where the file's `UNITS`
        cannot be read.

    Returns
    -------
    dict
        'time_data', the `TimeHistory`, and 'channel_table', its
        `ChannelTable`.

    Raises
    ------
    ValueError
        For anything the module docstring lists as refused.
    """
    path = str(path)
    base = os.path.basename(path)
    values = header(path)
    head = _Header(values)
    try:
        form = head.text('FORMAT').upper()
        if form not in _ORDERS:
            raise ValueError(f'FORMAT is {form}, which is not read; '
                             f'{", ".join(_ORDERS)} are')
        kind = head.text('FILE_TYPE').upper()
        if kind != 'TIME_HISTORY':
            raise ValueError(f'FILE_TYPE is {kind}, not TIME_HISTORY')
        # the description's own default where the file states none
        stored = (values.get('DATA_TYPE') or 'SHORT_INTEGER').upper()
        if stored == 'FLOATING_POINT':
            raise ValueError('DATA_TYPE is FLOATING_POINT, which is not read: the format '
                             'does not say whether SCALE applies to it; SHORT_INTEGER is')
        if stored != 'SHORT_INTEGER':
            raise ValueError(f'DATA_TYPE is {stored}, which is not read; SHORT_INTEGER is')
        if head.count('HALF_FRAMES', 0):
            raise ValueError('HALF_FRAMES is not 0, and a file with half frames at its '
                             'ends is not read')
        step = head.number('DELTA_T')
        if step <= 0:
            raise ValueError(f'DELTA_T is {step:g}; a time step is a positive number of '
                             'seconds')
        data = _samples(path, head, head.positive('NUM_HEADER_BLOCKS'),
                        np.dtype(_ORDERS[form] + 'i2'))
        channels, file_units, comments = [], [], []
        for k in range(len(data)):
            n = k + 1
            channels.append(values.get(f'DESC.CHAN_{n}') or f'channel {n}')
            file_units.append(values.get(f'UNITS.CHAN_{n}') or None)
            comments.append(f'{channels[k]}, channel {n} of {base}')
            data[k] *= head.number(f'SCALE.CHAN_{n}')
        if data.shape[1] < 2:
            raise ValueError('the file holds one sample a channel; a time history needs two')
        history, _labels, settled, notes = history_of(
            np.arange(data.shape[1]) * step, data, channels=channels, name=base,
            names=names, units=units, quantities=quantities, file_units=file_units,
            comments=comments)
    except ValueError as error:
        said = str(error)
        raise ValueError(said if said.startswith(base) else f'{base}: {said}') from None
    say(base, notes)
    return {'time_data': history,
            'channel_table': table_of(history.response_dof, settled.units,
                                      settled.quantity, comments)}
