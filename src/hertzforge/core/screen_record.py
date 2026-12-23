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
a person can settle waits for one (`waiting`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import numpy as np

from .averaging import Averaging
from .canonical import digest
from .screening import Repair
from .specify_findings import ACTIONS, SpecifyFinding, plain, severity_of
from .time_mask import TimeMask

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


def _print(history: TimeHistory) -> dict[str, Any]:
    """What tells the samples a screen is of from others."""
    values = np.real(np.asarray(history.ordinate))
    good = np.where(np.isfinite(values), values, 0.0)
    times = np.asarray(history.abscissa, dtype=float)
    return {'samples': int(values.shape[1]), 'channels': int(values.shape[0]),
            'seconds': rounded(float(times[-1] - times[0])),
            'rms': rounded(np.sqrt(np.mean(good ** 2, axis=1))),
            'peak': rounded(np.max(np.abs(good), axis=1, initial=0.0))}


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
        history.abscissa, history.ordinate,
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


def stands(held: Mapping[str, Any]) -> str:
    """The action that stands for a finding: the one chosen, or its
    default."""
    return held['action'] or held['default_action']


def left_out(screen: Mapping[str, Any]) -> str:
    """Why the record as a whole is not used, '' where it is."""
    for held in screen['findings']:
        if stands(held) == 'reject_record':
            return finding_of(held).title
    return '' if screen.get('mask') is not None else 'Record not screened'


def channels_out(screen: Mapping[str, Any]) -> dict[int, str]:
    """{channel: why} of the channels not used."""
    out = {int(k): 'Left out for the frames it costs'
           for k in screen.get('dropped', ())}
    for held in screen['findings']:
        if held['channel'] is not None and stands(held) == 'reject_channel':
            out.setdefault(int(held['channel']), finding_of(held).title)
    return out


def waiting(screen: Mapping[str, Any]
            ) -> list[tuple[int, SpecifyFinding, str]]:
    """The findings nothing has settled: each one's number, counting from
    1, the finding, and what is proposed. Those of a channel or a record
    that is left out are not among them, but for the one that leaves it
    out where only a person can settle it."""
    whole, gone, out = left_out(screen), channels_out(screen), []
    for number, held in enumerate(screen['findings'], 1):
        finding = finding_of(held)
        if held['action']:
            continue
        rejects = held['default_action'] in ('reject_channel',
                                             'reject_record')
        if (whole or finding.channel in gone) and not (
                rejects and finding.person_only):
            continue
        if not (finding.person_only or held['default_action'] in TO_APPLY):
            continue
        said = ACTIONS[held['default_action']]
        if finding.actions:
            said += ' Or: ' + ' '.join(ACTIONS[a] for a in finding.actions)
        out.append((number, finding, said))
    return out


def named(finding: SpecifyFinding, where: str) -> str:
    """A finding of the record `where` in words that no other finding has,
    which is how one is accepted by name. The same from a screen of the
    record and from a reduction of it."""
    here = replace(finding, record=0, record_name=where,
                   severity=severity_of(finding.kind, finding.person_only))
    return f'{here.describe()} ({digest(rounded(here.as_dict()))[:8]})'
