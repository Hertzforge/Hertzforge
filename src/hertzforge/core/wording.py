"""How a message counts things and how it joins its sentences: one place for each."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from numbers import Integral
from typing import Any

#: the verbs a counted noun is the subject of, plural to singular; any other takes an s
_VERBS = {'are': 'is', 'have': 'has', 'were': 'was', 'do not': 'does not'}


class Needs(ValueError):
    """What cannot be done until the caller supplies something: `params`, the names it is asked for
    by, the one to give first. The message says it by its label or in plain words, and a form goes
    to the field by the name."""

    def __init__(self, message: str, *params: str) -> None:
        super().__init__(message)
        self.params: tuple[str, ...] = params


#: what an object is called in a sentence, by its class, where its name in lower case is not it
_KINDS = {'Specification': 'a random spectrum', 'ShockSpecification': 'a shock spectrum',
          'SineSweepSpecification': 'a sine sweep', 'TransientSpecification': 'a waveform',
          'Psd': 'a spectral density', 'Srs': 'a shock response spectrum',
          'DerivationRecord': 'a derivation'}


def kind_said(obj: Any) -> str:
    """What kind of object this is, for a sentence a person reads, with its article: *a shock
    spectrum*, *a time history*, *an FRF*. A class's name is for the program."""
    from ..names import display_name

    name = type(obj).__name__
    if name in _KINDS:
        return _KINDS[name]
    words = ' '.join(word if word.isupper() else word.lower() for word in display_name(name).split())
    return f'an {words}' if words[0] in 'aeio' or words.startswith('FRF') else f'a {words}'


#: what the largest departure of the gauges from the rigid motion fitted to them is called, in every
#: answer, finding, sheet and report: the standardized residual over the gauges' mean autospectrum
#: (`core.table_coordinates.FitQuality.relative`)
RIGID_MISFIT = 'Rigid misfit at the gauges'
#: what goes with it wherever it is shown: a fit within its limit is of the gauges and no other point
NOT_WHERE_NO_GAUGE = ('A small misfit at the gauges does not show the motion is right where there '
                      'is no gauge.')


#: how the name of a finding ends that is accepted of one content and no other: a digest of it,
#: which is for the program to match and nobody reads
MARK = re.compile(r' ?(?:\([0-9a-f]{8}\)|\[[0-9a-f]{8}\])')


def unmarked(text: str) -> str:
    """A finding, or a sentence that names some, as it is read: without the digests of what each
    is accepted of."""
    return MARK.sub('', text)


def at_revision(name: str, revision: str) -> str:
    """An issued object's name and its revision, which an object named at its issue says already
    ("Shelf Life Ascent Revision B")."""
    return name if name.endswith(f' Revision {revision}') else f'{name}, revision {revision}'


def count_of(count: Any, noun: str, plural: str = '', verb: str = '') -> str:
    """A count and its noun, "1 record" or "2 records", and the `verb` of which it is the
    subject, given as the plural takes it: "1 record is", "2 records are".

    Parameters
    ----------
    count : int
    noun : str
        One of them.
    plural : str, optional
        Several of them, where that is not the noun and an s.
    verb : str, optional
    """
    said = f'{count} {noun if count == 1 else plural or noun + "s"}'
    return f'{said} {agreeing(count, verb)}' if verb else said


def counted(count: Any, noun: str, plural: str = '', verb: str = '') -> str:
    """`count_of` with the thousands of the count set apart: *10,010 samples*."""
    said = count_of(count, noun, plural, verb)
    return said.replace(str(count), f'{count:,}', 1) if isinstance(count, Integral) else said


def agreeing(count: Any, verb: str) -> str:
    """The verb a count of things is the subject of, given as the plural takes it, for one that
    does not stand next to its noun: "1 of 4 records is", "2 of 4 records are"."""
    return _VERBS.get(verb, verb + 's') if count == 1 else verb


def few_said(names: Iterable[str], most: int, between: str = ', ', of: int | None = None) -> str:
    """The first `most` names and how many more: "101Z+, 102Z+, 103Z+ and 21 more". Where only one
    is left it is named, which is no longer than counting it. `of` is how many there are where
    `names` is not all of them."""
    held = list(names)
    if max(len(held), of or 0) <= most + 1:
        return between.join(held)
    return (f'{between.join(held[:most])}{between.rstrip().rstrip(",")} and '
            f'{(len(held) if of is None else of) - most:,} more')


def joined(parts: Iterable[str]) -> str:
    """Statements as one text, a stop after each that another follows; blank ones are left out."""
    held = [each.strip() for each in parts if each and each.strip()]
    return ' '.join(each if k == len(held) - 1 or each[-1] in '.!?:;' else f'{each}.'
                    for k, each in enumerate(held))


def day_said(at: Any) -> str:
    """The day of a recorded time on the clock of this machine, '2026-12-26': the day `when_said`
    gives it, and not the one the time is stored in, which has turned by the evening west of
    Greenwich. One that is no time is given as it was recorded."""
    try:
        datetime.fromisoformat(str(at))
    except ValueError:
        return str(at)
    return when_said(at).partition(' ')[0]


def when_said(at: Any) -> str:
    """A recorded time as a person reads it, to the minute, on the clock of this machine and with
    its zone: '2026-12-24 03:24 MST (UTC-7)', or '2026-12-24 10:24 UTC' where that is the clock. The
    zone's letters are not one zone's alone, so what it stands from UTC is said beside them. One
    that is no time is given as it was recorded."""
    try:
        held = datetime.fromisoformat(str(at))
    except ValueError:
        return str(at)
    if held.tzinfo is None:
        return f'{held:%Y-%m-%d %H:%M}'
    held = held.astimezone()
    minutes = round((held.utcoffset() or timedelta()).total_seconds() / 60.0)
    zone = 'UTC'
    if minutes:
        hours, rest = divmod(abs(minutes), 60)
        zone += f'{"-" if minutes < 0 else "+"}{hours}' + (f':{rest:02d}' if rest else '')
        name = held.tzname() or ''
        # some systems name a zone in several words, or by its number
        zone = f'{name} ({zone})' if name.isalpha() and name.isascii() and len(name) < 6 else zone
    return f'{held:%Y-%m-%d %H:%M} {zone}'
