"""An allowance in decibels for the error of a map to a component, and the measured error it is set
beside.

The error of a map is a bias of one structure and not a scatter between records, so it is not in the
statistic a limit is taken by, nor is it the margin a test is given for its purpose. Specify keeps the
three apart: this allowance is a level of its own between the profile and the margin. No amount is
suggested and none is added by itself. What is known of the error, by band, is put where the person who
chooses looks (`errors`), and a specification with none, or with less than what was measured, says so
once (`finding`)."""

from __future__ import annotations

import copy
import itertools
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np

from . import component_map as cm
from .derivation import DerivationRecord
from .event_lineage import _records
from .map_check import runs, spans_said
from .specify_findings import SpecifyFinding
from .wording import Needs, count_of

#: the operation that adds one, and the param that holds it as typed
ADDS = 'project.add_expansion_allowance'
#: a step between two bands of a profile written at breakpoints is drawn over this share of the
#: frequency, inside the band that is raised less. This project's own
STEP = 0.01


# ---- what was typed -----------------------------------------------------------------------------


def typed(text: str) -> list[dict[str, float | None]]:
    """The bands of an allowance as typed: `low` and `high` Hz, None for no upper end, and `decibels`.
    One number is every band; else a band to a line or between semicolons, '20-100: 3'."""
    out: list[dict[str, float | None]] = []
    pieces = [each.strip() for each in text.replace('\n', ';').split(';') if each.strip()]
    for piece in pieces:
        span, colon, size = piece.rpartition(':')
        size = size.strip()
        size = (size[:-2] if size.lower().endswith('db') else size).strip()
        try:
            low, high = (0.0, None) if not colon else (
                float(end) for end in span.lower().replace('hz', '').replace(' to ', '-').split('-'))
            decibels = float(size)
        except ValueError:
            raise Needs(f'{piece!r} is not an allowance: type one number of dB for every band, such as '
                        '"3", or a band to a line, such as "20-100: 3"', 'allowance') from None
        if not np.isfinite(decibels) or not 0.0 <= decibels <= 40.0:
            raise Needs(f'{piece!r}: an allowance is from 0 to 40 dB. A level is lowered as a margin '
                        'under zero, which a person accepts', 'allowance')
        if high is not None and not 0.0 <= low < high < np.inf:
            raise Needs(f'{piece!r}: a band goes from a lower frequency to a higher one', 'allowance')
        out.append({'low': float(low), 'high': high, 'decibels': decibels})
    if any(each['high'] is None for each in out) and len(out) > 1:
        raise Needs('one number is the allowance of every band: type that alone, or a band to a line',
                    'allowance')
    out.sort(key=lambda each: each['low'])
    for below, above in itertools.pairwise(out):
        if below['high'] > above['low']:
            raise Needs(f'{cm.span_said(below["low"], below["high"])} and '
                        f'{cm.span_said(above["low"], above["high"])} overlap: one allowance to a line',
                        'allowance')
    return out


def said(bands: Sequence[Mapping[str, Any]]) -> str:
    """The allowance in words."""
    if len(bands) == 1 and bands[0]['high'] is None:
        return f'{bands[0]["decibels"]:g} dB in every band'
    return ', '.join(f'{each["decibels"]:g} dB {cm.span_said(each["low"], each["high"])}'
                     for each in bands)


def decibels_at(bands: Sequence[Mapping[str, Any]], frequency: Any) -> np.ndarray:
    """What is added at each frequency, dB: none outside the bands, and the more where two meet."""
    f = np.asarray(frequency, dtype=float)
    out = np.zeros(f.shape)
    for each in bands:
        top = np.inf if each['high'] is None else each['high']
        here = (f >= each['low']) & (f <= top)
        out[here] = np.maximum(out[here], each['decibels'])
    return out


def least_in(bands: Sequence[Mapping[str, Any]], low: float, high: float) -> float:
    """The least that is added anywhere from `low` to `high` Hz, dB."""
    ends = [low, high, *(end for each in bands for end in (each['low'], each['high'])
                         if end is not None and low < end < high)]
    ends = sorted(set(ends))
    middles = [0.5 * (a + b) for a, b in itertools.pairwise(ends)] or [low]
    return float(decibels_at(bands, middles).min())


# ---- putting it on ------------------------------------------------------------------------------


def on_lines(spec: Any, bands: Sequence[Mapping[str, Any]]) -> Any:
    """A copy of a specification of densities, and its limits, raised line by line. A line is raised
    whole, so that each cross term keeps its coherence and its phase."""
    out = copy.deepcopy(spec)
    up = 10.0 ** (decibels_at(bands, spec.abscissa) / 10.0)
    out.ordinate = np.asarray(spec.ordinate) * up
    for key, held in spec.limits.items():
        out.limits[key] = np.asarray(held) * up
    return bands_up(out, bands)


def bands_up(spec: Any, bands: Sequence[Mapping[str, Any]]) -> Any:
    """A specification with each narrow band laid over its floor raised by what its center is given."""
    if held := getattr(spec, 'narrowbands', ()):
        spec.narrowbands = tuple(replace(each, level=each.level * 10.0 ** (
            float(decibels_at(bands, [each.center])[0]) / 10.0)) for each in held)
    return spec


def on_draft(draft: Any, bands: Sequence[Mapping[str, Any]]) -> Any:
    """A sheet of levels at breakpoints raised by band, with a breakpoint at each side of a step."""
    if len(bands) == 1 and bands[0]['high'] is None:
        return draft.scaled_db(bands[0]['decibels'])
    held, asked = _steps(bands, draft.frequencies[0], draft.frequencies[-1])
    for at in asked:
        draft = draft.with_breakpoint(at)
    up = [asked.get(f, float(decibels_at(held, [f])[0])) for f in draft.frequencies]
    return draft._copy(levels=[[v * 10.0 ** (db / 10.0) for v, db in zip(row, up, strict=True)]
                               for row in draft.levels])


def _steps(bands: Sequence[Mapping[str, Any]], first: float, last: float
           ) -> tuple[list[Mapping[str, Any]], dict[float, float]]:
    """(the bands that raise anything between `first` and `last` Hz, {a breakpoint each step of them needs
    there: what it is raised by, dB}). A step is drawn over `STEP`, on its lower side."""
    # a band that ends where the levels begin would raise the first of them, and slope off from it
    held = [each for each in bands if each['low'] < last and (each['high'] is None or each['high'] > first)]
    points: dict[float, float] = {}
    for edge in sorted({end for each in held for end in (each['low'], each['high'])
                        if end is not None and first < end < last}):
        below, above = (float(decibels_at(held, [edge * by])[0]) for by in (1.0 - 1e-9, 1.0 + 1e-9))
        if below == above:
            continue
        # the higher side keeps all of its band
        away = edge * (1.0 - STEP) if below < above else edge * (1.0 + STEP)
        points |= {edge: max(below, above), **({away: min(below, above)} if first < away < last else {})}
    return held, points


def on_history(history: Any, bands: Sequence[Mapping[str, Any]]) -> tuple[Any, list[str]]:
    """(a record against time raised in amplitude, with its marks and what its comment says; how, in
    words). One amount is a factor on every sample. By band it goes through as a map does
    (`core.map_history`): each unbroken run line by line, with no delay."""
    from . import map_history as mh
    from .data import TimeHistory

    out = copy.deepcopy(history)
    if len(bands) == 1 and bands[0]['high'] is None:
        out.ordinate = np.asarray(history.ordinate) * 10.0 ** (bands[0]['decibels'] / 20.0)
        return out, [('every sample is multiplied by one factor, so the shock response, the levels and '
                      'the tones read from it rise by the same decibels')]
    edges = sorted({0.0, *(end for each in bands for end in (each['low'], each['high']))})
    held = SimpleNamespace(inputs=['1'], targets=['1'], bands=[
        {'low': low, 'high': high, 'route': 'direct', 'matrix': np.array([[10.0 ** (float(decibels_at(
            bands, [low + 1.0 if high is None else 0.5 * (low + high)])[0]) / 20.0) - 1.0]])}
        for low, high in [*itertools.pairwise(edges), (edges[-1], None)]])
    rate = float(history.sample_rate)
    marks = [each.bounds(rate) for each in history.shocks or ()]
    values = np.array(history.ordinate)
    in_taper, short = False, 0
    # a channel at a time: what is masked of one is no gap in another
    for row in range(len(values)):
        mapped = mh.through_history(held, TimeHistory(
            history.abscissa, values[row:row + 1], response_dof=['1Z+']), marks)
        values[row] += np.where(np.isfinite(mapped.ordinate[0]), mapped.ordinate[0], 0.0)
        in_taper, short = in_taper or mapped.in_taper, short + mapped.short
    out.ordinate = values
    how = [(f'what is added goes on line by line, with no delay; two bands are blended over {mh.EDGE:.3g} '
            'octave where they meet, and at the ends of an unbroken run what is added is tapered')]
    if in_taper:
        how.append('a marked event is in such a taper, and is raised by less there')
    if short:
        how.append(f'{count_of(short, "run")} too short to raise by band stay as they were')
    return out, how


def on_tones(tones: Any, bands: Sequence[Mapping[str, Any]]) -> Any:
    """Tones with each amplitude, and each limit on one, raised by what its frequency is given; the
    phases stay. A tone that sweeps through the end of a band has breakpoints added there, so that it is
    raised in the band and nowhere else."""
    from .sine import SineSweepSpecification

    return SineSweepSpecification([_raised(tone, bands) for tone in tones.tones], tones.response_dof,
                                  tones.ordinate_dim, tones.ordinate_unit, tones.comment)


def raises(spec: Any, bands: Sequence[Mapping[str, Any]], span: tuple[float, float]) -> bool:
    """Whether an allowance adds anything to a specification that holds `span` Hz: to a tone of it, where
    it holds tones."""
    spans = [(float(tone.frequency.min()), float(tone.frequency.max()))
             for tone in getattr(spec, 'tones', None) or ()]
    return any(decibels_at(bands, [first, last]).any() if spans and _held(first, last) else
               any(each['decibels'] > 0.0 for each in _steps(bands, first, last)[0])
               for first, last in spans or [span])


def _held(first: float, last: float) -> bool:
    """Whether a tone holds one frequency, which is in a band from its end on."""
    from .sine import DWELL_SPAN

    return last - first <= DWELL_SPAN * first


def _raised(tone: Any, bands: Sequence[Mapping[str, Any]]) -> Any:
    """A tone raised by band. A breakpoint added is on the tone's own curve, at the time the tone sweeps
    through it, so every segment keeps its rate and the tone its duration."""
    from .sine import LINEAR, SineTone

    first, last = float(tone.frequency.min()), float(tone.frequency.max())
    held, asked = _steps(bands, first, last)
    if _held(first, last):              # one level, though a dwell is written as a sweep over a hair
        most = float(decibels_at(bands, [first, last]).max())
        held, asked = [{'low': 0.0, 'high': None, 'decibels': most}], {}
    # each breakpoint, those added with them: the segment it is on with the share of it swept, and its Hz
    at, frequency, kept = [0.0], [float(tone.frequency[0])], []
    for k, (a, b) in enumerate(itertools.pairwise(map(float, tone.frequency))):
        inside = [each for each in asked if min(a, b) * (1.0 + 1e-9) < each < max(a, b) * (1.0 - 1e-9)]
        inside.sort(reverse=b < a)
        at += [*(k + float((f - a) / (b - a) if tone.segment_type[k] == LINEAR
                           else np.log(f / a) / np.log(b / a)) for f in inside), k + 1.0]
        frequency += [*inside, b]
        kept += [k] * (len(inside) + 1)

    def along(values: Any) -> np.ndarray:
        return np.stack([np.interp(at, np.arange(len(column)), column) for column in np.asarray(values).T],
                        axis=1)

    up = [asked.get(f, float(decibels_at(held, [f])[0])) for f in frequency]
    factor = (10.0 ** (np.asarray(up) / 20.0))[:, None]
    return SineTone(tone.name, tone.start_time, frequency, along(tone.amplitude) * factor,
                    tone.segment_type[kept], tone.segment_rate[kept], along(tone.phase),
                    **{key: along(each) * factor for key, each in tone.limits.items()})


# ---- the maps behind, and what is known of their error ------------------------------------------


def maps_behind(objects: Mapping[str, Any], record: DerivationRecord) -> tuple[list[str], list[Any]]:
    """(the maps to a component a derivation's records came through, by the names they have now; the
    steps they came through). An environment for one axis rests on the component's."""
    from .component_environment import mapped_sources

    steps = [(record, step) for step in record.steps]
    called, event = record.aliases.get(record.environment, record.environment), record.event
    current: set[str] | None = None
    while (life := objects.get(called)) is not None and getattr(life, 'rests_on', None) is not None:
        held = next((each for each in life.events if each['name'] == event), None)
        if held is None or 'original' not in held:
            break
        if 'axis' not in life.rests_on:
            current = {life.rests_on['map']['name'], *(
                source['mapped']['map'] for source in mapped_sources(objects, called, held).values())}
            break
        called, event = life.rests_on['environment'], held['original']['event']
        steps += [(each, step) for _name, each in _records(objects, called) if each.event == event
                  for step in each.steps]
    names, through = [], []
    for of, step in steps:
        for read in step['reads']:
            name = of.aliases.get(read['name'], read['name'])
            if read.get('param') == 'map' and isinstance(objects.get(name), cm.ComponentMap) and (
                    current is None or name in current):
                names.append(name)
                through.append(step)
    return list(dict.fromkeys([*names, *sorted(name for name in current or () if isinstance(
        objects.get(name), cm.ComponentMap))])), through


def errors(held: cm.ComponentMap, name: str, low: float, high: float,
           steps: Iterable[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """What is known of a map's error from `low` to `high` Hz, an octave at a time of each of its bands.

    Each is a dict of `map`, `low`, `high`, `route`; the last check against each lab test, `check_median_db`
    and `check_worst_db` over the check points with `check_at` and `checked_with`; `left_out_db`, the worst
    gauge with it left out, and `left_out_at`; `share`, the least of any record's motion the band carries; `gain`, how
    much an error at the gauges is raised at the target it is raised most at, `gain_at`; `allowed_db`, the
    error the check allowed; and `measured_db`, the larger of the two errors measured. None where nothing
    says."""
    shares = [each for step in steps for entry in step.get('quality', ())
              for each in entry.get('share_of_the_field', ()) if each['share'] is not None]
    out = []
    for band in held.bands:
        start, top = max(low, band['low']), high if band['high'] is None else min(high, band['high'])
        if start >= top:
            continue
        for a, b in cm.octaves(start, top):
            out.append(_error_in(held, name, band, a, b, shares))
    return out


def _error_in(held: cm.ComponentMap, name: str, band: Mapping[str, Any], low: float, high: float,
              shares: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def here(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        return [each for each in rows if min(each['high'], high) - max(each['low'], low)
                > 1e-6 * high and each.get('route', band['route']) == band['route']]

    checks = [(check, each) for check, rows in held._checks_here(low, high) for each in here(rows)
              if each['worst_db'] is not None]
    worst = max(checks, key=lambda each: each[1]['worst_db'], default=None)
    alone = band['conditions'].get('left_out_check') or {}
    raised = {target: gain for target, gain in (
        band['conditions'].get('gain_at') or band['conditions'].get('noise_raised') or {}).items()
        if gain is not None and cm.quantity_of(target) == 'acceleration'}
    carried = [each['share'] for each in here(shares)]
    most = max(raised, key=lambda each: raised[each], default=None)
    measured = [each for each in (worst and worst[1]['worst_db'], alone.get('worst_db'))
                if each is not None]
    allowed = [each for each in (*(check['allowed_db'] for check, _band in checks),
                                 alone.get('allowed_db')) if each]
    return {'map': name, 'low': float(low), 'high': float(high), 'route': band['route'],
            'check_median_db': max((each['median_db'] for _check, each in checks
                                    if each.get('median_db') is not None), default=None),
            'check_worst_db': worst and worst[1]['worst_db'],
            'check_at': worst and worst[1]['worst_point'],
            'checked_with': worst and worst[0]['with']['name'],
            'left_out_db': alone.get('worst_db'), 'left_out_at': alone.get('worst_gauge'),
            'share': min(carried, default=None),
            'gain': None if most is None else raised[most], 'gain_at': most,
            'allowed_db': min(allowed, default=None), 'measured_db': max(measured, default=None)}


def added_behind(steps: Sequence[Mapping[str, Any]], name: str) -> list[dict[str, float | None]]:
    """The bands of every allowance the steps put on the object they left as `name`, the last first."""
    out, wanted = [], {name}
    for step in reversed(steps):
        if wanted & {each['name'] for each in step['produced']}:
            wanted |= {each['name'] for each in step['reads']}
            if step['operation'] == ADDS:
                out += typed(step['params']['allowance'])
    return out


def _total(bands: Sequence[Mapping[str, Any]], low: float, high: float) -> float:
    """The allowances of several steps together, the least anywhere in a band, dB."""
    ends = sorted({low, high, *(end for each in bands for end in (each['low'], each['high'])
                                if end is not None and low < end < high)})
    return min(sum(least_in([each], a, b) for each in bands) for a, b in itertools.pairwise(ends))


def finding(rows: Sequence[Mapping[str, Any]], bands: Sequence[Mapping[str, Any]]
            ) -> SpecifyFinding | None:
    """The one look at an error nobody allowed for: with no allowance, where the measured error is over
    what its check allowed; with one, where it is smaller than the measured error. `rows` are `errors`,
    and `bands` those of every allowance added."""
    short = []
    for each in rows:
        if each['measured_db'] is None:
            continue
        given = _total(bands, each['low'], each['high'])
        limit = given if given > 0.0 else each['allowed_db'] or 0.0
        if each['measured_db'] > limit * (1.0 + 1e-9):
            short.append({**each, 'given_db': given})
    if not short:
        return None
    worst = max(short, key=lambda each: each['measured_db'] - each['given_db'])
    where, given = spans_said(short), worst['given_db']
    what = (f'the map to the component was off by up to {worst["measured_db"]:.3g} dB, '
            f'{cm.span_said(worst["low"], worst["high"])}')
    then = (f'and the allowance for it there is {given:.3g} dB' if given > 0.0 else
            'and no allowance was added for it')
    return SpecifyFinding.of(
        'expansion_not_allowed_for', record_name=worst['map'], bands=tuple(runs(short)),
        measured=worst['measured_db'], unit='dB', measure='measured error of the map, at worst',
        limit=given, facts={'allowance': [[each['low'], each['high'], each['decibels']] for each in bands]},
        effect=('The allowance added is less than that' if given > 0.0 else 'No allowance was added for it')
        + ', and the levels may be low by the difference. An error at a check point or at a gauge left out '
          'is not the error at the component, which nothing measured in the field.',
        details={'sheet': f'In {where} {what}, {then}. The error of a map is a bias of one structure, and '
                          'neither the statistic nor the margin stands for it.'})


def of_record(objects: Mapping[str, Any], record: DerivationRecord) -> SpecifyFinding | None:
    """`finding` of a derivation as it stands: None where its records came through no map, before it has
    a level of its own, and once an allowance was added, whose step says it."""
    if any(step['operation'] == ADDS for step in record.steps):
        return None
    names, steps = maps_behind(objects, record)
    levels = [objects.get(record.aliases.get(each['name'], each['name'])) for step in record.steps
              if step['stage'] in ('combine', 'shape', 'margin_duration') for each in step['produced']
              ] if names else []
    spans = [span for each in levels if (span := span_of(each)) is not None]
    if not spans:
        return None
    low, high = min(each[0] for each in spans), max(each[1] for each in spans)
    return finding([row for name in names for row in errors(objects[name], name, low, high, steps)], [])


def span_of(obj: Any) -> tuple[float, float] | None:
    """The band an object's levels are over, Hz; None for one with no level against frequency."""
    from . import map_history as mh

    if type(obj).__name__ == 'TimeHistory':
        held = mh.held_by(obj)
        return (held[0], held[1]) if held else (1.0 / float(np.ptp(obj.abscissa)), 0.5 * float(obj.sample_rate))
    if type(obj).__name__ == 'SineSweepSpecification':
        f = np.concatenate([np.atleast_1d(tone.frequency) for tone in obj.tones])
        return float(f.min()), max(float(f.max()), float(f.min()) * (1.0 + 1e-6))
    f = np.asarray(getattr(obj, 'abscissa', ()), dtype=float)
    f = f[f > 0.0] if f.ndim == 1 else f[:0]
    return (float(f[0]), float(f[-1])) if f.size > 1 and hasattr(obj, 'ordinate') else None


#: what a rung of the ladder is called, by the stage its step is at
_RUNGS = {'combine': 'environment', 'shape': 'profile'}


def ladder_of(objects: Mapping[str, Any], record: DerivationRecord, name: str) -> list[dict[str, Any]]:
    """`mission.ladder` of what a record's steps left as `name`: the limit, the profile, the allowance
    for the map's error, the margin and the compression, each from the last step of its kind. Empty
    where the first of them is gone or is no spectral density."""
    from .mission import ladder, margins_and_floors

    now = {then: called for then, called in record.aliases.items()}
    was = {called: then for then, called in now.items()}.get(name, name)
    held: dict[str, Any] = {}
    steps = record.steps
    for k in range(len(steps) - 1, -1, -1):
        step = steps[k]
        if was not in {each['name'] for each in step['produced']}:
            continue
        # one raised by hand with nothing else changed is a margin too
        rung = ('allowed' if step['operation'] == ADDS else
                'margined' if step['reads'] and len(margins_and_floors(steps[:k + 1], was)[0]) > len(
                    margins_and_floors(steps[:k], step['reads'][0]['name'])[0]) else
                'shortened' if step['stage'] == 'margin_duration' else _RUNGS.get(step['stage'], ''))
        made = objects.get(now.get(was, was))
        if rung and type(made).__name__ in ('Psd', 'Specification'):
            held.setdefault(rung, made)
        reads = [each['name'] for each in step['reads']]
        if step['stage'] == 'combine' or not reads:
            break
        was = reads[0]
    if not held:
        return []
    first = held.pop('environment', None) or held.pop('profile', None)
    try:
        return [] if first is None else ladder(first, **held)
    except ValueError:
        return []


__all__ = ['ADDS', 'STEP', 'added_behind', 'bands_up', 'decibels_at', 'errors', 'finding', 'ladder_of',
           'least_in', 'maps_behind', 'of_record', 'on_draft', 'on_history', 'on_lines', 'on_tones', 'said',
           'span_of', 'typed']
