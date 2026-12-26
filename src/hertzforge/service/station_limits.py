"""The limits of a station with several shakers, as Check Feasibility and Preview Lab Test take
them: typed for each shaker with their units, and read against the drives an FRF predicts. A limit
that cannot be held to anything is said, with why."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.drive_prediction import DURATION, DrivePrediction
from hertzforge.core.environment import Environment
from hertzforge.core.ranges import lasting
from hertzforge.core.shaker import ShakerRating
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.stroke import amount
from hertzforge.core.wording import few_said
from hertzforge.units import SI, dimension_of

from . import display_units
from .descriptors import Param
from .protocol import bad_request, refusing
from .typed_units import quantity

#: how the limits of the shakers are typed
FORM = '"24X+: drive 50 N, stroke 25 mm, velocity 1.5 m/s, force 500 N, moving mass 20 kg"'
SHAKERS = Param('shakers', 'Limits by shaker (blank: the same for all)', 'string',
                default='', multiline=True, reads=(
                    f'one shaker to a line, each number with its unit: {FORM}; "table 101X+" names '
                    'the channel its table is read at'))
DRIVE_LIMIT = Param('drive_limit', 'Peak drive limit, 0 for none', 'number', default=0.0, min=0.0,
                    step=1.0, reads=(
                        'a bare number is in V for a drive that is a voltage; a force is typed '
                        'with its unit where the project does not display newtons, "50 lbf"'))
#: how long the test runs, its own where that is known
RUNS = Param('duration', 'Duration, 0 for the test\'s own time', 'number', default=0.0, unit='s',
             min=0.0, step=10.0)
#: each limit a line may hold, with the unit it is read in; a drive's is its own
_READ = {'force': 'N', 'stroke': 'm', 'velocity': 'm/s', 'moving mass': 'kg', 'body mass': 'kg'}
_DRIVES = ('voltage', 'force', 'acceleration', 'current')
#: how many times the drives of the least method another's have to be before it is said. This
#: project's own
MANY_TIMES = 10.0


@dataclass
class Limits:
    """What each shaker can do, by its drive: the peak `drive` in SI, its `rating` and the channel
    its `table` is read at; `default_drive` and `default` hold for every shaker not named."""

    default_drive: float | None = None
    default: ShakerRating = field(default_factory=ShakerRating)
    drive: dict[str, float] = field(default_factory=dict)
    rating: dict[str, dict[str, float]] = field(default_factory=dict)
    table: dict[str, str] = field(default_factory=dict)

    @property
    def named(self) -> list[str]:
        """Every shaker a line named, in the order they were first named."""
        return list(dict.fromkeys([*self.drive, *self.rating, *self.table]))

    def drive_at(self, label: str) -> float | None:
        """The peak drive of one shaker, in SI: its own, else the common one."""
        return self.drive.get(label, self.default_drive)

    def rating_at(self, label: str) -> ShakerRating:
        """The rating of one shaker: what its line gives, and the common one for the rest."""
        return replace(self.default, **self.rating.get(label, {}))


def _fact(text: str, drive: str, kind: str | None) -> tuple[str, Any]:
    """One entry of a shaker's line: what it limits, and its value in SI."""
    found = re.match(r'(table|drive|force|stroke|velocity|moving mass|body mass)\s+(.+)$',
                     text.strip(), re.IGNORECASE)
    if found is None:
        raise bad_request(f'Limits by shaker, {drive}: {text.strip()!r} is not a limit. They are '
                          f'typed as {FORM}')
    what, value = found.group(1).lower(), found.group(2).strip()
    if what == 'table':
        return what, value
    said = f'Limits by shaker, the {what} of {drive}'
    if re.fullmatch(r'[-+.\deE]+', value):
        raise bad_request(f'{said}: type the unit after {value}')
    if what == 'drive':
        dimension = dimension_of(re.sub(r'^[-+.\d]+(?:[eE][-+]?\d+)?\s*', '', value))
        if dimension not in _DRIVES or kind is not None and dimension != kind:
            wanted = SI.label_text(kind) if kind else 'V or N'
            raise bad_request(f'{said}: {value!r} is not in a unit of the drive; give {wanted}')
        number = quantity(value, SI.label_text(dimension), said)
    else:
        number = quantity(value, _READ[what], said)
    if not number > 0.0:
        raise bad_request(f'{said} has to be above zero, not {value}')
    return what.replace(' ', '_'), number


def read_limits(text: str, default_drive: float | None, default: ShakerRating,
                kind: str | None = None) -> Limits:
    """The limits typed: `text` holds one shaker to a line (`FORM`), and `kind` is the quantity of
    the drives where an FRF says it."""
    out = Limits(default_drive or None, default)
    for line in filter(None, (each.strip() for each in re.split(r'[\n;]', text))):
        drive, colon, rest = line.partition(':')
        drive = drive.strip()
        if not colon or not drive or not rest.strip():
            raise bad_request(f'Limits by shaker is typed as {FORM}; {line!r} is not that')
        if drive in out.named:
            raise bad_request(f'Limits by shaker names {drive} twice')
        for entry in rest.split(','):
            what, value = _fact(entry, drive, kind)
            if what == 'drive':
                out.drive[drive] = value
            elif what == 'table':
                out.table[drive] = value
            else:
                out.rating.setdefault(drive, {})[what] = value
    for drive in out.rating:
        refusing(lambda name=drive: out.rating_at(name))
    return out


def known(limits: Limits, drives: Sequence[str]) -> None:
    """Refuse a line for what is no drive of the FRF."""
    lost = [drive for drive in limits.named if drive not in drives]
    if lost:
        raise bad_request(f'Limits by shaker names {", ".join(lost)}, which is not a drive of the '
                          f'FRF; its drives are {", ".join(drives)}')


def rated(predicted: DrivePrediction, limits: Limits, duration: float
          ) -> tuple[DrivePrediction, list[tuple[str, str, dict[str, list[str]]]]]:
    """The prediction held to every limit that can be, and, for each reason another cannot be,
    what is not checked, a sentence, and the names it says (`core.specify_check.cannot`): a table no acceleration is given for loses that shaker's travel, velocity and
    force, and never its drive limit or another shaker's."""
    known(limits, predicted.drives)
    shakers, tables, unread, no_mass = {}, {}, [], []
    for k, label in enumerate(predicted.drives):
        rating = limits.rating_at(label)
        asked = [what for what in ('force', 'stroke', 'velocity') if getattr(rating, what) is not None]
        if rating.force is not None and rating.moving_mass is None:
            no_mass.append(label)
            asked.remove('force')
        if not asked and rating.moving_mass is None and label not in limits.table:
            continue
        table = limits.table.get(label)
        if table is None and not predicted.single:
            dof = predicted.drive_channels[k][0]
            row = next((r for r, key in enumerate(predicted.row_channels)
                        if key == (dof, 'acceleration')), None)
            if row is None or not np.isfinite(predicted.asd[:, row]).any():
                if asked:
                    unread.append((label, tuple(asked)))
                continue
        if table is not None:
            tables[label] = table
        shakers[label] = rating
    out = predicted.with_ratings(
        drive_limit={label: limits.drive_at(label) for label in predicted.drives
                     if limits.drive_at(label) is not None} or None,
        shakers=shakers or None, tables=tables or None, duration=duration)
    said = []
    for asked in dict.fromkeys(what for _label, what in unread):
        at = [label for label, what in unread if what == asked]
        words = (f'The {_and(asked)} limit{"s" * (len(asked) > 1)} at {", ".join(at)}: the FRF '
                 'holds no acceleration there to read the table\'s motion from. Name the channel '
                 f'in Limits by shaker ("{at[0]}: table 101X+")')
        said.append(('table_motion', words, {'limits': list(asked), 'at': at}))
    if no_mass:
        words = (f'The force limit at {", ".join(no_mass)}: it needs the moving mass'
                 + ('. To hold the drive\'s own force to it, type it as the peak drive limit'
                    if predicted.drive_quantity == 'force' else ''))
        said.append(('moving_mass', words, {'at': no_mass}))
    return out, said


def _and(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f'{", ".join(words[:-1])} and {words[-1]}'


def in_display(finding: SpecifyFinding) -> SpecifyFinding:
    """A finding with its numbers in the project's display unit, as the table beside it is."""
    if finding.measured is None or not finding.unit or finding.unit == 'dB':
        return finding
    try:
        dimension = dimension_of(finding.unit)
    except (ValueError, KeyError):
        return finding
    if dimension not in ('acceleration', 'velocity', 'length', 'force'):
        return finding
    system = display_units.words_system()
    return replace(finding, unit=system.label_text(dimension),
                   measured=float(system.from_si(finding.measured, dimension)),
                   limit=None if finding.limit is None else
                   float(system.from_si(finding.limit, dimension)))


def written(value: float, dimension: str) -> str:
    """A value in SI as a number with its unit, in the display's."""
    return amount(value, dimension, display_units.words_system())


def own_time(project: Any, name: str, derivation: str = '') -> tuple[float, str] | None:
    """How long the test of `name` runs, and what says so: the time on test the last of the steps
    it was made by set, or how long its event lasts; None where no derivation made it. Of one that
    is in more derivations, such as an issued one its next revision goes on from, it is what
    `derivation` says where that is named."""
    from hertzforge.io.seeds import _time_on_test

    first = project.get(derivation) if derivation else None
    for record in (first, *(each for each in project.values() if each is not first)):
        if not isinstance(record, DerivationRecord) or not any(
                record.aliases.get(entry['name'], entry['name']) == name
                for step in record.steps for entry in step['produced']):
            continue
        test = _time_on_test(record, name)
        if test:
            return test, 'the time on test its derivation sets'
        life = project.get(record.aliases.get(record.environment, record.environment))
        event = None if not isinstance(life, Environment) else next(
            (each for each in life.events if each['name'] == record.event), None)
        lasts = None if event is None else event.get('duration_s')
        return (float(lasts), f'how long {record.event} lasts, as no step sets a time on test'
                ) if lasts else None
    return None


def lasts_otherwise(project: Any, name: str, duration: float, derivation: str = '') -> list[str]:
    """A note where the test of a specification runs another time than its peaks are read over: the
    largest peak grows with the time. Nothing for one no derivation made."""
    own = own_time(project, name, derivation)
    if own is None or abs(own[0] - duration) <= 1e-9 * own[0]:
        return []
    lasts = lasting(own[0])
    return [(f'The test lasts {lasts} and the peaks are read over {lasting(duration)}; give the '
             f'time the test runs in Duration. The {lasts} is {own[1]}.')]


def runs_for(project: Any, name: str, typed: float, derivation: str = '') -> tuple[float, str]:
    """(seconds, where they are from) the peaks are read over: what is typed, else the test's own
    time, else `DURATION`."""
    if typed:
        return typed, ''
    own = own_time(project, name, derivation)
    if own is None:
        return DURATION, (f'The peaks are read over {lasting(DURATION)}, this project\'s own '
                          f'choice: '
                          'nothing says how long the test runs. Type it in Duration.')
    return own[0], f'The peaks are read over {lasting(own[0])}, {own[1]}.'


def impossible(asked: Mapping[str, tuple[float, float | None]], dimension: str,
               seconds: float) -> str:
    """The drives over their limits in words, the furthest over first; '' for none. `asked` is
    (peak, limit) in SI by drive, each peak the largest expected in `seconds`: a longer test
    asks for a larger one."""
    over = sorted(((peak / limit, drive, peak, limit) for drive, (peak, limit) in asked.items()
                   if limit is not None and peak > limit), reverse=True)
    if not over:
        return ''
    first = [f'{drive} {written(peak, dimension)} peak, against {written(limit, dimension)}'
             for _ratio, drive, peak, limit in over]
    return f'{few_said(first, 3, "; ")}. The largest expected in {lasting(seconds)}'
