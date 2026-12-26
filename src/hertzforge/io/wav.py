"""Time histories from WAV files, integer or float, any number of channels.

    found = hertzforge.import_file('run.wav', scale=[50.0, 50.0], units='g')

A WAV holds a sample rate and samples, and nothing about what they
measure. An integer sample is a fraction of full scale and is read as
one, from -1 up to 1; a float sample is read as it is stored. `scale`
takes that number to engineering units: the units one channel reads at
1.0, which for an integer file is its full scale. It is one number for
every channel or one per channel, and it is never guessed: with none the
history holds the file's own fractions, undeclared, and a unit stated
without a scale is refused, because the file's numbers are not in it.

A file that ends before its header says it does is refused with both
counts. The sample rate is the header's, a whole number of samples per
second; nothing is resampled.
"""

from __future__ import annotations

import os
import struct
import warnings
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .channel_records import history_of, per_channel, say, table_of
from .refusals import words

SUFFIXES = ('.wav', '.wave')
_MAGIC = (b'RIFF', b'RIFX', b'RF64')


def sniff(path: str | os.PathLike) -> bool:
    """Whether a file opens with a WAV's RIFF header."""
    try:
        with open(path, 'rb') as f:
            head = f.read(12)
    except OSError:
        return False
    return head[:4] in _MAGIC and head[8:12] == b'WAVE'


def full_scale_of(scale: Any = None, units: Any = None) -> str:
    """What `load`'s `scale` and `units` say 1.0 reads, in words: '50 g' for every channel, or one
    each, '50 g, 10 V'. '' where no scale is given, or one for some channels only."""
    if scale is None or isinstance(scale, Mapping) or isinstance(units, Mapping):
        return ''
    each = isinstance(scale, Sequence | np.ndarray)
    alone = not each and (units is None or isinstance(units, str))
    sizes = list(scale) if each else [scale] * (1 if alone else len(units))
    of = [units] * len(sizes) if units is None or isinstance(units, str) else list(units)
    if len(of) != len(sizes) or None in sizes:
        return ''
    return ', '.join(f'{float(size):.15g} {unit or ""}'.rstrip()
                     for size, unit in zip(sizes, of, strict=True))


def _check_length(path: str, base: str) -> None:
    """Refuses a file whose data chunk runs past its end, which scipy reads
    as a shorter record, or not at all, without saying so."""
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        magic = f.read(12)[:4]
        order = '>' if magic == b'RIFX' else '<'
        while True:
            head = f.read(8)
            if len(head) < 8:
                raise ValueError(f'{base} has no data chunk: the file ends before its '
                                 'samples')
            name, length = head[:4], struct.unpack(f'{order}I', head[4:])[0]
            if name == b'data':
                held = size - f.tell()
                # RF64 keeps the length elsewhere and writes all ones here
                if length != 0xFFFFFFFF and held < length:
                    raise ValueError(f'{base} is cut short: its header says {length} bytes '
                                     f'of samples and it holds {held}')
                return
            f.seek(length + length % 2, os.SEEK_CUR)


def load(path: str | os.PathLike, scale: float | Sequence[float] | None = None,
         names: Sequence[str] | None = None, units: Any = None,
         quantities: Any = None) -> dict[str, Any]:
    """A WAV read as a time history and its channel table.

    Parameters
    ----------
    path : str or os.PathLike
        The file.
    scale : float, sequence or mapping, optional
        Engineering units per 1.0 of the file's sample, for every channel or
        one each, or {channel index from 0: scale}. An integer file's 1.0 is
        its full scale.
    names, units, quantities
        As for `delimited.read_delimited`.

    Returns
    -------
    dict
        'time_data', the `TimeHistory`, and 'channel_table', its
        `ChannelTable`.

    Raises
    ------
    ValueError
        For a file cut short or in an encoding that is not plain samples, a
        scale that is not a finite number other than zero, and a unit
        stated for a channel with no scale.
    """
    from scipy.io import wavfile

    path = str(path)
    base = os.path.basename(path)
    _check_length(path, base)
    try:
        with warnings.catch_warnings():
            # a chunk scipy does not read (a recorder's own notes) is not
            # part of the samples
            warnings.simplefilter('ignore', wavfile.WavFileWarning)
            rate, data = wavfile.read(path)
    except Exception as error:  # noqa: BLE001 - scipy's refusals vary by fault
        raise ValueError(f'{base} is not a WAV this reads: {words(error)}') from None
    if not rate > 0:
        raise ValueError(f'{base} states a sample rate of {rate}')
    data = data.reshape(len(data), -1)
    if len(data) < 2:
        raise ValueError(f'{base} holds {len(data)} sample{"s" * (len(data) != 1)} a '
                         'channel; a time history needs two')
    values = data.T.astype(np.float64)
    integer = data.dtype.kind in 'iu'
    if integer:
        # scipy gives a 24-bit sample in the top of 32, so the type's own
        # full scale is the file's; 8-bit samples are offset, not signed
        full = 2.0 ** (8 * data.dtype.itemsize - 1)
        values = (values - (full if data.dtype.kind == 'u' else 0.0)) / full
    count = len(values)
    stem = os.path.splitext(base)[0]
    channels = [stem if count == 1 else f'{stem} {k + 1}' for k in range(count)]
    scales = per_channel(scale, channels, range(count), 'scale')
    stated = per_channel(units, channels, range(count), 'units')
    for k, factor in enumerate(scales):
        if factor is None:
            if stated[k]:
                raise ValueError(f'units: {channels[k]} is stated in {stated[k]!r} with no '
                                 'scale; a WAV holds fractions of full scale, so give '
                                 f'scale, the {stated[k]} at 1.0')
            continue
        if (isinstance(factor, bool) or not isinstance(factor, (int, float, np.number))
                or not np.isfinite(factor) or factor == 0):
            raise ValueError(f'scale: {channels[k]} is given {factor!r}, which is not a '
                             'number other than zero')
        values[k] *= float(factor)
    comments = [f'channel {k + 1} of {base}' + (f', scaled by {factor:g}' if factor else '')
                for k, factor in enumerate(scales)]
    history, _labels, settled, notes = history_of(
        np.arange(len(data)) / float(rate), values, channels=channels, name=base,
        names=names, units=units, quantities=quantities, comments=comments,
        scaled=[k for k, factor in enumerate(scales) if factor is not None])
    if None in scales:
        notes.insert(0, 'no scale is stated, so the values are '
                     + ('fractions of full scale' if integer else 'as the file stores them'))
    say(base, notes)
    return {'time_data': history,
            'channel_table': table_of(history.response_dof, settled.units,
                                      settled.quantity, comments)}
