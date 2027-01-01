"""What a screen found, kept with the record it was found in.

`core.screening` gives a mask, findings and repairs apart from the samples.
Specifying a test from the record needs them again days later, from a file,
so they are written into the comment of the time history's first channel:
its own comment, then a line that starts with `MARKER` and holds one JSON
object. Every project file holds comments, so none changes its layout.

**Whether they still belong.** A record filtered or truncated from a
screened one takes its comments along, and a mask of other samples would
be wrong for it. The JSON holds the record's length, rate and start and the
rms and peak of each channel, and `screen_of` answers None where any of
them is not the record's own: such a record has not been screened.

**What a finding says now.** Each finding is held as `SpecifyFinding.as_dict`
gives it with `action`, the one chosen, '' until one is. Until then its
default stands. A default that takes nothing more (a mask, a channel left
out, a band marked) is in force from the start; one that changes the samples
or the averaging (`TO_APPLY`) is not until it is applied, and a finding only
a person can settle waits for one (`waiting`). A high kurtosis that masking
a spike brought under its limit has `settled`, the kurtosis read without the
masked samples and the limit; one it did not has `still`, why. One that the
checks did not find again once the record's gaps were filled is `cleared`:
it is kept for its number, and nothing reads it (`in_force`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from .averaging import Averaging
from .canonical import digest
from .ranges import digits, lasting, low_to_high
from .screening import Repair
from .specify_findings import (
    ACTIONS,
    OF_THE_DATA,
    FindingName,
    SpecifyFinding,
    as_one,
    plain,
    severity_of,
    ways_out,
)
from .stored_rows import rows_of
from .time_mask import TimeMask, runs_of

if TYPE_CHECKING:                                    # pragma: no cover
    from .data import TimeHistory

#: what the line of a comment that holds a screen starts with
MARKER = 'hertzforge screen 1: '

#: the defaults that do nothing until they are applied
TO_APPLY = frozenset({'interpolate', 'remove_mean', 'detrend', 'high_pass',
                      'overlap', 'shorten_frames', 'drop_channel', 'align',
                      'drop_cross_terms', 'split', 'maximax'})

#: figures kept of a number measured, so that the same screen run on another
#: machine writes the same text. This project's own.
FIGURES = 6

#: the share of a record that can be masked before what is read from the rest is said to be of the
#: lesser part of it. This project's own.
MOST_MASKED = 0.5

#: how many samples of each channel are looked at at a time
BLOCK = 1 << 18


def rounded(value: Any) -> Any:
    """`value` as JSON holds it, its numbers to `FIGURES` figures."""
    if isinstance(value, Mapping):
        return {str(k): rounded(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [rounded(v) for v in value]
    value = plain(value)
    return float(f'{value:.{FIGURES}g}') if isinstance(value, float) else value


def finding_as_held(finding: SpecifyFinding, **more: Any) -> dict[str, Any]:
    """A finding as a screen holds it, with no action chosen."""
    held = finding.as_dict()
    for key in ('measured', 'limit', 'details'):
        held[key] = rounded(held[key])
    return {**held, 'action': '', **more}


def finding_of(held: Mapping[str, Any]) -> SpecifyFinding:
    """The `SpecifyFinding` of an entry of a screen's findings."""
    return SpecifyFinding.from_dict({
        key: value for key, value in held.items()
        if key in SpecifyFinding.__dataclass_fields__})


def carrying(screen: dict[str, Any], earlier: Sequence[Mapping[str, Any]], channels: int
             ) -> list[str]:
    """Add to a screen the findings of an earlier one that it does not have,
    with no action chosen, and give what they are."""
    held = {named(finding_of(each), '') for each in screen['findings']}
    lost = [each for each in earlier if named(finding_of(each), '') not in held]
    for each in lost:
        channel = each['channel']
        screen['findings'].append({
            **each, 'action': '', 'carried': True,
            'channel': channel if channel is None or channel < channels else None})
    return [finding_of(each).title for each in lost]


def _print(history: TimeHistory) -> dict[str, Any]:
    """What tells the samples a screen is of from others."""
    rows = rows_of(history)
    channels, count = rows.shape
    rms, peak = np.zeros(channels), np.zeros(channels)
    for channel, _first, values in rows.blocks():
        good = np.where(np.isfinite(values), values, 0.0)
        rms[channel] += np.sum(good ** 2)
        peak[channel] = np.max(np.abs(good), initial=peak[channel])
    times = history.abscissa
    return {'samples': count, 'channels': channels,
            'seconds': rounded(float(times[-1]) - float(times[0])),
            'rms': rounded(np.sqrt(rms / max(count, 1))), 'peak': rounded(peak)}


def _is_of(held: Mapping[str, Any], history: TimeHistory) -> bool:
    now = _print(history)
    return (held['samples'] == now['samples']
            and held['channels'] == now['channels']
            and all(np.allclose(held[key], now[key], rtol=1e-4, atol=0.0)
                    for key in ('seconds', 'rms', 'peak')))


def own_comments(history: TimeHistory) -> list[str]:
    """Each channel's comment without a screen."""
    return ['\n'.join(line for line in str(text or '').split('\n')
                      if not line.startswith(MARKER))
            for text in history.comment]


def _copy(history: TimeHistory, comments: Sequence[str]) -> TimeHistory:
    from .data import TimeHistory
    from .filters import carrying_marks

    out = carrying_marks(history, TimeHistory(
        history.abscissa, history.stored,
        **{**history.record_fields(), 'comment': list(comments)}))
    out.source = history.source
    return out


def without_screen(history: TimeHistory) -> TimeHistory:
    """The record with its own comments alone, its marks and its source
    kept: what a spectrum is computed from, so that no comment of its
    carries the mask."""
    return _copy(history, own_comments(history))


def with_screen(history: TimeHistory, screen: Mapping[str, Any]
                ) -> TimeHistory:
    """The record with `screen` kept in it, in place of any it held."""
    comments = own_comments(history)
    line = MARKER + json.dumps({**plain(screen), 'of': _print(history)},
                               sort_keys=True, separators=(',', ':'))
    comments[0] = f'{comments[0]}\n{line}'
    return _copy(history, comments)


def screen_of(history: Any) -> dict[str, Any] | None:
    """The screen a record holds; None for one never screened, and for one
    whose samples are not those that were."""
    for line in str((getattr(history, 'comment', None) or [''])[0]
                    or '').split('\n'):
        if line.startswith(MARKER):
            try:
                held = json.loads(line[len(MARKER):])
                return held if _is_of(held['of'], history) else None
            except (ValueError, KeyError, TypeError):
                return None
    return None


# ---- what it says -------------------------------------------------------


def mask_of(screen: Mapping[str, Any]) -> TimeMask | None:
    """Its mask; None for a record whose times could not be read."""
    return (None if screen.get('mask') is None
            else TimeMask.from_dict(screen['mask']))


def repairs_of(screen: Mapping[str, Any]) -> tuple[Repair, ...]:
    """Every repair made since it was screened."""
    return tuple(Repair(**{**each, 'key': tuple(each['key']),
                           'runs': tuple(map(tuple, each['runs']))})
                 for each in screen.get('repairs', ()))


def averaging_of(screen: Mapping[str, Any]) -> Averaging | None:
    """The averaging its spectra are to be made with."""
    held = screen.get('averaging')
    return None if held is None else Averaging(**held)


def bands_of(screen: Mapping[str, Any]) -> dict[int, list[Any]]:
    """{channel: bands not valid}, in Hz."""
    return {int(k): v for k, v in screen.get('bands', {}).items()}


def in_force(screen: Mapping[str, Any]) -> list[tuple[int, Mapping[str, Any]]]:
    """Its findings with their numbers, from 1, without those that no longer hold: the ones a
    check made again on the record as repaired did not find (`cleared`). They keep their
    numbers, which the steps that acted on the others name."""
    return [(number, held) for number, held in enumerate(screen['findings'], 1)
            if not held.get('cleared')]


def stands(held: Mapping[str, Any]) -> str:
    """The action that stands for a finding: the one chosen, or its
    default."""
    return held['action'] or held['default_action']


@dataclass(frozen=True)
class Samples:
    """A time history as a step reads it once Screen Data has been over it
    (`samples_of`).

    `history` holds the channels asked for, in the order asked, with every
    masked sample not a number (NaN) and no screen in its comments. `masked`
    holds, for each, its masked stretches as (from, to) in seconds on the
    record's clock. `out` says why a channel, by its number in `history`, was
    left out, and `whole` why the record was, '' where it is used; their
    samples are handed over all the same, and a step that takes one refuses
    it or goes on without it (`used`).
    """

    history: TimeHistory
    masked: tuple[tuple[tuple[float, float], ...], ...]
    out: Mapping[int, str]
    whole: str = ''

    @property
    def seconds(self) -> tuple[float, ...]:
        """How long each channel is masked, in seconds."""
        return tuple(sum(b - a for a, b in each) for each in self.masked)

    @property
    def used(self) -> list[int]:
        """The channels not left out; none for a record left out."""
        return [] if self.whole else [
            k for k in range(len(self.masked)) if k not in self.out]

    def said(self, name: str, channels: Sequence[int] | None = None) -> str:
        """What of record `name` is masked, over `channels`, in words that
        go before what the step did with it; '' for nothing."""
        picked = range(len(self.masked)) if channels is None else channels
        spans = sorted({span for k in picked for span in self.masked[k]})
        if not spans:
            return ''
        most = max(self.seconds[k] for k in picked)
        # to the nanosecond: a start at zero is not what rounding leaves of it
        near = ', '.join(f'{low_to_high(digits(round(a, 9)), digits(round(b, 9)))} s'
                         for a, b in spans[:3])
        more = f' and {len(spans) - 3} more' if len(spans) > 3 else ''
        return (f'Screen Data masked {near}{more} of {name}, {lasting(most)} in all'
                + (' of the channel masked most' if len({
                    self.seconds[k] for k in picked}) > 1 else ''))


def samples_of(history: TimeHistory, channels: Sequence[int] | None = None) -> Samples:
    """The one way a step reads a time history's samples after Screen Data.

    What the record's screen masked is not a number in what comes back, so
    nothing can read it as data unnoticed, and what was left out is named. A
    record never screened, and one whose samples are not those that were
    (`screen_of`), comes back as it is.

    Parameters
    ----------
    history : TimeHistory
        The record.
    channels : sequence of int, optional
        The channels to hand over; all of them when left out.
    """
    from .data import TimeHistory
    from .filters import carrying_marks

    picked = list(range(history.num_records)) if channels is None else [
        int(k) for k in channels]
    screen = screen_of(history)
    whole = '' if screen is None else left_out(screen)
    gone = {} if screen is None else channels_out(screen)
    mask = None if screen is None else mask_of(screen)
    spans: list[tuple[tuple[float, float], ...]] = [() for _ in picked]
    every = picked == list(range(history.num_records))
    values = np.asarray(history.ordinate)
    if mask is not None and np.any(mask.codes):
        values = values[picked].astype(complex if np.iscomplexobj(values) else float)
        clock = np.asarray(history.abscissa)
        for row, channel in enumerate(picked):
            codes = mask.codes[0 if mask.channels == 1 else channel]
            values[row, codes != 0] = np.nan
            spans[row] = tuple(
                (float(clock[a]), float(clock[a]) + (b - a) / mask.sample_rate)
                for a, b in runs_of(codes != 0))
    elif screen is None and every:
        return Samples(history, tuple(spans), {})
    elif not every:
        values = values[picked[0]:picked[0] + 1] if len(picked) == 1 else values[picked]
    fields = history.record_fields()
    comments = own_comments(history)
    out = carrying_marks(history, TimeHistory(history.abscissa, values, **{
        key: None if held is None else [
            (comments if key == 'comment' else held)[k] for k in picked]
        for key, held in fields.items()}))
    out.source = history.source
    return Samples(out, tuple(spans), {
        row: gone[k] for row, k in enumerate(picked) if k in gone}, whole)


def mostly_masked(name: str, mask: TimeMask | None, channels: Sequence[int], read: str, *,
                  together: bool = False, within: tuple[int, int] | None = None,
                  part: str = '', channel_name: str = '') -> SpecifyFinding | None:
    """What to say of a statistic (`read`, "The kurtosis") read from what a mask leaves of a
    record, where more than `MOST_MASKED` of any of these channels is masked: a record gated to
    nothing between its bursts is then not taken for a steady one unremarked. None where less is.
    `together` is for a statistic that reads every channel at the same times. Where only a `part`
    of the record is read ("the window", "the sweep"), `within` holds its first sample and the one
    after its last, and the share is of that part.
    """
    if within is not None and mask is not None:
        first, last = max(within[0], 0), min(within[1], mask.samples)
        mask = TimeMask(mask.codes[:, first:last], mask.sample_rate) if last > first else None
    if mask is None or not channels or not np.any(mask.codes):
        return None
    share = 1.0 - min(mask.take(each).share_valid()
                      for each in ([channels] if together else [[k] for k in channels]))
    if not share > MOST_MASKED:
        return None
    kept = lasting(mask.samples * (1.0 - share) / mask.sample_rate)
    left = f'the {digits(100.0 * (1.0 - share))} % left, {kept} in all'
    if part:
        effect = (f'{read} is of {left}, and what the event did over the rest of {part} is not '
                  'known. ' if share < 1.0 else f'Nothing in {part} is data. ') + \
            'Read it from another record of the event, or keep the masked stretch if it is data.'
    else:
        effect = (f'{read} is of {left}, and stands for the event only while it is like that. A '
                  'record quiet between bursts is not a steady one: make each burst an event of '
                  'its own, or state the time spent in the bursts as the time in service.')
    return SpecifyFinding.of(
        'mostly_masked', record_name=name, channel_name=channel_name, measured=100.0 * share,
        unit='%', measure=f'of {part} masked' if part else 'of it masked',
        limit=100.0 * MOST_MASKED, facts={'share_masked': share}, effect=effect)


def left_out(screen: Mapping[str, Any]) -> str:
    """Why the record as a whole is not used, '' where it is."""
    for _number, held in in_force(screen):
        if stands(held) == 'reject_record':
            return finding_of(held).title
    return '' if screen.get('mask') is not None else 'Record not screened'


def channels_out(screen: Mapping[str, Any]) -> dict[int, str]:
    """{channel: why} of the channels not used."""
    out = {int(k): 'Left out for the frames it costs'
           for k in screen.get('dropped', ())}
    for _number, held in in_force(screen):
        if stands(held) == 'reject_channel':
            for channel in finding_of(held).channels or ():
                out.setdefault(int(channel), finding_of(held).title)
    return out


def waiting(screen: Mapping[str, Any]
            ) -> list[tuple[int, SpecifyFinding, str]]:
    """The findings nothing has settled: each one's number, counting from
    1, the finding, and all that can be done about it beside using it as it
    is. Those of a channel or a record that is left out are not among them, but for the one that leaves it
    out where only a person can settle it. One `carried` from an earlier
    screen of the record, which this one did not find, waits whatever its
    default: nothing here did that."""
    whole, gone, out = left_out(screen), channels_out(screen), []
    for number, held in in_force(screen):
        finding = finding_of(held)
        if held['action']:
            continue
        carried = bool(held.get('carried'))
        rejects = held['default_action'] in ('reject_channel',
                                             'reject_record')
        of = finding.channels
        if (whole or (of is not None and all(each in gone for each in of))) and not (
                rejects and finding.person_only):
            continue
        if not (carried or finding.person_only or held['default_action'] in TO_APPLY):
            continue
        # a record can be left out whatever was found in it
        out.append((number, finding, as_one(list(dict.fromkeys(
            (*ways_out(finding), ACTIONS['reject_record']))))))
    return out


def in_default(screen: Mapping[str, Any]) -> list[tuple[int, SpecifyFinding, str]]:
    """The findings of the data whose default is in force and that nobody chose an action for, as
    `waiting` gives those that wait: samples masked, a channel left out, a band marked. Nothing has
    to be done about one, and what the default took out is still to be said. One of a channel that
    another finding leaves out is not among them."""
    whole, gone, out = left_out(screen), channels_out(screen), []
    waits = {number for number, *_rest in waiting(screen)}
    # the step that took a skew out says of its channel that no drift could be told
    aligned = {each['channel'] for each in screen['findings']
               if (each['kind'], each['action']) == ('skew', 'align')}
    for number, held in in_force(screen):
        finding = finding_of(held)
        if (number in waits or held['action'] or held.get('settled') or whole
                or finding.kind not in OF_THE_DATA
                or finding.kind == 'drift_not_determined' and finding.channel in aligned):
            continue
        rejects = held['default_action'] == 'reject_channel'
        if not rejects and finding.channels and all(each in gone for each in finding.channels):
            continue
        out.append((number, finding, as_one(ways_out(finding))))
    return out


def named(finding: SpecifyFinding, where: str) -> str:
    """A finding of the record `where` in words that no other finding has,
    which is how one is accepted by name. The same from a screen of the
    record and from a reduction of it."""
    # how much it matters and what a sheet says of it are not what it is: the digest has the severity
    # one of the data had when acceptances were first given by it
    here = replace(finding, record=0, record_name=where, severity=(
        'blocks' if finding.kind in OF_THE_DATA and finding.person_only
        else severity_of(finding.kind, finding.person_only)),
        details={key: value for key, value in finding.details.items() if key != 'sheet'})
    mark = digest(rounded(here.as_dict()))[:8]
    return FindingName(f'{here.describe()} ({mark})', here.key, f'{here.former} ({mark})')
