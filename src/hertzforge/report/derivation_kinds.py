"""What the specification sheet says of each kind of specification beside the entries every kind
has: what a laboratory sets a shock, a sweep, a mix of tones and noise, a waveform or a test of
several shakers up from.

A step records these under keys of its quality entries, and a record made before a key was written
has none: then what the specification itself and the older entries say is used, and what neither
says is left out or, where a laboratory cannot run without it, said not to be stated. Quantities
stay in SI until the page is drawn (`report.shown`)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from ..core.author import ABORT_DB, WARNING_DB
from ..core.band_cover import BAND_RULE_SAID
from ..core.data import (
    DataArray,
    ShockSpecification,
    Specification,
    TransientSpecification,
)
from ..core.derivation import CHECKS, DerivationRecord, _replicated
from ..core.environment import content_hash
from ..core.field_limit import AREA_READ
from ..core.ranges import assumed_past, hertz, lasting_whole
from ..core.screening import LOUDER_DB
from ..core.sine import LINEAR, SineSweepSpecification
from ..core.sweep_reach import frequency_said
from ..core.tolerance_stated import bands_stated
from ..core.wording import RIGID_MISFIT, count_of
from ..units import dimension_of
from . import labels, shown
from .derivation_body import _range, prose, repair_said
from .markdown import exactly
from .recorded import CHAIN, EVENTS_COUNTED

#: how far a curve through fewer points may be from the curve, dB: under what a table of four
#: figures and a controller's own resolution show
SAME_DB = 0.02
#: a tolerance band that is not the same at every frequency: apart by more than this, dB
VARIES_DB = 0.05

Entries = Sequence[Mapping[str, Any]]


def last(entries: Entries, key: str) -> Any:
    """What the last of a specification's steps to record it holds under a key, else None."""
    return next((each[key] for each in reversed(entries) if each.get(key) is not None), None)


# ---- breakpoints -----------------------------------------------------------------------------


def corners(x: np.ndarray, curves: np.ndarray) -> list[int]:
    """The points of curves (a row each) that straight lines on log scales between them give all
    of the others back from, to `SAME_DB`. Every point where a value is not above zero."""
    if len(x) < 3 or not (np.all(x > 0.0) and np.all(curves > 0.0)):
        return list(range(len(x)))
    at, level = np.log10(x), 20.0 * np.log10(curves)
    kept, waiting = {0, len(x) - 1}, [(0, len(x) - 1)]
    while waiting:
        a, b = waiting.pop()
        if b - a < 2:
            continue
        inside = slice(a + 1, b)
        share = (at[inside] - at[a]) / (at[b] - at[a])
        off = np.max(np.abs(level[:, inside] - level[:, [a]]
                            - share * (level[:, [b]] - level[:, [a]])), axis=0)
        k = int(np.argmax(off))
        if off[k] > SAME_DB:
            kept.add(a + 1 + k)
            waiting += [(a, a + 1 + k), (a + 1 + k, b)]
    return sorted(kept)


def defining(x: np.ndarray, curves: np.ndarray, points: Sequence[Mapping[str, Any]]
             ) -> tuple[np.ndarray, np.ndarray] | None:
    """The breakpoints a step recorded that `curves` (a row each, the level first) were written on a
    grid from, and each curve at them: a grid has no line at a knee, and cuts its corner. A limit
    stands as far from the level there as at the nearest line. None where the lines through them
    are not the level, whatever margin it has had since."""
    at = np.array([each['frequency_hz'] for each in points], float)
    level = np.array([each['level'] for each in points], float)
    if len(at) < 2 or np.any(np.diff(at) <= 0.0) or np.any(level <= 0.0) or np.any(curves <= 0.0) \
            or at[0] > x[0] * 1.001 or at[-1] < x[-1] * 0.999:
        return None
    off = np.log(curves[0]) - np.interp(np.log(x), np.log(at), np.log(level))
    if np.ptp(off) * 20.0 / math.log(10.0) > SAME_DB:
        return None
    level = level * math.exp(float(np.mean(off)))
    near = np.abs(np.log(x)[None, :] - np.log(at)[:, None]).argmin(axis=1)
    return at, np.array([level * (each / curves[0])[near] for each in curves])


#: the tolerance of a random specification that states none, whose plots are drawn in the bands the
#: app opens it in
USUAL_BANDS = '; '.join(
    f'{word} {high:+g} dB, −{abs(low):g} dB'
    for word, (low, high) in (('alarm', WARNING_DB), ('abort', ABORT_DB))
) + ", this project's usual bands; the specification states none"


# ---- a tolerance -----------------------------------------------------------------------------


def _db(value: float) -> str:
    return f'{abs(value):.3g} dB'


#: the most lines a limit changes at that are named one by one, this project's own choice
EDGES_NAMED = 3
#: the entries a test is set up from, which a full page does not shorten
WHOLE_ROWS = ('Tolerance', 'Tone tolerance', 'Reference point', 'Motions', 'Timing and polarity',
              'Can be run')
#: what is said of a tolerance no person typed or picked
BY_DEFAULT = "this project's own default, which nobody chose"


def chosen_by(objects: Mapping[str, Any], record: DerivationRecord, name: str) -> str:
    """Who chose the alarm and the abort of the specification a record calls `name`, as the sheet
    says it after them: '' for one with neither, or of a step this program does not have."""
    if not all(step['operation'].startswith('project.') for step in record.steps):
        return ''
    # by the name the project has it under now, or the one the steps have
    name = next((old for old, new in record.aliases.items() if new == name), name)
    here = record.aliases.get(name, name)
    if objects.get(here) is None:
        return ''
    who = {}
    for each in bands_stated({**objects, name: objects[here]}, record.steps, name):
        who[each.band.lower()] = {
            'default': BY_DEFAULT, 'source': 'as a source it was made from states it',
            'person': 'chosen by a person'}.get(
                each.by, 'chosen by an agent' + (f' ({exactly(each.name)})' if each.name else ''))
    if len(set(who.values())) == 1:
        return f', {next(iter(who.values()))}'
    return ''.join(f'; the {band} {said}' for band, said in who.items())


def band_edges(off: np.ndarray) -> list[int]:
    """The last line of a grid with each of the few bands a limit keeps, by its decibels `off` the
    level at each line; none for one that changes at more lines than a sheet has rows for."""
    moved = np.abs(np.diff(np.asarray(off, float)))
    found = [int(k) for k in np.flatnonzero(np.isfinite(moved) & (moved > VARIES_DB))]
    return found if len(found) <= EDGES_NAMED else []


def band_said(level: np.ndarray, limits: Mapping[str, np.ndarray], power: bool,
              at: np.ndarray | None = None, edge: float | None = None) -> str:
    """A specification's alarm and abort limits as decibels about its level, and where one is not
    the same at every frequency its ends and the tightest, which is what a controller that takes
    one band can be given; '' for no limits. With the frequencies its levels are `at`, one that
    changes at a line or two is said with where: at the `edge` its document gives, where that is
    known."""
    out = []
    scale = 10.0 if power else 20.0
    for word, start in (('alarm', 'warning'), ('abort', 'abort')):
        said, varies = [], []
        for sign, side in (('+', 'upper'), ('−', 'lower')):
            held = limits.get(f'{start}_{side}')
            if held is None:
                continue
            with np.errstate(divide='ignore', invalid='ignore'):
                off = scale * np.log10(np.asarray(held, float) / level)
            changes = [] if at is None else band_edges(off)
            if changes and at is not None:
                ends = [f'{sign}{_db(off[0])} to '
                        f'{hertz(edge if edge and at[k] <= edge <= at[k + 1] else at[k])}, '
                        f'{sign}{_db(off[k + 1])} '
                        + ('above it' if edge and at[k] <= edge <= at[k + 1] else
                           f'from {hertz(at[k + 1])}') for k in changes[:1]]
                ends += [f'{sign}{_db(off[k + 1])} from {hertz(at[k + 1])}' for k in changes[1:]]
                varies.append(f'{sign}{_db(np.nanmin(np.abs(off)))}')
                said.append(', '.join(ends))
                continue
            off = np.abs(off[np.isfinite(off)])
            if not off.size:
                continue
            if off.max() - off.min() > VARIES_DB:
                varies.append(f'{sign}{_db(off.min())}')
                said.append(f'{sign}{off.min():.3g} to {_db(off.max())} by frequency')
            else:
                said.append(f'{sign}{_db(off.mean())}')
        if said:
            out.append(f'{word} {", ".join(said)}'
                       + (f' (tightest {", ".join(varies)}, for a controller that takes one band)'
                          if varies else ''))
    return '; '.join(out)


# ---- what every kind has more to say of --------------------------------------------------------


def records_said(entries: Entries, note: str) -> str:
    """The factor and the records a limit rests on, ' (k = 1.938, 3 records)' or '', from what its
    step recorded, else from its note."""
    import re

    limit = last(entries, 'limit')
    held = limit[-1] if isinstance(limit, (list, tuple)) and limit else {}
    k, count = held.get('k'), held.get('records')
    if k is None and (found := re.search(r'\bk = ([\d.]+)', note)):
        k = float(found[1])
    if count is None and (found := re.search(r'\bover (\d+) records?\b', note)):
        count = int(found[1])
    if count is None:
        read = [len(each['records_read']) for each in entries if each.get('records_read')]
        count = sum(read) or None
    stated = next((each['one_record_stated_db'] for each in entries
                   if each.get('one_record_stated_db')), held.get('sigma_db') if count == 1 else None)
    # a limit of shocks is over a spectrum of each shock at each channel
    noun = ('shock spectrum', 'shock spectra') if any(
        'shock' in str(each.get('operation')) for each in entries) else ('record',)
    said = [*([f'k = {k:.4g}'] if k else []), *([count_of(count, *noun)] if count else []),
            *([f'with a stated deviation of {stated:g} dB'] if stated else [])]
    return f' ({", ".join(said)})' if said else ''


def area_added(entries: Entries) -> str:
    """The area the shaped profile adds to its limit, and how the limit's own was read and
    the profile held to it; '' where no step fitted a profile over a density."""
    added, read = last(entries, 'area_added_db'), last(entries, 'limit_area_read')
    if added is None or read not in AREA_READ:
        return ''
    rule = last(entries, 'band_rule')
    return (('None: the rms of the limit is kept' if abs(added) < 0.005 else
             f'{added:+.2f} dB by the profile, before any margin') + '; the limit is read '
            + AREA_READ[read]
            + ('' if rule is None else f'; the profile {BAND_RULE_SAID[rule]}'))


def lost_said(entries: Entries) -> str:
    """That what was left out of the averages was louder than what is in them, so the spectra read
    low: of the channel that reads lowest, '' where none does by more than is a finding."""
    low = []
    for each in entries:
        louder = each.get('dropped_level_db')
        if louder is None:
            continue
        found = next((one for one in each.get('findings') or ()
                      if one.get('kind') == 'losses_follow_level'), None)
        out = 1.0 - (each.get('share_used') or 0.0)
        by = found['measured'] if found and found.get('measured') is not None else \
            10.0 * math.log10(1.0 + out * (10.0 ** (louder / 10.0) - 1.0))
        if found or by > LOUDER_DB:
            low.append((by, louder, each))
    if not low:
        return ''
    by, louder, each = max(low, key=lambda one: one[0])
    of = ', '.join(exactly(str(name)) for name in (each.get('channels') or ())[:1])
    return (f'In {exactly(str(each["record"]))}{f", {of}," if of else ""} the frames left out were '
            f'{louder:.2f} dB louder than those averaged, so its spectrum reads low, by {by:.1f} dB '
            'or more' + (f'; {count_of(len(low) - 1, "other spectrum", "other spectra")} read low '
                         'too' if len(low) > 1 else ''))


def damage_added(entries: Entries) -> str:
    """The fatigue damage the shaped profile adds to its limit, and what it was read at, or that
    the step that shaped it recorded none."""
    added = last(entries, 'damage_added_db')
    if added is None:
        return 'damage not recorded'
    said = last(entries, 'damage_read_from')
    return (f'damage {added:+.2f} dB of equal level, by the '
            f'narrow-band method at Q {last(entries, "damage_q"):g} and b '
            f'{last(entries, "damage_b"):g}' + (f', {said}' if said else ''))


def events_said(held: Mapping[str, Any]) -> str:
    """Every event a specification covers with its time, and the total: '' for its own alone."""
    counted = last(held['quality'], EVENTS_COUNTED)
    if counted:
        events = [(each['event'], each.get('seconds')) for each in counted]
        if [name for name, _s in events] == [held['title']['event']]:
            return ''
    else:
        events = list(dict.fromkeys(
            (each['event'], None if each.get('duration_s') is None else
             each['duration_s'] * (each.get('occurrences') or 1)) for each in held['chain']))
        if not events or {name for name, _s in events} == {held['title']['event']}:
            return ''
    known = [seconds for _name, seconds in events if seconds is not None]
    said = ', '.join(exactly(name) + ('' if seconds is None else f' {lasting_whole(seconds)}')
                     for name, seconds in events)
    return said + (f'; {lasting_whole(sum(known))} in all' if len(known) == len(events) > 1 else '')


#: the dimension of the rms a step that made response limits kept, by the name it kept it under
_RMS = {'rms_m_per_s2': 'acceleration', 'rms_m_per_s': 'velocity', 'rms_m': 'displacement',
        'rms_n': 'force'}


def response_limits_said(entries: Entries, made: Mapping[int, Sequence[str]]) -> str:
    """The limits a derivation made beside its specification, for the row of the one page: the points
    with a ceiling and those only watched, each with its rms, what the levels are and the object that
    has them; '' where there are none. `made` is what each step made. A point a later step named again
    is as that one holds it."""
    points: dict[str, tuple[int, Mapping[str, Any]]] = {}
    for each in entries:
        for dof, of in (each.get('response_limits') or {}).items():
            points[dof] = each['step'], of
    if not points:
        return ''
    said = []
    for how, words in (('Ceiling', 'Ceiling'), ('Watched', 'Watched, with no ceiling,')):
        at = [f'{dof}' + ''.join(f' {shown.held(of[key], dimension)} rms' for key, dimension in _RMS.items()
                                 if key in of)
              for dof, (_step, of) in points.items() if of['held'] == how]
        said += [f'{words} at {", ".join(at)}'] if at else []
    names = dict.fromkeys(name for step, _of in points.values() for name in made.get(step, ()))
    rules = dict.fromkeys(str(of['limit']) for _step, of in points.values())
    return '; '.join([*said, f'{", ".join(map(exactly, names))}, {" or ".join(rules)}',
                      'no test module holds a ceiling, and it is reported after the run'])


def margin_delivered(entries: Entries) -> str:
    """What became of the margin asked for on a reference of several channels, '' where no step
    says or where every channel has it."""
    held = last(entries, 'margin')
    if isinstance(held, Mapping) and held.get('words'):
        return str(held['words'])
    over = last(entries, 'over_the_damage_equivalent_level') or {}
    rows = {channel: (each['margin_asked_db'], min(
        value for name, value in each.items() if name.endswith('_over_the_band_db')))
        for channel, each in over.items() if isinstance(each, Mapping)
        and each.get('margin_asked_db') is not None
        and any(name.endswith('_over_the_band_db') for name in each)}
    if not rows:
        return ''
    channel, (asked, least) = min(rows.items(), key=lambda each: each[1][1] - each[1][0])
    return '' if least >= asked - VARIES_DB else (
        f'{asked:.3g} dB asked, {least:.3g} dB delivered at {channel}, the least of '
        f'{count_of(len(rows), "control")}')


def kind_facts(held: Mapping[str, Any], spec: Any, tones: Any = None) -> list[tuple[str, str]]:
    """The entries of one kind of specification, a heading and a line each. `held` is what
    `derivation._sheet_of` read of its record, `spec` the specification and `tones` the sines
    beside a random one."""
    entries = held['quality']
    out: list[tuple[str, str]] = []
    if isinstance(spec, ShockSpecification):
        out += _shock(held, spec, _shocks_set(held))
    elif isinstance(spec, SineSweepSpecification) and held['title']['kind'] != 'random_and_tones':
        out += [(name, said + held.get('chosen_by', '') * (
            name == 'Tolerance' and said != 'not stated')) for name, said in _sine(entries, spec)]
    elif isinstance(spec, SineSweepSpecification):
        out += _mixed(entries, spec)
    elif isinstance(spec, TransientSpecification):
        out += _waveform(held, entries, spec)
    elif isinstance(spec, DataArray):
        own = [k for k in range(spec.num_records)
               if str(spec.response_dof[k]) == str(spec.reference_dof[k])] \
            if getattr(spec, 'reference_dof', None) is not None else [0]
        if own and (said := band_said(np.real(spec.ordinate[own[0]]), {
                name: values[own[0]] for name, values in getattr(spec, 'limits', {}).items()},
                True)):
            out.append(('Tolerance', said + held.get('chosen_by', '')))
        elif own and isinstance(spec, Specification):
            out.append(('Tolerance', USUAL_BANDS))
        if own and (ends := last(entries, 'ends_held')):
            out.append(('Tolerance past the data', assumed_past(ends, spec.abscissa)))
        if tones is not None or getattr(spec, 'narrowbands', None):
            out += _mixed(entries, tones, held.get('tones_chosen_by', ''))
    if (rigid := last(entries, 'rigid')) and rigid.get('words'):
        out.append((RIGID_MISFIT, str(rigid['words'])))
    out += _motions(held, spec)
    if froms := last(entries, 'levels_from'):
        words = {'data': 'the data', 'zero': 'entered as zero, so not controlled', 'entered': 'typed in'}
        out.append(('Levels from', '; '.join(
            f'{words.get(of, of)} ({", ".join(m for m, each in froms.items() if each == of)})'
            for of in dict.fromkeys(froms.values()))))
    if (real := last(entries, 'realizable')) and real.get('words'):
        out.append(('Can be run', can_be_run(entries)))
        if real['words'] != out[-1][1]:         # a check's own words say it of the matrix too
            out.append(('Realizable', str(real['words'])))
    elif not isinstance(spec, TransientSpecification) and (
            any(step['operation'] == CHECKS[0] for steps in held['stages'].values() for step in steps)
            or (held.get('lists') or {}).get('system')):
        # a waveform has its station check; one nobody checked is said of a component's alone
        out.append(('Can be run', _run_on_station(held)))
    if over := _over_limit(entries):
        out.append(('Over its limit', over))
    return out


def _run_on_station(held: Mapping[str, Any]) -> str:
    """Whether the station can run a specification of one axis, from the last Check Feasibility:
    each quantity over its limit with both numbers, else what the check said."""
    over = {}
    step = max((each['step'] for steps in held['stages'].values() for each in steps
                if each['operation'] == CHECKS[0]), default=None)
    dims = {f'peak_{quantity}': (name, dimension) for name, quantity, dimension in _STATION_LIMITS}
    for entry in held['quality']:
        for each in entry.get('findings') or () if entry.get('step') == step else ():
            if each.get('kind') in dims and None not in (each.get('measured'), each.get('limit')):
                over.setdefault(each['kind'], []).append(each)
    if not over:
        return can_be_run(held['quality'])
    said = []
    for kind, found in over.items():
        name, dimension = dims[kind]
        worst = max(found, key=lambda each: each['measured'] / each['limit'])
        said.append(f'{"rms" if worst.get("measure") == "rms" else "peak"} {name} '
                    f'{shown.held(worst["measured"], dimension)} against '
                    f'{shown.held(worst["limit"], dimension)}')
    return f'**No**: {"; ".join(said)} (step {step}, {labels.title_of(CHECKS[0])})'


def _over_limit(entries: Entries) -> str:
    """Where a profile stands higher over its limit than was wanted, the most and where; '' where
    no step found that."""
    over = [(entry.get('step'), each) for entry in entries for each in entry.get('findings') or ()
            if each.get('kind') == 'profile_overshoot']
    # one of a shape that a later one stands in place of is not said
    last_shape = max((entry.get('step') or 0 for entry in entries
                      if entry.get('area_added_db') is not None), default=0)
    found = next((each for step, each in reversed(over) if (step or 0) >= last_shape), None)
    if found is None or found.get('measured') is None or not found.get('bands'):
        return ''
    return (f'{found["measured"]:.2f} dB at {hertz(found["bands"][0][0])} at most, by the profile, '
            f'before any margin; {found["limit"]:.3g} dB was wanted')


def can_be_run(entries: Entries) -> str:
    """What the last check of a specification against its station found, in the words the check
    has for it. That a matrix is realizable is another matter: it says the levels, coherence and
    phase agree with each other, and nothing of a shaker."""
    checked = next((each for each in reversed(entries) if each.get('operation') == CHECKS[0]
                    and each.get('notes')), None)
    if checked is None:
        return 'not checked against a station'
    if words := (checked.get('realizable') or {}).get('words'):
        return str(words)
    return (f'{checked["notes"][0]} (step {checked["step"]}, '
            f'{labels.title_of(CHECKS[0])})')


#: what Check Feasibility holds a waveform's peaks to: the setting of each limit, the quantity its
#: findings name, and the dimension it is in
_STATION_LIMITS = (('acceleration', 'acceleration', 'acceleration'), ('velocity', 'velocity', 'velocity'),
                   ('stroke', 'displacement', 'length'), ('force', 'force', 'force'))


def _held_to_station(held: Mapping[str, Any]) -> str:
    """What the last Check Feasibility of a record held the specification to and what it did not
    check, '' where none was run."""
    step = max((each for steps in held['stages'].values() for each in steps
                if each['operation'] == CHECKS[0]), key=lambda each: each['step'], default=None)
    if step is None:
        return ''
    found = [each for entry in held['quality'] if entry.get('step') == step['step']
             for each in entry.get('findings') or ()]
    over = {each.get('kind') for each in found}
    unread = {((each.get('details') or {}).get('facts') or {}).get('what') for each in found
              if each.get('kind') == 'cannot_check'}
    out: dict[str, list[str]] = {'**over**': [], 'within': [], 'not checked:': []}
    for name, quantity, dimension in _STATION_LIMITS:
        limit = step['params'].get(name)
        to = '**over**' if limit and f'peak_{quantity}' in over else \
            'within' if limit and quantity not in unread else 'not checked:'
        out[to].append(f'{name} {shown.held(limit, dimension)}' if to != 'not checked:' else name)
    at = f'at {labels.title_of(CHECKS[0])} (step {step["step"]}): '
    if not out['**over**'] and not out['within']:
        return f'{at}no limit of a station was given, so nothing was held to one'
    return at + '; '.join(f'{words} {_and(names)}' for words, names in out.items() if names)


def _and(names: Sequence[str]) -> str:
    return ' and '.join(filter(None, (', '.join(names[:-1]), names[-1])))


#: a level of a rotation as a pair of sensors a meter apart reads it, in SI
_G_PER_METER = 9.80665
_STATES = {'3dof': ('specified',) * 3 + ('free',) * 3, '6dof': ('specified',) * 6}


def _motions(held: Mapping[str, Any], spec: Any) -> list[tuple[str, str]]:
    """Of a reference in table coordinates: the point its motions are about, and which of the six
    are specified, limited by a ceiling and free. A step that records them (`motions` in its
    quality) is read by that, and one made before by what it was asked for."""
    from ..core.table_coordinates import MOTIONS

    step = max((each for steps in held['stages'].values() for each in steps
                if each['operation'] == 'project.derive_table_reference' and each['made']),
               key=lambda each: each['step'], default=None)
    if step is None:
        return []
    given, said = step['params'], [each for each in held['quality'] if each['step'] == step['step']]
    out = []
    if point := str(given.get('reference_point') or '').strip():
        try:
            out.append(('Reference point', ', '.join(
                f'{axis} {shown.held(float(each), "length")}'
                for axis, each in zip('XYZ', point.split(','), strict=True))))
        except ValueError:                      # typed with its unit
            out.append(('Reference point', shown.readings(prose(point))))
    limited = set(last(said, 'limited') or ())
    ceilings = last(said, 'ceilings') or {}
    typed = dict(part.split(':', 1) for part in re.split(r'[;\n]', str(given.get('ceilings') or ''))
                 if ':' in part)
    typed = {name.strip().upper(): value.strip() for name, value in typed.items()}
    chosen = _STATES.get(str(given.get('states')), ('specified',) * 6)
    zero = {name for name, of in (last(said, 'levels_from') or {}).items() if of == 'zero'}
    states: dict[str, list[str]] = {'specified': [], 'zero': [], 'limited': [], 'free': []}
    per_meter = given.get('rotations', 'sensor') == 'sensor'
    for name, usual in zip(MOTIONS, chosen, strict=True):
        state = 'limited' if name in limited else str(given.get(f'state_{name.lower()}') or usual)
        words = name
        if state == 'specified' and name in zero:
            state = 'zero'
        if state == 'limited':
            words += _ceiling(name, ceilings.get(name), typed.get(name), per_meter)
        states.setdefault(state, []).append(words)
    rotations = [(name, rms) for name, rms in _rms_of(spec)
                 if name.startswith('R') and name not in zero]
    parts = []
    if states['specified']:
        parts.append('specified: ' + ', '.join(states['specified']))
    if states['zero']:
        parts.append('entered as zero, so left out of the reference folder and not controlled: '
                     + ', '.join(states['zero']))
    if states['limited']:
        parts.append('limited by a ceiling, not specified: ' + ', '.join(states['limited']))
    if states['free']:
        parts.append('free, neither specified nor limited: ' + ', '.join(states['free']))
    if per_meter and rotations:
        parts.append('rms in g per meter, as chosen: ' + ', '.join(
            f'{name} {rms / _G_PER_METER:#.4g} g/m' for name, rms in rotations))
    out.append(('Motions', '; '.join(parts)))
    return out


def _ceiling(name: str, held: Any, typed: str | None, per_meter: bool) -> str:
    """The ceiling of a limited motion: as its step recorded it, as it was typed, or where it is."""
    if isinstance(held, Mapping) and held.get('rms') is not None:
        dimension = 'angular_acceleration' if name.startswith('R') else 'acceleration'
        return f' ({shown.held(held["rms"], dimension, full=True)} rms)'
    if typed:
        if not re.search(r'[a-zA-Z/]', re.sub(r'\d[eE][+-]?\d', '', typed)):
            typed += ' ' + ('g²/Hz' if not name.startswith('R') else
                            '(g/m)²/Hz' if per_meter else '(rad/s²)²/Hz')
        return f' ({shown.readings(prose(typed))})'
    return ' (its ceiling is in the side file of the reference folder)'


def _rms_of(spec: Any) -> list[tuple[str, float]]:
    from ..core.compliance import specification_rms

    return [(str(spec.response_dof[k]), float(specification_rms(spec, k)))
            for k in range(spec.num_records)
            if str(spec.response_dof[k]) == str(spec.reference_dof[k])
            and str(spec.ordinate_dim[k]).startswith('angular_acceleration')]


def _shocks_set(held: Mapping[str, Any]) -> str:
    """The number of shocks a step set by itself, after the profile was made, '' for none or
    where a profile made after it states its own."""
    shaped = max((each['step'] for each in held['quality'] if each.get('shocks_to_run')), default=0)
    for step in sorted((step for steps in held['stages'].values() for step in steps),
                       key=lambda each: -each['step']):
        if step['operation'] == 'project.set_number_of_shocks' and step['step'] > shaped:
            given = step['params']
            return (f'{count_of(int(given["number_of_shocks"]), "shock")} '
                    + str(given.get('each') or '').replace('_', ' ')).strip()
    return ''


def _shock(held: Mapping[str, Any], spec: Any, count: str = '') -> list[tuple[str, str]]:
    entries = held['quality']
    srs, covers = last(entries, 'srs') or {}, last(entries, 'covers_hz')
    points = srs.get('per_octave') or getattr(spec, 'per_octave', None)
    low, high = covers or (float(spec.abscissa[0]), float(spec.abscissa[-1]))
    out = [('Grid', (f'{points:g} points to an octave, ' if points else '')
            + f'{_range(low, high)} Hz')]
    band = last(entries, 'tolerance_band') or {}
    stated = band_said(
        np.abs(spec.ordinate[0]), {name: values[0] for name, values in spec.limits.items()}, False,
        np.asarray(spec.abscissa, float), band.get('above_hz'))
    if stated or band.get('name'):
        of = band.get('name')
        out.append(('Tolerance', (stated or str(band.get('stated') or 'as named'))
                    + (f', from {of}' if of else '')
                    + held.get('chosen_by', '')))
    else:
        out.append(('Tolerance', 'not stated'))
    run = last(entries, 'shocks_to_run')
    out.append(('Shocks', count or 'not stated' if count or not run else
                f'{count_of(run["count"], "shock")} '
                + ('in each of both directions' if run.get('directions') == 'both' else
                   'in one direction')))
    # what a spectrum cannot say, and a laboratory is asked for: it holds neither
    controls = len(dict.fromkeys(map(str, spec.response_dof)))
    out.append(('Timing and polarity',
                'not stated: a spectrum for each control does not say when each peaks against the '
                'others, nor which way each moves first; agree on both before the test'
                if controls > 1 else
                'one control, so no timing between controls; '
                + ('its shocks go both ways' if run and run.get('directions') == 'both'
                   and not count else 'the spectrum does not say which way it moves first')))
    return out


def _sine(entries: Entries, spec: SineSweepSpecification) -> list[tuple[str, str]]:
    held = np.concatenate([tone.frequency for tone in spec.tones])
    low, high = last(entries, 'band_hz') or (float(held.min()), float(held.max()))
    out = [('Band', f'{_range(low, high)} Hz')]
    if parts := last(entries, 'segments'):
        out.append(('Peak levels', '; '.join(
            f'{_range(each["low_hz"], each["high_hz"])} Hz: '
            f'{each["quantity"]} {shown.peak(each["level"], each["quantity"])}'
            for each in parts)))
    if crossed := last(entries, 'crossovers_hz'):
        out.append(('Crossovers', ', '.join(f'{each:.4g}' for each in crossed) + ' Hz'))
    sweep = last(entries, 'sweep')
    # said with the sweep: a row of its own takes the line the plot of a long notched one needs
    held_to = last(entries, 'frequency_tolerance')
    on_frequency = '; tolerance on frequency ' + (
        frequency_said(held_to['percent'], held_to['hertz']) if held_to else 'not stated')
    if sweep:
        way = {'both': 'up and down', 'up': 'up', 'down': 'down'}.get(
            sweep.get('direction'), str(sweep.get('direction') or ''))
        out.append(('Sweep', f'{sweep["rate"]:g} {sweep["unit"]}, {way}, '
                    + (count_of(sweep['sweeps'], 'sweep') if sweep.get('sweeps') else
                       'the number of sweeps not stated')
                    + (f', {lasting_whole(sweep["seconds_each"])} each'
                       if sweep.get('seconds_each') else '') + on_frequency))
    elif spec.tones and len(spec.tones[0].segment_rate):
        tone = spec.tones[0]
        out.append(('Sweep', f'{abs(tone.segment_rate[0]):.4g} '
                    + ('Hz/s' if tone.segment_type[0] == LINEAR else 'oct/min')
                    + f', {lasting_whole(tone.duration())} each' + on_frequency))
    if (peaks := last(entries, 'peaks')) and isinstance(peaks, Mapping):
        out.append(('Largest peaks', ', '.join(
            f'{name} {shown.peak(value, name)}' for name, value in peaks.items()
            if value is not None)))
    for notch in (last(entries, 'notches') or ()):
        out.append(('Notch', f'{_range(notch["low_hz"], notch["high_hz"])} Hz, '
                    f'{abs(notch["deepest_db"]):.3g} dB at {hertz(notch["deepest_hz"])}, '
                    + ('to hold a response' if notch.get('kind') == 'response' else 'by hand')
                    + (f': {exactly(notch["reason"])}' if notch.get('reason') else '')))
    band = last(entries, 'sine_tolerance_db')
    # as its step recorded it, else as its limits stand about it
    said = dict.fromkeys(band_said(tone.amplitude[:, k], {
        name: held[:, k] for name, held in tone.limits.items()}, False)
        for tone in spec.tones for k in range(len(spec.response_dof)))
    out.append(('Tolerance', _tone_band(band) if band else
                next(iter(said)) or 'not stated' if len(said) == 1 else
                'by channel or tone, as its limits are drawn'))
    return out


def _tone_band(band: Any) -> str:
    if isinstance(band, (list, tuple)):         # below and above the tone
        down, up = band
        return f'±{up:g} dB' if down == up else f'+{up:g} dB, −{down:g} dB'
    if not isinstance(band, Mapping):
        return f'±{band:g} dB'
    return ', '.join(f'{name} ±{value:g} dB' for name, value in band.items()
                     if value) or 'not stated'


def _mixed(entries: Entries, tones: Any, who: str = '') -> list[tuple[str, str]]:
    held = last(entries, 'mixed_levels') or {}
    band = held.get('sine_tolerance_db')
    if not band and tones is not None:
        tone = tones.tones[0]
        band = {word: 20.0 * math.log10(float(np.max(tone.limits[f'{start}_upper'][0]
                                                     / tone.amplitude[0])))
                for word, start in (('alarm', 'warning'), ('abort', 'abort'))
                if f'{start}_upper' in tone.limits and np.all(tone.amplitude[0] > 0.0)}
    return [('Tone tolerance', _tone_band({name: round(value, 3) for name, value in band.items()}
                                          if isinstance(band, Mapping) else band) + who
             if band else 'not stated')]


def _waveform(held: Mapping[str, Any], entries: Entries, spec: Any) -> list[tuple[str, str]]:
    """What was done to the record a waveform is from. An older step says it as its conditioning,
    in the order it was done."""
    if not any(name in each for each in entries for name in (
            'conditioning', 'part_kept_s', 'filters', 'taper_s')):
        return [('Conditioning', 'not recorded')]
    done = {each['step']: each for each in last(entries, 'conditioning') or ()
            if isinstance(each, Mapping) and 'step' in each}
    out: list[tuple[str, str]] = []
    part = last(entries, 'part_kept_s')
    if part is None and 'trim' in done:
        part = done['trim'].get('start_s'), done['trim'].get('stop_s')
    of = last(entries, 'of_seconds')
    if part and None not in part:
        share = last(entries, 'share_used')
        out.append(('Part kept', f'{_part(*part)} s'
                    + (f' of a record of {lasting_whole(of)}' if of else
                       f', {100.0 * share:.3g} % of the record' if share else '')))
    else:
        out.append(('Part kept', 'the whole record'))
    said = last(entries, 'filters')
    cut = said if said is not None else done.get('filter') or {}
    low, high = cut.get('high_pass_hz'), cut.get('low_pass_hz')
    words = ', '.join([*([f'high-pass {hertz(low)}'] if low else []),
                       *([f'low-pass {hertz(high)}'] if high else []),
                       *([f'order {cut["order"]:g}'] if (low or high) and cut.get('order') else [])])
    out.append(('Filter', words or 'none'))
    taper = last(entries, 'taper_s')
    taper = (done.get('taper') or {}).get('taper_s') if taper is None else taper
    out.append(('Taper', f'{lasting_whole(taper)} at each end' if taper else 'none'))
    if changed := [each for each in last(entries, 'level_kept') or () if isinstance(each, Mapping)]:
        out += [(f'{what}, measured and conditioned', '; '.join(
            f'{exactly(each["channel"])} {_accel(each[f"{what.lower()}_before"])} to '
            f'{_accel(each[f"{what.lower()}_after"])}' for each in changed[:4])
            + (f' and {len(changed) - 4} more' if len(changed) > 4 else ''))
            for what in ('Peak', 'Rms')]
    scale = last(entries, 'scale')
    if scale not in (None, 1.0):
        out.append(('Scaled by', f'{scale:g}'))
    fixed = [each for entry in held['quality'] for each in entry.get('repairs') or ()]
    if (last(entries, 'at_rest') or 'at_rest' in done) and not any(
            isinstance(each, Mapping) and each.get('kind') == 'return_to_rest' for each in fixed):
        # a step made before it was recorded as a repair
        fixed.append({'kind': 'return_to_rest'})
    out.append(('Repairs', '; '.join(map(repair_said, fixed[:3]))
        + (f' and {len(fixed) - 3} more' if len(fixed) > 3 else '') if fixed else 'none recorded'))
    peaks = [each for each in last(entries, 'peaks') or () if isinstance(each, Mapping)]
    checked = [each for each in peaks if each.get('limit') is not None]
    out.append(('Station check', _held_to_station(held) or ('; '.join(
        f'{exactly(each["channel"])} {each["quantity"]} {_of_unit(each["value"], each)} against '
        f'{_of_unit(each["limit"], each)}, '
        + ('within it' if each.get('within') else '**over it**') for each in checked[:4])
        if checked else 'not checked against a station')))
    return out


def _part(start: float, stop: float) -> str:
    """The ends of a part of a record to a hundredth of its length, however late it begins."""
    size = 10.0 ** (math.floor(math.log10(stop - start)) - 2) if stop > start else 0.0
    return _range(*((round(each / size) * size for each in (start, stop)) if size else
                    (start, stop)), 9)


def _accel(value: float) -> str:
    return shown.held(value, 'acceleration', full=True)


def _of_unit(value: float, row: Mapping[str, Any]) -> str:
    from ..units import to_si

    unit = str(row.get('unit') or '')
    of = dimension_of(unit) if unit else None
    if of is None:
        of = {'displacement': 'length'}.get(row['quantity'], row['quantity'])
        return shown.held(value, of, full=True)
    return shown.held(float(to_si(value, unit)), of, full=True)


# ---- a tailored revision, and what a derivation rests on ------------------------------------------


def _model_differences(record: DerivationRecord, objects: Mapping[str, Any] | None) -> list[str]:
    """What the stored article model a specification is tailored to leaves in doubt, as the step
    that attached it recorded it. How far the specification is over what was measured is worked out
    for the one that was issued, where the model is at hand: the one attached may be higher."""
    from ..core import tailoring as tl
    from ..core.article_model import ArticleModel
    from ..core.data import Psd
    from ..core.tailored import ATTACH

    step = next((each for each in reversed(record.steps) if each['operation'] == ATTACH), None)
    held = next(iter((step or {}).get('quality') or ()), None)
    if held is None:
        return []
    of_level = ('The specification is over the highest response', 'No response spectrum was kept')
    notes = list(map(str, held.get('notes') or ()))
    out = [f'In the climb that measured the model, level{each[5:]}' if each.startswith('Level ')
           else each for each in notes if not each.startswith(of_level)]
    model = next((each for each in (objects or {}).values() if isinstance(each, ArticleModel)
                  and each.model_hash == held.get('model_hash')), None)
    name = record.specification['name']
    spec = (objects or {}).get(record.aliases.get(name, name))
    if model is not None and isinstance(spec, Psd):
        return out + [each for each in [tl.above_said(model, spec, held.get('level'))] if each]
    return out + [f'When the model was attached: {each[0].lower()}{each[1:]}'
                  for each in notes if each.startswith(of_level)]


#: where the two sentences a sheet has of one replicated point meet, and as it joins them in one
_STUDY, _STUDY_JOINED = '. In a simulated study that read ', ', which in a simulated study read '


def _one_point(record: DerivationRecord, inputs: Sequence[Mapping[str, Any]], kind: str | None,
               spec: Any) -> list[str]:
    """That a replication of one point of a structure measured at several leaves motion out, and
    what a simulated study read that to cost on average. Its numbers are those of a shock or of
    random vibration where the event's kind or the step says which was replicated, and cover both
    for an event of the kind replication, which says neither."""
    name = record.specification['name']
    if kind != 'replication' and not _replicated(record.steps, name):
        return []
    controls = set(map(str, getattr(spec, 'response_dof', None) or ()))
    most = max((each.get('locations', 0) for each in inputs if not each['role']), default=0)
    if len(controls) != 1 or most < 2:
        return []
    made = next((step['operation'] for step in reversed(record.steps) if any(
        entry['name'] == name for entry in step['produced'])), None)
    shock = kind == 'shock' or made == 'project.replicate_shock'
    stress, box, frames = (
        ('peak stress', '7 dB', '6 dB') if shock else
        ('stress', '6 dB', '4 dB') if kind in ('random', 'random_and_tones') else
        ('stress', '6 to 7 dB', '4 to 6 dB'))
    return [(f'This replicates one reference point of a source measured at {most} locations, one '
             f"axis at a time{_STUDY}a component's {stress} low on "
             f'average, by about {box} on a box and about {frames} on frames. Part is from the '
             'rotations and non-rigid motion that one point leaves out and part from running the '
             'axes in turn; single cases varied widely.')]


def known_differences(record: DerivationRecord, objects: Mapping[str, Any] | None,
                      inputs: Sequence[Mapping[str, Any]], kind: str | None) -> list[str]:
    """What is known to differ between the test specified and what it stands for, a sentence or more
    each, the first of which can be read alone. Nothing waits for these."""
    name = record.specification['name']
    return [*_model_differences(record, objects), *_one_point(
        record, inputs, kind, (objects or {}).get(record.aliases.get(name, name)))]


def differences_said(held: Mapping[str, Any]) -> str:
    """The known differences as the one page has them: the first sentence of each."""
    return ' '.join(re.split(r'(?<=\.) (?=[A-Z])', each.replace(_STUDY, _STUDY_JOINED))[0].rstrip('.') + '.'
                    for each in held['known_differences'])


def tailoring_said(record: DerivationRecord, objects: Mapping[str, Any] | None
                   ) -> dict[str, Any] | None:
    """What a tailored revision says of its tailoring: what its record holds since it was issued,
    else, for a record from before it held any, the steps of tailoring with the policy each read
    and what each found outside it. None for a revision nobody tailored."""
    held = (record.issued or {}).get('tailoring')
    if held:
        # an article to tailor to and nothing done yet is no breach of a policy
        return held if held.get('done') or held.get('outside') or 'article' not in held else \
            {**held, 'says': _nothing_tailored(record, held)}
    from . import labels

    done, policies, outside, unsigned = [], [], [], []
    for k, step in enumerate(record.steps):
        read = [each for each in step['reads'] if each.get('param') == 'policy']
        found = [each for entry in step.get('quality', ()) for each in entry.get('findings') or ()
                 if each.get('kind') == 'outside_policy']
        none = [entry['no_standing_policy'] for entry in step.get('quality', ())
                if entry.get('no_standing_policy')]
        if not (read or found or none):
            continue
        done.append({'step': k + 1, 'operation': step['operation'], 'note': step['note']})
        unsigned += none
        outside += [{'step': k + 1, 'reason': each.get('effect') or '',
                     'accepted_by': None} for each in found]
        for each in read:
            policy = (objects or {}).get(record.aliases.get(each['name'], each['name']))
            policies.append({'name': each['name'], 'sha256': each['sha256'],
                             'signed_by': getattr(policy, 'signed_by', None)})
    if not done:
        return None
    names = list(dict.fromkeys(each['name'] for each in policies))
    says = ('Tailored by ' + ', '.join(dict.fromkeys(
        labels.title_of(each['operation']) or 'a step recorded by hand' for each in done)) + ', '
        + (f'under the policy {", ".join(names)}' if names else
           'with no standing policy'))
    signed = list(dict.fromkeys(str(each['signed_by']) for each in policies if each['signed_by']))
    if signed:
        says += f', signed by {", ".join(signed)}'
    if outside:
        says += f'; outside the policy in {count_of(len(outside), "place")}'
    return {'done': done, 'policies': policies, 'outside': outside, 'says': says,
            'inside': None if not names else not outside}


def _nothing_tailored(record: DerivationRecord, held: Mapping[str, Any]) -> str:
    article = held['article']
    says = (f'Nothing was tailored: {article.get("design") or article["object"]} is attached, and no '
            'step changed the level for it')
    ruled = list(dict.fromkeys(str(who['policy']) for step in record.steps
                               for who in step['chosen'].values() if who.get('policy')))
    return says + (f'. What an agent chose is inside the policy {" and ".join(ruled)}'
                   if ruled else '')


def chain_of(record: DerivationRecord, objects: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The derivations a specification rests on through what they made, nearest first, each with
    its event and the records it read: what the record holds since it was issued, else what the
    project shows by name and content."""
    held = (record.issued or {}).get(CHAIN)
    if held:
        return list(held)
    found: dict[str, dict[str, Any]] = {}
    waiting = [record]
    while waiting:
        reader = waiting.pop(0)
        wanted = set(reader.inputs().items())
        for name, each in (objects or {}).items():
            if not isinstance(each, DerivationRecord) or each is record or name in found:
                continue
            made = {(made['name'], made['sha256']) for step in each.steps
                    for made in step['produced']} & wanted
            if not made:
                continue
            event = each.event_held or _event_of(each, objects) or {}
            found[name] = {
                'derivation': name, 'environment': each.environment, 'event': each.event,
                'duration_s': event.get('duration_s'), 'occurrences': event.get('occurrences'),
                'revision': each.revision if each.frozen else None,
                'products': [{'name': of, 'sha256': sha} for of, sha in sorted(made)],
                'records': [{'name': of, 'sha256': sha} for of, sha in each.inputs().items()],
                'steps': [{'step': k, 'stage': step['stage'], 'operation': step['operation'],
                           'read': [read['name'] for read in step['reads']],
                           'made': [read['name'] for read in step['produced']],
                           'note': step['note']} for k, step in enumerate(each.steps)],
                'open': []}
            waiting.append(each)
    return list(found.values())


def _event_of(record: DerivationRecord, objects: Mapping[str, Any] | None) -> Any:
    life = (objects or {}).get(record.aliases.get(record.environment, record.environment))
    return next((each for each in getattr(life, 'events', ())
                 if each.get('name', each.get('event')) == record.event), None)


def unchanged(objects: Mapping[str, Any] | None, record: DerivationRecord, name: str,
              sha256: str) -> str | None:
    """The name the project holds something a record read or made under, with the content it had;
    None where it does not."""
    now = record.aliases.get(name, name)
    obj = (objects or {}).get(now)
    return now if obj is not None and content_hash(obj) == sha256 else None
