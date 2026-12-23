"""Time histories from NI TDMS files (.tdms), through npTDMS.

    found = hertzforge.import_file('run.tdms')
    found = hertzforge.import_file('run.tdms', time='Log/Time')

The file is read by npTDMS, an optional extra (``pip install
'hertzforge[tdms]'``): it is LGPL-3.0, which Python loads as a separate
library, and nothing here needs it until a `.tdms` is opened.

A TDMS file holds groups of channels, each with properties. What is read:

- **The clock**: a channel's waveform properties, `wf_increment` and
  `wf_start_offset`. Channels without them need `time`, the channel that
  holds the time of every sample, in seconds, or `sample_rate`. A stated
  rate must agree with the file's. An uneven time channel is kept as it
  stands (`channel_records.clock`).
- **The unit**: `unit_string`, or `NI_UnitDescription`.
- **The values** with the scaling the file states applied, as npTDMS does.

Channels on one clock are one `TimeHistory`. A file whose channels were
taken at different rates, starts or lengths gives one history for each,
and nothing is resampled to bring them together. A channel of text or of
time stamps is left out, by name. A file whose writer stopped partway is
read as far as it goes, and a note says so.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

import numpy as np

from .channel_records import (
    agreed_rate,
    clock,
    history_of,
    per_channel,
    positive_rate,
    renamed,
    say,
    table_of,
)

SUFFIX = '.tdms'
_UNIT_KEYS = ('unit_string', 'NI_UnitDescription')


def sniff(path: str | os.PathLike) -> bool:
    """Whether a file opens with TDMS's lead-in, whatever it is called. An
    index file (.tdms_index) opens otherwise and holds no samples. Text whose
    first word is the lead-in's is text: a TDMS's next four bytes are a mask
    of flags, which are not characters."""
    try:
        with open(path, 'rb') as f:
            head = f.read(8)
    except OSError:
        return False
    return head[:4] == b'TDSm' and any(b < 9 or b == 0xFF for b in head[4:])


def _file(path: str, base: str) -> Any:
    try:
        from nptdms import TdmsFile
    except ImportError:
        raise ValueError(f'{base} is a TDMS file, and reading one needs npTDMS: '
                         "pip install 'hertzforge[tdms]'") from None
    try:
        return TdmsFile.read(path)
    except Exception as error:  # noqa: BLE001 - its refusals vary by fault
        raise ValueError(f'{base} is not a readable TDMS file '
                         f'({type(error).__name__}: {error})') from None


def _picked(held: Sequence[Any], chosen: Sequence[str] | None) -> list[Any]:
    """The channels named, by 'group/channel' or by a channel's own name
    where one group alone has it."""
    if chosen is None:
        return list(held)
    chosen = [chosen] if isinstance(chosen, str) else chosen
    out = []
    for name in chosen:
        found = [c for c in held if name in (f'{c.group_name}/{c.name}', c.name)]
        if len(found) != 1:
            said = 'is not a channel' if not found else 'names channels in several groups'
            listing = ', '.join(f'{c.group_name}/{c.name}' for c in held)
            raise ValueError(f'{name!r} {said}; the file holds {listing}')
        out.append(found[0])
    return out


def load(path: str | os.PathLike, channels: Sequence[str] | None = None,
         time: str | None = None, sample_rate: float | None = None,
         names: Sequence[str] | None = None, units: Any = None,
         quantities: Any = None) -> dict[str, Any]:
    """A TDMS file read as time histories and one channel table.

    Parameters
    ----------
    path : str or os.PathLike
        The file.
    channels : sequence of str, optional
        The channels to read, as 'group/channel', or by name alone where
        only one group has it. Every numeric channel when omitted.
    time : str, optional
        The channel holding the time of every sample, in seconds, for
        channels with no waveform properties.
    sample_rate : float, optional
        Samples per second, for channels with no waveform properties.
    names, units, quantities
        As for `delimited.read_delimited`, over the channels read.

    Returns
    -------
    dict
        'time_data', the `TimeHistory`, or 'time_data - 1' and on for a file
        of several clocks; and 'channel_table', the `ChannelTable` of them
        all.

    Raises
    ------
    ValueError
        Without npTDMS, for a file it cannot read, a channel that is not
        there, channels with no clock, a rate that contradicts the file's,
        and anything `channel_records` refuses.
    """
    path = str(path)
    base = os.path.basename(path)
    rate = None if sample_rate is None else positive_rate(sample_rate)
    held = _file(path, base)
    notes = []
    if getattr(held.file_status, 'incomplete_final_segment', False):
        notes.append('the file ends partway through its last segment; what was written '
                     'before that was read')
    try:
        everything = [c for group in held.groups() for c in group.channels()]
        clocks = _picked(everything, [time]) if time is not None else []
        numeric = []
        for channel in _picked(everything, channels):
            if any(channel is c for c in clocks):
                continue
            values = np.asarray(channel[:])
            if values.dtype.kind not in 'iuf':
                notes.append(f'{channel.group_name}/{channel.name} holds no numbers and '
                             'was left out')
            elif not values.size:
                notes.append(f'{channel.group_name}/{channel.name} is empty and was left '
                             'out')
            else:
                numeric.append((channel, values.astype(np.float64)))
        if not numeric:
            raise ValueError('the file holds no numeric channel to read')

        kept = None
        if clocks:
            kept, more = clock(np.asarray(clocks[0][:], dtype=np.float64),
                               f'the time channel {time}', stated_rate=rate)
            notes += more
        groups: dict[tuple, list[int]] = {}
        for k, (channel, values) in enumerate(numeric):
            where = f'{channel.group_name}/{channel.name}'
            step = channel.properties.get('wf_increment')
            step = float(step) if step is not None and float(step) > 0 else None
            offset = float(channel.properties.get('wf_start_offset') or 0.0)
            if kept is not None:
                if len(values) != len(kept):
                    raise ValueError(f'{where} holds {len(values)} samples and the time '
                                     f'channel {time} holds {len(kept)}')
                if step is not None:
                    agreed_rate(float(np.median(np.diff(kept))), 1.0 / step,
                                f'the time channel {time}')
                key = ('time',)
            elif step is None and rate is None:
                raise ValueError(f'{where} has no wf_increment, so the file does not say '
                                 'when it was sampled; give time= or sample_rate=')
            else:
                if step is None:
                    step = 1.0 / rate
                elif rate is not None:
                    agreed_rate(step, rate, where)
                if len(values) < 2:
                    raise ValueError(f'{where} holds one sample; a time history needs two')
                key = (step, offset, len(values),
                       str(channel.properties.get('wf_start_time') or ''))
            groups.setdefault(key, []).append(k)

        several = len({c.group_name for c, _ in numeric}) > 1
        own = [c.name for c, _ in numeric]
        # two groups may each have a channel of one name; the group tells
        # them apart
        own = [f'{c.group_name} {c.name}' if several and own.count(c.name) > 1 else c.name
               for c, _ in numeric]
        labels = renamed(names, own)
        everyone = range(len(numeric))
        stated = per_channel(units, own, everyone, 'units')
        claimed = per_channel(quantities, own, everyone, 'quantities')
        file_units = [next((str(c.properties[key]) for key in _UNIT_KEYS
                            if c.properties.get(key)), None) for c, _ in numeric]
        comments = [f'{c.group_name}/{c.name} of {base}'
                    + (f', started {c.properties["wf_start_time"]}'
                       if c.properties.get('wf_start_time') else '')
                    for c, _ in numeric]
        out: dict[str, Any] = {}
        settled_units: list[str | None] = [None] * len(numeric)
        settled_tags: list[str | None] = [None] * len(numeric)
        dofs = [''] * len(numeric)
        for n, (key, rows) in enumerate(groups.items()):
            abscissa = kept if kept is not None else key[1] + np.arange(key[2]) * key[0]
            history, _labels, settled, more = history_of(
                abscissa, np.vstack([numeric[k][1] for k in rows]),
                channels=[own[k] for k in rows], name=base,
                names=[labels[k] for k in rows], units=[stated[k] for k in rows],
                quantities=[claimed[k] for k in rows],
                file_units=[file_units[k] for k in rows],
                comments=[comments[k] for k in rows])
            notes += more
            for position, k in enumerate(rows):
                settled_units[k] = settled.units[position]
                settled_tags[k] = settled.quantity[position]
                dofs[k] = history.response_dof[position]
            out['time_data' if len(groups) == 1 else f'time_data - {n + 1}'] = history
        if len(groups) > 1:
            notes.append(f'its channels were taken on {len(groups)} clocks (rate, start or '
                         'length) and are one time history each, on its own zero; nothing '
                         'was resampled')
    except ValueError as error:
        said = str(error)
        raise ValueError(said if said.startswith(base) else f'{base}: {said}') from None
    say(base, notes)
    out['channel_table'] = table_of(dofs, settled_units, settled_tags, comments)
    return out
