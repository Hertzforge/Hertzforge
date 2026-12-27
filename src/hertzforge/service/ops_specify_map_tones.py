"""Map Tones to Component: the tones of an event at a region's gauges, taken to a component by a map
(`core.map_tones`), and how each moves the component against the axes of a test."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import component_map as cm
from hertzforge.core import map_tones as mt
from hertzforge.core.brought_in import refuse_waiting
from hertzforge.core.environment import PREDICTED
from hertzforge.core.ranges import hertz
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.tone_phase import phases_told
from hertzforge.core.wording import Needs

from . import display_units
from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Param
from .made_names import after
from .ops_environment import INSIDE, step_of
from .ops_specify_map import MAP
from .ops_specify_tones import MEASURED, _simulated
from .protocol import core_refusals
from .whole_steps import all_whole

MAPPING_TONES = 'project.map_tones'
SOURCE = Param('source', 'Tones at the gauges', 'enum', options_from='objects:sine_sweep_specification')
WIDTH = Param('width_percent', 'Width a map by FRFs is averaged over about each tone (% of its frequency; '
              'this project\'s own choice)', 'number', default=100.0 * mt.WIDTH, min=0.0, max=50.0)


def _columns(spec: SineSweepSpecification, name: str, held: cm.ComponentMap, map_name: str) -> list[int]:
    """Where the tones hold each gauge the map reads."""
    dofs = [str(each) for each in spec.response_dof]
    if spec.ordinate_dim != 'acceleration' or spec.ordinate_unit is None:
        raise Needs(f'{name} is not an acceleration in a stated unit, and a map reads one: state its unit '
                    'first', 'source')
    missing = [each for each in held.inputs if each not in dofs]
    if missing:
        raise Needs(f'{name} is not written at {first_few(missing)}, which {map_name} reads: lift the tones '
                    'with every gauge of the region named, each at its own level', 'source')
    return [dofs.index(each) for each in held.inputs]


def _rests(name: str, spec: SineSweepSpecification, columns: Sequence[int]) -> list[SpecifyFinding]:
    """What the tones at the gauges leave open that a map reads: a phase that was assumed, and one level
    written at every gauge."""
    told, out = phases_told(spec), []
    gauges = [str(spec.response_dof[k]) for k in columns]
    if len(columns) < 2:
        return out
    assumed = [tone.name for tone in spec.tones if tone.name in told and told[tone.name] is None]
    if assumed:
        out.append(SpecifyFinding.of(
            'tone_phase_assumed', record_name=name, facts={'tones': assumed, 'controls': gauges},
            effect=f'{first_few(assumed, "tones")}: the phase between the gauges is assumed, and what a tone '
                   'comes to at the component rests on it. Another phase can give more or less there.'))
    alike = [tone.name for tone in spec.tones
             if np.allclose(tone.amplitude[:, columns], tone.amplitude[:, columns[:1]], rtol=1e-9)]
    if alike:
        out.append(SpecifyFinding.of(
            'tone_level_shared', record_name=name, facts={'tones': alike, 'controls': gauges},
            effect=f'{first_few(alike, "tones")}: one level is written at every gauge. A map reads the '
                   'motion of each, so lift the tones with each gauge\'s own level where the gauges differ.'))
    return out


def _specification(made: Sequence[mt.Carried], columns: Sequence[int], targets: Sequence[str],
                   spec: SineSweepSpecification, reached: str, source: str, map_name: str, checked: str
                   ) -> SineSweepSpecification:
    """The mapped tones as a sine specification: its comment says how it was reached, whether the data are
    simulated, and where each phase came from."""
    told = phases_told(spec)
    said = f'tones of {source} at the component by {map_name}'
    head = f'{PREDICTED}: {reached}: {said}; {mimo.CHECKED}{checked}' if reached else said
    data = 'from simulated data' if _simulated(spec) else MEASURED if (
        MEASURED in spec.comment and not reached) else ''
    phases = [f'{each.name}: phase between controls measured in {told[each.name]}, through {map_name}'
              for each in made if told.get(each.name)]
    return SineSweepSpecification(
        [SineTone(each.name, each.start, each.frequency, np.abs(each.values[:, columns]), each.kinds,
                  each.rates, np.angle(each.values[:, columns])) for each in made],
        [f'{targets[k].rstrip("+")}+' if targets[k][-1] != '-' else targets[k] for k in columns],
        'acceleration', spec.ordinate_unit,
        '\n'.join(filter(None, (head, data, *phases))))


def _as_kept(each: mt.Carried, targets: Sequence[str], over: Sequence[mt.Strongest]) -> dict[str, Any]:
    """One tone as the step records it: at each target the most over its range, and the spread."""
    most = np.abs(each.values).argmax(axis=0)
    return {'tone': each.name, 'low_hz': float(each.frequency.min()), 'high_hz': float(each.frequency.max()),
            'routes': each.routes, 'lines': each.lines, 'at': [
                {'target': target, 'amplitude': float(abs(each.values[at, k])),
                 'phase_deg': round(float(np.degrees(np.angle(each.values[at, k]))), 3),
                 'spread_db': [round(float(each.low_db[k]), 3), round(float(each.high_db[k]), 3)]}
                for k, (target, at) in enumerate(zip(targets, most, strict=True))],
            'strongest': [one.as_dict() for one in over if one.tone == each.name]}


def _span(each: Mapping[str, Any]) -> str:
    low, high = each['low_hz'], each['high_hz']
    return hertz(low) if high <= low * (1.0 + 1e-3) else hertz(low, high)


def _tables(kept: Sequence[Mapping[str, Any]], width: float) -> list[dict]:
    """The tones at the component with the spread of the map under each, and the largest amplitude in any
    direction beside those of the three axes."""
    rows, strong = [], []
    unit, scale = display_units.words_in('acceleration')
    for each in kept:
        for at in each['at']:
            called, times = display_units.words_in(cm.quantity_of(at['target']))
            low, high = at['spread_db']
            rows.append([each['tone'], _span(each), at['target'], f'{times * at["amplitude"]:.4g} {called}',
                         f'{at["phase_deg"]:.0f}°', ', '.join(each['routes']),
                         'One matrix' if each['lines'] is None else
                         f'{low:.2g} to +{high:.2g} dB over {each["lines"]} lines' if each['lines'] else
                         'Between two lines'])
        for one in each['strongest']:
            strong.append([one['tone'], f'Point {one["point"]}' if one['point'] else 'Reference point', hertz(one['frequency_hz']),
                           *(f'{scale * value:.4g}' for value in one['axes']),
                           f'{scale * one["largest"]:.4g}', mt.direction_said(one['direction']),
                           f'{one["over_the_axes_db"]:.2g}'])
    out = [v.table('Tones at the Component', (
        'Tone', 'Frequency', 'At', 'Largest Amplitude', 'Phase', 'Route',
        f'Spread of the Map over {width:g}% of the Frequency'), rows)]
    if strong:
        out.append(v.table('Strongest Direction of Each Tone', (
            'Tone', 'At', 'Frequency', f'X [{unit}]', f'Y [{unit}]', f'Z [{unit}]',
            f'In Any Direction [{unit}]', 'Direction', 'Over the Largest Axis [dB]'), strong))
    return out


def map_tones(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.map_tones`: each tone at the gauges, its amplitude and phase through the map at its
    frequency or along its range."""
    name, map_name = params['source'], params['map']
    spec, held = project[name], project[map_name]
    width = float(params['width_percent']) / 100.0
    with core_refusals():
        refuse_waiting(map_name, held)
        at = _columns(spec, name, held, map_name)
    with step_of(project, MAPPING_TONES, params, 'reduce', {'source': [name], 'map': [map_name]}) as step:
        with core_refusals():
            tried = [(tone, mt.through_tone(held, tone, at, width)) for tone in spec.tones]
            made = [each for _tone, each in tried if each is not None]
            gone = [(tone.name, (float(tone.frequency.min()), float(tone.frequency.max())))
                    for tone, each in tried if each is None]
            gone += [(each.name, span) for each in made for span in each.left]
            if not made:
                raise Needs('no tone is in a band that gives one: a tone goes through a direct, rigid, modal, '
                            'measured or predicted band, and not through a level. Make the map with one of '
                            'those routes at the tones\' frequencies', 'map')
        targets = [str(each) for each in held.targets]
        moving = [k for k, each in enumerate(targets) if cm.quantity_of(each) == 'acceleration']
        low = min(float(each.frequency.min()) for each in made)
        high = max(float(each.frequency.max()) for each in made)
        reached = held.reached(high, low)
        checked = '; '.join(filter(None, (held.checked(high, low), held.lab_said(high, low))))
        over = [one for each in made for one in mt.strongest(each, targets)]
        kept = [_as_kept(each, targets, over) for each in made]
        place = f'at {(held.read("component") or {"name": "the Component"})["name"]}'
        out = _specification(made, moving, targets, spec, reached, name, map_name,
                             checked or cm.NOT_CHECKED)
        added = mimo._added(project, after(name, place), out, name)
        step.produced.append(added)
        findings = [*held.findings(map_name, low, high), *_rests(name, spec, at),
                    *mt.left_out(name, gone), *mt.off_the_axes(name, over)]
        notes = [_width_said(made, width)]
        if len(moving) < len(targets):
            turned = [each for k, each in enumerate(targets) if k not in moving]
            notes.append(f'{first_few(turned)}: a rotation is in the table and not in {added}, which holds '
                         'accelerations alone')
        if any(tone.limits for tone in spec.tones):
            notes.append(f'the tolerance bands of {name} are of the gauges and are not mapped')
        if reached:
            step.models.append(map_name)
            if checked:
                notes.append(cm.NOT_A_BOUND)
        step.note = (f'a prediction and not a measurement: {reached}' if reached else
                     'the gauges\' own values: every band is direct')
        mimo._quality(step, findings, notes, name, mapped_tones=kept,
                      tone_width_percent=float(params['width_percent']))
    rows = [*mimo._made_row(project, added, [name, map_name]),
            v.row('Rests on', step.note, None, 'warn' if reached else 'info')]
    return [v.reading(added, rows), *_tables(kept, float(params['width_percent'])),
            *mimo._said(findings, notes)]


def _width_said(made: Sequence[mt.Carried], width: float) -> str:
    """How the map was read at the tones, and the widest spread."""
    by_lines = [each for each in made if each.lines is not None]
    if not by_lines:
        return 'each tone goes through one matrix that holds over its whole band'
    worst = max(by_lines, key=lambda each: float(np.max(each.high_db - each.low_db)))
    said = (f'the map is averaged over {100.0 * width:g}% of the frequency about each tone, this project\'s '
            f'own choice. Its lines there give {float(worst.low_db.min()):.2g} to '
            f'+{float(worst.high_db.max()):.2g} dB of the value used, at the most, for {worst.name}')
    few = [each.name for each in by_lines if (each.lines or 0) < 2]
    return said + (f'. {first_few(few, "tones")}: fewer than two lines of the map are in that width, so '
                   'there is no spread to see' if few else '')


OPERATIONS = all_whole((
    Operation(
        id=MAPPING_TONES, title='Map Tones to Component', workspace='specify',
        summary='The tones of an event at the gauges, each amplitude and phase taken to the component by a '
                'map made before, at the tone\'s frequency or along its range where it drifts. A map by FRFs '
                'is noisy at one line, so it is averaged over a width about the tone, and the spread over that '
                'width is shown. A tone in a band that gives a level alone is left out and said. The largest '
                'amplitude in any direction is shown beside those of the three axes, with a finding where it '
                f'is over all of them by more than {mt.OFF_AXES:g} dB, this project\'s own choice. The result '
                'is a sine specification, for Add Tones to Floor or the Sine stages.',
        params=(SOURCE, MAP, WIDTH, INSIDE), outputs=('table', 'reading'), run=map_tones, previews=True),
))
