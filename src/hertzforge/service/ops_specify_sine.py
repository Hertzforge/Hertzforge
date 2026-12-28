"""Swept sine events in the Specify workspace, from amplitudes against frequency to the
specification a sine test is seeded from (`core.sine_environment`).

A limit and a profile are objects of the project as levels against frequency, so either can be
looked at, plotted and started from. What a profile's stretches hold constant and what notched it
are in the recipe of the object and in the step (`_profile_of`). Only Set Sweep makes a
specification: a level with no sweep rate is not one."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import persons_notches as pn
from hertzforge.core import sine_environment as sn
from hertzforge.core import sine_profile as sp
from hertzforge.core import sweep_reach as reach
from hertzforge.core.canonical import digest
from hertzforge.core.ranges import hertz, lasting
from hertzforge.core.sine import SineLevel, SineLevelSet, SineSweepSpecification
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import count_of, joined
from hertzforge.units import dimension_of

from . import acting, stated_band
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .made_names import after, of_several
from .ops_environment import INSIDE, step_of
from .ops_generate import FREQUENCY
from .ops_sine_shock import _positive
from .ops_specify import (
    ADDERS,
    CONFIDENCE,
    COVERAGE,
    SIGMA,
    STATISTIC,
    WEIGHTS,
    K,
    typed_dof,
    written_elsewhere,
)
from .ops_specify_random import (
    ALLOWED,
    one_alone,
    put_findings,
    record_count,
    source_terms,
    statistic_kept,
    statistic_preset,
    term_presets,
)
from .ops_specify_shock import MOST_OVER_DB
from .parsing import both_ends, in_order
from .protocol import bad_request, core_refusals, of_param, refused
from .sine_answers import (
    LIMIT_OP,
    MARGIN_OP,
    NOTCH_OP,
    SHAPE_OP,
    SWEEP_OP,
    carried,
)
from .stated_terms import accepted_only, applied, below_zero, marked
from .step_facts import HOLES_OUTSIDE, holes_said
from .typed_units import quantity
from .waterfalls import unit_text
from .whole_steps import all_whole

SOURCE = Param('source', 'Amplitude against frequency', 'enum',
               options_from='objects:sine_level|sine_level_set|sine_sweep_specification')
MORE = Param('more', 'With (blank: the first alone)', 'string', default='', multiline=True)
AMPLITUDE = Param('amplitude', 'Amplitudes of a table that does not say', 'enum', default='stated', options=(
    Option('stated', 'Not known: say so and stop'), Option('peak', 'Peak'),
    Option('rms', 'RMS'), Option('peak to peak', 'Peak to peak')))
LOW = Param('band_low', 'Limit from (0: the band every source covers)', 'number', default=0.0,
            unit='Hz', min=0.0, step=1.0)
HIGH = Param('band_high', 'Limit to (0: the band every source covers)', 'number', default=0.0,
             unit='Hz', min=0.0, step=10.0)
DOF = Param('dof', 'Written at DOF (blank: the source\'s)', 'string', default='',
            required_when='the source is of more than one channel')

IN_SHAPE = 'Written at DOF in Shape Sine Profile'

LIMIT = Param('limit', 'Sine limit or table', 'enum', options_from='objects:sine_level')
SHAPES = {'dva': tuple(sp.POWERS), 'da': ('displacement', 'acceleration'),
          'va': ('velocity', 'acceleration'), 'a': ('acceleration',)}
SHAPE = Param('shape', 'Hold constant', 'enum', default='dva', options=(
    Option('dva', 'Displacement, then velocity, then acceleration, as low as the limit allows'),
    Option('da', 'Displacement, then acceleration, as low as the limit allows'),
    Option('va', 'Velocity, then acceleration, as low as the limit allows'),
    Option('a', 'Acceleration, as low as the limit allows'),
    Option('typed', 'The segments typed below')))
SEGMENTS = Param('segments', 'Segments, one a line', 'string', default='', multiline=True,
                 shown_with=('shape', 'typed'), required_when='the segments are typed',
                 reads='each level has its unit and a displacement its convention, as in '
                       '"5 to 14 Hz: 0.2 in peak to peak"; without a frequency the crossover '
                       'is worked out')

PROFILE = Param('source', 'Sine profile', 'enum', options_from='objects:sine_level')
MARGIN = Param('margin_db', 'Margin', 'number', default=0.0, unit='dB', min=-40.0, max=40.0,
               step=1.0, required_when='no earlier step of the derivation says it')
WHY = Param('why', 'Why', 'string', default='')
REASON = Param('why', 'Reason for the notch', 'string', default='',
               required_when='a notch is made: the record keeps it')
HOW = Param('how', 'Notch', 'enum', default='response', options=(
    Option('response', 'To hold a response limit'), Option('hand', 'By hand')))
CENTER = Param('center_hz', 'Center', 'number', default=0.0, unit='Hz', min=0.0, step=1.0,
               shown_with=('how', 'hand'), required_when='a notch is made by hand')
WIDTH = Param('width_hz', 'Width of its floor', 'number', default=0.0, unit='Hz', min=0.0,
              step=1.0, shown_with=('how', 'hand'), required_when='a notch is made by hand')
DEPTH = Param('depth_db', 'Depth', 'number', default=0.0, unit='dB', min=0.0, max=60.0, step=1.0,
              shown_with=('how', 'hand'), required_when='a notch is made by hand')
SIDES = Param('sides_db_per_octave', 'Slope of its sides, in each octave', 'number', unit='dB',
              default=sn.SIDES_DB_PER_OCTAVE, min=1.0, max=200.0, step=6.0,
              shown_with=('how', 'hand'))
FUNCTION = Param('function', 'Frequency response, limited channel to control', 'enum', default='',
                 options_from='objects:frf', shown_with=('how', 'response'),
                 required_when='a response limit is held')
CHANNEL = Param('channel', 'Limited channel (blank: the only one)', 'string', default='',
                shown_with=('how', 'response'))
RESPONSE = Param('response_limit', 'Response limit, peak', 'number', default=0.0, min=0.0,
                 unit='m/s²', quantity='acceleration', shown_with=('how', 'response'),
                 required_when='a response limit is held')

RATE = Param('rate', 'Sweep rate, with its unit', 'string', default='',
             required_when='no earlier step of the derivation says it',
             reads='the unit is typed: "2 oct/min" or "1 Hz/s"')
DIRECTION = Param('direction', 'Sweep', 'enum', default='up', options=(
    Option('up', 'Up'), Option('down', 'Down'), Option('both', 'Up and back down')))
SWEEPS = Param('sweeps', 'Sweeps at full level, up and back is 2 (0: not stated)', 'integer',
               default=0, min=0, max=100000, step=1)
ALARM = Param('alarm_db', 'Tolerance, alarm either way (0: not stated)', 'number', default=0.0,
              unit='dB', min=0.0, max=40.0, step=0.5)
ABORT = Param('abort_db', 'Tolerance, abort either way (0: not stated)', 'number', default=0.0,
              unit='dB', min=0.0, max=40.0, step=0.5)
FREQUENCY_PERCENT = Param('frequency_percent', 'Tolerance on frequency, either way (0: not stated)',
                          'number', default=0.0, unit='%', min=0.0, max=50.0, step=0.5)
FREQUENCY_HZ = Param('frequency_hz', 'Or this much, where it is wider (0: none)', 'number',
                     default=0.0, unit='Hz', min=0.0, max=100.0, step=0.1)
ARTICLE_Q = Param('article_q', 'Highest Q of the test article (0: not known)', 'number', default=0.0,
                  min=0.0, max=10000.0, step=5.0)

LEVEL = v.axis('Amplitude, peak', unit_text('acceleration'), 'log')
#: a law by its unit as a person types it
_LAWS = {'oct/min': 'log', 'octave/min': 'log', 'octaves/min': 'log', 'octaves/minute': 'log',
         'octave/minute': 'log', 'octaves per minute': 'log', 'octave per minute': 'log',
         'oct per min': 'log', 'hz/s': 'linear', 'hz/sec': 'linear', 'hz per second': 'linear'}
_UNIT = {'log': 'oct/min', 'linear': 'Hz/s'}
_NUMBER = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
_CONVENTIONS = {'peak to peak': 'peak to peak', 'pk-pk': 'peak to peak', 'p-p': 'peak to peak',
                'pk to pk': 'peak to peak', 'double amplitude': 'peak to peak',
                'da': 'peak to peak', 'peak': 'peak', 'pk': 'peak', '0-pk': 'peak', 'rms': 'rms'}
_SEGMENT = re.compile(
    rf'^(?:(?P<low>{_NUMBER})?\s*(?:Hz)?\s*(?:to|-|–)\s*(?P<high>{_NUMBER})?\s*(?:Hz)?\s*:)?'
    rf'\s*(?P<value>{_NUMBER})\s*(?P<unit>[^\s\d.]\S*)'
    rf'(?:\s+(?P<said>{"|".join(map(re.escape, _CONVENTIONS))}))?\s*$', re.IGNORECASE)


def _hash(f: Any, levels: Any) -> str:
    return digest([[float(f'{x:.12g}') for x in np.ravel(np.real(each))] for each in (f, levels)])


def _profile_of(project: Any, name: str) -> tuple[sn.Profile, list[str]]:
    """A level against frequency as a profile, and the DOFs it is written at. What its stretches
    hold and what notched it are its recipe's, while the levels are still those it was made
    with; a table, a limit or one edited since has its points and no more."""
    data = project[name]
    with core_refusals():
        curves = sn.curves_of(data, name, _factor(data, name, 'stated'))
    if any(c.frequency.shape != curves[0].frequency.shape
           or not np.allclose(c.level, curves[0].level, rtol=1e-9) for c in curves):
        raise refused(f'{name} has a level for each of {count_of(len(curves), "record")}; take one limit over '
                      'them with Sine Limit first')
    held = (project.provenance.get(name) or {}).get('params', {})
    said = held if held.get('levels') == _hash(data.abscissa, data.ordinate) else {}
    return sn.Profile(curves[0].frequency, curves[0].level, copy.deepcopy(said.get('segments', [])),
                      copy.deepcopy(said.get('notches', []))), [c.dof for c in curves]


def one_control(name: str, dofs: Sequence[str], where: str) -> list[str]:
    """The one control an object is for. Several are refused: this route has one control per axis,
    and levels for several would be tested as if one control held them all."""
    found = list(dict.fromkeys(dofs))
    if len(found) > 1:
        raise refused(f'{name} is for {count_of(len(found), "control")}, {first_few(found)}, and a '
                      'swept sine specification here is for one control per axis. Name one under '
                      f'"{where}", and derive each of the others as an event of its own',
                      detail=of_param('source' if where == IN_SHAPE else 'dof'))
    return found


def _factor(data: Any, name: str, given: str) -> float:
    """What takes the numbers of a source to a peak: one, but for a table that did not say, whose
    numbers a person says."""
    if not any(sn.UNSTATED in str(each) for each in getattr(data, 'comment', None) or ()):
        return 1.0
    if given == 'stated':
        raise refused(f'{name} does not say whether its amplitudes are peak, RMS or peak to peak. '
                      f'Say which under "{AMPLITUDE.label}" in Sine Limit',
                      detail=of_param('amplitude'))
    return sn.TO_PEAK[given]


def _kept(project: Any, step: Any, source: str, name: str, profile: sn.Profile,
          dofs: Sequence[str], verb: str, comment: str, **more: Any) -> str:
    """Add a profile to the project with its recipe, which holds what its points do not."""
    made = SineLevel(profile.frequency, np.tile(profile.level, (len(dofs), 1)),
                     response_dof=list(dofs), ordinate_dim=['acceleration'] * len(dofs),
                     comment=[comment] * len(dofs))
    added = project._derive(source, made, name, recipe=(verb, {
        **more, 'segments': profile.segments, 'notches': profile.notches,
        'levels': _hash(made.abscissa, made.ordinate)}))
    step.produced.append(added)
    return added


def _keys(profile: sn.Profile) -> dict[str, Any]:
    """What a sheet says of a profile (`report.derivation`): SI, peak."""
    return {'band_hz': list(profile.band), 'segments': copy.deepcopy(profile.segments),
            'crossovers_hz': profile.crossovers(), 'peaks': profile.peaks(),
            'notches': copy.deepcopy(profile.notches)}


def _segment_rows(profile: sn.Profile) -> dict[str, Any]:
    return v.table('Segments', ('From [Hz]', 'To [Hz]', 'Held constant', 'Level'), [
        [f'{each["low_hz"]:.4g}', f'{each["high_hz"]:.4g}', each['quantity'].capitalize(),
         _said_level(each['quantity'], each['level'])] for each in profile.segments])


def _said_level(quantity_: str, level: float) -> str:
    """A level in the display unit; a displacement peak to peak, as test documents write it."""
    from .display_units import words_in

    twice = quantity_ == 'displacement'
    unit, factor = words_in('length' if twice else quantity_)
    return f'{level * (2.0 if twice else 1.0) * factor:.4g} {unit} peak' + ' to peak' * twice


def _notch_rows(notches: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return v.table('Notches', ('From [Hz]', 'To [Hz]', 'Deepest at [Hz]', 'Depth [dB]', 'Made',
                               'Reason', 'By'), [
        [f'{each["low_hz"]:.4g}', f'{each["high_hz"]:.4g}', f'{each["deepest_hz"]:.4g}',
         f'{each["deepest_db"]:.2f}', 'By hand' if each['kind'] == 'hand' else
         f'To hold {each["channel"]} to {_said_level("acceleration", each["limit"])}',
         each['reason'], each['by']] for each in notches])


def _peak_rows(profile: sn.Profile) -> list[dict[str, Any]]:
    return [v.row(f'Largest {name}', _said_level(name, level), None, 'info')
            for name, level in profile.peaks().items()]


# ---- the limit -----------------------------------------------------------------------------


def _names(project: Any, params: Mapping[str, Any]) -> list[str]:
    names = [params['source'], *(line.strip() for line in params['more'].split('\n')
                                 if line.strip())]
    for name in names:
        if name not in project or not isinstance(project[name], (
                SineLevel, SineLevelSet, SineSweepSpecification)):
            raise refused(f'{name!r} is not an amplitude against frequency in the project')
    if len(set(names)) < len(names):
        raise refused('a source is named twice')
    return names


def _said_bands(bands: Sequence[Sequence[float]]) -> str:
    """Bands, or frequencies as bands of no width, in words: each end rounded away from the band,
    so that a limit typed to it or from it is beside the band."""
    return ', '.join(hertz(*each, 1).removesuffix(' Hz') for each in bands) + ' Hz'


def _holes_beside(curve: sn.SineCurve, over: tuple[float, float]
                  ) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """The bands missing inside a source that the limit's own band has any of, and the others."""
    inside = [each for each in curve.holes if each[0] < over[1] * (1.0 - 1e-9)
              and each[1] > over[0] * (1.0 + 1e-9)]
    return inside, [each for each in curve.holes if each not in inside]


def _over_curves(curves: list[sn.SineCurve], per_record: list[str],
                 band: tuple[float, float] | None, over: tuple[float, float],
                 dofs: list[str]) -> list[SpecifyFinding]:
    """What the limit does not have of the sources: the ones short of the band asked, bands
    missing inside one within `over`, the band the limit is taken over, and different channels in
    one limit."""
    record = {c.label: name for c, name in zip(curves, per_record, strict=True)}
    dof = {c.label: c.dof for c in curves}
    found = [SpecifyFinding.of(
        'curve_short_of_band', record_name=record[label], channel_name=dof[label] or None,
        bands=((low, high),) if high > low else (), measured=100.0 * float(
            np.log(high / low) / np.log(last / first)), unit='%',
        measure=f'of the octaves from {hertz(first, last)} are covered',
        facts={'covers_hz': [low, high], 'of_hz': [first, last]},
        effect=f'It covers {hertz(low, high, -1)} of it. The limit is over the band every '
               'source covers, and says nothing past it.')
        for label, low, high, first, last in sn.short_of(curves, band)
        # a tracked level begins a cycle into its sweep: less than a line of the limit says nothing
        if max(low / first, last / high) > 2.0 ** (1.0 / sn.PER_OCTAVE)]
    found += [SpecifyFinding.of(
        'curve_with_hole', record_name=record[c.label], channel_name=c.dof or None,
        bands=tuple(holes), facts={'missing_hz': holes, 'limit_hz': list(over)},
        effect=f'It has no level over {_said_bands(holes)}. The limit '
        'takes a straight line between the levels on either side; a resonance there is not in '
        'it.') for c in curves if (holes := _holes_beside(c, over)[0])]
    if len(dofs) > 1:
        found.append(SpecifyFinding.of(
            'channels_as_one', channel_name=', '.join(dofs), facts={'channels': dofs},
            effect='One level is specified for all of them. Take a limit for each unless they are '
                   'places on one mounting that is to have one level.'))
    return found


def limit_sines(project: Any, params: Resolved) -> list[dict]:
    """`project.limit_sines`: the largest, or a statistical limit, of several amplitudes against
    frequency, in decibels of acceleration (`core.sine_environment.gather`)."""
    names = _names(project, params)
    params, taken = carried(project, params, LIMIT_OP, (
        AMPLITUDE, STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, LOW, HIGH, DOF), names)
    both_ends(params, LOW, HIGH)
    in_order(params['band_low'], params['band_high'], LOW.called,
             HIGH.called)
    dof = typed_dof(params, names[0])
    curves, per_record, asked = [], [], False
    for name in names:
        data = project[name]
        levels = data.levels if isinstance(data, SineLevelSet) else [data]
        if len(levels) != 1:
            raise refused(f'{name} has {count_of(len(levels), "tone")}, and a sweep is one')
        factor = _factor(levels[0], name, params['amplitude'])
        asked = asked or any(sn.UNSTATED in str(each) for each in
                             getattr(levels[0], 'comment', None) or ())
        with core_refusals():
            found = sn.curves_of(levels[0], name, factor)
        curves += found
        per_record += [name] * len(found)
    notes = []
    if params['amplitude'] != 'stated' and not asked:
        raise refused(f'"{AMPLITUDE.label}" is {params["amplitude"]}, and every source says what '
                      'it is; leave it at Not known')
    if asked:
        notes.append(f'A table that does not say what its amplitudes are was taken as '
                     f'{params["amplitude"].replace("rms", "RMS")}, as stated here.')
    params, alone = one_alone(params, len(curves))
    notes += alone
    terms = source_terms(project, params, names,
                         params['statistic'] in ('envelope', 'distribution_free'))
    params = terms.recorded(params)
    settings: dict[str, Any] = {'statistic': params['statistic'], 'coverage': params['coverage'],
                                'confidence': params['confidence']}
    if params['statistic'] == 'mean_k':
        settings['k'] = params['k']
    if params['statistic'] in ('tolerance', 'mean_k') and params['sigma_db'] > 0.0:
        settings['sigma_db'] = params['sigma_db']
    stated = stated_band.lowest_stated(project, params['derivation'])
    first, last = (max(float(c.frequency[0]) for c in curves),
                   min(float(c.frequency[-1]) for c in curves))
    if stated is not None and not params['band_low'] and first < stated[0] < last:
        params = params.unsent('band_low', stated[0]).unsent('band_high', last)
        notes.append(stated_band.taken_from(stated))
    from hertzforge.core.profile_shape import sourced_limit

    with step_of(project, 'project.limit_sines', params, 'combine',
                 {'source': names[:1], 'more': names[1:]}) as step:
        step.chosen = taken.chosen
        with core_refusals():
            band = (params['band_low'], params['band_high']) if params['band_low'] else None
            held = sn.gather(curves, band, [terms.adder_db.get(name, 0.0) for name in per_record])
            limit = sourced_limit(held, sources=per_record, adder_db=terms.adder_db,
                                  weight=terms.weight, **settings)
        count, need, found = record_count(limit, terms, per_record, params['coverage'],
                                          params['confidence'])
        dofs = sorted({c.dof for c in curves if c.dof})
        over = (float(limit.frequencies[0]), float(limit.frequencies[-1]))
        outside: dict[str, list[dict[str, Any]]] = {}
        for name, curve in zip(per_record, curves, strict=True):
            if missing := _holes_beside(curve, over)[1]:
                outside.setdefault(name, []).append(
                    {'channel': curve.dof, 'missing_hz': [list(each) for each in missing]})
        found = [*found, *written_elsewhere(names[0], dof, dofs), *terms.found, *_over_curves(
            curves, per_record, band, over, dofs)]
        found += stated_band.under_it(project, params['derivation'], names[0], limit.frequencies,
                                      len(curves), limit.levels, 20.0)
        added = _kept(project, step, names[0],
                      of_several(project, names, 'Sine Limit', params['derivation']),
                      sn.Profile(limit.frequencies, limit.levels),
                      [dof or (dofs[0] if len(dofs) == 1 else '')], 'limit_sines',
                      f'{limit.describe()}, from {", ".join(names)}', sources=names[1:])
        step.presets = [statistic_preset(limit), *term_presets(terms)]
        step.quality = [{'record': name, 'applied': applied(terms.weight.get(name, 1.0),
                                                            terms.adder_db.get(name, 0.0)),
                         **({HOLES_OUTSIDE: outside[name]} if name in outside else {})}
                        for name in names]
        step.quality[0]['limit'] = [statistic_kept(limit)]
        if len(dofs) > 1:
            step.quality[0]['channels_pooled'] = {
                each: sum(c.dof == each for c in curves) for each in dofs}
        put_findings(step, names[0], found)
        step.note = '; '.join([limit.describe(), *notes, *terms.notes, *limit.notes,
                               *(f'{name}: {holes_said(each)}' for name, each in outside.items()),
                               *filter(None, [taken.note()])])
    rows = [v.row('Added', added, None, 'info'),
            v.row('Limit', limit.describe(), None, 'info'),
            v.row('From', float(limit.frequencies[0]), 'Hz', 'info'),
            v.row('To', float(limit.frequencies[-1]), 'Hz', 'info'),
            v.row('Records', f'{len(curves)}', None, 'info'),
            v.row('Records needed', f'{need}', None, 'warn' if count < need else 'pass')]
    rows += v.notes([each.describe() for each in found], 'warn')
    rows += v.notes([*notes, *terms.notes, *limit.notes])
    return [v.spectrum(f'{added} over {count_of(len(curves), "record")}', FREQUENCY,
                       LEVEL, [*(_positive(c.label, 'measured', c.frequency[inside], c.level[inside])
                                 for c in curves if (inside := (c.frequency >= over[0]) & (
                                     c.frequency <= over[1])).any()),
                               _positive('Limit', 'limit', limit.frequencies, limit.levels)],
                       link='frequency'),
            v.reading('Sine limit', rows), *taken.views()]


# ---- the shape -----------------------------------------------------------------------------


def _segments(text: str) -> list[sp.ProfileSegment]:
    """The segments of a text, one a line."""
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    if not lines:
        raise refused(f'"{SEGMENTS.label}" is blank; type a segment a line, as in "5 to 14 Hz: '
                      '0.2 in peak to peak"', detail=of_param('segments'))
    out = []
    for line in lines:
        found = _SEGMENT.match(line)
        if found is None:
            raise refused(f'{line!r} is not a segment; type its frequencies, its level and its '
                          'unit, as in "5 to 14 Hz: 0.2 in peak to peak" or "2 g"',
                          detail=of_param('segments'))
        unit = found['unit']
        try:
            what = dimension_of(unit)
        except ValueError:
            what = ''
        what = sn.QUANTITIES.get(what, what)
        if what not in sp.POWERS:
            raise refused(f'{line!r} is in {unit!r}, which is no unit of displacement, velocity '
                          'or acceleration')
        said = _CONVENTIONS.get((found['said'] or '').lower())
        if what == 'displacement' and said is None:
            raise refused(f'{line!r} does not say whether the displacement is peak or peak to '
                          'peak; type it after the unit', detail=of_param('segments'))
        value = float(found['value']) * sn.TO_PEAK[said or 'peak']
        ends = {'start': None if found['low'] is None else float(found['low']),
                'end': None if found['high'] is None else float(found['high'])}
        with core_refusals():
            out.append(sp.displacement(value, unit, 'peak', **ends) if what == 'displacement' else
                       getattr(sp, what)(value, unit, **ends))
    return out


def shape_sine(project: Any, params: Resolved) -> list[dict]:
    """`project.shape_sine`: a profile of constant displacement, velocity and acceleration over a
    limit and nowhere under it, with the crossovers worked out."""
    from dataclasses import replace

    params, taken = carried(project, params, SHAPE_OP, (SHAPE, SEGMENTS, DOF))
    name, typed, unused = params['limit'], params['shape'] == 'typed', ''
    not_used = (f'"{SEGMENTS.label}" was not used: "{SHAPE.label}" is '
                f'"{next(o.label for o in SHAPE.options if o.value == params["shape"])}"')
    if params['segments'].strip() and not typed and SHAPE.name in params.given:
        unused = not_used
        params = params.unsent('segments')
    if params['segments'].strip() and not typed:
        raise refused(f'"{SEGMENTS.label}" is used with "{SHAPE.options[-1].label}" under '
                      f'"{SHAPE.label}"; choose it there, or clear the segments',
                      detail=of_param('shape'))
    written = typed_dof(params, name)
    with step_of(project, 'project.shape_sine', params, 'shape', {'limit': [name]}) as step:
        step.chosen = taken.chosen
        if step.again is not None and not typed:
            # a form that hides the field sends nothing of what was typed there before
            was = project[params['derivation']].steps[step.again]['params']
            if was.get('shape') == 'typed' and (was.get('segments') or '').strip():
                unused = not_used
        under, dofs = _profile_of(project, name)
        elsewhere = written_elsewhere(name, written, dofs)
        dofs = [written] if written else one_control(name, dofs, DOF.called)
        with core_refusals():
            if typed:
                parts = _segments(params['segments'])
                if parts[0].start is None:
                    parts[0] = replace(parts[0], start=under.band[0])
                if parts[-1].end is None:
                    parts[-1] = replace(parts[-1], end=under.band[1])
                made = sn.drawn(parts, under.frequency, under.level)
            else:
                made = sn.tightest(under.frequency, under.level, SHAPES[params['shape']])
        f = under.frequency[(under.frequency >= made.band[0]) & (under.frequency <= made.band[1])]
        over = 20.0 * np.log10(made.at(f) / under.at(f))
        mean = float(np.trapezoid(over, np.log(f)) / np.log(f[-1] / f[0]))
        short = made.band[0] > under.band[0] * (1 + 1e-6) or \
            made.band[1] < under.band[1] * (1 - 1e-6)
        base = re.sub(r'(?<=\bSine) Limit(?= \(\d+\)$|$)', '', name)
        added = _kept(project, step, name, after(base, 'Sine Profile'), made,
                      dofs, 'shape_sine', f'shaped over {name}')
        step.quality = [{'record': name, **_keys(made),
                         'overshoot_db': {'mean': mean, 'most': float(over.max())}}]
        put_findings(step, name, elsewhere)
        put_findings(step, name, _over(name, f, over, mean))
        if short:
            put_findings(step, name, [SpecifyFinding.of(
                'profile_ends_short', record_name=name,
                facts={'profile_hz': list(made.band), 'limit_hz': list(under.band)},
                effect=f'The profile covers {hertz(made.band[0], made.band[1])}, and the '
                       f'limit {hertz(under.band[0], under.band[1])}.')])
        step.note = joined((('Crossovers at ' + ', '.join(
            f'{hertz(each)}' for each in made.crossovers()) if made.crossovers() else
            'One quantity over the whole band') + '.' * bool(taken.said), unused, taken.note()))
    rows = [v.row('Added', added, None, 'info'),
            *(v.row(f'Crossover, {a["quantity"]} to {b["quantity"]}', a['high_hz'], 'Hz', 'info')
              for a, b in zip(made.segments, made.segments[1:], strict=False)),
            v.row('Over the limit on average', mean, 'dB', 'info'),
            v.row('Over the limit at most', float(over.max()), 'dB', 'info'), *_peak_rows(made),
            *v.notes([unused])]
    return [_drawn(added, made, ('Limit', under)), v.reading('Sine profile', rows),
            _segment_rows(made), *taken.views()]


def _over(name: str, f: np.ndarray, over: np.ndarray, mean: float) -> list[SpecifyFinding]:
    """The finding of a profile that stands far over its limit: at some frequency by more than a
    shock's shape may, or on average by more than a random profile's default."""
    k, wanted = int(np.argmax(over)), ALLOWED.default
    if over[k] <= MOST_OVER_DB + 1e-6 and mean <= wanted + 1e-6:
        return []
    return [SpecifyFinding.of(
        'profile_overshoot', record_name=name, bands=((float(f[k]), float(f[k])),),
        measured=float(over[k]), unit='dB', measure=f'over the limit at {hertz(f[k])}',
        limit=MOST_OVER_DB, severity='look', actions=('choose_constants', 'state_sine_band'),
        effect='What it is held against is this project\'s own. On average it is over by '
               f'{mean:.2f} dB, against {wanted:g} dB. The test is higher there than was wanted.')]


def _drawn(name: str, profile: sn.Profile, *others: tuple[str, sn.Profile]) -> dict[str, Any]:
    return v.spectrum(name, FREQUENCY, LEVEL, [
        *(_positive(said, 'limit' if said == 'Limit' else 'other', each.frequency, each.level)
          for said, each in others),
        _positive('Profile', 'reference', profile.frequency, profile.level)], link='frequency')


# ---- margin, notches and the sweep ---------------------------------------------------------


def _over_response(profile: sn.Profile, margin: float) -> list[str]:
    held = dict.fromkeys(each['channel'] for each in profile.notches if each['kind'] == 'response')
    return [f'The notch that holds {channel} to its limit is raised with the rest, so the '
            f'response is {margin:g} dB over it: notch again after the margin.'
            for channel in held] if margin > 0.0 else []


def margin_sine(project: Any, params: Resolved) -> list[dict]:
    """`project.margin_sine`: a profile with a margin on every level. One below zero takes a
    person's acceptance."""
    params, taken = carried(project, params, MARGIN_OP, (MARGIN, WHY))
    name, margin = params['source'], params['margin_db']
    if margin == 0.0:
        raise refused(f'type the margin under "{MARGIN.label}"; one of 0 dB changes nothing',
                      detail=of_param('margin_db'))
    lowered = below_zero(project, params, [name], margin)
    with step_of(project, 'project.margin_sine', params, 'margin_duration',
                 {'source': [name]}) as step:
        step.chosen = taken.chosen
        under, dofs = _profile_of(project, name)
        dofs = one_control(name, dofs, IN_SHAPE)
        made = under.with_margin(margin)
        notes = _over_response(under, margin)
        # the limit each notch held is the one it was cut for, and is not raised
        for each in made.notches:
            each['level'] *= 10.0 ** (margin / 20.0)
        why = params['why'].strip()
        added = _kept(project, step, name, f'{name} {margin:+g} dB', made, dofs, 'margin_sine',
                      f'{name} {margin:+g} dB', margin_db=margin, why=why)
        step.quality = [{'record': name, **_keys(made), 'margin': {'decibels': margin,
                                                                   'why': why}}]
        put_findings(step, name, [] if lowered is None else [lowered])
        step.note = joined((f'{margin:+g} dB on every level' + (f': {why}' if why else '')
                            + '.' * bool(taken.said), *notes, taken.note()))
    return [_drawn(added, made, ('Before', under)),
            v.reading('Margin', [v.row('Added', added, None, 'info'),
                                 v.row('Margin', float(margin), 'dB', 'info'), *_peak_rows(made),
                                 *v.notes(notes, 'warn')]), _segment_rows(made), *taken.views()]


def _gain(project: Any, params: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray, str, str]:
    """(frequencies, abs(H), the limited channel, the control) of the response function named."""
    if not params['function']:
        raise refused(f'name the frequency response of the limited channel to the control, under '
                      f'"{FUNCTION.label}"', detail=of_param('function'))
    data, wanted = project[params['function']], params['channel'].strip()
    rows = [k for k, dof in enumerate(data.response_dof) if not wanted or dof == wanted]
    if len(rows) != 1:
        pairs = ', '.join(f'{r} to {c}' for r, c in zip(data.response_dof, data.reference_dof,
                                                        strict=True))
        raise refused(f'{params["function"]} has {pairs}; '
                      + ('type the limited channel' if not wanted else
                         f'{wanted!r} is ' + ('none of them' if not rows else 'more than one of '
                                              'them')), detail=of_param('channel'))
    k = rows[0]
    dim = str(data.ordinate_dim[k])
    if dim != 'acceleration/acceleration':
        raise refused(f'{params["function"]} is {dim} at {data.response_dof[k]}; the response '
                      'function of an acceleration limit is acceleration per control acceleration')
    return (np.asarray(data.abscissa, dtype=float), np.abs(data.ordinate[k]),
            str(data.response_dof[k]), str(data.reference_dof[k]))


def _allowed(project: Any, params: Mapping[str, Any], name: str, notches: Sequence[Mapping]
             ) -> SpecifyFinding:
    """The finding of these notches. A person who makes one has decided it, and the step says so;
    an agent's waits for a person to accept it by name."""
    said = '; '.join(f'{hertz(each["low_hz"], each["high_hz"])}, '
                     f'{each["deepest_db"]:.2f} dB' for each in notches)
    found = SpecifyFinding.of(
        'sine_notched', record_name=marked(project, [name]), channel_name=said,
        facts={'channels': [], 'why': params['why'].strip(), 'notches': [
            [each['low_hz'], each['high_hz'], each['deepest_db']] for each in notches]},
        effect=f'The test is under the environment it is for there: {params["why"].strip()}')
    return found if acting.agent() is None else accepted_only(
        project, params, found, 'a notch lowers the test under its environment')


def notch_sine(project: Any, params: Resolved) -> list[dict]:
    """`project.notch_sine`: a profile lowered by hand over a band, or wherever the response it
    gives through a named frequency response is over a limit. The reason and who are kept."""
    params, taken = carried(project, params, NOTCH_OP, (
        HOW, FUNCTION, CHANNEL, RESPONSE, CENTER, WIDTH, DEPTH, SIDES, REASON))
    name, by_hand = params['source'], params['how'] == 'hand'
    if not params['why'].strip():
        raise refused('say why the test is notched: the reason is kept with the notch',
                      detail=of_param('why'))
    others = (FUNCTION, CHANNEL, RESPONSE) if by_hand else (CENTER, WIDTH, DEPTH, SIDES)
    for param in others:
        if param.name in params.given and params[param.name] != param.default:
            raise refused(f'"{param.label}" is not used by a notch made '
                          + ('by hand' if by_hand else 'to hold a response limit')
                          + f'; clear it, or change "{HOW.label}"',
                          detail=of_param(param.name, HOW.name))
    reads = {'source': [name]} | ({} if by_hand or not params['function']
                                  else {'function': [params['function']]})
    with step_of(project, 'project.notch_sine', params, 'margin_duration', reads) as step:
        step.chosen = taken.chosen
        under, dofs = _profile_of(project, name)
        dofs = one_control(name, dofs, IN_SHAPE)
        unjudged: list[SpecifyFinding] = []
        if by_hand:
            with core_refusals():
                made = sn.notch_by_hand(under, params['center_hz'], params['width_hz'],
                                        params['depth_db'], params['sides_db_per_octave'])
            more: dict[str, Any] = {}
        else:
            f, gain, channel, control = _gain(project, params)
            with core_refusals():
                made = sn.notch_to_response(under, f, gain, params['response_limit'])
            more = {'channel': channel, 'control': control, 'function': params['function']}
            left, steps = made.notches[-1]['unjudged_hz'], made.notches[-1]['steps_hz']
            if left:
                unjudged = [SpecifyFinding.of(
                    'notch_not_judged', record_name=params['function'], channel_name=channel,
                    bands=tuple((a, b) for a, b in left),
                    facts={'unjudged_hz': left, 'steps_hz': steps}, effect=(
                        f'The frequency response has no lines over {_said_bands(left)}, so nothing '
                        'is lowered there and the response is not known.' + (
                            ' It is over the limit at '
                            f'{_said_bands([(each, each) for each in steps])}, where the lines '
                            'end, and the profile steps down there: extend the frequency response, '
                            'or notch by hand past it.' if steps else '')))]
        new = made.notches[len(under.notches):]
        found = _allowed(project, params, name, new)
        by = acting.agent() or 'A person'
        for each in new:
            each.update(more, reason=params['why'].strip(), by=by)
        added = _kept(project, step, name, after(re.sub(r' Notched(?= \(\d+\)$|$)', '', name),
                                                 'Notched'), made, dofs, 'notch_sine',
                      f'{name}, notched: {params["why"].strip()}',
                      **({} if by_hand else {'function': params['function']}))
        step.quality = [{'record': name, **_keys(made), pn.KEPT: pn.levels_kept(
            project[added], [(each['low_hz'], each['high_hz']) for each in new])}]
        put_findings(step, name, [found, *unjudged])
        step.note = ' '.join([f'Notched: {params["why"].strip()}.',
                              *filter(None, [taken.note()])])
    views = [_drawn(added, made, ('Before', under)),
             v.reading('Notch', [v.row('Added', added, None, 'info'), *_peak_rows(made),
                                 *v.notes([each.describe() for each in unjudged],
                                          'warn')]), _notch_rows(made.notches)]
    if not by_hand:
        inside = (f >= made.band[0]) & (f <= made.band[1])
        views.append(v.spectrum(f'Response at {channel}', FREQUENCY, LEVEL, [
            _positive('Before', 'other', f[inside], under.at(f[inside]) * gain[inside]),
            _positive('After', 'measured', f[inside], made.at(f[inside]) * gain[inside]),
            _positive('Limit', 'limit', list(made.band), [params['response_limit']] * 2)],
            link='frequency'))
    return [*views, *taken.views()]


def _rate(text: str) -> tuple[float, str]:
    """A sweep rate and its law, by the unit typed."""
    if not text.strip():
        raise refused(f'type the sweep rate with its unit under "{RATE.called}", such '
                      'as "2 oct/min" or "1 Hz/s"', detail=of_param('rate'))
    found = re.match(rf'^\s*({_NUMBER})\s*(.*?)\s*$', text)
    law = None if found is None else _LAWS.get(re.sub(r'\s*/\s*', '/', found[2].lower()))
    if found is None or law is None:
        raise bad_request(f'{RATE.called}: {text.strip()!r} is not a rate with its '
                          'unit, such as "2 oct/min" or "1 Hz/s"')
    return quantity(found[1], '', RATE.called), law


def _missing(name: str, params: Mapping[str, Any]) -> list[SpecifyFinding]:
    """What a laboratory needs and nobody has stated."""
    out = []
    if not params['sweeps']:
        out.append(SpecifyFinding.of(
            'sweeps_not_stated', record_name=name,
            effect='The specification says no time on test, and a seed leaves the count to the '
                   f'draft. Set it under "{SWEEPS.called}".'))
    blank = [word for word, key in (('alarm', 'alarm_db'), ('abort', 'abort_db'))
             if not params[key]]
    if not (params['frequency_percent'] or params['frequency_hz']):
        blank.append('frequency tolerance')
    if blank:
        out.append(SpecifyFinding.of(
            'sine_tolerance_not_stated', record_name=name, facts={'not_stated': blank},
            effect=f'No {" and no ".join(blank)} is stated, and a seed leaves '
                   f'{"them" if len(blank) > 1 else "it"} to the draft.'))
    return out


def _share(share: float) -> str:
    return f'{100.0 * share:.3g} %'


def _reach(name: str, band: Sequence[float], rate: float, law: str, down: bool, article_q: float
           ) -> tuple[list[SpecifyFinding], dict[str, Any], list[dict[str, Any]]]:
    """What the sweep lets a resonance build (`core.sweep_reach`): the note every swept sine has,
    what a Q somebody stated makes of it, the keys of both and the rows."""
    share, ends = _share(reach.STEADY_SHARE), []
    with core_refusals():
        highest = [reach.highest_q(f, rate, law, descending=down) for f in band]
    for end, q in zip(('lower', 'upper'), highest, strict=True):
        ends.append(('at no Q' if q is None else f'up to a Q of {q:.3g}') + f' at the {end} end')
    keys: dict[str, Any] = {'share': reach.STEADY_SHARE, 'at_hz': list(band), 'highest_q': highest,
                            'article_q': article_q or None}
    found = [SpecifyFinding.of(
        'sweep_reach', record_name=name, bands=((band[0], band[1]),),
        effect=f'At {rate:g} {_UNIT[law]} a resonance reaches {share} of its steady response '
               f'{" and ".join(ends)}. A sharper one is tested under the level written. One linear '
               'resonance, base driven (Davis, Durham and Brown, NASA NTRS 20100021009, Eq. 10).',
        details={'highest_q': highest, 'share': reach.STEADY_SHARE},
        facts={'rate': rate, 'law': law, 'highest_q': highest, 'share': reach.STEADY_SHARE})]
    rows = [v.row(f'Highest Q that reaches {share}, at {hertz(f)}',
                  'None' if q is None else f'{q:.3g}', None, 'info')
            for f, q in zip(band, highest, strict=True)]
    if not article_q:
        return found, keys, rows
    with core_refusals():
        lowest = reach.lowest_frequency(article_q, rate, law, descending=down)
        worst = reach.reached(band[0], article_q, rate, law, descending=down)
    keys['article_reaches'] = worst
    if worst >= reach.STEADY_SHARE:
        rows.append(v.row('Sweep rate for the Q stated',
                          f'A resonance of Q {article_q:g} reaches {_share(worst)} or more all over '
                          'the band', None, 'pass'))
        return found, keys, rows
    keys['article_from_hz'] = lowest
    enough = (f'From {hertz(lowest)} up it reaches {share}.' if lowest < band[1] else
              f'Nowhere in the band does it reach {share}.')
    found.append(SpecifyFinding.of(
        'sweep_too_fast', record_name=name, bands=((band[0], min(lowest, band[1])),),
        measured=100.0 * worst, unit='%', measure='of the steady response', limit=95.0,
        effect=f'A resonance of Q {article_q:g} at {hertz(band[0])} reaches {_share(worst)} of its '
               f'steady response at {rate:g} {_UNIT[law]}. {enough} Sweep slower, or keep the rate '
               'and say why.', facts={'article_q': article_q, 'rate': rate, 'law': law,
                                      'from_hz': lowest}, details={'article_q': article_q, 'from_hz': lowest}))
    rows.append(v.row('Sweep rate for the Q stated', f'Too fast under '
                                                     f'{hertz(min(lowest, band[1]))} '
                      f'for a Q of {article_q:g}', None, 'warn'))
    return found, keys, rows


def _held(name: str, band: tuple[float, float], rate: float, law: str, percent: float,
          off: float) -> tuple[list[SpecifyFinding], dict[str, Any], list[dict[str, Any]]]:
    """The tolerance on frequency against what the Sine module holds: it sets the frequency once a
    control tick, so between two it is off the sweep by up to one step."""
    if not (percent or off):
        return [], {}, [v.row('Tolerance on frequency', 'Not stated', None, 'warn')]
    longest, said = reach.longest_tick(band, rate, law, percent, off), \
        reach.frequency_said(percent, off)
    keys = {'percent': percent or None, 'hertz': off or None, 'longest_tick_s': longest}
    rows = [v.row('Tolerance on frequency', said, None, 'info')]
    default, shortest = reach.TICK_S, reach.SHORTEST_TICK_S
    if longest >= default:
        most = min(longest, reach.LONGEST_TICK_S)
        rows.append(v.row('Held by the Sine module', f'With a control tick of up to '
                          f'{1000.0 * most:.4g} ms; it starts at {1000.0 * default:g} ms', None,
                          'pass'))
        return [], keys, rows
    does = (f'Set the control tick to {1000.0 * longest:.3g} ms or less in the test.'
            if longest >= shortest else
            f'Its shortest tick, {1000.0 * shortest:g} ms, does not hold it either: sweep slower, '
            'or state a wider tolerance.')
    rows.append(v.row('Held by the Sine module', f'Not at its {1000.0 * default:g} ms control tick',
                      None, 'warn'))
    return [SpecifyFinding.of(
        'frequency_not_held', record_name=name, measured=1000.0 * default, unit='ms',
        measure='control tick', limit=1000.0 * longest,
        facts={'percent': percent, 'off_hz': off, 'rate': rate, 'law': law, 'band_hz': list(band)},
        effect=f'The tolerance on frequency is {said}. The Sine module sets the frequency once a '
               f'control tick, and in {1000.0 * default:g} ms the sweep moves '
               f'{hertz(reach.frequency_step(band[0], rate, law))} at {hertz(band[0])} and '
               f'{hertz(reach.frequency_step(band[1], rate, law))} at {hertz(band[1])}. {does}')], \
        keys, rows


def _event_location(project: Any, derivation: str) -> str:
    """The location the event of a derivation states, where it is a DOF; '' otherwise."""
    from hertzforge.core.validate import dofs

    record = project.get(derivation or '')
    life = None if record is None else project.get(
        record.aliases.get(record.environment, record.environment))
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    try:
        return '' if not event or not event['location'] else dofs([event['location']])[0]
    except ValueError:
        return ''


def sweep_sine(project: Any, params: Resolved) -> list[dict]:
    """`project.sweep_sine`: a profile with its sweep and its tolerances, as the specification a
    sine test is seeded from. The time on test follows from the rate and the count."""
    params, taken = carried(project, params, SWEEP_OP, (
        RATE, DIRECTION, SWEEPS, ALARM, ABORT, FREQUENCY_PERCENT, FREQUENCY_HZ, ARTICLE_Q, DOF))
    name = params['source']
    rate, law = _rate(params['rate'])
    if 0.0 < params['article_q'] <= 0.5:
        raise bad_request(f'{ARTICLE_Q.called}: a Q of {params["article_q"]:g} is no '
                          'resonance; one is over 0.5')
    alarm, abort, sweeps = params['alarm_db'], params['abort_db'], params['sweeps']
    if alarm and abort and alarm > abort:
        raise refused(f'the alarm, {alarm:g} dB, is wider than the abort, {abort:g} dB')
    dof = typed_dof(params, name)
    if not dof and not all(_profile_of(project, name)[1]) and (
            dof := _event_location(project, params['derivation'])):
        # recorded as the step used it, so that a replay writes it there whatever the event says then
        params = Resolved({**params, 'dof': dof}, params.given - {'dof'})
        at_event = f'Written at {dof}, the location of the event: {name} names no control point'
    else:
        at_event = ''
    with step_of(project, 'project.sweep_sine', params, 'margin_duration',
                 {'source': [name]}) as step:
        step.chosen = taken.chosen
        profile, dofs = _profile_of(project, name)
        elsewhere = written_elsewhere(name, dof, dofs)
        dofs = [dof] if dof else one_control(name, dofs, DOF.called)
        if not all(dofs):
            raise refused(f'{name} names no control point; type one under "{DOF.label}"',
                          detail=of_param('dof'))
        with core_refusals():
            spec = sn.sweep(profile, dofs, rate, law=law,
                            descending=params['direction'] == 'down', alarm_db=alarm,
                            abort_db=abort, comment=f'swept sine from {name}')
        one = sn.sweep_seconds(profile.band, rate, law)
        base = re.sub(r' Sine Profile\b', '', name)
        added = project._derive(name, spec, after(base, 'Sine Specification'), recipe=(
            'sweep_sine', {'rate': rate, 'law': law, 'direction': params['direction'],
                           'sweeps': sweeps}))
        step.produced.append(added)
        entry = {'record': name, **_keys(profile), 'sweep': {
            'rate': rate, 'unit': _UNIT[law], 'law': law, 'direction': params['direction'],
            'sweeps': sweeps or None, 'seconds_each': one},
            'sine_tolerance_db': {'alarm': alarm or None, 'abort': abort or None}}
        if sweeps:
            entry['test_seconds'] = one * sweeps
        built, entry['sweep_reach'], reach_rows = _reach(
            added, profile.band, rate, law, params['direction'] == 'down', params['article_q'])
        unheld, held, held_rows = _held(added, profile.band, rate, law,
                                        params['frequency_percent'], params['frequency_hz'])
        if held:
            entry['frequency_tolerance'] = held
        step.quality = [entry]
        found = [*elsewhere, *_missing(added, params), *unheld, *built]
        put_findings(step, name, found)
        step.note = joined((
            f'{rate:g} {_UNIT[law]}, {_direction(params["direction"])}, '
            + (f'{count_of(sweeps, "sweep")}, {lasting(one * sweeps)} on test'
               if sweeps else f'{lasting(one)} a sweep') + '.' * bool(taken.said), taken.note()))
    rows = [v.row('Added', added, None, 'info'),
            v.row('From', profile.band[0], 'Hz', 'info'), v.row('To', profile.band[1], 'Hz', 'info'),
            v.row('Sweep rate', f'{rate:g} {_UNIT[law]}', None, 'info'),
            v.row('Direction', _direction(params['direction']).capitalize(), None, 'info'),
            v.row('Time of one sweep', lasting(one), None, 'info'),
            v.row('Sweeps', f'{sweeps}' if sweeps else 'Not stated', None,
                  'info' if sweeps else 'warn'),
            *([v.row('Time on test at full level', lasting(one * sweeps), None, 'info')]
              if sweeps else []),
            *(v.row(word, f'{value:g} dB either way' if value else 'Not stated', None,
                    'info' if value else 'warn') for word, value in (('Alarm', alarm),
                                                                     ('Abort', abort))),
            *held_rows, *reach_rows, *_peak_rows(profile),
            *([v.row('Written at', at_event, None, 'info')] if at_event else []),
            *v.notes([each.describe() for each in found if each.severity != 'note'], 'warn'),
            *v.notes([each.effect for each in built if each.severity == 'note'])]
    lines = [_positive('Profile', 'reference', profile.frequency, profile.level)]
    for word, decibels in (('Alarm', alarm), ('Abort', abort)):
        lines += [_positive(f'{word}, {side}', 'limit', profile.frequency,
                            profile.level * 10.0 ** (sign * decibels / 20.0))
                  for side, sign in (('below', -1.0), ('above', 1.0)) if decibels]
    return [v.spectrum(added, FREQUENCY, LEVEL, lines, link='frequency'),
            v.reading('Swept sine specification', rows), _segment_rows(profile),
            *([_notch_rows(profile.notches)] if profile.notches else []), *taken.views()]


def _direction(direction: str) -> str:
    return {'up': 'up', 'down': 'down', 'both': 'up and back down'}[direction]


# ---- registration --------------------------------------------------------------------------


def preview_reads(project: Any, scratch: Any, params: dict[str, Any]) -> None:
    """Put on a preview's copy what these operations read beside the object picked: the others
    named on lines, the response function, and each one's recipe."""
    names = [params.get(key) or '' for key in ('source', 'limit', 'function')]
    names += [line.strip() for line in (params.get('more') or '').split('\n')]
    for name in dict.fromkeys(each for each in names if each in project):
        if name not in scratch:
            scratch.add(name, copy.deepcopy(project[name]))
        if name in project.provenance:
            scratch.provenance[name] = copy.deepcopy(project.provenance[name])
        if name in project.made_from:
            scratch.made_from[name] = copy.deepcopy(project.made_from[name])


OPERATIONS = all_whole(tuple(Operation(
    id=f'project.{verb}', title=title, workspace='specify', summary=summary, params=params,
    outputs=('spectrum', 'reading', 'table'), run=run, previews=True,
    preview_reads=preview_reads) for verb, title, summary, params, run in (
        ('limit_sines', 'Sine Limit',
         ('One amplitude against frequency over several tables, tracked levels or one-tone '
         'specifications: the largest at each frequency, or a statistical limit in decibels of '
         'acceleration. Others are named one a line. Weights and uncertainty are the event\'s '
         'unless given, as "Name: number; Name: number".'),
         (SOURCE, MORE, AMPLITUDE, STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, WEIGHTS, ADDERS, LOW,
          HIGH, DOF, INSIDE), limit_sines),
        ('shape_sine', 'Shape Sine Profile',
         ('A sine profile over a limit and nowhere under it: constant displacement, velocity and '
         'acceleration, as low as the limit allows, or segments typed one a line. The crossovers '
         'are worked out.'), (LIMIT, SHAPE, SEGMENTS, DOF, INSIDE), shape_sine),
        ('margin_sine', 'Add Sine Margin',
         ('A sine profile with a margin added to every level, as one of its own. A margin below '
         'zero takes a person\'s acceptance in the derivation.'),
         (PROFILE, MARGIN, WHY, INSIDE), margin_sine),
        ('notch_sine', 'Notch Sine Profile',
         ('A sine profile lowered so that a response stays at its limit, through a frequency '
         'response of that channel to the control, or by hand over a band. The reason and who '
         'made it are kept with each notch. An agent\'s takes a person\'s acceptance in the '
         'derivation.'),
         (PROFILE, HOW, FUNCTION, CHANNEL, RESPONSE, CENTER, WIDTH, DEPTH, SIDES, REASON, INSIDE),
         notch_sine),
        ('sweep_sine', 'Set Sweep',
         ('The specification of a swept sine test from a profile: sweep rate, direction, number of '
         'sweeps, tolerances on level and frequency, and the time on test that follows. It says how '
         'sharp a resonance the sweep still brings to 95 % of its steady response, and with the '
         'highest Q of the test article whether the rate is slow enough for it.'),
         (PROFILE, RATE, DIRECTION, SWEEPS, ALARM, ABORT, FREQUENCY_PERCENT, FREQUENCY_HZ,
          ARTICLE_Q, DOF, INSIDE), sweep_sine))))
