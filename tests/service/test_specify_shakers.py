"""What a person doing a several-shaker specification is told where the choice is made: which frames
the modules run, which events are counted, how cross terms are set, whether the result can be
played, and what a table can and cannot represent."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.derivation import replay
from hertzforge.core.environment import content_hash
from hertzforge.core.geometry import Geometry
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.io import reference_convert
from hertzforge.io.module_lines import run_at
from hertzforge.service.ops_environment import became, run_operation
from hertzforge.service.ops_specify_check import to_issue
from hertzforge.service.ops_specify_mimo import (
    suggest_combination,
    suggest_cross_terms,
    suggest_events,
)
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .test_environment_ops import request, run
from .test_specify_mimo import G, psd_of
from .test_specify_revisions_apart import issue
from .test_specify_screen import RATE, history, life, noise

OPS = {op.id: op for op in OPERATIONS}


def param(op, name):
    return next(each for each in OPS[op].params if each.name == name)


def rows_of(views, title):
    (view,) = [each for each in views if each.get('title') == title]
    return view['rows']


# ---- Reduce: which frames the modules run ----------------------------------------------------


@pytest.mark.parametrize(('rate', 'points', 'runs', 'said'), [
    (2560.0, 1280, False, ['lines 2 Hz apart', '1280 points is not a power of two',
                           '4096 Hz, in frames of 2048 points', '0.4 s (1024 points, lines 2.5 Hz']),
    (2048.0, 1024, True, ['run lines 2 Hz apart at the record\'s 2048 Hz']),
    (128.0, 128, False, ['outside the 256 to', 'at 256 Hz, in frames of 256 points']),
])
def test_whether_the_modules_run_a_frames_lines_is_said_with_what_does(rate, points, runs, said):
    does, words = run_at(rate, points)
    assert does is runs
    assert all(each in words for each in said), words


def test_reduce_says_of_each_frame_length_whether_the_modules_run_it(validate):
    p = life({'Flight': history(noise(seconds=40))})
    run(p, 'project.screen_data', derivation='Record')
    from hertzforge.service.ops_specify_screen import frame_length

    answer = frame_length(p, {'derivation': 'Record'})
    points = [each['points'] for each in answer['choices']]
    assert answer['value'] * RATE in points and len(points) >= 2
    for each in answer['choices']:
        assert each['df_hz'] == pytest.approx(RATE / each['points'])
        assert each['runs'] is (each['points'] & (each['points'] - 1) == 0)
    # only the modules for several shakers read a matrix, and the other spectra are read by one
    assert 'several-shaker modules' not in answer['reason']
    assert 'several-shaker modules' in frame_length(
        p, {'derivation': 'Record', 'spectrum': 'matrix'})['reason']
    views = run(p, 'project.suggest_reduction', derivation='Record')
    wire_views(views, validate)
    listed = rows_of(views, 'Frame lengths and the several-shaker modules')
    assert [int(row[1]) for row in listed] == points
    odd = run(p, 'project.reduce_data', derivation='Record', spectrum='matrix', frame_s=300 / RATE)
    wire_views(odd, validate)
    (row,) = rows_of(odd, 'Several-shaker modules')
    assert '300 points is not a power of two' in row['value']


def test_reduce_says_at_the_choice_which_choice_gives_no_cross_terms():
    options = {each.value: each.help for each in param('project.reduce_data', 'spectrum').options}
    for each in ('', 'random'):
        assert '2 to 16 channels' in options[each] and 'cross-spectral matrix' in options[each]
    assert 'No cross terms' in options['density']


# ---- Combine: which events are counted -------------------------------------------------------

F = 10.0 * np.arange(1, 13)
AT = ['1X+', '2Y+']
SAME = {'service_seconds': 60.0, 'test_seconds': 60.0, 'exponent': 7.0, 'margin_db': 0.0}
ANNEX = 'project.derive_reference_matrix'


def flat(levels, dofs=AT):
    """A measured matrix of `levels` [g²/Hz], the same at every line, with small cross terms."""
    held = np.diag(np.asarray(levels, float)).astype(complex)
    held[0, 1] = held[1, 0] = 0.1 * np.sqrt(levels[0] * levels[1])
    return psd_of(F, np.broadcast_to(held, (F.size, *held.shape)), dofs)


def two_events():
    """Cruise, 12000 s, and Descent, 400 s, each with a derivation and matrices of its own."""
    p = Project('Two Events')
    for name, level in (('Cruise 1', 1.0), ('Cruise 2', 3.0), ('Descent 1', 10.0)):
        p.add(name, flat([level, level]))
    run(p, 'project.new_environment', name='Life')
    for event, lasts, times in (('Cruise', 1200.0, 10), ('Descent', 40.0, 10)):
        run(p, 'project.add_environment_event', event=event, kind='random', duration_s=lasts,
            occurrences=times)
    for name in ('Cruise 1', 'Cruise 2', 'Descent 1'):
        run(p, 'project.add_environment_source', event=name.split()[0], source=name,
            source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Of Cruise')
    run(p, 'project.start_derivation', event='Descent', name='Of Descent')
    return p


def counted(p, record):
    return p[record].steps[-1]['quality'][0]['events_counted']


def row(views, label):
    return next(each for view in views if view['view'] == 'reading' for each in view['rows']
                if each['label'] == label)


def test_an_events_matrices_added_to_another_event_are_still_its_own(validate):
    # what the walk did: a matrix made in Cruise's derivation listed as a source of Descent
    p = life({'Flight': history(noise(seconds=40)), 'Drop': history(3.0 * noise(seconds=40))},
             sources=['Flight'])
    run(p, 'project.edit_environment_event', event='Cruise', duration_s=1200.0, occurrences=10)
    run(p, 'project.add_environment_event', event='Descent', kind='random', duration_s=40.0,
        occurrences=10)
    run(p, 'project.add_environment_source', event='Descent', source='Drop',
        source_class='field')
    run(p, 'project.start_derivation', event='Descent', name='Of Descent')

    def reduced(record, source):
        held = set(p)
        run(p, 'project.reduce_data', derivation=record, source=source, spectrum='matrix')
        (made,) = [each for each in set(p) - held if type(p[each]).__name__ == 'Psd']
        return made

    of_cruise, of_descent = reduced('Record', 'Flight'), reduced('Of Descent', 'Drop')
    run(p, 'project.add_environment_source', event='Descent', source=of_cruise,
        source_class='field')
    held = set(p)
    views = run(p, ANNEX, combine_by='annex', derivation='Of Descent', source=of_descent, more=of_cruise, **SAME)
    wire_views(views, validate)
    (added,) = set(p) - held
    share = 12000.0 / 12400.0
    said = {each['event']: each for each in counted(p, 'Of Descent')}
    assert said['Cruise']['seconds'] == 12000.0 and said['Descent']['seconds'] == 400.0
    assert said['Cruise']['share'] == pytest.approx(share)
    # by hand, at the lines above 0 Hz the reference has: 12000 s of one and 400 s of the other
    lines = np.isin(p[of_cruise].abscissa, p[added].abscissa)
    want = share * p[of_cruise].ordinate[0, lines] + (1 - share) * p[of_descent].ordinate[0, lines]
    assert np.allclose(p[added].ordinate[0], want)
    words = row(views, 'Events')['value']
    assert words.startswith('2 counted: ') and '96.8 %' in words and '3.23 %' in words


def test_a_matrix_no_event_is_known_for_is_asked_about_and_nothing_changes():
    p = two_events()
    p.add('Stray', flat([1.0, 1.0]))
    before = len(p), len(p['Of Descent'].steps)
    with pytest.raises(ProtocolError, match='no event lists Stray') as error:
        run(p, ANNEX, derivation='Of Descent', source='Descent 1', more='Stray', **SAME)
    assert 'Name the event of each matrix in Events' in str(error.value)
    assert (len(p), len(p['Of Descent'].steps)) == before
    run(p, ANNEX, combine_by='annex', derivation='Of Descent', source='Descent 1', more='Stray',
        events='Descent; Cruise', **SAME)
    assert [each['event'] for each in counted(p, 'Of Descent')] == ['Descent', 'Cruise']


def test_events_are_combined_by_name_with_each_ones_own_matrices(validate):
    p = two_events()
    made = set(p)
    views = run(p, ANNEX, combine_by='annex', derivation='Of Descent', combine_events='Cruise\nDescent', **SAME)
    wire_views(views, validate)
    (added,) = set(p) - made
    step = p['Of Descent'].steps[-1]
    assert [each['name'] for each in step['reads']] == ['Cruise 1', 'Cruise 2', 'Descent 1']
    # by hand: 6000 s at 1, 6000 s at 3 and 400 s at 10 g²/Hz
    want = (6000.0 * 1 + 6000.0 * 3 + 400.0 * 10) / 12400.0
    assert np.allclose(np.real(p[added].ordinate[0]) / G ** 2, want)
    assert replay(p, p['Of Descent'], run_operation)['identical']
    with pytest.raises(ProtocolError, match='no event .Climb.; its events are Cruise, Descent'):
        run(p, ANNEX, derivation='Of Descent', combine_events='Climb', **SAME)
    with pytest.raises(ProtocolError, match='or the events to combine'):
        run(p, ANNEX, derivation='Of Descent', **SAME)


@pytest.mark.parametrize('combine_by', ['annex', 'damage_weighted'])
def test_a_preview_of_events_combined_by_name_is_what_apply_makes(combine_by, monkeypatch):
    p = two_events()
    # one matrix is a step's of the other event's derivation, which the preview has to follow
    p.add('Field', flat([4.0, 4.0]))
    run(p, 'project.add_environment_source', event='Cruise', source='Field', source_class='field')
    run(p, ANNEX, combine_by='annex', derivation='Of Cruise', source='Field', **SAME)
    given = {'combine_by': combine_by, 'derivation': 'Of Descent',
             'combine_events': 'Cruise\nDescent', **SAME}
    before, steps = set(p), len(p['Of Descent'].steps)
    shown = request(p, monkeypatch)({'op': ANNEX, 'preview': True, 'params': given})['views']
    assert set(p) == before and len(p['Of Descent'].steps) == steps
    made = run(p, ANNEX, **given)
    assert row(shown, 'Events')['value'] == row(made, 'Events')['value']
    assert row(shown, 'Would add')['value'] == row(made, 'Added')['value']


def test_the_events_to_combine_are_suggested_with_what_each_holds():
    p = two_events()
    answer = suggest_events(p, {'derivation': 'Of Descent'})
    assert answer['value'] == 'Cruise\nDescent'
    assert answer['events'][0] == {'event': 'Cruise', 'seconds': 12000.0,
                                   'matrices': ['Cruise 1', 'Cruise 2'], 'derivations': []}


def test_a_second_derivation_is_offered_the_events_own_matrices():
    p = life({'Flight': history(noise(seconds=40))})
    made = set(p)
    run(p, 'project.reduce_data', derivation='Record', spectrum='matrix')
    (matrix,) = [each for each in set(p) - made if type(p[each]).__name__ == 'Psd']
    run(p, 'project.start_derivation', event='Cruise', name='Again')
    offered = [made for made, _source, _step in became(p, 'Again')]
    assert offered == ['Flight', matrix]
    # the step done again leaves its later version alone
    held, first = set(p), content_hash(p[matrix])
    run(p, 'project.reduce_data', derivation='Record', spectrum='matrix', frame_s=0.25)
    assert set(p) == held and content_hash(p[matrix]) != first, 'in the place of the first'
    assert [made for made, _source, _step in became(p, 'Again')] == ['Flight', matrix]


# ---- the verdict on the matrix, and the margin ------------------------------------------------

def test_whether_the_matrix_can_be_played_is_the_first_line():
    p = two_events()
    views = run(p, ANNEX, derivation='Of Cruise', source='Cruise 1', more='Cruise 2', **SAME)
    assert views[0]['view'] == 'reading'
    first = views[0]['rows'][0]
    assert (first['label'], first['value']) == ('Realizable', 'Yes')
    assert p['Of Cruise'].steps[-1]['quality'][0]['realizable']['realizable'] is True


def test_the_margin_asked_is_beside_the_margin_delivered():
    p = two_events()
    # the highest measured is 3 g²/Hz and the average 2: 3 dB over the highest is 6, 4.77 dB over
    # the average, so 6 dB cannot be delivered
    run(p, ANNEX, derivation='Of Cruise', source='Cruise 1', more='Cruise 2',
        **{**SAME, 'margin_db': 6.0})
    margin = p['Of Cruise'].steps[-1]['quality'][0]['margin']
    assert margin['asked_db'] == 6.0 and sorted(margin['held_by_cap']) == AT
    at_most = 10 * np.log10(3 * 10 ** 0.3 / 2)
    assert margin['delivered_db'].keys() == set(AT)
    if margin['over'] == 'the level with no margin':
        assert margin['least_db'] == pytest.approx(at_most, abs=0.01)
    assert margin['least_db'] < 6.0
    assert '6 dB asked' in margin['words'] and 'cap held' in margin['words']


# ---- cross terms -----------------------------------------------------------------------------

LEVELS = 'project.reference_from_levels'


def test_each_way_to_set_the_cross_terms_says_what_it_assumes_needs_and_is_for(validate):
    cross = param(LEVELS, 'cross').to_json()
    assert [each['value'] for each in cross['options']] == [
        'none', 'independent_drives', 'minimum_drive', 'buzz_test', 'measured', 'constant']
    for each in cross['options']:
        assert all(len(each[key]) > 10 for key in ('assumes', 'needs', 'use_when'))
    assert 'default' not in cross, 'no fill is chosen for a person'


def test_a_constant_coherence_and_phase_are_the_ones_entered(validate):
    p = two_events()
    before = set(p)
    views = run(p, LEVELS, derivation='Of Cruise', source='Cruise 2', cross='constant',
                coherence=0.25, phase_deg=90.0)
    wire_views(views, validate)
    (added,) = set(p) - before
    # by hand: the root of 0.25, times 3 g²/Hz, a quarter turn on
    assert np.allclose(p[added].ordinate[1] / G ** 2, 0.5 * 3.0 * 1j)
    assert np.allclose(p[added].ordinate[2] / G ** 2, -0.5 * 3.0 * 1j)
    assert replay(p, p['Of Cruise'], run_operation)['identical']
    views = run(p, LEVELS, derivation='Of Cruise', source='Cruise 2', cross='none', coherence=0.5)
    assert 'only constant coherence' in str(views), 'nothing typed is ignored in silence'


def test_a_constant_phase_three_channels_cannot_have_is_repaired_and_said_first(validate):
    p = two_events()
    p.add('Three', flat([1.0, 2.0, 3.0], [*AT, '3Z+']))
    views = run(p, LEVELS, source='Three', cross='constant', coherence=1.0, phase_deg=90.0)
    wire_views(views, validate)
    first = views[0]['rows'][0]
    assert first['label'] == 'Realizable'
    assert first['value'].startswith(f'Yes, after a repair at {F.size} lines (largest coherence')


def test_suggest_gives_its_reason_and_leaves_a_choice_made():
    p = two_events()
    answer = suggest_cross_terms(p, {'source': 'Cruise 1', 'cross': 'constant'})
    assert (answer['value'], answer['suggested']) == ('constant', None)
    assert answer['reason'].startswith('Kept as you chose it. No low-level run')
    # with no exponent it says what to give in place of nothing
    answer = suggest_combination(p, {'derivation': 'Of Cruise', 'source': 'Cruise 1',
                                     'combine_by': 'damage_weighted'})
    assert answer['value'] == 'damage_weighted' and answer['suggested'] is None
    assert 'Give the fatigue exponent first' in answer['reason']
    answer = suggest_combination(p, {'derivation': 'Of Cruise', 'source': 'Cruise 1',
                                     'exponent': 7.0, 'combine_by': 'damage_weighted'})
    assert (answer['value'], answer['suggested']) == ('damage_weighted', 'annex')
    assert answer['reason'].startswith('Kept as you chose it.')


# ---- table coordinates -----------------------------------------------------------------------

TABLE = 'project.derive_table_reference'
#: four corners of a part 0.4 m by 0.3 m, three sensors on each, by hand
CORNER = np.array([[0.0, 0.0, 0.0], [0.4, 0.0, 0.0], [0.4, 0.3, 0.0], [0.0, 0.3, 0.05]])
SENSORS = [f'{node}{axis}+' for node in range(1, 5) for axis in 'XYZ']
LINES = np.arange(20.0, 201.0, 5.0)


def on_a_rigid_part(point, bent=0.0, together=()):
    """(what six uncorrelated motions about `point` give the sensors, the sensors against the
    motions): each sensor reads the translation and what each turn moves its place by. `bent`
    [g²/Hz] is added to the last sensor over 100 Hz, which no rigid motion gives; `together` are
    pairs of motions and their cross term."""
    turns = np.eye(3)
    a = np.array([[*np.eye(3)[axis], *(np.cross(turns[k], CORNER[node] - point)[axis]
                                       for k in range(3))]
                  for node in range(4) for axis in range(3)])
    motions = np.diag([1.0, 2.0, 3.0, 40.0, 50.0, 60.0])        # g²/Hz, (g/m)²/Hz
    for i, j, term in together:
        motions[i, j] = motions[j, i] = term
    out = np.broadcast_to(a @ motions @ a.T, (LINES.size, 12, 12)).astype(complex).copy()
    out[LINES > 100, 11, 11] += bent
    return out, a


def table_of(matrix):
    p = Project('Table')
    p.add('Table', psd_of(LINES, matrix, SENSORS))
    fixture = Geometry(node_id=np.arange(1, 5), node_xyz=CORNER)
    fixture.length_unit = 'm'
    p.add('Fixture', fixture)
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    run(p, 'project.add_environment_source', event='Cruise', source='Table', source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


def table_reference(p, **given):
    views = run(p, TABLE, derivation='Record', source='Table', geometry='Fixture',
                **{'states': '6dof', **SAME, **given})
    (made,) = p['Record'].steps[-1]['produced']
    spec = p[made['name']]
    n = len(set(spec.response_dof))
    return spec.ordinate.T.reshape(-1, n, n) / G ** 2, views


def test_the_reference_point_left_blank_is_the_centroid_and_says_so(validate):
    middle = CORNER.mean(axis=0)
    matrix, _a = on_a_rigid_part(middle)
    p = table_of(matrix)
    got, views = table_reference(p)
    wire_views(views, validate)
    # about the centroid the motions are the six put in, by hand
    assert np.allclose(np.real(got[3].diagonal()), [1, 2, 3, 40, 50, 60], rtol=1e-6)
    said = row(views, 'Reference point')['value']
    assert 'X 0.2 m, Y 0.15 m, Z 0.0125 m' in said and 'centroid of the control points' in said
    step = p['Record'].steps[-1]
    assert np.allclose([float(each) for each in step['params']['reference_point'].split(',')],
                       middle)
    assert step['chosen']['reference_point']['by'] == 'default'
    assert replay(p, p['Record'], run_operation)['identical']


def test_the_level_of_each_motion_is_a_persons_to_set(validate):
    # X with Y at a coherence of 0.72, Z with RZ at 0.8, by hand
    matrix, _a = on_a_rigid_part(CORNER.mean(axis=0), together=((0, 1, 1.2), (2, 5, 12.0)))
    p = table_of(matrix)
    plain, _views = table_reference(p)
    got, views = table_reference(p, level_x='0.5', level_ry='20: 0.1; 200: 0.001', level_rz='zero')
    wire_views(views, validate)
    level = np.real(np.einsum('kii->ki', got))
    lines = LINES
    assert np.allclose(level[:, 0], 0.5)
    # a straight line on log axes: a fall of 100 over a decade of frequency
    assert np.allclose(level[:, 4], 0.1 * (lines / 20.0) ** -2.0)
    assert not got[:, 5, :].any() and not got[:, :, 5].any()
    assert np.allclose(level[:, 1:4], np.real(np.einsum('kii->ki', plain))[:, 1:4])

    def coherence(m, i, j):
        return np.abs(m[:, i, j]) ** 2 / np.real(m[:, i, i] * m[:, j, j])
    assert np.allclose(coherence(plain, 0, 1), 0.72) and np.allclose(coherence(got, 0, 1), 0.72)
    assert np.allclose(coherence(plain, 2, 5), 0.8)
    assert np.allclose(got, np.conj(np.swapaxes(got, 1, 2))), 'both halves are scaled'
    step = p['Record'].steps[-1]
    assert step['quality'][0]['levels_from'] == {
        'X': 'entered', 'Y': 'data', 'Z': 'data', 'RX': 'data', 'RY': 'entered', 'RZ': 'zero'}
    assert step['chosen']['level_rz']['by'] == 'person'
    assert step['chosen']['level_y']['by'] == 'default'
    assert {r[0]: r[2] for r in next(view for view in views if view.get('title') == 'Motions')[
        'rows']}['RZ'] == 'Zero, not controlled'
    assert replay(p, p['Record'], run_operation)['identical']


def test_a_level_typed_in_another_unit_is_taken_in_its_own(monkeypatch):
    p = table_of(on_a_rigid_part(CORNER.mean(axis=0))[0])
    before = set(p)
    request(p, monkeypatch)({'op': TABLE, 'params': {
        'derivation': 'Record', 'source': 'Table', 'geometry': 'Fixture', 'states': '6dof', **SAME,
        'level_x': f'{0.5 * G ** 2!r} (m/s^2)^2/Hz', 'level_rx': '20 Hz: 0.1; 0.2 kHz: 0.1'}})
    (added,) = set(p) - before
    got = p[added].ordinate.T.reshape(-1, 6, 6) / G ** 2
    assert np.allclose(np.real(got[:, 0, 0]), 0.5) and np.allclose(np.real(got[:, 3, 3]), 0.1)


@pytest.mark.parametrize(('given', 'said'), [
    ({'states': '3dof', 'level_rx': '0.1'}, 'RX, which is free; mark it specified'),
    ({'level_x': '-1'}, 'the level of X is "zero"'),
    ({'level_x': 'loud'}, 'level of X'),
    ({'level_x': '200: 1; 20: 1'}, 'the level of X is "zero"'),
])
def test_a_level_that_cannot_be_used_is_refused(given, said):
    p = table_of(on_a_rigid_part(CORNER.mean(axis=0))[0])
    with pytest.raises(ProtocolError) as error:
        table_reference(p, **given)
    assert said in str(error.value)
    assert len(p['Record'].steps) == 0


def test_the_preview_says_first_the_rigid_misfit_at_the_gauges(monkeypatch):
    middle = CORNER.mean(axis=0)
    matrix, a = on_a_rigid_part(middle, bent=30.0)
    # by hand: what is left of the sensors' motion with the best rigid motion taken out
    left = np.eye(12) - a @ np.linalg.pinv(a)
    at = int(np.argmax(LINES > 100))
    kept = np.real(np.diag(left @ matrix[at] @ left.T)) / np.diag(left)
    times = (kept / np.real(np.diag(matrix[at])).mean()).max() / 0.1
    assert times > 1.5
    p = table_of(matrix)
    before = list(p), len(p['Record'].steps)
    views = request(p, monkeypatch)({'op': TABLE, 'preview': True, 'params': {
        'derivation': 'Record', 'source': 'Table', 'geometry': 'Fixture', 'states': '6dof',
        **SAME}})['views']
    first = next(view for view in views if view['view'] == 'reading')['rows'][0]
    assert first['label'] == 'Rigid misfit at the gauges'
    assert first['value'].startswith(f'Over the limit: {times:.2g} times the limit, 10 % of '
                                     "the gauges' mean autospectrum")
    assert '105 to 200 Hz: a table specification cannot represent these points' in first['value']
    assert (list(p), len(p['Record'].steps)) == before
    _got, views = table_reference(table_of(on_a_rigid_part(middle)[0]))
    assert views[0]['rows'][0]['value'].startswith('Within the limit: at most')


def test_no_help_talks_of_what_is_merged():
    from hertzforge.service.ops_specify_mimo import OPERATIONS as MINE

    for op in MINE:
        for words in (op.summary, *(str(each.to_json()) for each in op.params)):
            assert 'merge' not in words.lower()


# ---- what the shakers can give ------------------------------------------------------------------

STATION, LAB = 'project.check_feasibility', 'project.preview_lab_test'
STATION_F = np.arange(20.0, 501.0, 2.0)
#: accelerations at 1Z+ and 2Z+ for a force at 11Z+ and at 12Z+, the same at every line
PLANT = np.array([[2.0, 0.3], [0.1, 1.5]])
WANTED = np.array([[4.0, 1.0 + 0.5j], [1.0 - 0.5j, 9.0]])


def station():
    from hertzforge.core.data import Frf, Specification

    pairs = [(i, j) for i in range(2) for j in range(2)]
    flat = np.ones(STATION_F.size)
    p = Project('Station')
    p.add('Spec', Specification(
        STATION_F, np.array([WANTED[i, j] * flat for i, j in pairs]),
        response_dof=[f'{i + 1}Z+' for i, _j in pairs], reference_dof=[f'{j + 1}Z+' for _i, j in pairs],
        ordinate_dim='acceleration**2/frequency'))
    p.add('FRFs', Frf(
        STATION_F, np.array([PLANT[i, j] * flat.astype(complex) for i, j in pairs]),
        response_dof=[f'{i + 1}Z+' for i, _j in pairs],
        reference_dof=[f'{j + 11}Z+' for _i, j in pairs], ordinate_dim='acceleration/force'))
    return p


def by_hand():
    """The rms force of each drive: the inverse of the FRFs on the matrix wanted, a level spectrum
    from 20 to 500 Hz."""
    inverse = np.linalg.inv(PLANT)
    return np.sqrt(np.real(np.diag(inverse @ WANTED @ inverse.T)) * 480.0)


def said(views):
    return [(row['label'], str(row['value'])) for view in views if view['view'] == 'reading'
            for row in view['rows']]


def held_in(views, title):
    return next(view for view in views if view['title'].startswith(title))['rows']


def test_a_typed_drive_limit_is_held_though_the_tables_motion_is_not_known():
    views = run(station(), STATION, specification='Spec', frf='FRFs', drive_limit=50.0,
                velocity=1.0, force=500.0, acceleration=49.03)
    drives = [row for row in held_in(views, 'What Spec asks') if row[1] == 'Drive']
    assert [row[0] for row in drives] == ['11Z+', '12Z+']
    assert [float(row[7].split()[0]) for row in drives] == pytest.approx(by_hand(), rel=0.01)
    assert {row[5] for row in drives} == {'Over'}
    label, first = said(views)[0]
    assert label == 'Drive over the limit' and '12Z+' in first and '11Z+' in first
    assert first.count(' N peak, against 50 N') == 2, 'each with its unit'
    words = ' '.join(value for _label, value in said(views))
    assert 'which an FRF from the drives says' not in words, 'the FRF was given'
    assert 'velocity limit at 11Z+, 12Z+' in words and 'force limit at 11Z+, 12Z+' in words
    assert 'Name the channel in Limits by shaker' in words, 'a field the form has'
    # one line with a list of channels, in one unit
    over = [value for name, value in said(views) if name == 'Peak acceleration over the limit']
    assert len(over) == 1 and '1Z+' in over[0] and '2Z+' in over[0]


def test_each_shaker_has_its_own_limits(monkeypatch):
    p = station()
    limits = ('11Z+: drive 200 N, table 1Z+, velocity 1 m/s, stroke 25 mm\n'
              '12Z+: drive 0.3 kN, table 2Z+, velocity 1 mm/s')
    views = run(p, STATION, specification='Spec', frf='FRFs', drive_limit=50.0, shakers=limits)
    rows = {(row[0], row[1]): row for row in held_in(views, 'What Spec asks')}
    assert rows['11Z+', 'Drive'][3] == '200 N, peak' and rows['11Z+', 'Drive'][5] == 'Within'
    assert rows['12Z+', 'Drive'][3] == '300 N, peak' and rows['12Z+', 'Drive'][5] == 'Within'
    text = ' '.join(value for _label, value in said(views))
    assert 'no velocity rating was given' not in text, 'each shaker has one'
    assert 'Velocity at the drive over the limit' in text or 'velocity over the limit' in text and '12Z+' in text, 'the slow one is said'
    # one without its own takes the common limit
    views = run(p, STATION, specification='Spec', frf='FRFs', drive_limit=50.0,
                shakers='11Z+: drive 200 N')
    rows = {(row[0], row[1]): row for row in held_in(views, 'What Spec asks')}
    assert [rows[f'{n}Z+', 'Drive'][5] for n in (11, 12)] == ['Within', 'Over']
    for text, why in (('11Z+: drive 200', 'type the unit'), ('13Z+: drive 200 N', 'not a drive'),
                      ('11Z+: drive 5 V', 'unit of the drive'), ('11Z+ 200 N', 'is typed as'),
                      ('11Z+: drive 2 N\n11Z+: drive 3 N', 'twice'),
                      ('11Z+: reach 3 m', 'is not a limit'), ('11Z+: stroke -1 mm', 'above zero')):
        with pytest.raises(ProtocolError, match=why):
            run(p, STATION, specification='Spec', frf='FRFs', shakers=text)


def test_the_cards_and_the_table_are_in_the_display_unit(monkeypatch):
    p = station()
    views = request(p, monkeypatch)({'op': STATION, 'params': {
        'specification': 'Spec', 'acceleration': '5 g'}})['views']
    (over,) = [value for name, value in said(views) if name == 'Peak acceleration over the limit']
    assert 'against 5 g' in over and 'm/s²' not in over
    assert held_in(views, 'What Spec asks')[0][3] == '5 g, peak'


def test_the_time_the_test_runs_is_not_asked_again():
    p = station()
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Climb', kind='random', duration_s=600.0)
    p.add('Flight', station()['Spec'])
    run(p, 'project.add_environment_source', event='Climb', source='Flight', source_class='field')
    run(p, 'project.start_derivation', event='Climb', name='Record')
    p.append_step('Record', 'combine', 'any', {}, {}, ['Flight'], ['Spec'])
    from hertzforge.core.specify_check import check_station

    views = run(p, STATION, specification='Spec')
    assert any('10 min, how long Climb lasts' in value for _label, value in said(views))
    want = check_station(p['Spec'], duration=600.0).peaks[0]['value']
    assert float(held_in(views, 'What Spec asks')[0][2].split()[0].replace(',', '')) \
        == pytest.approx(want, rel=0.01)
    # one typed stands, and that it is another is said
    views = run(p, STATION, specification='Spec', duration=60.0)
    assert any('lasts 10 min and the peaks are read over 60 s' in value for _l, value in said(views))
    p.append_step('Record', 'combine', 'any', {'test_seconds': 3600.0},
                  {'test_seconds': {'by': 'person'}}, ['Flight'], ['Spec'])
    views = run(p, STATION, specification='Spec')
    assert any('1 h, the time on test' in value for _label, value in said(views))


def test_impossible_drives_are_said_first_in_the_lab_preview(validate):
    p = station()
    views = run(p, LAB, target='Spec', frfs='FRFs', drive_limit=50.0, shakers='11Z+: drive 1 kN')
    wire_views(views, validate)
    assert views[0]['view'] == 'reading'
    label, value = said(views)[0]
    assert label.startswith('Impossible drives') and value.startswith('12Z+ ')
    assert 'against 50 N' in value and '11Z+' not in value
    rows = [row for row in held_in(views, 'Drives') if row[0] == 'Pseudo-inverse']
    assert [float(row[2].split()[0]) for row in rows] == pytest.approx(by_hand(), rel=0.01)
    assert [row[-1] for row in rows] == ['Within', 'Over']
    # with no limit it is said that nothing was held to one
    label, value = said(run(p, LAB, target='Spec', frfs='FRFs'))[0]
    assert label == 'Drives not judged' and 'Peak drive limit' in value
    with pytest.raises(ProtocolError, match='Check Feasibility takes its stroke'):
        run(p, LAB, target='Spec', frfs='FRFs', shakers='11Z+: stroke 5 mm')


def test_a_method_whose_drives_are_many_times_anothers_is_said_without_a_limit():
    p = station()
    frf = p['FRFs']                         # two drives that do nearly the same
    values = np.array(frf.ordinate)
    values[1], values[3] = values[0] * 1.0001, values[2]
    frf.ordinate = values
    found = [(label, value) for label, value in said(run(p, LAB, target='Spec', frfs='FRFs'))
             if label.startswith('Large drives')]
    assert {label for label, _value in found} >= {'Large drives, Pseudo-inverse'}
    assert ' N peak at ' in found[0][1] and 'times the largest drive by' in found[0][1]


def test_several_methods_at_once_are_each_method_alone():
    from hertzforge.core import field_to_lab as ftl

    h = np.broadcast_to(PLANT.astype(complex), (STATION_F.size, 2, 2))
    s = np.broadcast_to(WANTED, (STATION_F.size, 2, 2))
    told = []
    together = ftl.preview_lab_tests(STATION_F, h, s, [0, 1], ftl.METHODS,
                                     progress=lambda done, total: told.append((done, total)))
    assert told[-1] == (4, 4)
    for method, each in zip(ftl.METHODS, together, strict=True):
        alone = ftl.preview_lab_test(STATION_F, h, s, [0, 1], method)
        assert np.array_equal(each.drive, alone.drive) and each.notes == alone.notes


# ---- what is open in a derivation whose products are read ----------------------------------------

def descent_on_cruise():
    """Descent's reference over both events, on a matrix Cruise's own derivation reduced from a
    flight record nobody screened."""
    p = life({'Flight': history(noise(seconds=40)), 'Drop': history(3.0 * noise(seconds=40))},
             sources=['Flight'])
    run(p, 'project.edit_environment_event', event='Cruise', duration_s=1200.0, occurrences=10)
    run(p, 'project.add_environment_event', event='Descent', kind='random', duration_s=40.0,
        occurrences=10)
    run(p, 'project.add_environment_source', event='Descent', source='Drop', source_class='field')
    run(p, 'project.start_derivation', event='Descent', name='Of Descent')
    made = {}
    for record, source in (('Record', 'Flight'), ('Of Descent', 'Drop')):
        held = set(p)
        run(p, 'project.reduce_data', derivation=record, source=source, spectrum='matrix')
        (made[source],) = [each for each in set(p) - held if type(p[each]).__name__ == 'Psd']
    held = set(p)
    run(p, ANNEX, combine_by='annex', derivation='Of Descent', source=made['Drop'], more=made['Flight'],
        events='Descent; Cruise', **SAME)
    (reference,) = set(p) - held
    return p, made, reference


def open_in(p, record):
    from hertzforge.core.derivation import open_findings

    held = p[record]
    return open_findings(p, held, p['Life'], p['Life'].event(held.event))


def accept_all(p, record, *, but=()):
    for _again in range(3):
        for each in open_in(p, record):
            if each.accepts and each.severity == 'blocks' and each.kind not in but:
                run(p, 'project.accept_derivation_finding', derivation=record, by='A. Person',
                    text='Seen and judged', finding=each.finding)


def test_a_derivation_on_a_blocked_ones_products_is_blocked_by_one_finding_that_names_it():
    p, made, reference = descent_on_cruise()
    # what is not taken up there is a change to what a step used: it blocks Cruise
    p['Flight'].ordinate = p['Flight'].ordinate * 1.5
    there = [each for each in open_in(p, 'Record') if each.severity == 'blocks']
    assert there
    found = [each for each in open_in(p, 'Of Descent') if each.kind == 'input_blocked']
    assert len(found) == 1
    assert found[0].finding.startswith(f'Record, which made {made["Flight"]}, is itself blocked by '
                                       f'{len(there)} finding')
    assert found[0].severity == 'blocks' and not found[0].accepts
    assert found[0].step == len(p['Of Descent'].steps) - 1
    words = {each.finding for each in there}
    assert not words & {each.finding for each in open_in(p, 'Of Descent')}, 'one fact, once'
    accept_all(p, 'Of Descent')
    before = dict(p.items())
    with pytest.raises(ProtocolError, match='Record, which made .* is itself blocked'):
        run(p, 'project.issue_derivation', derivation='Of Descent', specification=reference,
            by='A. Person')
    assert list(before) == list(p) and not p['Of Descent'].frozen
    # settled there, it is settled here
    accept_all(p, 'Record')
    assert 'input_blocked' not in {each.kind for each in open_in(p, 'Of Descent')}


def test_what_needs_a_look_there_is_listed_with_where_it_is_from():
    p, _made, _reference = descent_on_cruise()
    p.add('Other', history(noise(seconds=5)))
    p['Other'].source = None                # of Cruise alone, and its origin not stated
    # a prediction beside the records: a record added after the steps ran would hold the issue
    run(p, 'project.add_environment_source', event='Cruise', source='Other', source_class='model')
    accept_all(p, 'Record')
    looks = [each for each in open_in(p, 'Record') if each.severity == 'look']
    here = {each.finding for each in open_in(p, 'Of Descent')}
    assert looks
    for each in looks:
        assert (each.finding in here) != (f'Record: {each.finding}' in here), 'listed once'
    assert 'input_blocked' not in {each.kind for each in open_in(p, 'Of Descent')}


def test_what_an_issued_one_found_of_a_product_not_read_is_not_listed():
    p, made, _reference = descent_on_cruise()
    # Cruise derives its own matrix 10 dB up, which the cap holds, and is issued; Descent reads
    # only the spectra reduced before that
    run(p, ANNEX, combine_by='annex', derivation='Record', source=made['Flight'],
        **{**SAME, 'margin_db': 10.0})
    accept_all(p, 'Record')
    run(p, 'project.issue_derivation', derivation='Record', by='A. Person', name='Cruise',
        with_open=True)
    kept = {each['kind'] for each in p['Record'].issued['findings']}
    assert 'cap_held' in kept
    listed = {each.kind for each in open_in(p, 'Of Descent')
              if each.finding.startswith('Record: ')}
    assert 'cap_held' not in listed


def test_a_finding_of_a_derivation_read_keeps_the_weight_it_was_given_there():
    """A replication's own high kurtosis is a note; one that was found where a Gaussian spectrum
    was made of its record is not made one by the replication that reads the spectrum."""
    p, _made, _reference = descent_on_cruise()
    for record, source in (('Record', 'Flight'), ('Of Descent', 'Drop')):
        found = SpecifyFinding.of('kurtosis', record_name=source, channel_name='1Z+', measured=9.0,
                                  limit=5.0, severity='look')
        p[record]._steps[0]['quality'] = [{'record': source, 'findings': [found.as_dict()]}]
    p['Life'].event('Descent')['kind'] = 'replication'
    accept_all(p, 'Record')
    found = [each for each in open_in(p, 'Of Descent') if each.kind == 'kurtosis']
    assert {each.finding.startswith('Record: '): each.severity for each in found} == {
        True: 'look', False: 'note'}


def test_two_derivations_that_read_each_other_are_asked_once():
    p, made, reference = descent_on_cruise()
    p.append_step('Record', 'combine', 'any', {}, {}, [reference], [made['Flight']])
    assert isinstance(open_in(p, 'Record'), list) and isinstance(open_in(p, 'Of Descent'), list)


def test_the_chain_reaches_the_field_records_and_is_kept_with_the_issue(tmp_path):
    from hertzforge.core.derivation_inputs import chain_of
    from hertzforge.report import derivation as told

    p, made, reference = descent_on_cruise()
    (link,) = chain_of(p, p['Of Descent'], reference)
    assert link['derivation'] == 'Record' and link['event'] == 'Cruise'
    assert link['duration_s'] == 1200.0 and link['occurrences'] == 10
    assert [each['name'] for each in link['products']] == [made['Flight']]
    assert [each['name'] for each in link['records']] == ['Flight']
    assert [step['operation'] for step in link['steps']] == ['project.reduce_data']
    assert {each['finding'] for each in link['open']} == {
        each.said or each.finding for each in open_in(p, 'Record')}
    # a matrix a step made, listed as a source as the walk did, was read by the step after it
    run(p, 'project.add_environment_source', event='Descent', source=made['Drop'],
        source_class='field')
    run(p, 'project.add_environment_source', event='Descent', source=made['Flight'],
        source_class='field')
    run(p, ANNEX, combine_by='annex', derivation='Of Descent', source=made['Drop'], more=made['Flight'],
        events='Descent; Cruise', **SAME)
    reference = p['Of Descent'].steps[-1]['produced'][-1]['name']
    accept_all(p, 'Record')
    accept_all(p, 'Of Descent')
    run(p, 'project.issue_derivation', derivation='Of Descent', specification=reference,
        by='A. Person', with_open=True)
    issued = p['Of Descent']
    assert [each['derivation'] for each in issued.issued['chain']] == ['Record']
    held = told.content(issued, p['Life'], p)
    assert held['chain'] == issued.issued['chain']
    assert not any('and not read' in each for each in held['limits'])
    text = str(told.derivation_blocks(p))
    assert '| `Descent` | 400 |' in text and '| `Cruise` | 12000 |' in text
    assert ('`Descent` 6 min 40 s (400 s), `Cruise` 3 h 20 min (12,000 s); '
            '3 h 26 min 40 s (12,400 s) in all') in text
    assert 'realizable: Yes' in text
    assert '`Record`, step 1: Reduce Data' in text, 'counted from one'
    # a file keeps it, and the record is still as issued
    again = Project.open(p.save(tmp_path / 'chain'))['Of Descent']
    assert again.issued['chain'] == issued.issued['chain'] and again.intact


def test_what_the_cap_did_to_many_channels_is_said_once_with_the_channels():
    p = two_events()
    given = {**SAME, 'service_seconds': 12400.0, 'test_seconds': 120.0, 'margin_db': 6.0}
    views = run(p, ANNEX, combine_by='annex', derivation='Of Descent', combine_events='Cruise\nDescent', **given)
    (finding,) = [each for entry in p['Of Descent'].steps[-1]['quality']
                  for each in entry.get('findings', ()) if each['kind'] == 'cap_held']
    channels = [each['channel'] for each in finding['details']['channels']]
    assert len(channels) == 2
    assert all(channel in finding['channel_name'] for channel in channels)
    assert not any('above its highest measured level' in value for _label, value in said(views))
    notes = [note for entry in p['Of Descent'].steps[-1]['quality']
             for note in entry.get('notes', ())]
    assert not any('above its highest measured level' in note for note in notes)


# ---- a step done again, and what an event is said to do ------------------------------------------

def test_what_nobody_typed_is_a_default_when_the_step_is_done_again():
    p = two_events()
    run(p, ANNEX, combine_by='annex', derivation='Of Descent', combine_events='Cruise\nDescent',
        test_seconds=600.0, exponent=7.0, margin_db=0.0)
    first = p['Of Descent'].steps[-1]
    filled = [key for key in ('weights', 'events', 'service_seconds', 'source', 'more')
              if first['params'][key]]
    assert filled and {first['chosen'][key]['by'] for key in filled} == {'default'}
    # the form of the step sends every value it was run with, and one was changed
    everything = {**first['params'], 'margin_db': 1.0, 'derivation': 'Of Descent'}
    run(p, ANNEX, **everything)
    (again,) = p['Of Descent'].steps
    assert {key: again['chosen'][key]['by'] for key in filled} == dict.fromkeys(filled, 'default')
    assert again['chosen']['margin_db']['by'] == 'person'
    assert again['chosen']['combine_by']['by'] == 'person'
    assert [again['params'][key] for key in filled] == [first['params'][key] for key in filled]
    # and it follows the environment, as what is not typed does
    run(p, 'project.edit_environment_event', event='Descent', duration_s=4000.0, occurrences=10)
    run(p, ANNEX, **{**again['params'], 'derivation': 'Of Descent'})
    assert [each['seconds'] for each in counted(p, 'Of Descent')] == [12000.0, 40000.0]


def test_the_share_of_an_event_in_a_sum_of_damage_is_of_the_damage():
    p = two_events()
    given = {'derivation': 'Of Descent', 'combine_events': 'Cruise\nDescent', **SAME}
    views = run(p, ANNEX, combine_by='damage_weighted', **given)
    said = {each['event']: each for each in counted(p, 'Of Descent')}
    # by hand: 12000 s at 2 g²/Hz, the average of its records, and 400 s at 10; b = 7 on the rms
    cruise, descent = 12000.0 * 2.0 ** 3.5, 400.0 * 10.0 ** 3.5
    want = descent / (cruise + descent)
    assert said['Descent']['share'] == pytest.approx(want) and want > 0.9 * 0.5
    assert said['Descent']['share_of'] == 'damage'
    assert said['Descent']['time_share'] == pytest.approx(400.0 / 12400.0)
    words = row(views, 'Events')['value']
    assert f'{100 * want:.3g} % of the damage' in words and 'of the average' not in words


# ---- cross terms measured, under levels of their own ---------------------------------------------

def test_a_mixed_specification_at_several_controls_keeps_its_measured_cross_terms(validate):
    """The route the guide names: lift the tones, take the cross terms of the records' matrices, put
    them under the floor, lay the tones back, and hand it over."""
    from hertzforge.io import seeds

    t = np.arange(40 * RATE) / RATE

    def flight(seed):
        x = noise(channels=3, seed=seed)
        shared = noise(channels=1, seed=100 + seed)
        return history(x + 1.5 * shared + 3.0 * np.sin(2 * np.pi * 100.0 * t))
    p = life({'Flight 1': flight(1), 'Flight 2': flight(2)})
    record = {'derivation': 'Record'}

    def did(op, **given):
        before = set(p)
        views = run(p, f'project.{op}', **record, **given)
        return [name for name in p if name not in before], views
    controls = '1Z+, 2Z+, 3Z+'
    names, _views = did('lift_tones', source='Flight 1', more='Flight 2', classes='100: sine',
                        dof=controls)
    floor = next(name for name in names if 'Floor' in name)
    tones = next(name for name in names if 'Tones' in name)
    step = float(np.diff(np.asarray(p[floor].abscissa)[:2])[0])
    matrices = [did('reduce_data', source=f'Flight {k}', spectrum='matrix', frame_s=1.0 / step)[0][0]
                for k in (1, 2)]
    (matrix,), _views = did('derive_reference_matrix', source=matrices[0], more=matrices[1],
                            combine_by='annex', exponent=7.0, service_seconds=60.0,
                            test_seconds=60.0, margin_db=0.0, low=20.0, high=250.0)
    (put,), views = did('reference_from_levels', source=floor, cross='measured', measured=matrix,
                        low=20.0, high=250.0)
    wire_views(views, validate)
    said = row(views, 'Cross terms')['value']
    assert said == f'the coherence and phase of {matrix}' and 'laboratory' not in str(views)
    names, _views = did('mixed_specification', floor=put, tones=tones)
    part = seeds.seed(p, names[0], 'mimo_mixed', tones=names[1])
    parts = next(each['value'] for each in part['sets'] if each['path'] == 'parts')
    assert {each['body']['kind'] for each in parts} >= {'floor', 'tone'}, parts
    # white noise shared at 1.5 of every channel's own: a coherence of (2.25 / 3.25)^2
    held = p[names[0]]
    from hertzforge.core.matrix_checks import spectral_matrix
    _channels, m, _filled = spectral_matrix(held)
    coherence = np.abs(m[:, 0, 1]) ** 2 / np.real(m[:, 0, 0] * m[:, 1, 1])
    assert np.median(coherence) == pytest.approx((2.25 / 3.25) ** 2, abs=0.1)
    assert replay(p, p['Record'], run_operation)['identical']


def test_a_field_record_is_not_called_the_laboratorys_own_run():
    p = two_events()
    given = {'derivation': 'Of Cruise', 'source': 'Cruise 2'}
    views = run(p, LEVELS, **given, cross='buzz_test', low_level='Cruise 1')
    held = p['Of Cruise'].steps[-1]['quality'][0]
    said = ' '.join([held['cross_terms'], held['drive_estimate']['words'],
                     row(views, 'Cross terms')['value']])
    assert 'of the field records of Cruise' in said and 'laboratory' not in said
    assert 'low-level' not in said
    assert any('choose Measured' in each for each in held['notes'])
    run(p, LEVELS, **given, cross='measured', measured='Cruise 1')
    assert 'role' not in p['Of Cruise'].steps[-1]['reads'][1]
    with pytest.raises(ProtocolError, match='name the matrix') as refusal:
        run(p, LEVELS, **given, cross='measured')
    assert refusal.value.detail['param'] == 'measured'


def test_the_constant_fill_says_what_results_where_no_motion_has_what_was_entered():
    from hertzforge.core import reference_matrix as rm

    f = np.arange(20.0, 60.0)
    made = rm.from_levels(f, np.ones((f.size, 4)), list('ABCD'), cross='constant', coherence=0.8,
                          phase_deg=60.0)
    pairs = made.matrix[:, *np.triu_indices(4, 1)]
    low, high = np.min(np.abs(pairs) ** 2), np.max(np.abs(pairs) ** 2)
    assert high < 0.8
    assert f'coherence {low:.2f} to {high:.2f}' in made.cross_terms
    assert 'every line' in made.cross_terms and 'nearest' in made.cross_terms
    # and nothing more where a motion has them
    kept = rm.from_levels(f, np.ones((f.size, 2)), list('AB'), cross='constant', coherence=0.8,
                          phase_deg=60.0)
    assert kept.cross_terms == rm.CROSS_CONSTANT.format(0.8, 60.0)


def test_the_time_a_drives_peak_is_read_over_is_said_with_it():
    """Two peaks of one drive, over two times, are two numbers: each says its time."""
    p = station()
    first = said(run(p, STATION, specification='Spec', frf='FRFs', drive_limit=50.0,
                     duration=600.0))[0][1]
    assert 'The largest expected in 10 min' in first
    rows = said(run(p, 'project.drive_prediction', specification='Spec', frf='FRFs',
                    drive_limit=50.0, duration=60.0))
    assert all('peak expected in 60 s against' in value for label, value in rows
               if label.startswith('Drive at'))


def test_a_level_a_hair_under_is_not_minus_zero():
    from hertzforge.service import ops_specify_mimo as mimo

    assert mimo._db(-0.0001) == '0.00' and str(mimo._rounded(-0.0001)) == '0.0'


def issued_table(p, record='Record', **given):
    _made, _views = table_reference(p, **given)
    issue(p, record, name='Table')
    return p[record].specification['name']


def test_a_motion_entered_as_zero_is_written_as_not_controlled(tmp_path):
    # RY at zero and RZ entered: the other five are the reference, in their own rows of the fit
    p = table_of(on_a_rigid_part(CORNER.mean(axis=0), together=((0, 1, 1.2), (0, 4, 2.0)))[0])
    name = issued_table(p, level_ry='zero', level_rz='0.5')
    folder = tmp_path / 'reference'
    views = run(p, 'project.write_reference_folder', derivation='Record', specification=name,
                folder=str(folder))
    back = reference_convert.read(folder)
    five = ['X', 'Y', 'Z', 'RX', 'RZ']
    assert list(back.response_transformation.row_labels) == five
    lines = np.round(LINES / back.df_hz).astype(int)
    level = np.real(np.einsum('kii->ki', back.sdm[lines]))
    assert np.allclose(level, [1.0, 2.0, 3.0, 40.0, 0.5]) and np.allclose(
        back.sdm[lines][:, 0, 1], 1.2), 'the cross term of X and Y is kept'
    beside = json.loads((folder / 'table_coordinates.json').read_text())
    assert beside['states'] == {**dict.fromkeys(five, 'specified'), 'RY': 'free'}
    assert beside['entered_at_zero'] == ['RY'] and not beside['limited_motions']
    said = row(views, 'Not controlled')
    assert said['status'] == 'warn' and said['value'].startswith('RY, entered as zero')
    assert any('RY was entered as zero' in each for each in back.provenance['assumptions'])


def test_the_folder_says_the_cap_held_only_the_levels_it_held():
    # an average of 1 and 100 is 50.5, and 10 dB over it is 505: over 3 dB on the highest, 200
    from hertzforge.service.ops_specify_mimo import build_table

    quiet = on_a_rigid_part(CORNER.mean(axis=0))[0]
    p = table_of(quiet)
    p.add('Loud', psd_of(LINES, 100.0 * quiet, SENSORS))
    table_reference(p, more='Loud', margin_db=10.0, level_ry='0.1', level_rz='zero')
    built, _records, _notes = build_table(
        p, {**p['Record'].steps[-1]['params'], 'derivation': 'Record'})
    held = {note.split(' ')[0] for note in built.assumptions() + list(built.reference.notes)
            if ' was held to ' in note}
    assert held == {'X', 'Y', 'Z', 'RX'}


def test_a_revision_that_raises_one_rotation_from_zero_names_it():
    p = table_of(on_a_rigid_part(CORNER.mean(axis=0))[0])
    issued_table(p, level_ry='zero')
    before = set(p)
    run(p, 'project.start_derivation', environment='Life', event='Cruise', revises='Record')
    (record,) = set(p) - before
    run(p, TABLE, derivation=record, source='Table', geometry='Fixture', states='6dof',
        **SAME, level_ry='0.01', level_x='1.5')
    ((_made, _name, letter, level, lasts, change),) = to_issue(p, p[record], p['Life'])
    assert letter == 'B' and lasts == '60 s'
    # X went from 1 to 1.5 g²/Hz, 10 log10(1.5) = 1.76 dB; RY from nothing; the other four stand
    assert change == ('Against revision A: overall level +1.76 dB at X+, up from zero at RY+, '
                      'unchanged at the other 4 controls; time on test 60 s, unchanged')
    # each motion has its own level in its own unit: 37 lines 5 Hz wide make 185 Hz, and
    # sqrt(0.01 (g/m)²/Hz x 185 Hz) = 1.360 g/m, which is 13.34 rad/s²
    said = dict(each.split(': ') for each in level.split('; '))
    assert list(said) == ['X+', 'Y+', 'Z+', 'RX+', 'RY+', 'RZ+']
    assert said['RY+'] == '13.3 rad/s² rms' and said['X+'].endswith(' rms')
    assert 'rad' not in said['X+']


def test_the_level_of_every_control_is_named_and_a_zero_is_said():
    p = table_of(on_a_rigid_part(CORNER.mean(axis=0))[0])
    table_reference(p, level_ry='zero', level_y='1')
    ((_made, _name, _letter, level, _lasts, _change),) = to_issue(p, p['Record'], p['Life'])
    first, *_others = level.split('; ')
    assert first.startswith('X+, Y+: '), 'two of one level, together'
    assert 'RY+: zero, so not controlled' in level


# ---- what a refusal and a finding name --------------------------------------------------------


def test_the_overall_level_of_a_rotation_is_given_in_both_of_its_units():
    p = table_of(on_a_rigid_part(CORNER.mean(axis=0))[0])
    _made, views = table_reference(p, level_ry='0.01')
    held = next(each for each in views if each.get('title') == 'Motions')
    overall = {line[0]: line[held['columns'].index('Overall')] for line in held['rows']}
    # 37 lines 5 Hz wide make 185 Hz: sqrt(0.01 x 185) = 1.360 g/m, and x 9.80665 = 13.34 rad/s²
    assert overall['RY'] == '1.36 g/m rms, which is 13.34 rad/s² rms'
    # sqrt(1 g²/Hz x 185 Hz) = 13.6 g, which is a level along a line and has the one unit
    assert overall['X'] == '13.6 g rms'


def test_a_folder_of_anothers_reference_says_which_derivation_to_open(tmp_path):
    p = two_events()
    run(p, ANNEX, derivation='Of Cruise', source='Cruise 1', more='Cruise 2', **SAME)
    ((made),) = p['Of Cruise'].steps[-1]['produced']
    with pytest.raises(ProtocolError, match='Of Cruise made it: open that derivation'):
        run(p, 'project.write_reference_folder', derivation='Of Descent',
            specification=made['name'], folder=str(tmp_path / 'reference'))


def test_a_finding_of_a_matrix_made_of_several_names_them_all():
    # an average of 1 and 100 is 50.5; 10 dB over it is 505, and the cap is 3 dB over 100: held
    p = two_events()
    p.add('Loud', flat([100.0, 100.0]))
    run(p, ANNEX, derivation='Of Cruise', source='Cruise 1', more='Loud',
        events='Cruise; Cruise', **{**SAME, 'margin_db': 10.0})
    found = [each for entry in p['Of Cruise'].steps[-1]['quality']
             for each in entry.get('findings', ()) if each['kind'] == 'cap_held']
    assert [each['record_name'] for each in found] == ['Cruise 1, Loud']


def test_reference_from_levels_opens_on_what_the_derivation_made():
    p = two_events()

    def opens_on():
        views = run(p, 'project.derivation_stages', derivation='Of Cruise')
        (held,) = [each for each in views
                   if each.get('title') == 'Sources each operation opens with']
        return dict(held['rows']).get('project.reference_from_levels')

    assert opens_on() is None
    run(p, ANNEX, derivation='Of Cruise', source='Cruise 1', more='Cruise 2', **SAME)
    assert opens_on() == p['Of Cruise'].steps[-1]['produced'][0]['name']


def test_a_replication_event_says_what_makes_its_reference():
    p = life({'Flight': history(noise(seconds=4))}, kind='replication')
    ((*_event, needs),) = rows_of(run(p, 'project.plan_specifications', environment='Life'),
                                  'What Life issues')
    assert 'Replication Reference, at Check and issue, makes it' in needs


def test_a_check_not_made_opens_its_form_on_the_specification():
    from hertzforge.service.ops_specify_issue import list_findings

    p = two_events()
    run(p, ANNEX, derivation='Of Cruise', source='Cruise 1', more='Cruise 2', **SAME)
    (made,) = p['Of Cruise'].steps[-1]['produced']
    table = list_findings(p, {'derivation': 'Of Cruise'})[1]
    (opens,) = [dict(zip(table['columns'], each, strict=True))['Opens'] for each in table['rows']
                if 'No check was made of' in str(each)]
    assert json.loads(opens) == [{
        'label': 'Check Feasibility', 'operation': 'project.check_feasibility',
        'stage': 'check_issue',
        'params': {'derivation': 'Of Cruise', 'specification': made['name']}}]
