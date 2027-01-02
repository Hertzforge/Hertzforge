"""Add Expansion Allowance: decibels for the error of the map a component's records came through, as a
step of its own (`core.expansion_allowance`).

The form opens on what is known of that error, by band, and has no amount in it: none is suggested,
and none is added until whoever fills it in types one, with its basis. It goes between the profile and
the margin, and the ladder of levels shows it as a rung of its own."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import component_map as cm
from hertzforge.core import expansion_allowance as ea
from hertzforge.core.canonical import text
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.mission import margins_and_floors
from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import Needs

from . import ops_specify_tones as st
from . import views as v
from .descriptors import Operation, Param
from .history_at_component import traces
from .made_names import after
from .ops_environment import INSIDE, step_of
from .ops_specify_random import KEEP, put_findings, sentences
from .protocol import core_refusals, of_param, refused
from .screened_samples import screened
from .waterfalls import unit_text
from .whole_steps import all_whole

ADD = ea.ADDS

LEVELS = Param('specification', 'Specification, mapped time history or tones', 'enum',
               options_from='objects:specification|time_history|sine_sweep_specification',
               not_taken='For a shock specification or a replication reference, use Add Expansion '
                         'Allowance on the mapped time history, before the later steps')
SINES = Param('tones', 'Its sines, for a floor with tones (blank: its own)', 'enum', default='',
              options_from='objects:sine_sweep_specification')
ALLOWANCE = Param('allowance', 'Allowance in dB: one number, or a band in Hz to a line ("20-100: 3")',
                  'string', default='', multiline=True, reads='bands are in Hz and amounts in dB',
                  required_when='the allowance is added')
BASIS = Param('basis', 'Basis of the allowance', 'string', default='', multiline=True,
              required_when='the allowance is added')

#: what the table of errors is not
_NOT_A_BOUND = ('An error at a check point or at a gauge left out is not the error at the component, '
                'which nothing measured in the field')


def _record_of(project: Any, params: Mapping[str, Any], name: str) -> DerivationRecord | None:
    """The derivation the step is of, or, with none named, the last whose steps made the object."""
    if params['derivation']:
        return project[params['derivation']]
    return next((each for each in reversed(list(project.values()))
                 if isinstance(each, DerivationRecord) and any(
                     each.aliases.get(made['name'], made['name']) == name
                     for step in each.steps for made in step['produced'])), None)


def _errors(project: Any, record: DerivationRecord | None, name: str
            ) -> tuple[list[dict[str, Any]], list[str]]:
    """(what is known of the error of each map behind the object, by band; the maps)."""
    span = ea.span_of(project[name])
    if record is None or span is None:
        return [], []
    names, steps = ea.maps_behind(project, record)
    axis = ea.axis_of(project, record)
    return [row for each in names for row in ea.errors(project[each], each, *span, steps, axis)], names


def _number(value: float | None, form: str = '.3g') -> str:
    return 'Not known' if value is None else format(value, form)


def _error_table(rows: Sequence[Mapping[str, Any]], names: Sequence[str],
                 bands: Sequence[Mapping[str, Any]]) -> dict:
    """The measured error by band, with the allowance beside it where one is typed."""
    several = len(names) > 1
    return v.table('Measured Error of the Map', (
        *(['Map'] if several else []), 'Band', 'Route', 'Lab Check, Median [dB]', 'Lab Check, Worst [dB]',
        'At', 'Map Over Lab There, Mean [dB]', 'Gauge Left Out, Worst [dB]', 'Share of the Field Carried',
        'Gain on Gauge Error',
        *(['Allowance [dB]'] if bands else [])), [
        [*([each['map']] if several else []), cm.span_said(each['low'], each['high']),
         cm.ROUTES[each['route']], _number(each['check_median_db']), _number(each['check_worst_db']),
         each['check_at'] or '', _number(each['check_over_db'], '+.3g'), _number(each['left_out_db']),
         _number(each['share'], '.2f'), _number(each['gain']),
         *([f'{ea.least_in(bands, each["low"], each["high"]):.3g}'] if bands else [])] for each in rows])


def ladder_table(rows: Sequence[Mapping[str, Any]], error: float | None) -> list[dict]:
    """The ladder of levels as a table, the measured error beside the allowance; none for one rung."""
    if len(rows) < 2:
        return []
    return [v.table('Ladder of Levels', (
        'Level', 'Overall [g rms]', 'Step [dB]', 'Over the First [dB]', 'Beside It'), [
        [each['step'][0].upper() + each['step'][1:], f'{each["grms"]:.4g}',
         '' if each['step_db'] is None else f'{each["step_db"]:+.2f}', f'{each["total_db"]:+.2f}',
         f'Measured error of the map, at worst: {error:.3g} dB'
         if each['step'] == 'after expansion allowance' and error is not None else ''] for each in rows])]


def _raised(project: Any, params: Mapping[str, Any], step: Any, bands: Sequence[Mapping[str, Any]],
            sines: str) -> tuple[str, list[str]]:
    """Add the object with the allowance on it, and its sines; (its name, how in words)."""
    from hertzforge.core.author import SpecificationDraft
    from hertzforge.project import _rewritten

    name = params['specification']
    held, made_name, how = project[name], after(name, 'with Expansion Allowance'), []
    whole = len(bands) == 1 and bands[0]['high'] is None
    kind = type(held).__name__
    if kind == 'TimeHistory':
        got, _kept, passed = screened(project, name)
        made, how = ea.on_history(got.history, bands)
        masked = got.said(name)
        how += [*passed, *([f'{masked}, and it stays masked'] if masked else [])]
    elif kind == 'SineSweepSpecification':
        made = ea.on_tones(held, bands)
        how = ['each amplitude is raised by a factor, and each phase is as it was' + (
            '' if whole else ', and a tone that sweeps through the end of a band has breakpoints added there')]
    else:
        matrix = any(a != b for a, b in zip(held.reference_dof or held.response_dof,
                                            held.response_dof, strict=True))
        if matrix:
            how = ['each line of the matrix is raised whole, so every coherence and phase is as it was']
        if not sines and not getattr(held, 'narrowbands', ()):
            draft = None if matrix else SpecificationDraft.from_specification(held)
            if whole and matrix:
                return project.scale_levels(name, bands[0]['decibels'], into=made_name), how
            if draft is not None:
                return project.author_specification(name, ea.on_draft(draft, bands), name=made_name), how
            made = ea.on_lines(held, bands)
        else:
            made = ea.on_lines(held, bands) if whole or matrix else ea.bands_up(_rewritten(
                held, ea.on_draft(SpecificationDraft.from_specification(held), bands),
                f'written on {name}'), bands)
    pair = [(made_name, made)]
    if sines:
        pair.append((after(made_name, 'Sines'), ea.on_tones(project[sines], bands)))
        how.append(f'the narrow bands and the sines of {sines} are raised by what their frequencies are given')
    names = st._added(project, ADD, params, pair, lambda added: [[name, *added]])
    step.produced += names[1:]
    if sines:
        step.of[names[1]] = [sines]
    return names[0], how


def _sines_of(project: Any, params: Mapping[str, Any]) -> tuple[str, list[str]]:
    """(the sines that go with a floor; why they could not be told)."""
    from hertzforge.io.seeds import SeedRefused, sines_of

    if params['tones'] or type(project[params['specification']]).__name__ != 'Specification':
        return params['tones'], []
    try:
        return sines_of(project, params['specification']) or '', []
    except SeedRefused as error:
        return '', [f'its sines are not raised, since which they are is not known: {error}']


def _drawn(project: Any, name: str, made: str) -> list[dict]:
    """The levels before and after."""
    if type(project[made]).__name__ == 'TimeHistory':
        return [traces(made, project[made])]
    lines = []
    if type(project[made]).__name__ == 'SineSweepSpecification':
        for each, role in ((name, 'measured'), (made, 'reference')):
            for tone in project[each].tones:
                lines += [v.drawable(f'{each}, {tone.name}, {dof}', role, tone.frequency,
                                     tone.amplitude[:, k], True)
                          for k, dof in enumerate(project[each].response_dof)]
        unit, label = unit_text(project[name].ordinate_dim[0]), 'Peak'
    else:
        for each, role in ((name, 'measured'), (made, 'reference')):
            spec = project[each]
            across = spec.reference_dof or list(spec.response_dof)
            lines += [v.drawable(f'{each}, {spec.response_dof[k]}', role, spec.abscissa,
                                 np.abs(spec.ordinate[k]), True)
                      for k in range(spec.num_records) if across[k] == spec.response_dof[k]]
        unit, label = unit_text(project[name].ordinate_dim[0]), 'PSD'
    return [v.spectrum(made, v.axis('Frequency', 'Hz', 'log'), v.axis(label, unit, 'log'), lines,
                       link='frequency')]


def add_expansion_allowance(project: Any, params: Any) -> list[dict]:
    """`project.add_expansion_allowance`: a level raised by a stated allowance for the error of the
    map behind it, for every band or by band, as one of its own beside the one it was. Without
    `keep` it shows what is known of that error, by band, and adds nothing."""
    name = params['specification']
    with core_refusals():
        amount, basis = text(params['allowance']).strip(), text(params['basis']).strip()
        bands = ea.typed(amount) if amount else []
        record = _record_of(project, params, name)
        rows, names = _errors(project, record, name)
        span = ea.span_of(project[name])
        if bands and span is not None and not ea.raises(project[name], bands, span):
            raise Needs(f'that adds nothing to {name}, which holds {cm.span_said(*span)}', 'allowance')
    steps = [] if record is None else record.steps
    called = {} if record is None else {now: then for then, now in record.aliases.items()}
    was = called.get(name, name)
    notes = []
    before = ea.added_behind(steps, was)
    if before:
        notes.append(f'{name} already carries an allowance: {"; ".join(ea.said([each]) for each in before)}')
    if margins_and_floors(steps, was)[0]:
        notes.append(f'{name} already has a margin on it. The allowance goes before the margin, on the '
                     'profile, where the ladder is to show each on its own')
    measured = [each['measured_db'] for each in rows if each['measured_db'] is not None]
    error = max(measured, default=None)
    if not names:
        notes.append(f'no map to a component is behind {name}, so nothing measured is known of its error')
    elif error is None:
        notes.append(f'nothing was measured of the error of {first_few(names, "maps")} in the band of '
                     f'{name}: check it against a lab test, or give a modal band a check matrix')
    else:
        if rows[0]['axis']:
            notes.append(f'the check\'s errors are of its points along {rows[0]["axis"]}, which these levels '
                         'are of, where it has any')
        notes.append(_NOT_A_BOUND)
    table = [_error_table(rows, names, bands)] if rows else []
    known = v.row('Measured error of the map, at worst', 'Not known' if error is None else error,
                  None if error is None else 'dB', 'info')
    if not params['keep']:
        return [*table, v.reading('Expansion allowance', [
            known, v.row('Allowance', ea.said(bands) if bands else 'None typed, and none is suggested', None,
                         'info'), *v.notes(notes, 'warn')])]
    if not bands:
        raise refused('type the allowance in dB: none is suggested, and the table shows what was measured '
                      'of the map\'s error', detail=of_param('allowance'))
    if not basis:
        raise refused('an allowance needs its basis in words: the specification says it',
                      detail=of_param('basis'))
    sines, unsure = _sines_of(project, params)
    notes += unsure
    found = ea.finding(rows, [*bands, *before])
    reads = {'specification': [name], **({'tones': [sines]} if sines else {})}
    if sines and not params['tones']:
        params = type(params)({**params, 'tones': sines}, params.given - {'tones'})
    with core_refusals(), step_of(project, ADD, params, 'margin_duration', reads) as step:
        made, how = _raised(project, params, step, bands, sines)
        step.produced.insert(0, made)
        step.of[made] = [name]
        step.note = sentences([f'{ea.said(bands)} on {name}, for the error of the map: {basis}',
                               *how, *notes])
        step.quality.append({
            'record': name, 'expansion_allowance': bands, 'expansion_errors': rows,
            'expansion_maps': names})
        put_findings(step, name, [] if found is None else [found])
    ladder = _ladder(project, record, params, name, made)
    said = [v.row('Added', each, None, 'info') for each in step.produced]
    said += [v.row('Allowance', ea.said(bands), None, 'info'), v.row('Basis', basis, None, 'info'), known]
    said += v.notes([] if found is None else [found.describe()], 'warn') + v.notes([*how, *notes], 'warn')
    return [*_drawn(project, name, made), *table, *ladder_table(ladder, error),
            v.reading('Expansion allowance', said)]


def _ladder(project: Any, record: DerivationRecord | None, params: Mapping[str, Any], name: str,
            made: str) -> list[dict[str, Any]]:
    """The rungs up to what was made: a derivation's own, or the two levels where no step is held."""
    from hertzforge.core.mission import ladder

    if params['derivation'] and record is not None:
        return ea.ladder_of(project, project[params['derivation']], made)
    if type(project[made]).__name__ != 'Specification':
        return []
    try:
        return ladder(project[name], allowed=project[made])
    except ValueError:
        return []


OPERATIONS = all_whole((
    Operation(
        id=ADD, title='Add Expansion Allowance', workspace='specify',
        summary='An allowance in dB for the error of the map a component\'s records came through, for '
                'every band or by band, with its basis, as a level of its own between the profile and '
                'the margin. The form shows what was measured of that error by band: the check '
                'against a lab test, the gauges left out in turn, the share of the field the map '
                'carries, and how much it raises an error at the gauges. No amount is suggested. A '
                'matrix keeps its coherence and phase, a time history is raised in amplitude, and '
                'its shock response with it, and tones keep their phases.',
        params=(LEVELS, SINES, ALLOWANCE, BASIS, KEEP, INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=add_expansion_allowance, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
))
