"""The Specify workspace for tests on several shakers: a reference matrix from measured
cross-spectral matrices or from levels alone, the same in table coordinates, field gauges mapped
to lab control points through mode shapes, and the lab test previewed.

The mathematics is `core.reference_matrix`, `core.table_coordinates` and `core.field_to_lab`. This
module reads the project's objects into it, records each step (`ops_environment.step_of`), turns
what it reports into findings (`core.specify_findings`) in the step's quality, and marks the
results: simulated when any source is, and a model's prediction where one was used.

A choice that goes past a rule (a level over the 3 dB cap, a motion the sensors resolve poorly, a
band checked in part, cross terms that are only approximate) is made by a param, and allowed only
when a person has accepted it by name in the derivation (`_accepted`)."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import field_to_lab as ftl
from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.data import SIM
from hertzforge.core.derivation import acceptance_of
from hertzforge.core.environment import INHERITED, PREDICTED, content_hash, marks_of
from hertzforge.core.fatigue import CAP, exaggeration
from hertzforge.core.specify_findings import KINDS, SpecifyFinding
from hertzforge.units import si_factor

from . import views as v
from .descriptors import Operation, Option, Param
from .ops_environment import INSIDE, step_of
from .ops_specify import listed_sources, unlisted
from .parsing import parse_numbers
from .protocol import bad_request, core_refusals, refused

STANDARD = 'MIL-STD-810H with Change 1 (2022), Method 527.2, Annex E'
OUTLINE = f'{STANDARD}, paragraph 6.1.1'
INDEPENDENT = f'{STANDARD}, paragraph 4.5.5.1'
PROPOSAL = 'this project\'s own proposal, not standard practice'

#: what the leave-one-out check is worth, as it was measured on one structure, simulated, with
#: exact shapes and no noise. Quoted whole wherever the check is offered: no one of the three
#: stands for the others
CHECK_LIMITS = (
    'The check does not rank layouts within a band (rank correlation -0.34 to 0.35).',
    ('It is not a bound: true error exceeded left-out error in 23 percent of 120 random '
    'layout-bands.'),
    ('False passes at 3 dB with eight random points: rms rule 5 of 60 by point, 16 of 82 by '
    'channel; every-gauge rule 0 of 35.'))
MEASURED_ON = 'Measured on one simulated structure, with exact shapes and no noise:'

SIDE_FILE = ('A limited motion is not in the reference: its ceiling, weights and unit are carried in '
             f'a side file, {tc.GEOMETRY_FILE}. The random module for several shakers does not read '
             'that file yet; a version not merged yet does. Until it is merged, a limited motion '
             'is not enforced.')
ONE_READER = ('Only the random module for several shakers reads a response transformation today; '
              'the sine, shock, replication and mixed modules for several shakers do not.')

#: the order that works when the control points are not where the gauges were, and why
MAP_FIRST = ('map each measured matrix to the control points first (Map Field to Control Points), '
             'then run Derive Reference Matrix on the mapped ones')
WHY_FIRST = ('A derived reference has had pairs set to zero and its levels changed channel by '
             'channel, so it is no longer a motion the mode shapes can make: the leave-one-out '
             'check then fails for that and not for the model')
#: what stands before a mapping's leave-one-out check in the comment of what rests on it
CHECKED = 'leave-one-out check: '

#: the unit each quantity's matrix is worked in, and the pairs drawn one by one at most
UNITS = {'acceleration': 'g', 'velocity': 'm/s', 'displacement': 'm', 'force': 'N'}
MOST_PAIRS = 12
#: modes under this are taken as rigid-body modes, in Hz: a solver's zero is not zero. This
#: project's own
RIGID_BELOW = 1.0
#: the most candidate points a choice is made from. This project's own
MOST_CANDIDATES = 4000

FREQUENCY = v.axis('Frequency', 'Hz', 'log')

SOURCE = Param('source', 'Cross-spectral matrix', 'enum', options_from='objects:psd')
MORE = Param('more', 'With', 'string', default='')
QUANTITY = Param('quantity', 'Quantity', 'enum', default='acceleration',
                 options=tuple(Option(q, q.capitalize()) for q in UNITS))
WEIGHTS = Param('weights', 'Weights, one per matrix (blank: 1 each)', 'string', default='')
AVERAGES = Param('averages', 'Independent averages, one per matrix (blank: as stored)',
                 'string', default='')
LOW = Param('low', 'From (0: the first line)', 'number', default=0.0, min=0.0, unit='Hz')
HIGH = Param('high', 'To (0: the last line)', 'number', default=0.0, min=0.0, unit='Hz')
EXPONENT = Param('exponent', 'Fatigue exponent, on the rms (the annex: 7)', 'number', min=1.0,
                 max=50.0, step=0.5)
SERVICE = Param('service_seconds', 'Time in service', 'number', unit='s', min=0.0)
TEST = Param('test_seconds', 'Time on test', 'number', unit='s', min=0.0)
MARGIN = Param('margin_db', 'Margin', 'number', unit='dB', min=0.0, max=30.0, step=0.5)
LIFT = Param('lift_cap', 'Go past the 3 dB cap, as accepted', 'boolean', default=False)
CONFIDENCE = Param('coherence_confidence', 'Coherence kept above noise at (0: keep all)',
                   'number', default=rm.COHERENCE_CONFIDENCE, min=0.0, max=0.999, step=0.01)
FLOOR = Param('coherence_floor', 'Coherence kept above (the annex: 0.2)', 'number', default=0.0,
              min=0.0, max=0.99, step=0.05)
CROSS_BANDS = Param('cross_bands', 'Cross terms only in (Hz: "20-100, 200-500"; blank: all)',
                    'string', default='')
REPAIR = Param('repair', 'Repair', 'enum', default='reduced', options=(
    Option('reduced', 'Reduce every cross term (the annex)'),
    Option('nearest', 'Nearest realizable matrix (not the annex)')))
STATISTIC = Param('statistic', 'Limit', 'enum', default='tolerance', options=(
    Option('tolerance', 'Tolerance limit'), Option('distribution_free', 'Distribution-free'),
    Option('mean_k', 'Mean plus k sigma'), Option('envelope', 'Envelope')))
COVERAGE = Param('coverage', 'Coverage', 'number', default=0.95, min=0.5, max=0.999, step=0.01)
LIMIT_CONFIDENCE = Param('confidence', 'Confidence', 'number', default=0.5, min=0.5, max=0.999,
                         step=0.05)
K = Param('k', 'k', 'number', default=2.0, min=-10.0, max=20.0, step=0.1,
          shown_with=('statistic', 'mean_k'))
SIGMA = Param('sigma_db', 'Std. dev. stated (0: from the records)', 'number', default=0.0,
              unit='dB', min=0.0, max=30.0, step=0.5)
_CROSS_RULES = (CONFIDENCE, FLOOR, CROSS_BANDS, REPAIR)
_LIMIT = (STATISTIC, COVERAGE, LIMIT_CONFIDENCE, K, SIGMA)
_READ = (SOURCE, MORE, QUANTITY, WEIGHTS, AVERAGES, LOW, HIGH)


# ---- reading the project -------------------------------------------------------------------


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.split('\n') if line.strip()]


def _sources(project: Any, params: Mapping[str, Any]) -> list[str]:
    """The matrices named, the first and those with it, each a set of PSDs and named once."""
    names = [params['source'], *_lines(params['more'])]
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if type(project[name]).__name__ != 'Psd':
            raise refused(f'{name} is not a cross-spectral matrix')
    if len(set(names)) != len(names):
        raise refused('a matrix is named twice')
    return names


def _bands(text: str, what: str) -> list[tuple[float, float]]:
    """'20-100, 200-500' as pairs of frequencies."""
    out = []
    for piece in text.replace(';', ',').replace('\n', ',').split(','):
        if not piece.strip():
            continue
        ends = piece.replace(' to ', '-').split('-')
        try:
            low, high = (float(end) for end in ends)
        except ValueError:
            raise bad_request(f'{what} are pairs of frequencies such as "20-100, 200-500", not '
                              f'{piece.strip()!r}') from None
        out.append((low, high))
    return out


def _one_each(text: str, count: int, what: str) -> list[float] | None:
    held = parse_numbers(text, what) if text.strip() else []
    if held and len(held) != count:
        raise bad_request(f'{len(held)} {what} for {count} matrices')
    return held or None


def _square(data: Any, name: str, quantity: str) -> tuple[list[str], np.ndarray, list[str]]:
    """(DOFs, matrix in `UNITS`, notes) of an object's records of one quantity, lines x n x n as
    conj(X_a)·X_b, each pair or its mirror there."""
    from hertzforge.core.matrix_checks import _completed, spectral_matrix

    channels, matrix, filled = spectral_matrix(data, quantity=quantity)
    if not channels:
        raise ValueError(f'{name} holds no matrix of {quantity}; declare its units, or choose '
                         'another quantity')
    dofs = [dof for dof, _quantity in channels]
    try:
        matrix, notes = _completed(matrix, filled, dofs)
    except ValueError as error:
        raise ValueError(f'{name}: {error}') from None
    return dofs, matrix / si_factor(UNITS[quantity]) ** 2, [f'{name}: {note}' for note in notes]


def _records(project: Any, params: Mapping[str, Any]
             ) -> tuple[list[rm.RecordMatrix], list[str]]:
    """Each matrix named as a `RecordMatrix`, and what was done to read them."""
    names = _sources(project, params)
    weights = _one_each(params['weights'], len(names), 'weights') or [1.0] * len(names)
    given = _one_each(params['averages'], len(names), 'averages')
    out, notes = [], []
    for k, name in enumerate(names):
        data = project[name]
        dofs, matrix, said = _square(data, name, params['quantity'])
        if len(dofs) < 2:
            raise ValueError(f'{name} holds one channel, and a reference matrix is of several; '
                             'Derive Specification takes one')
        notes += said
        if given is not None:
            averages = given[k]
        else:
            worth = getattr(data, 'statistical_dof', None)
            if worth is None or not np.isfinite(worth).all():
                raise ValueError(f'{name} does not say how many averages it is worth; give them')
            averages = float(np.min(worth)) / 2.0
        out.append(rm.RecordMatrix(data.abscissa, matrix, tuple(dofs), averages, weights[k],
                                   UNITS[params['quantity']], name, data.source))
    return out, notes


def _band(params: Mapping[str, Any], records: Sequence[rm.RecordMatrix]
          ) -> tuple[float, float] | None:
    """The band asked for, an end not given the records' own; None for every line."""
    if not params['low'] and not params['high']:
        return None
    f = records[0].frequencies
    return params['low'] or float(f[f > 0][0]), params['high'] or float(f[-1])


def _weighing(project: Any, params: Mapping[str, Any], names: Sequence[str],
              records: Sequence[rm.RecordMatrix]) -> list[str]:
    """What the derivation's event says of the sources that this step does not follow."""
    if not params['derivation']:
        return []
    record = project[params['derivation']]
    life = project.get(record.aliases.get(record.environment, record.environment))
    if life is None:                                # a preview's copy, which has no environment
        return []
    listed, out = listed_sources(project, params['derivation']), []
    for name, held in zip(names, records, strict=True):
        if name not in listed:
            if apart := unlisted(project, params['derivation'], [name]):
                out.append(apart.rstrip('.'))
            continue
        if listed[name]['weight'] != held.weight:
            out.append(f'{name} was given the weight {held.weight:g}, and the event says '
                       f'{listed[name]["weight"]:g}')
        if listed[name]['uncertainty_db']:
            out.append(f'the uncertainty adder of {name} was not applied')
    return out


def _accepted(project: Any, params: Mapping[str, Any], finding: str, reason: bool = False
              ) -> dict[str, Any]:
    """The acceptance of `finding` a person recorded in the derivation (or, in a replay, in the
    record replayed); refused, with what to do, when there is none, or none with the reason a
    rule asks for."""
    name = params['derivation']
    found = acceptance_of(project[name] if name else None, finding)
    if found is None:
        raise refused(f'this needs a person\'s acceptance: in the derivation, accept the finding '
                      f'"{finding}" by that name'
                      + (', with the reason in your words' if reason else '')
                      + (', and run this again' if name else ', and run this as a step of it'))
    if reason and not found['text'].strip():
        raise refused(f'"{finding}" was accepted by {found["by"]} with no reason; this one needs '
                      'a stated reason')
    return found


def cap_acceptance(names: Sequence[str]) -> str:
    """What a person accepts, by this name, before a level goes past the cap."""
    return f'Levels of {", ".join(names)} more than {rm.CAP_DB:g} dB above the highest measured'


def motion_acceptance(motion: str, names: Sequence[str]) -> str:
    """The same, for a motion the sensors resolve poorly."""
    return f'{motion} of {", ".join(names)} specified though poorly resolved'


def band_acceptance(low: float, high: float, name: str) -> str:
    """The same, for a band some gauges could not be checked in."""
    return f'{low:g} to {high:g} Hz of {name} used though checked in part'


def approximate_acceptance(name: str) -> str:
    """The same, for cross terms from drives that do not give the levels."""
    return f'Approximate cross terms of {name} where independent drives cannot give the levels'


# ---- findings ------------------------------------------------------------------------------


def _finding(kind: str, record: str, **given: Any) -> SpecifyFinding:
    return SpecifyFinding.of(kind, record_name=record, **given)


def _of_core(found: Mapping[str, Any], record: str, **more: Any) -> SpecifyFinding:
    """A finding of the core's, a plain mapping, as a `SpecifyFinding`."""
    where, size = found['where'], found['size']
    measured, limit, measure, unit = {
        'levels_out_of_reach': (size.get('worst_db'), size.get('allowed_db'), 'at worst', 'dB'),
        'rigid_fit': (size.get('relative_residual'), size.get('allowed'),
                      'of the mean autospectrum', ''),
        'gauge_unchecked': (size.get('redundancy'), size.get('needed'),
                            'of a departure shown', ''),
        'motions_poorly_resolved': (size.get('condition'), size.get('limit'),
                                    'as the condition number', ''),
        'limits_refused_by_controller': (size.get('rank'), size.get('of'),
                                         'motions resolved', ''),
    }.get(found['kind'], (None, None, '', ''))
    said = {'default_action': found['default_action'],
            'actions': tuple(a for a in found['actions'] if a != found['default_action']),
            'person_only': found['person_only'], **more}
    return _finding(
        found['kind'], where.get('record') or record,
        channel_name=str(where.get('channel') or where.get('gauge')
                         or ', '.join(where.get('motions') or ())),
        bands=tuple((float(a), float(b)) for a, b in where.get('bands') or ()),
        measured=measured, limit=None if measured is None else limit, measure=measure, unit=unit,
        effect=found['effect'][0].upper() + found['effect'][1:] + '.',
        details={'where': where, 'size': size}, **said)


def _of_reference(ref: rm.ReferenceMatrix, record: str) -> list[SpecifyFinding]:
    """Every repair, zeroed pair, cap and core finding of a reference."""
    out = []
    for each in ref.repairs:
        said = each.describe()
        out.append(_finding(
            'cross_terms_repaired', record, channel_name=f'after the {each.stage} step',
            bands=((float(each.frequencies[0]), float(each.frequencies[-1])),),
            measured=each.coherence_change, measure='largest change in a coherence',
            effect=said[0].upper() + said[1:] + '.',
            details={'lines': each.frequencies.size, 'how': each.how,
                     'worst_eigenvalue': each.worst_eigenvalue}))
    for each in ref.zeroed:
        why = [f'{count} lines {words}' for count, words in (
            (each.low_coherence, ('where its coherence is too low to tell from noise or under '
                                 'the floor')),
            (each.outside_bands, 'outside the bands the cross terms are kept in')) if count]
        out.append(_finding(
            'pair_zeroed', record, channel_name=' and '.join(each.pair),
            measured=float(each.low_coherence + each.outside_bands), unit='lines',
            measure=f'of {ref.frequencies.size}',
            effect=f'Its cross term is zero at {" and ".join(why)}.',
            details={'low_coherence': each.low_coherence, 'outside_bands': each.outside_bands}))
    reason = ref.settings.get('accept_above_cap')
    for row in ref.levels:
        if row.get('held_by_overall_cap') or row.get('lines_held_by_cap'):
            asked = row['compression_db'] + row['margin_db']
            out.append(_finding(
                'cap_held', record, channel_name=row['channel'],
                measured=asked, unit='dB', measure='asked for over the average',
                effect=f'Its level is held to {rm.CAP_DB:g} dB above the highest measured, over '
                       f'the band or at {row["lines_held_by_cap"]} lines, so it carries less '
                       'than the compression and margin asked for.',
                details={'lines': row['lines_held_by_cap'],
                         'overall': row['held_by_overall_cap']}))
    if reason and ref.highest is not None:
        over = 10.0 * np.log10(ref.autospectra / ref.highest)
        for k, channel in enumerate(ref.channels):
            if over[:, k].max() > rm.CAP_DB * (1 + 1e-9):
                out.append(_finding(
                    'cap_lifted', record, channel_name=channel,
                    measured=float(over[:, k].max()), unit='dB', limit=rm.CAP_DB,
                    measure='above the highest measured',
                    effect=f'It was let past the cap, accepted: {reason}'))
    return out + [_of_core(each, record) for each in ref.findings]


def _quality(step: Any, findings: Sequence[SpecifyFinding], notes: Sequence[str], first: str,
             records: Sequence[rm.RecordMatrix] = (), **results: Any) -> None:
    """Put what was found, what was noted and what each record is worth in the step, with
    `results` under the names the report has words for. A finding holds an issue only from here."""
    entries = {r.label: {'record': r.label, 'channels': list(r.channels),
                         'equivalent_averages': r.averages, 'weight': r.weight}
               for r in records}
    entries.setdefault(first, {'record': first})
    entries[first].update(results)
    for each in findings:
        at = each.record_name if each.record_name in entries else first
        entries[at].setdefault('findings', []).append(each.as_dict())
    if notes:
        entries[first]['notes'] = list(notes)
    step.quality.extend(entries.values())


def _presets(step: Any, *presets: tuple[str, str, Mapping[str, Any]]) -> None:
    for name, reference, sets in presets:
        step.presets.append({'name': name, 'reference': reference, 'sets': dict(sets)})
        if reference and reference not in step.references:
            step.references.append(reference)


def _own(params: Mapping[str, Any], *names: str) -> tuple[str, str, dict[str, Any]]:
    """The preset of values with no published source."""
    return 'This project\'s own', '', {name: params[name] for name in names}


# ---- what is made, and how it is shown -------------------------------------------------------


def _source_of(project: Any, name: str) -> str | None:
    """Where an object says its values came from; None for one that cannot say, a shape set."""
    return getattr(project[name], 'source', None)


def _label(project: Any, names: Sequence[str]) -> str | None:
    """The label of what is made from `names`: simulated when any is, else theirs where all
    agree. One that says nothing leaves the result without one."""
    return rm.combined_source([_source_of(project, name) for name in names])


def _check_of(data: Any) -> str:
    """How the leave-one-out check of the mapping an object rests on came out, as its comment
    says it; '' for one that rests on none."""
    for each in getattr(data, 'comment', None) or ():
        if str(each).startswith(PREDICTED) and CHECKED in str(each):
            return str(each).partition(CHECKED)[2]
    return ''


def _checks_of(project: Any, names: Sequence[str]) -> dict[str, str]:
    """The check of each of `names` that rests on a mapping."""
    return {name: said for name in names if (said := _check_of(project[name]))}


def _of_mapped(project: Any, names: Sequence[str], records: Sequence[rm.RecordMatrix] = (),
               averages: str = '') -> list[SpecifyFinding]:
    """What the mapped ones of `names` leave to know of a reference made from them: their check,
    and a count of averages that is the field's, unless `averages`, as typed, gave others."""
    counted = [] if averages.strip() else [
        _finding('averages_inherited', r.label, measured=r.averages, unit='averages',
                 effect='It takes its count of averages from the field matrix it was predicted '
                        'from, through a mapping. A pair is held to the noise of that many '
                        'averages, which is the field\'s scatter and not the model\'s error.')
        for r in records if marks_of(project[r.label])['predicted']]
    return counted + [_finding('rests_on_mapping', name,
                     effect='It was mapped through mode shapes, so the reference is a model\'s '
                            f'prediction too, and no better than that mapping\'s check: {said}.')
            for name, said in _checks_of(project, names).items()]


def _rests_on(project: Any, names: Sequence[str]) -> list[dict]:
    """The row that says a result is a model's prediction, for one that is."""
    if not marks_of(*(project[name] for name in names))['predicted']:
        return []
    return [v.row('Rests on', 'a model\'s prediction, not a measurement', None, 'warn')]


def _marked(project: Any, obj: Any, names: Sequence[str], predicted: bool = False,
            check: str = '') -> Any:
    """`obj` with the marks its sources' comments give, said on a record each: an inherited
    table's values, or a model's prediction (`core.environment.marks_of`). With the prediction
    goes how its mapping's check came out: `check`, or what its sources say of theirs."""
    check = check or '; '.join(f'{name}: {said}' for name, said
                               in _checks_of(project, names).items())
    marks = marks_of(*(project[name] for name in names))
    said = [mark for mark, on in ((PREDICTED, predicted or marks['predicted']),
                                  (INHERITED, marks['inherited'])) if on]
    comment = [str(each) for each in obj.comment]
    for k, mark in enumerate(said):
        comment[k % len(comment)] = f'{mark}: {comment[k % len(comment)]}'
    if check:
        comment[0] += f'; {CHECKED}{check}'
    obj.comment = comment
    return obj


def _added(project: Any, name: str, obj: Any, beside: str) -> str:
    """Add what was made, linked with what it was made from."""
    added = project.add(name, obj)
    try:
        project.link(beside, added)
    except ValueError:
        # one that does not share its source's geometry is a result all the same
        pass
    return added


def _pairs(n: int) -> list[tuple[int, int]]:
    return [(i, j) for i in range(n) for j in range(i + 1, n)]


def matrix_views(title: str, ref: rm.ReferenceMatrix) -> list[dict]:
    """A matrix as its levels, and the coherence and phase of each pair: curves for the first
    `MOST_PAIRS`, and every pair's coherence as rows beyond that."""
    f, names = ref.frequencies, ref.channels
    levels = ref.autospectra
    out = []
    for unit in dict.fromkeys(ref.units):
        out.append(v.spectrum(
            f'{title}: levels', FREQUENCY, v.axis('Level', f'({unit})²/Hz', 'log'),
            [v.drawable(name, 'reference', f, levels[:, k], positive=True, x_above_zero=True)
             for k, name in enumerate(names) if ref.units[k] == unit], link='frequency'))
    pairs = _pairs(len(names))
    if not pairs or ref.cross_terms == rm.CROSS_NONE:
        return out
    shown = pairs[:MOST_PAIRS]
    some = '' if len(shown) == len(pairs) else f', the first {len(shown)} of {len(pairs)} pairs'
    out.append(v.spectrum(
        f'{title}: coherence{some}', FREQUENCY, v.axis('Coherence', None, 'linear'),
        [v.drawable(f'{names[i]} and {names[j]}', 'reference', f, ref.coherence(i, j),
                    x_above_zero=True) for i, j in shown], link='frequency'))
    out.append(v.spectrum(
        f'{title}: phase{some}', FREQUENCY, v.axis('Phase', '°', 'linear'),
        [v.drawable(f'{names[i]} and {names[j]}', 'reference', f, ref.phase(i, j),
                    x_above_zero=True) for i, j in shown], link='frequency'))
    if some:
        out.append(v.heatmap(
            f'{title}: coherence of every pair', 'Pair',
            [f'{names[i]} and {names[j]}' for i, j in pairs], FREQUENCY, f,
            np.array([ref.coherence(i, j) for i, j in pairs]), 'Coherence', None))
    return out


def _said(findings: Sequence[SpecifyFinding], notes: Sequence[str]) -> list[dict]:
    """The findings as a table, with what each does by default, and the notes."""
    out = []
    if findings:
        from hertzforge.core.specify_findings import ACTIONS
        out.append(v.table('Findings', ('Finding', 'On', 'What It Does', 'By Default',
                                        'Needs a Person'), [
            [each.title, ', '.join(x for x in (each.record_name, each.channel_name) if x),
             each.effect, ACTIONS[each.default_action], 'Yes' if each.person_only else 'No']
            for each in findings]))
    if notes:
        out.append(v.reading('Notes', v.notes(dict.fromkeys(notes), 'warn')))
    return out


def _made_row(added: str, source: str | None) -> list[dict]:
    rows = [v.row('Added', added, None, 'info')]
    if source == SIM:
        rows.append(v.row('Data', 'SIMULATED: a source is', None, 'warn'))
    return rows


# ---- 1. the reference matrix ------------------------------------------------------------------


def _cross_rules(params: Mapping[str, Any]) -> dict[str, Any]:
    return {'coherence_confidence': params['coherence_confidence'] or None,
            'coherence_floor': params['coherence_floor'],
            'cross_bands': _bands(params['cross_bands'], 'the bands of the cross terms') or None,
            'repair': params['repair']}


def _annex_rule(project: Any, params: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """The annex method's settings, its compression within the factor of 4 on the density that
    holds on every path, and its cap lifted only as accepted."""
    for key, what in (('exponent', 'a fatigue exponent'), ('service_seconds', 'a time in service'),
                      ('test_seconds', 'a time on test')):
        if not params[key] > 0:
            raise ValueError(f'the annex\'s method needs {what} above zero; there is no default')
    factor = exaggeration(params['service_seconds'] / params['test_seconds'], params['exponent'])
    if factor > CAP['asd'] * (1.0 + 1e-9):
        least = params['service_seconds'] / CAP['asd'] ** (params['exponent'] / 2.0)
        raise ValueError(f'the compression raises the density {factor:.3g} times, and no more '
                         f'than {CAP["asd"]:g} is taken; test for at least {least:.4g} s')
    reason = ''
    if params['lift_cap']:
        held = _accepted(project, params, cap_acceptance(names), reason=True)
        reason = f'{held["text"].strip()} ({held["by"]})'
    return {'exponent': params['exponent'], 'service_seconds': params['service_seconds'],
            'test_seconds': params['test_seconds'], 'margin_db': params['margin_db'],
            'accept_above_cap': reason}


def _limit_rule(params: Mapping[str, Any]) -> dict[str, Any]:
    """The limit's settings, each given only what it reads."""
    statistic = params['statistic']
    out: dict[str, Any] = {'statistic': statistic, 'coverage': params['coverage']}
    if statistic in ('tolerance', 'distribution_free'):
        out['confidence'] = params['confidence']
    if statistic == 'mean_k':
        out['k'] = params['k']
    if statistic in ('tolerance', 'mean_k') and params['sigma_db'] > 0.0:
        out['sigma_db'] = params['sigma_db']
    return out


def build_annex(project: Any, params: Mapping[str, Any]
                ) -> tuple[rm.ReferenceMatrix, list[rm.RecordMatrix], list[str]]:
    """The reference `project.derive_reference_matrix` makes, with the records read."""
    records, notes = _records(project, params)
    rule = _annex_rule(project, params, [r.label for r in records])
    return rm.derive_annex(records, band=_band(params, records), **rule,
                           **_cross_rules(params)), records, notes


def build_limit(project: Any, params: Mapping[str, Any]
                ) -> tuple[rm.ReferenceMatrix, list[rm.RecordMatrix], list[str]]:
    """The reference `project.derive_limit_rebuild` makes, with the records read."""
    records, notes = _records(project, params)
    return rm.derive_limit_rebuild(records, band=_band(params, records), **_limit_rule(params),
                                   **_cross_rules(params)), records, notes


def _preset_of(params: Mapping[str, Any], method: str) -> list[tuple[str, str, dict[str, Any]]]:
    if method == 'annex':
        published = ('MIL-STD-810H Method 527.2 Annex E outline', OUTLINE, {
            'repair': 'reduced', 'cap_db': rm.CAP_DB})
    else:
        published = ('Limit rebuild: ' + PROPOSAL, '',
                     {key: params[key] for key in ('statistic', 'coverage', 'confidence')})
    return [published, _own(params, 'coherence_confidence')]


def _reference(project: Any, params: dict[str, Any], op_id: str, method: str) -> list[dict]:
    names = _sources(project, params)
    with step_of(project, op_id, params, 'combine',
                 {'source': names[:1], 'more': names[1:]}) as step:
        with core_refusals():
            ref, records, notes = (build_annex if method == 'annex' else build_limit)(
                project, params)
            spec = _marked(project, ref.to_specification(), names)
        notes = [*notes, *ref.notes, *_weighing(project, params, names, records)]
        findings = [*_of_mapped(project, names, records, params['averages']),
                    *_of_reference(ref, names[0])]
        name = (f'{names[0]} Reference Matrix' if method == 'annex' else
                f'{names[0]} Limit Rebuild (Proposed)')
        added = _added(project, name, spec, names[0])
        step.produced.append(added)
        step.note = f'{ref.standing}; cross terms: {ref.cross_terms}'
        _quality(step, findings, notes, names[0], records, cross_terms=ref.cross_terms)
        _presets(step, *_preset_of(params, method))
    rows = [*_made_row(added, ref.source), *_rests_on(project, names),
            v.row('Method', ref.standing, None,
                                                 'warn' if ref.proposed else 'info'),
            v.row('Cross terms', ref.cross_terms, None, 'info')]
    return [*matrix_views(added + (', this project\'s own proposal' if ref.proposed else ''), ref),
            v.reading(added, rows), *_said(findings, notes)]


def derive_reference_matrix(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_reference_matrix`: the reference by the published outline
    (`core.reference_matrix.derive_annex`)."""
    return _reference(project, params, 'project.derive_reference_matrix', 'annex')


def derive_limit_rebuild(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_limit_rebuild`: a statistical limit for the levels and the averaged
    coherence and phase (`core.reference_matrix.derive_limit_rebuild`), this project's own
    proposal."""
    return _reference(project, params, 'project.derive_limit_rebuild', 'limit_rebuild')


# ---- levels alone ---------------------------------------------------------------------------

LEVELS = Param('source', 'Levels', 'enum', options_from='objects:psd|specification')
CROSS = Param('cross', 'Cross terms', 'enum', options=(
    Option('none', 'None: levels only'),
    Option('independent_drives', 'Independent drives')))
FRFS = Param('frfs', 'FRFs, drives to channels', 'enum', default='', options_from='objects:frf',
             shown_with=('cross', 'independent_drives'))
UNMET = Param('unmet', 'Where the drives cannot give the levels', 'enum', default='none',
              options=(Option('none', 'No cross terms there'),
                       Option('approximate', 'The nearest drives\', as accepted')),
              shown_with=('cross', 'independent_drives'))


def _lab_frfs(project: Any, name: str, rows: Sequence[str] | None, frequency: np.ndarray,
              quantity: str) -> tuple[np.ndarray, list[str], list[str]]:
    """(FRFs, rows, drives) of an object on the lines given, lines x rows x drives, in `UNITS`
    per SI of the drive, at the DOFs `rows` in their order or at every one of the quantity. A line
    or a row it does not hold is refused, since nothing here is interpolated."""
    from hertzforge.core.matrix_checks import frf_matrix

    outs, into, matrix, filled = frf_matrix(project[name])
    f = np.asarray(project[name].abscissa, dtype=float)
    at = np.clip(np.searchsorted(f, frequency - 1e-9 * np.abs(frequency)), 0, len(f) - 1)
    if not np.allclose(f[at], frequency, rtol=1e-6, atol=1e-9):
        off = frequency[~np.isclose(f[at], frequency, rtol=1e-6, atol=1e-9)][0]
        raise ValueError(f'{name} has no line at {off:g} Hz; the FRFs and the levels have to be '
                         'on one set of lines')
    held = [dof for dof, out in outs if out == quantity]
    rows = held if rows is None else list(rows)
    missing = [dof for dof in rows if dof not in held]
    if missing:
        raise ValueError(f'{name} has no {quantity} response at {", ".join(missing)}')
    pick = [outs.index((dof, quantity)) for dof in rows]
    if not filled[pick].all():
        raise ValueError(f'{name} does not hold an FRF from every drive to every channel')
    return matrix[at][:, pick] / si_factor(UNITS[quantity]), rows, [dof for dof, _q in into]


def build_levels(project: Any, params: Mapping[str, Any]
                 ) -> tuple[rm.ReferenceMatrix, list[rm.RecordMatrix], list[str]]:
    """The reference `project.reference_from_levels` makes; it reads no record matrices."""
    from hertzforge.core.data import autospectrum

    name, quantity = params['source'], params['quantity']
    data = project[name]
    rows = [i for i in range(data.num_records) if autospectrum(data, i)
            and data.known_dim(i) == f'{quantity}**2/frequency']
    channels = [str(data.response_dof[i]) for i in rows]
    if len(rows) < 2:
        raise ValueError(f'{name} holds {len(rows)} levels of {quantity}, and a reference '
                         'matrix is of several channels')
    f = np.asarray(data.abscissa, dtype=float)
    levels = np.real(np.asarray(data.ordinate)[rows]).T / si_factor(UNITS[quantity]) ** 2
    # 0 Hz, and the lines outside a specification's band, hold no level on any channel
    keep = (f > 0) & (levels > 0).any(axis=1)
    if params['low'] or params['high']:
        keep &= (f >= params['low']) & (f <= (params['high'] or np.inf))
    if keep.sum() < 2:
        raise ValueError(f'{name} has fewer than two lines with a level in the band')
    notes = [] if len(rows) == data.num_records else [
        f'{data.num_records - len(rows)} records of {name} were not read: only its levels are']
    given: dict[str, Any] = {}
    if params['cross'] == 'independent_drives':
        if not params['frfs']:
            raise ValueError('independent drives need the FRFs from the drives to the channels')
        if params['unmet'] == 'approximate':
            _accepted(project, params, approximate_acceptance(name))
        given = {'frf': _lab_frfs(project, params['frfs'], channels, f[keep], quantity)[0],
                 'unmet': params['unmet']}
    sources = [_source_of(project, each) for each in
               (name, *([params['frfs']] if given else []))]
    ref = rm.from_levels(f[keep], levels[keep], channels, cross=params['cross'],
                         unit=UNITS[quantity], sources=sources, **given)
    return ref, [], notes


def reference_from_levels(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.reference_from_levels`: a reference where only levels are known, its cross terms
    none or those of independent drives (`core.reference_matrix.from_levels`)."""
    name = params['source']
    independent = params['cross'] == 'independent_drives'
    beside = [params['frfs']] if independent and params['frfs'] else []
    with step_of(project, 'project.reference_from_levels', params, 'combine',
                 {'source': [name], 'frfs': beside}) as step:
        with core_refusals():
            ref, _records_read, notes = build_levels(project, params)
            spec = _marked(project, ref.to_specification(), [name, *beside])
        findings = _of_reference(ref, name)
        mapped = _of_mapped(project, [name])
        if params['unmet'] == 'approximate' and independent:
            # accepted before it ran, or it would not have
            findings = [SpecifyFinding.from_dict({
                **each.as_dict(), 'default_action': 'accept_approximate',
                'actions': tuple(a for a in ('none_there', *each.actions)
                                 if a != 'accept_approximate'), 'person_only': False})
                for each in findings]
        added = _added(project, f'{name} Reference ({"Independent Drives" if independent else "Levels Only"})',
                       spec, name)
        step.produced.append(added)
        step.note = f'cross terms: {ref.cross_terms}'
        findings = [*mapped, *findings]
        _quality(step, findings, notes, name, cross_terms=ref.cross_terms)
        _presets(step, ('MIL-STD-810H Method 527.2 Annex E independent drives', INDEPENDENT,
                        {'cross': 'independent_drives'}) if independent else
                 _own(params, 'cross'))
    rows = [*_made_row(added, ref.source), *_rests_on(project, [name, *beside]),
            v.row('Cross terms', ref.cross_terms, None, 'info')]
    return [*matrix_views(added, ref), v.reading(added, rows), *_said(findings, notes)]


# ---- 2. table coordinates -------------------------------------------------------------------

GEOMETRY = Param('geometry', 'Geometry of the sensors', 'enum', options_from='objects:geometry')
POINT = Param('reference_point', 'Reference point (x, y, z)', 'string', length=True)
PRESET = Param('states', 'Motions', 'enum', options=(
    Option('3dof', '3-DOF: X, Y, Z specified, rotations free'),
    Option('6dof', '6-DOF: all specified')))
STATES = tuple(
    Param(f'state_{m.lower()}', m, 'enum', default='', options=(
        Option('', 'As chosen above'), Option('specified', 'Specified'),
        Option('limited', 'Limited'), Option('free', 'Free'))) for m in tc.MOTIONS)
CEILINGS = Param('ceilings', 'Ceilings of limited motions ("RX: 0.01"; blank: as derived)',
                 'string', default='')
ROTATIONS = Param('rotations', 'Rotations in', 'enum', default='sensor', options=(
    Option('sensor', 'g per meter'), Option('rad/s**2', 'rad/s²')))
RIGID = Param('rigid_share', 'Rigid share asked for', 'number',
              default=1.0 - tc.RESIDUAL_THRESHOLD, min=0.5, max=0.999, step=0.01)
CONDITION = Param('condition_limit', 'Condition number, at most', 'number',
                  default=tc.CONDITION_LIMIT, min=1.0, max=tc.CONDITION_LIMIT, step=1.0)
POOR = Param('accept_motions', 'Poorly resolved motions to specify, as accepted ("RX, RY")',
             'string', default='')
METHOD = Param('method', 'Levels', 'enum', default='annex', options=(
    Option('annex', 'MIL-STD-810H Method 527.2 Annex E'),
    Option('limit_rebuild', 'Limit rebuild (this project\'s own proposal)')))
#: the annex's settings where the method may be the other: no value stands for one not given
_IF_ANNEX = tuple(Param(p.name, p.label, p.type, unit=p.unit, min=0.0, max=p.max, step=p.step,
                        default=0.0, shown_with=('method', 'annex'))
                  for p in (EXPONENT, SERVICE, TEST, MARGIN))


def _geometry(project: Any, name: str, dofs: Sequence[str], point: str) -> tc.RigidGeometry:
    """Where each sensor is and the way it points, from the geometry its DOFs name."""
    from hertzforge.drawing.viz.geometry import dof_arrow_vectors

    geometry = project[name]
    if not geometry.units_defined:
        raise ValueError(f'{name} has no declared length unit; declare it first')
    if any('R' in dof.upper() for dof in dofs):
        raise ValueError('a rotational DOF is not a sensor on a rigid part here')
    hits = dof_arrow_vectors(geometry, dofs)
    lost = [dof for dof, hit in zip(dofs, hits, strict=True) if hit is None]
    if lost:
        raise ValueError(f'{name} does not place {", ".join(lost)}')
    at = parse_numbers(point, 'the reference point')
    if len(at) != 3:
        raise ValueError('the reference point is three numbers: x, y, z')
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    return tc.RigidGeometry(
        tuple(tc.Sensor(dof, tuple(xyz[hit[0]]), tuple(hit[1]))
              for dof, hit in zip(dofs, hits, strict=True)),
        (at[0], at[1], at[2]), UNITS['acceleration'], 'm')


def _motions(text: str) -> list[str]:
    out = [piece.strip().upper() for piece in text.replace(';', ',').split(',') if piece.strip()]
    for each in out:
        if each not in tc.MOTIONS:
            raise ValueError(f'{each!r} is not a motion; one of ' + ', '.join(tc.MOTIONS))
    return out


def _ceilings(text: str) -> dict[str, float]:
    out = {}
    for piece in text.replace(';', ',').split(','):
        if not piece.strip():
            continue
        motion, colon, value = piece.partition(':')
        try:
            if not colon:
                raise ValueError
            out[_motions(motion)[0]] = float(value)
        except (ValueError, IndexError):
            raise ValueError(f'a ceiling is a motion and a level such as "RX: 0.01", not '
                             f'{piece.strip()!r}') from None
    return out


def build_table(project: Any, params: Mapping[str, Any]
                ) -> tuple[tc.TableReference, list[rm.RecordMatrix], list[str]]:
    """The reference `project.derive_table_reference` makes, with the records read."""
    records, notes = _records(project, {**params, 'quantity': 'acceleration'})
    names = [r.label for r in records]
    geometry = _geometry(project, params['geometry'], records[0].channels, params['reference_point'])
    states = tc.motion_states(params['states'], **{
        m: params[f'state_{m.lower()}'] for m in tc.MOTIONS if params[f'state_{m.lower()}']})
    poor = _motions(params['accept_motions'])
    for motion in poor:
        _accepted(project, params, motion_acceptance(motion, names))
    rule = (_annex_rule(project, params, names) if params['method'] == 'annex'
            else _limit_rule(params))
    table = tc.derive_table_reference(
        records, geometry, states, rigid_share=params['rigid_share'], method=params['method'],
        rotations=params['rotations'], ceilings=_ceilings(params['ceilings']),
        band=_band(params, records), condition_limit=params['condition_limit'],
        accept_poorly_resolved=poor, **rule, **_cross_rules(params))
    return table, records, notes


def _of_table(table: tc.TableReference, record: str) -> list[SpecifyFinding]:
    """What the fit, the layout and the way the reference is carried leave to settle."""
    out = _of_reference(table.reference, record)
    for each in table.findings:
        more: dict[str, Any] = {}
        if each['kind'] == 'motions_poorly_resolved':
            # one specified was accepted by name before this ran, and one free is not specified:
            # only a limited one, whose ceiling rests on it, is still open
            open_yet = [m for m in each['where']['motions'] if table.states[m] == 'limited']
            more['person_only'] = bool(open_yet)
        out.append(_of_core(each, record, **more))
    for motion in table.ceilings:
        out.append(_finding('limit_in_side_file', record, channel_name=motion, effect=SIDE_FILE))
    out.append(_finding('transformation_reader', record, effect=ONE_READER))
    return out


def derive_table_reference(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_table_reference`: the motions of a reference point of a rigid part, from
    the sensors on it, as a reference (`core.table_coordinates.derive_table_reference`)."""
    names = _sources(project, params)
    annex = params['method'] == 'annex'
    with step_of(project, 'project.derive_table_reference', params, 'shape',
                 {'source': names[:1], 'more': names[1:],
                  'geometry': [params['geometry']]}) as step:
        with core_refusals():
            table, records, notes = build_table(project, params)
            spec = _marked(project, table.reference.to_specification(), names)
        ref = table.reference
        notes = [*notes, *ref.notes, *_weighing(project, params, names, records)]
        findings = [*_of_mapped(project, names, records, params['averages']),
                    *_of_table(table, names[0])]
        added = _added(project, f'{names[0]} Table Reference'
                       + ('' if annex else ' (Proposed)'), spec, names[0])
        step.produced.append(added)
        step.note = (f'{ref.standing}; motions at ({params["reference_point"]}) m of '
                     f'{len(table.geometry.sensors)} sensors; the response transformation is '
                     'written with the reference folder')
        _quality(step, findings, notes, names[0], records, cross_terms=ref.cross_terms,
                 condition=float(table.fit.scaled_condition), resolved=list(table.fit.resolved),
                 limited=list(table.ceilings))
        _presets(step, *_preset_of(params, params['method']),
                 _own(params, 'rigid_share', 'condition_limit'))
    rows = [*_made_row(added, ref.source), *_rests_on(project, names),
            v.row('Method', ref.standing, None, 'warn' if ref.proposed else 'info'),
            v.row('Fit', table.fit.describe(), None, 'info')]
    quality = []
    for each in table.quality:
        lines = [v.drawable(gauge, 'measured', each.frequencies, 100.0 * each.explained[:, k],
                            x_above_zero=True) for k, gauge in enumerate(each.gauges)]
        quality.append(v.spectrum(f'{each.label}: motion the rigid fit explains', FREQUENCY,
                                  v.axis('Explained', '%', 'linear'), lines, link='frequency'))
    limits = [v.spectrum(
        f'{motion}: ceiling, carried in a side file', FREQUENCY,
        v.axis('Ceiling', f'({table.units[motion]})²/Hz', 'log'),
        [v.drawable(motion, 'tolerance', ref.frequencies, level, positive=True,
                    x_above_zero=True)], link='frequency')
        for motion, level in table.ceilings.items()]
    states = v.table('Motions', ('Motion', 'State', 'Unit', 'Rests on Unchecked'), [
        [m, table.states[m].capitalize(), table.units[m],
         ', '.join(table.unchecked_motions.get(m, ()))] for m in tc.MOTIONS])
    return [*matrix_views(added, ref), *limits, *quality, states, v.reading(added, rows),
            *_said(findings, notes)]


# ---- the folder a controller reads ----------------------------------------------------------

DERIVED_IN = Param('derivation', 'Derivation', 'enum', options_from='objects:derivation_record')
SPECIFICATION = Param('specification', 'Reference', 'enum', options_from='objects:specification')
FOLDER = Param('folder', 'New folder on the service\'s machine', 'string')

#: how each operation's reference is made again from its step, for its folder
BUILDERS = {'project.derive_reference_matrix': build_annex,
            'project.derive_limit_rebuild': build_limit,
            'project.reference_from_levels': build_levels,
            'project.derive_table_reference': build_table}


def write_reference_folder(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.write_reference_folder`: a reference a step of the derivation made, as the folder
    the random module for several shakers reads, with the response transformation and the
    ceilings a specification has no place for. It is made again from the step's own values, and
    refused unless its sources and the specification are still what the step recorded."""
    record, name = project[params['derivation']], params['specification']
    called = {now: then for then, now in record.aliases.items()}
    was = called.get(name, name)
    step = next((each for each in reversed(record.steps) if each['operation'] in BUILDERS
                 and any(made['name'] == was for made in each['produced'])), None)
    if step is None:
        raise refused(f'no step of {params["derivation"]} made {name} as a reference matrix')
    made = next(each for each in step['produced'] if each['name'] == was)
    if content_hash(project[name]) != made['sha256']:
        raise refused(f'{name} is not what its step made; do the step again')
    for each in step['reads']:
        now = record.aliases.get(each['name'], each['name'])
        if now != each['name']:
            raise refused(f'{each["name"]}, which it was made from, is now called {now}; name it '
                          'as it was to write the folder')
        if now not in project or content_hash(project[now]) != each['sha256']:
            raise refused(f'{now} is not what {name} was made from; do the step again')
    folder = os.path.expanduser(params['folder'].strip())
    if not os.path.isabs(folder):
        raise refused(f'{params["folder"]!r} is not a full path; name a folder to write')
    if os.path.isdir(folder) and os.listdir(folder):
        raise refused(f'{folder} is not empty; name a new folder')
    with core_refusals():
        built, _read, _notes = BUILDERS[step['operation']](
            project, {**step['params'], 'derivation': params['derivation']})
        ref = built.reference if isinstance(built, tc.TableReference) else built
        steps = np.diff(ref.frequencies)
        if not np.allclose(steps, steps[0], rtol=1e-6):
            raise ValueError('its lines are not evenly spaced, as a controller\'s are')
        df = float(steps[0])
        # the folder's layout has no field for a model's prediction, so its provenance says it
        predicted = [str(each) for each in project[name].comment
                     if str(each).startswith(PREDICTED)]
        digest = built.write(folder, df_hz=df, lines=round(float(ref.frequencies[-1]) / df) + 1,
                             assumptions=predicted)
    rows = [v.row('Folder', folder, None, 'info'), v.row('Content', digest, None, 'info'),
            v.row('Line spacing', df, 'Hz', 'info'),
            v.row('State', f'Revision {record.revision}, issued' if record.frozen
                  else 'A draft: the derivation is not issued', None,
                  'info' if record.frozen else 'warn')]
    if ref.source == SIM:
        rows.append(v.row('Data', 'SIMULATED: a source is', None, 'warn'))
    rows += _rests_on(project, [name])
    if isinstance(built, tc.TableReference):
        rows += v.notes([ONE_READER, *([SIDE_FILE] if built.ceilings else [])], 'warn')
    return [v.reading(f'{name} written', rows)]


# ---- 3. field gauges to lab control points --------------------------------------------------

FIELD = Param('source', 'Field matrix, at the gauges', 'enum',
              options_from='objects:psd|specification')
SHAPES = Param('shapes', 'Mode shapes', 'enum', options_from='objects:shape_set')
CONTROLS = Param('controls', 'Control points (nodes "12, 45", or DOFs "12X+, 45Z+")', 'string',
                 suggest='project.suggest_controls')
COUNT = Param('count', 'Points for Suggest to choose', 'integer', default=4, min=1, max=100,
              step=1)
BANDS = Param('bands', 'Bands (Hz: "100-230, 230-400")', 'string')
RULE = Param('rule', 'Modes of a band', 'enum', options=(
    Option('nearest', 'The nearest, so many'),
    Option('factor', 'Those within a factor of the band')))
NEAREST = Param('nearest', 'Modes, nearest first', 'integer', default=0, min=0, max=1000, step=1,
                shown_with=('rule', 'nearest'))
FACTOR = Param('factor', 'Factor', 'number', default=0.0, min=0.0, max=100.0, step=0.1,
               shown_with=('rule', 'factor'))
ALLOWED = Param('allowed_db', 'Error the model may have', 'number', unit='dB', min=0.0, max=30.0,
                step=0.5)
REGULARIZE = Param('regularize', 'Tikhonov weight for unresolved bands (0: refuse them)',
                   'number', default=0.0, min=0.0)
LEAVE_OUT = Param('leave_out', 'Left out at a time', 'enum', default='point', options=(
    Option('point', 'Each whole point'), Option('channel', 'One channel (optimistic)')))
IN_PART = Param('accept_bands', 'Bands checked in part to use, as accepted ("230-400")',
                'string', default='')
ZONE = Param('zone', 'Zone level, above the model\'s limit', 'enum', default='',
             options_from='objects:psd|specification')
ZONE_RECORD = Param('zone_record', 'Zone level record', 'integer', default=1, min=1, step=1)


def _rule(params: Mapping[str, Any]) -> ftl.ModeRule:
    if params['rule'] == 'nearest':
        if not params['nearest']:
            raise ValueError('say how many modes are the nearest; there is no default')
        return ftl.ModeRule(nearest=params['nearest'])
    if not params['factor']:
        raise ValueError('say the factor modes are taken within; there is no default')
    return ftl.ModeRule(factor=params['factor'])


def _modes(shapes: Any) -> np.ndarray:
    """The modes' frequencies, a solver's near-zero rigid-body ones at 0 Hz."""
    f = np.asarray(shapes.frequency, dtype=float)
    return np.where(f < RIGID_BELOW, 0.0, f)


def _phi(shapes: Any, name: str, dofs: Sequence[str]) -> np.ndarray:
    from hertzforge.core.transform import matrix_at

    at = matrix_at(shapes, dofs)
    if at.missing:
        raise ValueError(f'{name} has no shape at {", ".join(at.missing)}')
    values = np.asarray(at.values)
    if np.iscomplexobj(values) and np.abs(values.imag).max() > 0:
        raise ValueError(f'{name} holds complex shapes, and the mapping takes real ones')
    return np.real(values)


def _dofs(text: str) -> list[str]:
    """Control DOFs from nodes, each in three directions, or DOFs."""
    out: list[str] = []
    for piece in text.replace(';', ',').replace('\n', ',').split(','):
        piece = piece.strip()
        if piece:
            out += [f'{int(piece)}{axis}+' for axis in 'XYZ'] if piece.isdigit() else [piece]
    if not out:
        raise ValueError('name the control points: nodes, or DOFs')
    if len(set(out)) != len(out):
        raise ValueError('a control point is named twice')
    return out


def _field(project: Any, name: str) -> tuple[np.ndarray, list[str], np.ndarray, list[str]]:
    """(lines, gauges, matrix, notes) of a field matrix, without 0 Hz."""
    dofs, matrix, notes = _square(project[name], name, 'acceleration')
    f = np.asarray(project[name].abscissa, dtype=float)
    return f[f > 0], dofs, matrix[f > 0], notes


def _averages_of(data: Any, quantity: str) -> float | None:
    """The independent averages a matrix's records of one quantity are worth, the least of them,
    as `_records` reads them; None for one that does not say."""
    worth = getattr(data, 'statistical_dof', None)
    if worth is None:
        return None
    held = np.asarray(worth, dtype=float)[[data.known_dim(k) == f'{quantity}**2/frequency'
                                           for k in range(data.num_records)]]
    return float(held.min()) / 2.0 if held.size and np.isfinite(held).all() else None


def _status_rows(check: ftl.LeaveOneOut) -> list[list[str]]:
    """The check, a row per band."""
    rows = []
    for k, (low, high) in enumerate(check.bands):
        errors = check.band_db[k]
        read = np.isfinite(errors)
        worst = (f'{errors[read].max():.2f} dB at '
                 f'{check.gauges[int(np.nanargmax(np.where(read, errors, np.nan)))]}'
                 if read.any() else 'not judged')
        used = ('Yes' if high <= check.limit else
                'Accepted, but past the limit' if (low, high) in check.accepted else 'No')
        rows.append([f'{low:g} to {high:g} Hz', check.status[k].replace('_', ' ').capitalize(),
                     worst, ', '.join(check.unchecked[k]), used])
    return rows


def _check_said(check: ftl.LeaveOneOut, limit: float) -> str:
    """The check in a line, as what rests on the mapping carries it: how far up the model was
    used, and each band's status and worst gauge."""
    return f'used to {limit:g} Hz; ' + ', '.join(
        f'{band} {status.lower()}, {worst}' + (', accepted' if edges in check.accepted else '')
        for edges, (band, status, worst, *_rest)
        in zip(check.bands, _status_rows(check), strict=True))


def _is_reference(data: Any) -> bool:
    """Whether a field matrix given is a specification, so derived and not measured."""
    from hertzforge.core.data import Specification

    return isinstance(data, Specification)


def _of_check(out: ftl.Expansion, record: str) -> list[SpecifyFinding]:
    check, found = out.check, []
    kinds = {ftl.FAIL: 'model_band_failed', ftl.IN_PART: 'model_band_in_part',
             ftl.UNCHECKED: 'model_band_unchecked'}
    for k, (low, high) in enumerate(check.bands):
        if check.status[k] not in kinds:
            continue
        errors = check.band_db[k][np.isfinite(check.band_db[k])]
        accepted = (low, high) in check.accepted
        said = {'model_band_failed': 'A gauge left out was not predicted within what was allowed',
                'model_band_in_part': 'Some gauges could not be checked: '
                                      + ', '.join(check.unchecked[k]),
                'model_band_unchecked': 'No gauge could be checked'}[kinds[check.status[k]]]
        given: dict[str, Any] = {}
        if accepted:
            given = {'default_action': 'accept_by_name', 'actions': ('stop_model', 'add_gauges')}
        found.append(_finding(
            kinds[check.status[k]], record, bands=((low, high),),
            measured=float(errors.max()) if len(errors) else None, unit='dB',
            limit=check.allowed_db if len(errors) else None,
            measure='at the worst gauge' if len(errors) else '',
            effect=said + ('; accepted by name.' if accepted else '; the model is not used '
                           'there or above.'), **given))
    if check.limit < check.bands[-1][1]:
        found.append(_finding(
            'model_limit', record, measured=float(check.limit), unit='Hz', measure='at most',
            effect=f'Above it the model is not used: {check.reason}.'))
    return found


def _object_like(like: Any, f: np.ndarray, matrix: np.ndarray, dofs: Sequence[str],
                 said: str, source: str | None) -> Any:
    """A matrix at `dofs` as an object of the kind of `like`, a specification or a set of PSDs."""
    from hertzforge.core.data import Psd, Specification

    n = len(dofs)
    kind = Specification if isinstance(like, Specification) else Psd
    out = kind(f, np.array([matrix[:, i, j] for i in range(n) for j in range(n)]),
               response_dof=[a for a in dofs for _b in dofs],
               reference_dof=[b for _a in dofs for b in dofs],
               ordinate_dim='acceleration**2/frequency', comment=[said] * n * n)
    out.interpolation = 'bin'
    out.source = source
    return out


def expand_field(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.expand_field`: a field matrix taken from the gauges to the lab's control points
    through mode shapes (`core.field_to_lab.expand`), used up to where its leave-one-out check
    supports it, and above that the zone's level with no coherence (`splice_zone_level`) or
    nothing."""
    from hertzforge.core.compliance import log_interpolate

    name, shapes_name, zone = params['source'], params['shapes'], params['zone']
    with step_of(project, 'project.expand_field', params, 'check_issue',
                 {'source': [name], 'shapes': [shapes_name],
                  'zone': [zone] if zone else []}) as step:
        with core_refusals():
            f, gauges, matrix, notes = _field(project, name)
            shapes, targets = project[shapes_name], _dofs(params['controls'])
            bands = _bands(params['bands'], 'the bands')
            in_part = _bands(params['accept_bands'], 'the bands accepted')
            for band in in_part:
                if band not in bands:
                    raise ValueError(f'{band[0]:g} to {band[1]:g} Hz is not one of the bands')
                _accepted(project, params, band_acceptance(*band, name))
            out = ftl.expand(
                f, matrix, _phi(shapes, shapes_name, gauges),
                _phi(shapes, shapes_name, targets), _modes(shapes), bands, _rule(params),
                allowed_db=params['allowed_db'], regularize=params['regularize'] or None,
                gauges=gauges, targets=targets, leave_out=params['leave_out'],
                accept_in_part=in_part)
            level = np.full(len(f), np.nan)
            if zone:
                held, record = project[zone], params['zone_record'] - 1
                if record >= held.num_records:
                    raise ValueError(f'{zone} has {held.num_records} records')
                if held.known_dim(record) != 'acceleration**2/frequency':
                    raise ValueError(f'{held.record_label(record)} of {zone} is not a level of '
                                     'acceleration')
                level = log_interpolate(f, held.abscissa, np.real(held.ordinate[record])) \
                    / si_factor(UNITS['acceleration']) ** 2
            spliced = ftl.splice_zone_level(out, level)
            keep = spliced.source != ftl.NOTHING
            if keep.sum() < 2 or not (spliced.source == ftl.MODEL).any():
                status = '; '.join(f'{row[0]}: {row[1].lower()}, {row[2]}'
                                   for row in _status_rows(out.check))
                raise ValueError(f'the model is not supported in any band ({status}): '
                                 f'{out.check.reason}. ' + (
                                     f'{name} is a reference already derived. {WHY_FIRST}. '
                                     f'Instead, {MAP_FIRST}' if _is_reference(project[name]) else
                                     'Add gauges, change the bands or the modes, or accept by '
                                     'name a band checked in part'))
            read = [name, shapes_name, *([zone] if zone else [])]
            source = _label(project, read)
            made = _marked(project, _object_like(
                project[name], f[keep],
                spliced.density[keep] * si_factor(UNITS['acceleration']) ** 2, targets,
                f'{name} at the control points through {shapes_name}, to {spliced.limit:g} Hz',
                source), read, predicted=True, check=_check_said(out.check, spliced.limit))
            averages = _averages_of(project[name], 'acceleration')
            if averages is None:
                notes.append(f'{name} does not say how many averages it is worth, so the mapped '
                             'matrix does not either')
            else:
                made.statistical_dof = np.full(made.num_records, 2.0 * averages)
                notes.append(f'{averages:.4g} averages, inherited from {name}: they stand for the '
                             'field\'s scatter and not for the model\'s error'
                             + (', nor for the zone\'s level' if zone else ''))
        findings = _of_check(out, name)
        if _is_reference(project[name]):
            findings.insert(0, _finding(
                'derived_before_mapping', name,
                effect=f'{WHY_FIRST}. The order that works: {MAP_FIRST}.'))
        notes = list(dict.fromkeys([*notes, *out.notes, *spliced.notes]))
        added = _added(project, f'{name} at Control Points', made, name)
        step.produced.append(added)
        step.models.append(shapes_name)
        step.note = (f'a model\'s prediction, not a measurement: {out.rule.describe()}; used to '
                     f'{spliced.limit:g} Hz')
        _quality(step, findings, notes, name, limit=float(spliced.limit))
        _presets(step, _own(params, 'leave_out', 'regularize'))
    shown = rm.ReferenceMatrix(f[keep], spliced.density[keep], tuple(targets),
                               (UNITS['acceleration'],) * len(targets), 'levels', 'expanded', {})
    check = v.table('Leave-one-out check', ('Band', 'Status', 'Worst Gauge', 'Not Checked',
                                            'Model Used'), _status_rows(out.check))
    rows = [*_made_row(added, source),
            v.row('Rests on', f'a model\'s prediction ({shapes_name}), not a measurement', None,
                  'warn'),
            v.row('Model used to', float(spliced.limit), 'Hz', 'info'),
            v.row('Why it stops', out.check.reason, None, 'info'),
            *(v.row('The check', each, None, 'info') for each in (MEASURED_ON, *CHECK_LIMITS))]
    return [*matrix_views(f'{added}, a model\'s prediction', shown), check,
            v.reading(added, rows), *_said(findings, notes)]


# ---- choosing points ------------------------------------------------------------------------


def _candidates(shapes: Any, name: str, text: str, without: Sequence[str] = ()
                ) -> tuple[list[str], np.ndarray]:
    """(nodes, shapes (points, 3, modes)) of the candidate points: those named, or every node the
    set has in all three directions, but not those in `without`."""
    from hertzforge.core.data import parse_dof

    from .parsing import parse_id_runs

    if text.strip():
        nodes = [str(k) for k in parse_id_runs(text)]
    else:
        held: dict[str, set[str]] = {}
        for dof in shapes.coordinate:
            node, direction = parse_dof(dof)
            if node is not None:
                held.setdefault(str(node), set()).add(str(direction).upper().rstrip('+-'))
        nodes = [node for node, axes in held.items() if {'X', 'Y', 'Z'} <= axes]
    nodes = [node for node in nodes if node not in without]
    if not nodes:
        raise ValueError(f'{name} has no candidate point with shapes in three directions')
    if len(nodes) > MOST_CANDIDATES:
        raise ValueError(f'{len(nodes)} candidate points is more than {MOST_CANDIDATES}; name '
                         'the ones to choose from')
    phi = _phi(shapes, name, [f'{node}{axis}+' for node in nodes for axis in 'XYZ'])
    return nodes, phi.reshape(len(nodes), 3, -1)


def _reason(choice: ftl.PointChoice, bands: Sequence[tuple[float, float]]) -> str:
    """Why these points: what was resolved, and how well, band by band."""
    said = ', '.join(f'{low:g} to {high:g} Hz: ' + (f'{c:.3g}' if np.isfinite(c) else
                                                    'its modes are not told apart')
                     for (low, high), c in zip(bands, choice.band_condition, strict=True))
    short = '' if len(choice.planned) == len(choice.modes) else \
        f' (the choice could be made for {len(choice.planned)} of them)'
    return (f'Chosen by Effective Independence to tell apart the {len(choice.modes)} modes the '
            f'bands use{short}. Condition number of the shapes there, lower is better: {said}. '
            'It rests on the model\'s shapes, and says nothing of where a gauge can be mounted.')


def suggest_controls(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The control points Suggest offers for `project.expand_field`, a list of nodes away from
    the gauges, and the reason. Nothing is applied."""
    from hertzforge.core.data import parse_dof

    for key in ('source', 'shapes', 'bands', 'rule'):
        if not params.get(key):
            raise bad_request(f'project.suggest_controls needs "{key}"')
    for key in ('source', 'shapes'):
        if params[key] not in project:
            raise refused(f'the project has no object {params[key]!r}')
    given = {'nearest': 0, 'factor': 0.0, 'count': COUNT.default, **params}
    with core_refusals():
        gauges = _square(project[given['source']], given['source'], 'acceleration')[0]
        shapes, bands = project[given['shapes']], _bands(str(given['bands']), 'the bands')
        nodes, phi = _candidates(shapes, given['shapes'], '',
                                 [str(parse_dof(dof)[0]) for dof in gauges])
        choice = ftl.choose_points(phi, int(given['count']), _modes(shapes), bands, _rule(given))
    order = (f'{given["source"]} is a reference already derived, and mapping it is the wrong '
             f'order: {MAP_FIRST}. ' if _is_reference(project[given['source']]) else '')
    return {'value': ', '.join(nodes[k] for k in choice.points),
            'reason': order + _reason(choice, bands)}


def choose_points(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.choose_gauges_and_controls`: where to put field gauges and lab control points
    (`core.field_to_lab.choose_gauges_and_controls`), with the reason. A suggestion: nothing is
    added or applied."""
    name = params['shapes']
    with core_refusals():
        shapes, bands = project[name], _bands(params['bands'], 'the bands')
        nodes, phi = _candidates(shapes, name, params['candidates'])
        picked = ftl.choose_gauges_and_controls(phi, params['gauges'], params['controls'],
                                                _modes(shapes), bands, _rule(params))
    rows = []
    for what, choice in zip(('Field gauges', 'Control points'), picked, strict=True):
        rows += [v.row(what, ', '.join(nodes[k] for k in choice.points), None, 'info'),
                 v.row(f'{what}, why', _reason(choice, bands), None, 'info')]
    rows.append(v.row('State', 'Suggested, not applied', None, 'info'))
    return [v.reading(f'Points suggested from {len(nodes)} of {name}', rows)]


# ---- the lab test, previewed -----------------------------------------------------------------

TARGET = Param('target', 'Target, at the controls', 'enum',
               options_from='objects:specification|psd')
LAB = Param('frfs', 'Lab FRFs, drives to every gauge', 'enum', options_from='objects:frf')
COMPARED = Param('field', 'Field, at every gauge (blank: controls only)', 'enum', default='',
                 options_from='objects:psd|specification')
DRIVES = Param('method', 'Drives by', 'enum', default='all', options=(
    Option('all', 'All four, compared'), Option('pseudo_inverse', 'Pseudo-inverse'),
    Option('scaled', 'Scaled to the levels'), Option('tikhonov', 'Tikhonov'),
    Option('iterative_tikhonov', 'Iterative Tikhonov')))
WEIGHT = Param('weight', 'Tikhonov weight', 'number', default=ftl.TIKHONOV, min=0.0)
ITERATIONS = Param('iterations', 'Iterations', 'integer', default=ftl.ITERATIONS, min=1, max=1000,
                   step=1)
TOLERANCE = Param('tolerance_db', 'Tolerance', 'number', default=ftl.TOLERANCE_DB, unit='dB',
                  min=0.1, max=30.0, step=0.5)
STRESS_SHAPES = Param('shapes', 'Mode shapes, for stress', 'enum', default='',
                      options_from='objects:shape_set')
STRESS = Param('stress', 'Stress shapes (blank: no stress)', 'enum', default='',
               options_from='objects:element_shape_set')
MOST_STRESSED = 10


def _on(f: np.ndarray, held: np.ndarray, matrix: np.ndarray, name: str) -> np.ndarray:
    """`matrix` at the lines `f`, which `held` must have."""
    at = np.clip(np.searchsorted(held, f - 1e-9 * f), 0, len(held) - 1)
    if not np.allclose(held[at], f, rtol=1e-6):
        raise ValueError(f'{name} is not on the target\'s lines')
    return matrix[at]


def _db(value: float) -> str:
    return f'{value:.2f}' if np.isfinite(value) else 'not judged'


def _stress(project: Any, params: Mapping[str, Any], previews: Sequence[ftl.LabPreview],
            field: tuple[np.ndarray, list[str], np.ndarray]) -> list[dict]:
    """The rms stress each preview gives against the field's, at every element's centroid.

    Both sides are the model's: the lab's from the drives through the modes, the field's from the
    gauges, whose accelerations the elastic modes are fitted to. Refused when the gauges do not
    tell those modes apart, since no stress of theirs is then the field's."""
    from hertzforge.core.data import Psd
    from hertzforge.core.modal_response import modal_response_density

    shapes, held = project[params['shapes']], project[params['stress']]
    modes = np.flatnonzero(_modes(shapes) > 0)
    if len(held.frequency) != shapes.num_shapes or not np.allclose(
            held.frequency, shapes.frequency, rtol=1e-6, atol=1e-3):
        raise ValueError(f'{params["stress"]} does not hold the modes of {params["shapes"]}')
    f, gauges, matrix = field
    phi = _phi(shapes, params['shapes'], gauges)
    if np.linalg.matrix_rank(phi) < phi.shape[1]:
        raise ValueError(f'{len(gauges)} gauges do not tell the {phi.shape[1]} modes of '
                         f'{params["shapes"]} apart, so the field\'s stress is not known; keep '
                         'fewer modes or give more gauges')
    inverse = np.linalg.pinv(phi)[modes] * si_factor(UNITS['acceleration'])
    omega = 2.0 * np.pi * f
    modal = (inverse @ matrix @ inverse.T) / omega[:, None, None] ** 4
    rows = np.flatnonzero(held.point == 0)
    tensors = np.real(held.tensors('stress', rows=rows, modes=modes))
    wanted = ftl.rms_stress(f, modal, tensors)
    names = [f'Element {held.element[k]}' for k in rows]
    out = []
    for each in previews:
        n = len(each.drives)
        forces = Psd(f, np.array([each.drive[:, i, j] for i in range(n) for j in range(n)]),
                     response_dof=[a for a in each.drives for _b in each.drives],
                     reference_dof=[b for _a in each.drives for b in each.drives],
                     ordinate_dim='force**2/frequency')
        answer = modal_response_density(forces, shapes, modes=list(modes),
                                        quantity='displacement')
        lab = np.asarray(answer.ordinate).T.reshape(len(f), len(modes), len(modes))
        error = ftl.stress_error(ftl.rms_stress(f, lab, tensors), wanted, locations=names,
                                 tolerance_db=params['tolerance_db'])
        worst = np.argsort(-wanted)[:MOST_STRESSED]
        within = (f'{100 * error.share_within_db:.0f} % of {error.judged} elements within '
                  f'{error.tolerance_db:g} dB' if error.judged else 'none judged')
        out.append(v.table(
            f'Stress by {METHOD_NAMES[each.method]}: {within}',
            ('Most Stressed in the Field', 'Field rms von Mises [Pa]', 'Lab [Pa]', 'Error [dB]'),
            [[names[k], f'{wanted[k]:.4g}', f'{error.predicted[k]:.4g}', _db(error.error_db[k])]
             for k in worst]))
    return out


METHOD_NAMES = {option.value: option.label for option in DRIVES.options}


def preview_lab_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.preview_lab_test`: the drives a target takes in the lab and what every gauge would
    read (`core.field_to_lab.preview_lab_test`), by one of the four methods or all, with the error
    at each gauge and, where a model gives it, in stress. Nothing is added."""
    target, lab, field_name = params['target'], params['frfs'], params['field']
    if bool(params['stress']) != bool(params['shapes']):
        raise refused('stress needs the mode shapes and the stress shapes both')
    if params['stress'] and not field_name:
        raise refused('stress is compared with the field\'s, so it needs the field')
    methods = ftl.METHODS if params['method'] == 'all' else (params['method'],)
    with core_refusals():
        f, controls, wanted, notes = _field(project, target)
        live = np.real(np.einsum('kii->ki', wanted)).max(axis=1) > 0
        f, wanted = f[live], wanted[live]
        plant, gauges, drives = _lab_frfs(project, lab, None, f, 'acceleration')
        lost = [dof for dof in controls if dof not in gauges]
        if lost:
            raise ValueError(f'{lab} has no response at the control {", ".join(lost)}')
        judged, measured = None, None
        if field_name:
            g, dofs, held, said = _field(project, field_name)
            notes += said
            held = _on(f, g, held, field_name)
            judged = np.full((len(f), len(gauges)), np.nan)
            for k, dof in enumerate(dofs):
                if dof in gauges:
                    judged[:, gauges.index(dof)] = np.real(held[:, k, k])
            measured = (f, dofs, held)
            apart = [dof for dof in dofs if dof not in gauges]
            if apart:
                notes.append(f'{", ".join(apart)} of {field_name} has no lab FRF, so it is not '
                             'compared')
        previews = [ftl.preview_lab_test(
            f, plant, wanted, [gauges.index(dof) for dof in controls], method,
            weight=params['weight'], iterations=params['iterations'], field=judged,
            gauges=gauges, drives=drives, tolerance_db=params['tolerance_db'])
            for method in methods]
        stress = _stress(project, params, previews, measured) if params['stress'] else []
    summary, errors = [], []
    unit = UNITS['acceleration']
    for each in previews:
        reports = [('Control', each.control_error)]
        if each.gauge_error is not None:
            reports.append(('Not controlled', each.gauge_error))
        for which, report in reports:
            errors += [[METHOD_NAMES[each.method], row['gauge'], which, _db(row['rms_db']),
                        _db(row['mean_db']),
                        f'{100 * row["lines_within"]:.0f}' if np.isfinite(row['lines_within'])
                        else 'not judged',
                        f'{row["rms_wanted"]:.4g}', f'{row["rms_predicted"]:.4g}']
                       for row in report.rows()]
        share = [f'{which.lower()} {100 * report.share_within_db:.0f} %' if report.judged else
                 f'{which.lower()} not judged' for which, report in reports]
        summary.append([METHOD_NAMES[each.method],
                        ', '.join(f'{d}: {r:.4g}' for d, r in
                                  zip(each.drives, each.drive_rms, strict=True)),
                        ', '.join(share)])
        notes += [f'{METHOD_NAMES[each.method]}: {note}' if note not in ftl.CAUTIONS else note
                  for note in each.notes]
    curves = [v.spectrum(
        f'Error at each gauge, {METHOD_NAMES[each.method]}', FREQUENCY,
        v.axis('Predicted over wanted', 'dB', 'linear'),
        [v.drawable(gauge, role, f, report.error_db[:, k], x_above_zero=True)
         for role, report in (('measured', each.control_error), ('other', each.gauge_error))
         if report is not None for k, gauge in enumerate(report.gauges)], link='frequency')
        for each in previews]
    read = [target, lab, *([field_name] if field_name else []),
            *([params['shapes']] if params['stress'] else [])]
    rows = [v.row('Rests on', 'a prediction, open loop, from the FRFs given; not a measurement',
                  None, 'warn'),
            v.row('Condition number, at most',
                  float(np.nanmax(np.where(np.isfinite(previews[0].condition),
                                           previews[0].condition, np.nan)))
                  if np.isfinite(previews[0].condition).any() else 'not finite', None, 'info')]
    if _label(project, read) == SIM:
        rows.append(v.row('Data', 'SIMULATED: a source is', None, 'warn'))
    return [*curves,
            v.table('Drives', ('Method', 'Drive rms', f'Gauges Within {params["tolerance_db"]:g} dB'),
                    summary),
            v.table('Error by gauge', ('Method', 'Gauge', 'Used As', 'Rms Error [dB]',
                                       'Mean Error [dB]', 'Lines Within [%]', f'Wanted [{unit} rms]',
                                       f'Predicted [{unit} rms]'), errors),
            *stress, v.reading(f'Lab test of {target}, predicted', rows), *_said([], notes)]


_ANNEX_HELP = ('The records\' matrices are averaged with their weights, the levels compressed in '
               'time and given a margin, and held to 3 dB above the highest measured. A pair '
               'whose coherence cannot be told from noise is set to zero, and a matrix that is '
               'not positive definite is repaired; each is reported.')
#: said at the combine and shape stages, where the matrices are chosen
_ORDER_HELP = ('Where the control points are not where the gauges were, map each record\'s matrix '
               'to them first (Map Field to Control Points, listed at Check and Issue), and give '
               'the mapped ones here.')
_LIFT_HELP = ('Going past the cap needs a person\'s acceptance with a reason, recorded in the '
              'derivation first.')

OPERATIONS = (
    Operation(
        id='project.derive_reference_matrix', title='Derive Reference Matrix',
        workspace='specify',
        summary='A reference matrix for several shakers from measured cross-spectral matrices, '
                'by the outline of MIL-STD-810H Method 527.2 Annex E. ' + _ANNEX_HELP + ' '
                + _LIFT_HELP + ' ' + _ORDER_HELP,
        params=(*_READ, EXPONENT, SERVICE, TEST, MARGIN, LIFT, *_CROSS_RULES, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=derive_reference_matrix,
        previews=True),
    Operation(
        id='project.derive_limit_rebuild',
        title='Rebuild Matrix at a Limit (This Project\'s Own Proposal)', workspace='specify',
        summary='This project\'s own proposal, not standard practice: a statistical limit of the '
                'measured levels, with the averaged coherence and phase put back. It claims '
                'nothing of how coherence and phase spread between records. The published '
                'method is Derive Reference Matrix. ' + _ORDER_HELP,
        params=(*_READ, *_LIMIT, *_CROSS_RULES, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=derive_limit_rebuild,
        previews=True),
    Operation(
        id='project.reference_from_levels', title='Reference from Levels', workspace='specify',
        summary='A reference matrix where only the levels are known. Its cross terms are none, '
                'or those of independent drives through measured or modeled FRFs (MIL-STD-810H '
                'Method 527.2 Annex E, 4.5.5.1), and the result says which. Lines where '
                'independent drives cannot give the levels are reported.',
        params=(LEVELS, QUANTITY, LOW, HIGH, CROSS, FRFS, UNMET, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=reference_from_levels,
        previews=True),
    Operation(
        id='project.derive_table_reference', title='Reference in Table Coordinates',
        workspace='specify',
        summary='The motions of a reference point fitted to the sensors on a rigid part, as a '
                'reference with its response transformation. Mark each motion specified, limited '
                'or free. How rigid the part is, sensors nothing checks and motions poorly '
                'resolved are reported; six sensors cannot check themselves. ' + _ORDER_HELP
                + ' ' + SIDE_FILE + ' ' + ONE_READER,
        params=(SOURCE, MORE, GEOMETRY, POINT, PRESET, *STATES, CEILINGS, ROTATIONS, RIGID,
                CONDITION, POOR, METHOD, *_IF_ANNEX, LIFT, *_LIMIT, WEIGHTS, AVERAGES, LOW, HIGH,
                *_CROSS_RULES, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=derive_table_reference,
        previews=True),
    Operation(
        id='project.expand_field', title='Map Field to Control Points', workspace='specify',
        summary='A field matrix taken from its gauges to the lab\'s control points through mode '
                'shapes, a model\'s prediction. Each point is left out in turn and predicted '
                'from the rest, and the model is used up to the first band where any gauge '
                'fails or could not be checked; above it, the zone\'s level or nothing. '
                'Do this before the reference is derived: ' + MAP_FIRST + '. ' + WHY_FIRST + '. '
                + MEASURED_ON + ' ' + ' '.join(CHECK_LIMITS),
        params=(FIELD, SHAPES, CONTROLS, COUNT, BANDS, RULE, NEAREST, FACTOR, ALLOWED, REGULARIZE,
                LEAVE_OUT, IN_PART, ZONE, ZONE_RECORD, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=expand_field, previews=True),
    Operation(
        id='project.choose_gauges_and_controls', title='Suggest Gauges and Controls',
        workspace='specify',
        summary='Where to put field gauges and lab control points so that they tell the modes of '
                'the bands apart, with the reason. No point is both. Nothing is applied.',
        params=(SHAPES, Param('gauges', 'Field gauges', 'integer', min=1, max=200, step=1),
                Param('controls', 'Control points', 'integer', min=1, max=200, step=1),
                BANDS, RULE, NEAREST, FACTOR,
                Param('candidates', 'Nodes to choose from (blank: all)', 'string', default='')),
        outputs=('reading',), run=choose_points),
    Operation(
        id='project.preview_lab_test', title='Preview Lab Test', workspace='specify',
        summary='The drives a target takes in the lab, by one of four methods or all, and what '
                'every gauge would read, against the field; and the stress, where mode shapes and '
                'stress shapes are given. A prediction: nothing is added.',
        params=(TARGET, LAB, COMPARED, DRIVES, WEIGHT, ITERATIONS, TOLERANCE, STRESS_SHAPES,
                STRESS),
        outputs=('spectrum', 'table', 'reading'), run=preview_lab_test),
    Operation(
        id='project.write_reference_folder', title='Write Reference Folder', workspace='specify',
        summary='A reference a derivation made, as the folder the random module for several '
                'shakers reads, its response transformation with it. ' + SIDE_FILE + ' '
                + ONE_READER,
        params=(DERIVED_IN, SPECIFICATION, FOLDER), outputs=('reading',),
        run=write_reference_folder),
)

assert set(ftl.METHODS) <= set(METHOD_NAMES) and 'limit_in_side_file' in KINDS
