"""What every reader of recorded channels does once it has the numbers.

A text file, a MATLAB file, a WAV, a TDMS and an RPC file differ in how
they hold their samples and agree on the rest: a unit, a quantity and a
name stated for one channel or for all of them, a unit stated by the
caller that contradicts the file's, a unit that cannot be declared, a
channel that never varies, and a clock that may not be even. Those rules
are here once, so every reader refuses and notes the same things in the
same words.

**Clocks.** `clock` reads a time vector. An even one, or one whose
unevenness is within the digits it was stored to, gives an even
abscissa. One that is uneven beyond that is kept as it stands: its gaps
are in the history's `abscissa`, no sample is moved or made, and a note
says where the widest step is. Every operation that needs an even step
refuses such a history by itself (`core.data`). A time vector that stops
rising is refused, since no reading of it is the order things happened.
"""

from __future__ import annotations

import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from .notes import Routine, noted
from .stated_units import CHANNEL_QUANTITIES, declare_stated_units, unit_problem

#: how far a time vector's rate may sit from a stated one, relative, and
#: still be the same rate: a step printed to six significant figures is
#: good to about one part in a million
RATE_TOLERANCE = 1e-4


def per_channel(value: Any, channels: Sequence[str], indices: Sequence[int],
                what: str) -> list[Any]:
    """A stated value spread over the channels kept: one value for all, a
    sequence with one per channel, or a mapping by column name or
    column index (from 0)."""
    if value is None:
        return [None] * len(channels)
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, str) or not isinstance(value, (Sequence, Mapping)):
        return [value] * len(channels)
    if isinstance(value, Mapping):
        out = [None] * len(channels)
        for key, entry in value.items():
            if isinstance(key, (int, np.integer)) and int(key) in indices:
                out[list(indices).index(int(key))] = entry
            elif key in channels:
                out[by_name(key, channels, what, indices)] = entry
            else:
                raise ValueError(f'{what} names {key!r}, which is not a '
                                 f'channel read: {list(channels)}')
        return out
    value = list(value)
    if len(value) != len(channels):
        raise ValueError(f'{what} has {len(value)} entries for '
                         f'{len(channels)} channels — they must match')
    return value


def by_name(key: Any, names: Sequence[str], what: str,
            indices: Sequence[int] | None = None) -> int:
    """The one position `key` names in `names`; refused when it names
    none, or two, which a name cannot tell apart. `indices` are the
    file's columns `names` stand for, when they are not all of them."""
    found = [k for k, name in enumerate(names) if name == key]
    if not found:
        raise ValueError(f'{what} {key!r} is not a column: {list(names)}')
    if len(found) > 1:
        at = found if indices is None else [indices[k] for k in found]
        said = ' and '.join(f'column {k + 1}' for k in at)
        raise ValueError(f'{what} {key!r} names {said}; name it by its '
                         'index (from 0)')
    return found[0]


def renamed(names: Sequence[str] | None, channels: Sequence[str]) -> list[str]:
    """The channels' labels: `names` when given, one per channel."""
    if names is None:
        return list(channels)
    names = [names] if isinstance(names, str) else [str(n) for n in names]
    if len(names) != len(channels):
        raise ValueError(f'names has {len(names)} entries for '
                         f'{len(channels)} channels — they must match')
    return names


@dataclass(frozen=True)
class Settled:
    """Each channel's unit and quantity once the caller's word and the
    file's agree: `units` is the unit to declare, `stated` the caller's own
    and `quantity` the claimed dimension tag, each None where nothing said."""

    units: list[str | None]
    stated: list[str | None]
    quantity: list[str | None]


def settle(labels: Sequence[str], channels: Sequence[str], indices: Sequence[int],
           units: Any, quantities: Any,
           file_units: Sequence[str | None]) -> Settled:
    """The units and quantities stated by the caller, checked against the
    file's own. Refused: a quantity no channel measures, a stated unit
    that cannot be declared, and a stated unit that contradicts one the
    file gives, since neither claim is preferred."""
    from ..core.unit_choices import stored_dimension

    stated = per_channel(units, channels, indices, 'units')
    claimed = per_channel(quantities, channels, indices, 'quantities')
    quantity: list[str | None] = []
    for k, claim in enumerate(claimed):
        if claim is None:
            quantity.append(None)
            continue
        tag = stored_dimension(str(claim))
        if tag not in CHANNEL_QUANTITIES:
            raise ValueError(f'quantities: {labels[k]} is stated as {claim!r}, '
                             'which is not a quantity a channel measures')
        quantity.append(tag)
    for k, unit in enumerate(stated):
        if unit:
            reason = unit_problem(str(unit), quantity[k])
            if reason is not None:
                raise ValueError(f'units: {labels[k]} is stated in {unit!r}, '
                                 f'which {reason}')
    for k, (said, header) in enumerate(zip(stated, file_units, strict=True)):
        # a header that states a unit the reader can use, and a stated
        # unit that says otherwise, are two claims about one column;
        # neither is preferred
        if (said and header and unit_problem(str(header)) is None
                and not same_unit(str(said), str(header))):
            raise ValueError(f'units: {labels[k]} is stated in {said!r} and '
                             f'headed in {header!r}; leave it out of units to '
                             'take the header, or correct the header')
    return Settled([said or header for said, header in
                    zip(stated, file_units, strict=True)], stated, quantity)


def same_unit(a: str, b: str) -> bool:
    """Whether two unit strings are one unit: the same quantity and the
    same factor to SI ('m/s**2' and 'm/s^2'; not 'g' and 'm/s**2')."""
    from ..units import dimension_of, si_factor

    if a.strip() == b.strip():
        return True
    dimension = dimension_of(a)
    if dimension is None or dimension != dimension_of(b):
        return False
    return bool(np.isclose(si_factor(a, dimension), si_factor(b, dimension),
                           rtol=1e-12, atol=0.0))


def declare(history: Any, labels: Sequence[str], settled: Settled,
            name: str, gaps: Sequence[tuple[int, int]] | None = None) -> list[str]:
    """Declare each channel's unit on `history`, and say what a person
    should know: the units that could not be declared, the missing samples
    and the dead channels. `gaps`, each (first, stop), are samples missing of
    every channel that the reader has spoken of. Refused when a file's unit
    contradicts the quantity the caller claimed."""
    notes = []
    for k, unit, reason in declare_stated_units(history, settled.units,
                                                settled.quantity):
        # a stated unit passed the same check in `settle`, so what fails
        # here came from the header: a claimed quantity it contradicts is
        # two claims at odds, and a unit that is merely unreadable is noted
        if settled.stated[k] or settled.quantity[k] is not None:
            raise ValueError(f'{name}: {labels[k]} is headed in {unit!r}, '
                             f'which {reason}')
        notes.append(f'{labels[k]}: the unit {unit!r} in the header {reason}; '
                     'left undeclared, holding the file\'s numbers')
    return notes + health_notes(history, labels, gaps)


def health_notes(history: Any, labels: Sequence[str],
                 gaps: Sequence[tuple[int, int]] | None = None) -> list[str]:
    """What to say of the samples a file holds: each channel's missing and
    infinite samples, how many and where the first is, and a dead channel.
    The two are told apart, since a missing sample was never written and an
    infinite one was. Channels that miss as many from the same sample on are
    named together, and those of `gaps` are not counted again."""
    from ..core.channel_health import channel_health
    from ..units import from_si

    notes: list[str] = []
    spoken = np.zeros(len(history.abscissa), dtype=bool)
    for first, stop in gaps or ():
        spoken[first:stop] = True
    alike: dict[tuple[int, int], list[str]] = {}
    for finding in channel_health(history):
        label, unit = labels[finding.record], history.ordinate_unit[finding.record]
        if finding.dead and unit:
            # the dead value as the file wrote it, not in SI
            finding = replace(finding, constant=float(
                from_si(finding.constant, unit)))
        row = np.asarray(history.ordinate[finding.record])
        absent = np.flatnonzero(np.isnan(row) & ~spoken)
        endless = np.flatnonzero(np.isinf(row))
        held = finding.samples - int(spoken.sum())
        finding = replace(finding, missing=len(absent),
                          samples=held if len(absent) == held else finding.samples,
                          first_missing=int(absent[0]) if len(absent) else None)
        if len(endless):
            first = int(endless[0])
            notes.append(f'{label} has {len(endless)} infinite sample'
                         f'{"s" * (len(endless) != 1)} of {finding.samples} (the first at '
                         f'sample {first + 1}, {float(history.abscissa[first]):g} s), kept as '
                         'infinite')
        if finding.missing and not finding.dead and not finding.empty:
            alike.setdefault((finding.missing, finding.first_missing), []).append(label)
            if len(alike[finding.missing, finding.first_missing]) > 1:
                continue
        if finding.missing or finding.dead:
            notes.append(finding.describe(label, history.abscissa, unit))
    for together in alike.values():
        if len(together) > 1:
            k = next(k for k, note in enumerate(notes) if note.startswith(f'{together[0]} has '))
            everyone = ', '.join(together[:-1]) + f' and {together[-1]}'
            notes[k] = f'{everyone} each have {notes[k][len(together[0]) + 5:]}'
    return notes


def kept_clock(time: np.ndarray, what: str) -> str:
    """The note for a time vector kept as it stands, uneven: its usual
    step, and where its widest is."""
    steps = np.diff(time)
    usual, at = float(np.median(steps)), int(np.argmax(steps))
    return (f'{what} is not even and was kept as given, with nothing resampled: '
            f'its usual step is {usual:.6g} s and its widest is '
            f'{float(steps[at]):.6g} s, after sample {at + 1} at '
            f'{float(time[at]):.9g} s')


def gapped(time: np.ndarray) -> bool:
    """Whether a step of a time vector is half again its usual one or more:
    a sample looks to be missing there, and a reader asked to keep gaps does
    not explain it as rounding."""
    steps = np.diff(time)
    return bool(steps.max() >= 1.5 * np.median(steps))


def rising(time: np.ndarray, what: str) -> None:
    """Refuses a time vector with a value missing or that stops rising,
    naming the sample."""
    bad = np.flatnonzero(~np.isfinite(time))
    if bad.size:
        raise ValueError(f'{what} has no value at sample {int(bad[0]) + 1}')
    back = np.flatnonzero(np.diff(time) <= 0)
    if back.size:
        k = int(back[0]) + 1
        raise ValueError(f'{what} is out of order: sample {k + 1} is at '
                         f'{float(time[k]):.9g} s, after {float(time[k - 1]):.9g} s')


def agreed_rate(step: float, stated: float, what: str, slack: float = 0.0) -> None:
    """Refuses a stated rate that is not the one a time vector steps at.
    `slack` is how far, in seconds, the step itself may have been rounded."""
    if abs(step - 1.0 / stated) > max(RATE_TOLERANCE / stated, slack):
        raise ValueError(f'{what} steps at {step:g} s ({1.0 / step:.6g} per second) '
                         f'and the stated sample rate is {stated:g}; one of them '
                         'is wrong')


def plain_rate(rate: float, span: float, reach: float) -> float | None:
    """The whole number of samples per second that times stored to within
    `reach` seconds plainly mean over a record `span` seconds long: 2048 for
    2047.99999992807. None where the rate is whole already, or the nearest
    whole one is further off than the rounding explains."""
    whole = round(rate)
    off = abs(rate - whole) / rate if whole > 0 else 1.0
    return float(whole) if 0.0 < off <= 1e-6 and off * span <= reach else None


def clock(time: np.ndarray, what: str, *, stated_rate: float | None = None,
          reach: np.ndarray | float = 0.0) -> tuple[np.ndarray, list[str]]:
    """(abscissa, notes) for a time vector in seconds.

    `reach` is how far the file's storage may have moved each time: the
    spacing of single precision, or half a unit of the last digit printed.
    Times within it of an even step are read as that step, and a note says
    so; times beyond it are kept as given (`kept_clock`).
    """
    from .delimited import _line_within

    time = np.asarray(time, dtype=np.float64).ravel()
    if time.size < 2:
        raise ValueError(f'{what} holds {time.size} value'
                         f'{"s" * (time.size != 1)}; a time history needs two')
    rising(time, what)
    steps = np.diff(time)
    slack = 2.0 * float(np.max(reach))
    if stated_rate is not None:
        agreed_rate(float(np.median(steps)), stated_rate, what, slack)
    if np.allclose(steps, steps[0], rtol=1e-6, atol=0.0):
        span = float(time[-1] - time[0])
        whole = plain_rate((time.size - 1) / span, span, slack) if stated_rate is None else None
        step = span / (time.size - 1)
        start = start_of(float(time[0]), step, float(time[0]))
        if whole is None:
            return (time if start == time[0] else time - time[0]), []
        return start + np.arange(time.size) / whole, [
            Routine(f'{what} was rounded when it was stored, and its times mean {whole:g} samples '
                    'per second')]
    if slack > 0 and not gapped(time):
        # the least-squares step, not first to last: those two are rounded
        # like the rest
        reach = np.broadcast_to(reach, time.shape)
        index = np.arange(time.size, dtype=np.float64)
        middle = index - index.mean()
        step = float(middle @ (time - time.mean()) / (middle @ middle))
        start = float(time.mean() - step * index.mean())
        if ((np.abs(time - (start + step * index)) <= reach).all()
                or _line_within(time, reach)):
            if stated_rate is not None:
                step = 1.0 / stated_rate
                start = float(time.mean() - step * index.mean())
            start = start_of(start, step, float(time[0]))
            said = (f'{what} was rounded when it was stored; its times are within '
                    f'that rounding of an even step and were read as {1.0 / step:.6g} '
                    'samples per second')
            return start + step * index, [Routine(said)]
    return time, [kept_clock(time, what)]


#: how far from zero a record's first time may be and still be zero, in sample periods, this
#: project's own choices: by the arithmetic alone, and where the file itself writes that time as 0
#: and the even step fitted to its rounded times begins beside it
ZERO_START, ZERO_WRITTEN = 1e-6, 1e-3


def start_of(start: float, step: float, written: float) -> float:
    """The first time of an even clock, zero where all it is off zero is rounding: within
    `ZERO_START` of a sample period of it, or within `ZERO_WRITTEN` where the file has the time as
    0 (`written`). Any other start is a real one and is kept."""
    return 0.0 if abs(start) <= (ZERO_WRITTEN if written == 0.0 else ZERO_START) * step else start


def positive_rate(rate: Any, what: str = 'sample_rate') -> float:
    """A stated rate as a number, refused unless positive and finite."""
    try:
        value = float(rate)
    except (TypeError, ValueError):
        value = float('nan')
    if not (np.isfinite(value) and value > 0):
        raise ValueError(f'{what} must be a positive number, not {rate!r}')
    return value


def history_of(abscissa: np.ndarray, values: np.ndarray, *, channels: Sequence[str],
               name: str, names: Sequence[str] | None = None, units: Any = None,
               quantities: Any = None, file_units: Sequence[str | None] | None = None,
               comments: Sequence[str], scaled: Sequence[int] = ()
               ) -> tuple[Any, list[str], Settled, list[str]]:
    """(history, labels, units settled, notes): the channels' samples as a
    `TimeHistory`, one record a channel, with its units declared. `scaled` are the channels
    whose values are the file's times a scale given."""
    from ..core.data import TimeHistory
    from ..core.validate import dof_or_name

    labels = renamed(names, channels)
    settled = settle(labels, channels, range(len(channels)), units, quantities,
                     file_units or [None] * len(channels))
    dofs = [dof_or_name(label) for label in labels]
    history = TimeHistory(abscissa, values, response_dof=dofs,
                          dimension_hint=settled.quantity, comment=list(comments))
    notes = [f'{label!r} is neither a node and a direction nor a name a DOF can '
             'hold; its DOF is left empty'
             for label, dof in zip(labels, dofs, strict=True) if label and not dof]
    notes += declare(history, labels, settled, name)
    bare = [label for label, unit, tag in zip(labels, settled.units, settled.quantity,
                                              strict=True) if not unit and not tag]
    if bare:
        times = [labels[k] for k in scaled if labels[k] in bare]
        holding = ("the file's numbers" if not times else
                   "the file's numbers times the scale given" if len(times) == len(bare) else
                   f"the file's numbers, those of {', '.join(times[:8])} times the scale given")
        notes.append(f'no unit is stated for {", ".join(bare[:8])}'
                     f'{", …" if len(bare) > 8 else ""}; left undeclared, holding {holding}')
    return history, labels, settled, notes


def table_of(dofs: Sequence[str], units: Sequence[str | None],
             quantities: Sequence[str | None], comments: Sequence[str]) -> Any:
    """The `ChannelTable` of the channels read: node, direction, unit and
    quantity, with the file's own name for each in its comment."""
    from ..core.channel_table import CHANNEL_TYPES, ChannelTable
    from ..core.data import parse_dof
    from ..units import dimension_of

    parsed = [parse_dof(dof) if dof else (None, '') for dof in dofs]
    kinds = [tag or (dimension_of(unit) if unit else None)
             for unit, tag in zip(units, quantities, strict=True)]
    return ChannelTable({
        'channel': np.arange(1, len(dofs) + 1),
        'node': ['' if node is None else str(node) for node, _ in parsed],
        'direction': [direction for _, direction in parsed],
        'unit': [unit or '' for unit in units],
        'channel_type': [kind if kind in CHANNEL_TYPES else '' for kind in kinds],
        'comment': list(comments),
    })


def say(name: str, notes: Sequence[str]) -> None:
    """Give a file's notes as `ImportNote` warnings."""
    for note in notes:
        warnings.warn(noted(name, note), stacklevel=3)
