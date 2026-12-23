"""Several shakers in the Specify workspace (`service.ops_specify_mimo`): each operation against
the mathematics it wraps, the step it leaves, its replay, who may run it, and what it refuses."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import field_to_lab as ftl
from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.data import HARDWARE, SIM, Frf, Psd
from hertzforge.core.derivation import replay
from hertzforge.core.geometry import Geometry
from hertzforge.core.modal_response import modal_response_density
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.transform import matrix_at
from hertzforge.io import reference_convert, seeds
from hertzforge.service import agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service import ops_specify_mimo as mimo
from hertzforge.service.protocol import ProtocolError
from hertzforge.units import si_factor

from .conftest import wire_views
from .test_environment_ops import request, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_element_shapes import _cells

G = si_factor('g')
F = np.arange(20.0, 201.0, 5.0)
SAME = {'exponent': 7.0, 'service_seconds': 60.0, 'test_seconds': 60.0, 'margin_db': 0.0}
ANNEX, LIMIT = 'project.derive_reference_matrix', 'project.derive_limit_rebuild'
LEVELS, TABLE = 'project.reference_from_levels', 'project.derive_table_reference'
MAP, PREVIEW = 'project.expand_field', 'project.preview_lab_test'
CHOOSE, WRITE = 'project.choose_gauges_and_controls', 'project.write_reference_folder'
ACCEPT = 'project.accept_derivation_finding'


def psd_of(f, matrix, dofs, label=HARDWARE, dof=400.0, unit=G):
    """A matrix in g, lines x n x n, as the object the Reduce stage makes."""
    n = len(dofs)
    out = Psd(f, np.array([matrix[:, i, j] for i in range(n) for j in range(n)]) * unit ** 2,
              response_dof=[a for a in dofs for _b in dofs],
              reference_dof=[b for _a in dofs for b in dofs],
              ordinate_dim='acceleration**2/frequency')
    if dof is not None:
        out.statistical_dof = np.full(n * n, dof)
    out.source = label
    return out


def density(n, seed, looks=9, lines=F.size):
    """A complex matrix whose cross terms have a phase, so a conjugation error shows."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(lines, n, looks)) + 1j * rng.normal(size=(lines, n, looks))
    x[:, 1:] += (0.8 + 0.6j) * x[:, :1]
    return np.einsum('kia,kja->kij', np.conj(x), x) / looks


THREE = ['1X+', '2Y+', '3Z+']


def started(p, names, kind='random'):
    run(p, 'project.new_environment', name='Life', title='Carriage Life')
    run(p, 'project.add_environment_event', event='Cruise', kind=kind, duration_s=60.0,
        occurrences=10, location='Bay 1')
    for name in names:
        run(p, 'project.add_environment_source', event='Cruise', source=name,
            source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


@pytest.fixture
def project():
    p = Project('Several Shakers')
    p.add('Run 1', psd_of(F, density(3, 1), THREE))
    p.add('Run 2', psd_of(F, density(3, 2), THREE))
    p.add('Model', psd_of(F, density(3, 3), THREE, SIM))
    return started(p, ('Run 1', 'Run 2'))


def made_by(p, op, agent=None, **given):
    before = set(p)
    views = run(p, op, agent, derivation='Record', **given)
    (added,) = set(p) - before
    return added, views


def last(p):
    return p['Record'].steps[-1]


def found(step):
    """The findings a step holds, each read back as the type it was."""
    return [SpecifyFinding.from_dict(each) for entry in step['quality']
            for each in entry.get('findings', ())]


def kinds(step):
    return [each.kind for each in found(step)]


def accept(p, name, text='The margin of the article was shown by analysis.'):
    run(p, ACCEPT, derivation='Record', finding=name, by='A. Person', text=text)


def same(spec, ref):
    want = ref.to_specification()
    assert list(spec.response_dof) == list(want.response_dof)
    assert list(spec.reference_dof) == list(want.reference_dof)
    assert np.array_equal(spec.abscissa, want.abscissa)
    assert np.allclose(spec.ordinate, want.ordinate, rtol=1e-12, atol=0)


def records_of(p, *names, weights=None):
    return [rm.RecordMatrix(F, p[name].ordinate.T.reshape(F.size, 3, 3) / G ** 2, tuple(THREE),
                            200.0, 1.0 if weights is None else weights[k], 'g', name,
                            p[name].source) for k, name in enumerate(names)]


# ---- the reference matrix -------------------------------------------------------------------

def test_the_reference_is_the_annexs_and_its_step_says_so(project, validate):
    rule = {**SAME, 'service_seconds': 6000.0, 'exponent': 8.0, 'margin_db': 1.0}
    added, views = made_by(project, ANNEX, source='Run 1', more='Run 2', weights='2, 1', **rule)
    wire_views(views, validate)
    want = rm.derive_annex(records_of(project, 'Run 1', 'Run 2', weights=(2.0, 1.0)), **rule)
    same(project[added], want)
    step = last(project)
    assert step['stage'] == 'combine' and step['operation'] == ANNEX
    assert [each['name'] for each in step['reads']] == ['Run 1', 'Run 2']
    assert [each['name'] for each in step['produced']] == [added]
    assert step['params']['service_seconds'] == 6000.0
    assert step['chosen']['service_seconds']['by'] == 'person'
    assert step['chosen']['repair']['by'] == 'default'
    preset = step['presets'][0]
    assert 'MIL-STD-810H Method 527.2 Annex E' in preset['name']
    assert '6.1.1' in preset['reference'] and preset['reference'] in step['references']
    notes = ' '.join(step['quality'][0]['notes'])
    assert 'Run 1 was given the weight 2, and the event says 1' in notes
    assert replay(project, project['Record'], ran(project))['identical']
    # levels, coherence and phase, a curve per pair
    titles = [view['title'] for view in views[:3]]
    assert [t.split(': ')[1] for t in titles] == ['levels', 'coherence', 'phase']


def ran(_project):
    from hertzforge.service.ops_environment import run_operation
    return run_operation


def test_a_replay_fails_when_a_source_changed(project):
    made_by(project, ANNEX, source='Run 1', more='Run 2', **SAME)
    project['Run 2'].ordinate[:] *= 2.0
    assert not replay(project, project['Record'], ran(project))['matches']


def test_held_to_the_cap_until_a_person_lifts_it_with_a_reason(project):
    over = {**SAME, 'margin_db': 6.0}
    added, _views = made_by(project, ANNEX, source='Run 1', more='Run 2', **over)
    held = found(last(project))
    assert {'cap_held'} <= set(kinds(last(project)))
    assert {each.channel_name for each in held if each.kind == 'cap_held'} <= set(THREE)
    highest = rm.derive_annex(records_of(project, 'Run 1', 'Run 2'), **over).highest
    levels = np.real(project[added].ordinate[[0, 4, 8]].T) / G ** 2
    assert (levels <= highest * 10 ** 0.3 * (1 + 1e-9)).all()
    # lifting it is not a choice a param makes
    lift = dict(source='Run 1', more='Run 2', lift_cap=True, **over)
    name = mimo.cap_acceptance(['Run 1', 'Run 2'])
    with pytest.raises(ProtocolError, match='acceptance') as error:
        made_by(project, ANNEX, **lift)
    assert name in str(error.value)
    with pytest.raises(ProtocolError, match='as a step of it'):
        run(project, ANNEX, **lift)
    lifted, _views = made_by_after(project, name, lift)
    assert (np.real(project[lifted].ordinate[[0, 4, 8]].T) / G ** 2
            > highest * 10 ** 0.3 * (1 + 1e-9)).any()
    step = last(project)
    said = [each for each in found(step) if each.kind == 'cap_lifted']
    assert said and 'shown by analysis' in said[0].effect and 'A. Person' in said[0].effect
    assert 'cap_held' not in kinds(step)
    assert replay(project, project['Record'], ran(project))['identical']


def made_by_after(p, name, given):
    accept(p, name)
    return made_by(p, ANNEX, **given)


def test_a_cap_accepted_without_a_reason_stays(project):
    accept(project, mimo.cap_acceptance(['Run 1']), text='')
    with pytest.raises(ProtocolError, match='with no reason'):
        made_by(project, ANNEX, source='Run 1', lift_cap=True, **{**SAME, 'margin_db': 6.0})


def test_compression_past_a_factor_of_4_is_refused(project):
    with pytest.raises(ProtocolError, match='no more than 4 is taken; test for at least 46.88 s'):
        made_by(project, ANNEX, source='Run 1',
                **{**SAME, 'service_seconds': 6000.0, 'test_seconds': 30.0})
    made_by(project, ANNEX, source='Run 1',
            **{**SAME, 'service_seconds': 6000.0, 'test_seconds': 46.9})
    with pytest.raises(ProtocolError, match='needs a time on test above zero'):
        made_by(project, ANNEX, source='Run 1', **{**SAME, 'test_seconds': 0.0})


def test_a_pair_set_to_zero_and_a_repair_are_findings(project):
    weak = density(3, 5, looks=400)
    weak[:, 0, 1:] = weak[:, 1:, 0] = 0.0
    weak[:, 0, 1] = weak[:, 1, 0] = 0.001
    project.add('Weak', psd_of(F, weak, THREE))
    made_by(project, ANNEX, source='Weak', **SAME)
    pairs = {each.channel_name for each in found(last(project)) if each.kind == 'pair_zeroed'}
    assert '1X+ and 2Y+' in pairs
    made_by(project, ANNEX, source='Run 1', cross_bands='20-100', **SAME)
    assert kinds(last(project)).count('pair_zeroed') == 3
    # three channels close to coherent, one pair's coherence dropped: not a matrix that can be
    near = np.broadcast_to(np.array([[1, .95, .95], [.95, 1, .3], [.95, .3, 1]], complex),
                           (F.size, 3, 3)).copy()
    project.add('Near', psd_of(F, near, THREE))
    made_by(project, ANNEX, source='Near', **SAME)
    repaired = [each for each in found(last(project)) if each.kind == 'cross_terms_repaired']
    assert repaired and repaired[0].details['worst_eigenvalue'] < 0


def test_the_limit_rebuild_is_labeled_as_this_projects_own(project, validate):
    project.add('Run 3', psd_of(F, density(3, 7), THREE))
    added, views = made_by(project, LIMIT, source='Run 1', more='Run 2\nRun 3')
    wire_views(views, validate)
    want = rm.derive_limit_rebuild(records_of(project, 'Run 1', 'Run 2', 'Run 3'),
                                   coverage=0.95, confidence=0.5)
    same(project[added], want)
    op = next(op for op in mimo.OPERATIONS if op.id == LIMIT)
    step = last(project)
    own = 'project\'s own proposal'
    assert own in op.title.lower() and own in op.summary
    assert 'proposed by this project' in step['note'] and own in step['presets'][0]['name']
    assert 'Proposed' in added and own in views[0]['title']
    assert replay(project, project['Record'], ran(project))['identical']


def test_the_simulated_mark_carries(project):
    added, views = made_by(project, ANNEX, source='Run 1', more='Model', **SAME)
    assert project[added].source == SIM
    assert any('SIMULATED' in str(row) for view in views for row in view.get('rows', ()))
    plain, _views = made_by(project, ANNEX, source='Run 1', **SAME)
    assert project[plain].source == HARDWARE


def test_what_is_not_a_matrix_of_several_channels_is_refused(project):
    project.add('One', psd_of(F, density(3, 1)[:, :1, :1], ['1X+']))
    project.add('Unknown', psd_of(F, density(3, 1), THREE, dof=None))
    for given, words in (({'source': 'One'}, 'holds one channel'),
                         ({'source': 'Run 1', 'more': 'Run 1'}, 'named twice'),
                         ({'source': 'Run 1', 'more': 'Gone'}, 'no object'),
                         ({'source': 'Unknown'}, 'how many averages'),
                         ({'source': 'Run 1', 'weights': '1, 2'}, '2 weights for 1')):
        with pytest.raises(ProtocolError, match=words):
            run(project, ANNEX, **SAME, **given)
    run(project, ANNEX, source='Unknown', averages='50', **SAME)


# ---- levels alone ---------------------------------------------------------------------------

def frfs_of(f, h, rows, drives, label=HARDWARE):
    n = len(drives)
    out = Frf(f, np.array([h[:, i, j] for i in range(len(rows)) for j in range(n)]) * G,
              response_dof=[a for a in rows for _b in drives],
              reference_dof=[b for _a in rows for b in drives],
              ordinate_dim='acceleration/force')
    out.source = label
    return out


def plant(rows, drives, seed=4):
    rng = np.random.default_rng(seed)
    return rng.normal(size=(F.size, rows, drives)) + 1j * rng.normal(size=(F.size, rows, drives))


def test_levels_alone_take_no_cross_terms_or_independent_drives(project, validate):
    h = plant(3, 3)
    drive = np.array([1.0, 2.0, 0.5])
    levels = np.einsum('kij,j->ki', np.abs(h) ** 2, drive)
    full = np.einsum('ki,ij->kij', levels, np.eye(3)).astype(complex)
    project.add('Levels', psd_of(F, full, THREE))
    project.add('Lab FRFs', frfs_of(F, h, THREE, ['101Z+', '102Z+', '103Z+'], SIM))
    alone, views = made_by(project, LEVELS, source='Levels', cross='none')
    wire_views(views, validate)
    same(project[alone], rm.from_levels(F, levels, THREE, unit='g', cross='none'))
    assert len(views[0]['traces'] if 'traces' in views[0] else views[0]['series']) == 3
    added, _views = made_by(project, LEVELS, source='Levels', cross='independent_drives',
                            frfs='Lab FRFs')
    want = np.einsum('kia,a,kja->kij', np.conj(h), drive, h)
    held = project[added].ordinate.T.reshape(F.size, 3, 3) / G ** 2
    assert np.allclose(held, want, rtol=1e-8)
    step = last(project)
    assert 'independent drives' in step['note'].lower() and '4.5.5.1' in step['references'][0]
    assert project[added].source == SIM
    assert replay(project, project['Record'], ran(project))['identical']


def test_levels_independent_drives_cannot_give_are_reported(project):
    h = np.ones((F.size, 3, 1), complex)
    levels = np.broadcast_to(np.eye(3) * [1.0, 10.0, 100.0], (F.size, 3, 3)).astype(complex)
    project.add('Levels', psd_of(F, levels, THREE))
    project.add('Lab FRFs', frfs_of(F, h, THREE, ['101Z+']))
    given = {'source': 'Levels', 'cross': 'independent_drives', 'frfs': 'Lab FRFs'}
    made_by(project, LEVELS, **given)
    (finding,) = [e for e in found(last(project)) if e.kind == 'levels_out_of_reach']
    assert finding.person_only and finding.default_action == 'none_there'
    with pytest.raises(ProtocolError, match='acceptance'):
        made_by(project, LEVELS, unmet='approximate', **given)
    accept(project, mimo.approximate_acceptance('Levels'))
    made_by(project, LEVELS, unmet='approximate', **given)
    (finding,) = [e for e in found(last(project)) if e.kind == 'levels_out_of_reach']
    assert not finding.person_only and finding.default_action == 'accept_approximate'
    assert replay(project, project['Record'], ran(project))['identical']


# ---- table coordinates ----------------------------------------------------------------------

CORNERS = np.array([(0.0, 0.0, 0.0), (0.4, 0.0, 0.0), (0.4, 0.3, 0.02), (0.0, 0.3, 0.0)])
TWELVE = [f'{k + 1}{a}+' for k in range(4) for a in 'XYZ']
POINT = '0.2, 0.15, 0'
#: what a table takes with no time compression, and the band its records are rigid in
FIT = dict(source='Table', geometry='Fixture', reference_point=POINT, **SAME)


def rigid(dofs=TWELVE, label=HARDWARE, bent=None):
    sensors = tuple(tc.Sensor(d, tuple(CORNERS[int(d[0]) - 1]), tuple(np.eye(3)['XYZ'.index(d[1])]))
                    for d in dofs)
    geometry = tc.RigidGeometry(sensors, (0.2, 0.15, 0.0), 'g', 'm')
    a = geometry.kinematic_matrix()
    motions = density(6, 11) * 4.0
    out = a @ motions @ a.T
    if bent is not None:
        k = list(dofs).index(bent)
        out[F > 100, k, k] += 400.0
    return psd_of(F, out, list(dofs), label, dof=2e6), geometry


@pytest.fixture
def table():
    p = Project('Table')
    held, _geometry = rigid()
    p.add('Table', held)
    fixture = Geometry(node_id=np.arange(1, 5), node_xyz=CORNERS)
    fixture.length_unit = 'm'
    p.add('Fixture', fixture)
    return started(p, ('Table',))


def straight(p, name='Table', dofs=TWELVE, states=None, **more):
    """The table reference the mathematics gives, called with no service between."""
    n = len(dofs)
    record = rm.RecordMatrix(F, p[name].ordinate.T.reshape(F.size, n, n) / G ** 2, tuple(dofs),
                             1e6, 1.0, 'g', name, p[name].source)
    return tc.derive_table_reference([record], rigid(dofs)[1], states or tc.motion_states('6dof'),
                                     rigid_share=0.9, **SAME, **more)


def test_the_table_reference_is_the_fits(table, validate):
    added, views = made_by(table, TABLE, states='6dof', **FIT)
    wire_views(views, validate)
    same(table[added], straight(table).reference)
    step = last(table)
    assert step['stage'] == 'shape'
    assert [each['name'] for each in step['reads']] == ['Table', 'Fixture']
    assert [each['name'] for each in step['produced']] == [added]
    assert 'transformation_reader' in kinds(step)
    assert replay(table, table['Record'], ran(table))['identical']
    # the geometry it was fitted with is one of its inputs
    table['Fixture'].node_xyz[2, 0] += 0.05
    assert not replay(table, table['Record'], ran(table))['matches']


def test_each_motion_is_what_the_person_marked(table):
    added, _views = made_by(table, TABLE, states='3dof', state_rx='limited', state_y='free',
                            ceilings='RX: 0.5', **FIT)
    assert list(dict.fromkeys(table[added].response_dof)) == ['X+', 'Z+']
    limited = [e for e in found(last(table)) if e.kind == 'limit_in_side_file']
    assert [e.channel_name for e in limited] == ['RX'] and limited[0].person_only
    assert 'side file' in limited[0].effect and 'is not enforced' in limited[0].effect
    reader = next(e for e in found(last(table)) if e.kind == 'transformation_reader')
    assert 'Only the random module' in reader.effect
    op = next(op for op in mimo.OPERATIONS if op.id == TABLE)
    assert mimo.SIDE_FILE in op.summary and mimo.ONE_READER in op.summary


def test_a_part_that_bends_is_a_finding(table):
    table.add('Bent', rigid(bent='3Z+')[0])
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Bent'})
    (finding,) = [e for e in found(last(table)) if e.kind == 'rigid_fit']
    assert finding.record_name == 'Bent' and '3Z+' in finding.channel_name
    assert finding.person_only and finding.bands[0][0] == 105.0


def test_six_sensors_cannot_check_themselves(table):
    six = ['1X+', '1Y+', '1Z+', '2Y+', '2Z+', '4Z+']
    table.add('Six', rigid(six)[0])
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Six'})
    (finding,) = [e for e in found(last(table)) if e.kind == 'rigid_fit_unchecked']
    assert finding.person_only and finding.default_action == 'accept_unchecked'


def test_a_gauge_nothing_checks_and_motions_not_resolved_are_findings(table):
    # 3X is the only one in X, so the fit always gives it back
    few = ['1Y+', '2Y+', '3Y+', '1Z+', '2Z+', '3Z+', '4Z+', '3X+']
    table.add('Few', rigid(few)[0])
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Few'})
    assert any(e.kind == 'gauge_unchecked' and '3X+' in e.channel_name
               for e in found(last(table)))
    flat = ['1Z+', '2Z+', '3Z+', '4Z+']
    table.add('Flat', rigid(flat)[0])
    made_by(table, TABLE, states='3dof', state_x='free', state_y='free',
            **{**FIT, 'source': 'Flat'})
    assert 'motions_unresolved' in kinds(last(table))


def test_a_poorly_resolved_motion_is_specified_only_as_accepted(table):
    given = dict(states='6dof', condition_limit=1.01, **FIT)
    with pytest.raises(ProtocolError):
        made_by(table, TABLE, **given)
    names = ', '.join(tc.MOTIONS)
    with pytest.raises(ProtocolError, match='acceptance'):
        made_by(table, TABLE, accept_motions=names, **given)
    for motion in tc.MOTIONS:
        accept(table, mimo.motion_acceptance(motion, ['Table']))
    made_by(table, TABLE, accept_motions=names, **given)
    said = [e for e in found(last(table)) if e.kind == 'motions_poorly_resolved']
    assert said and not any(e.person_only for e in said)
    assert replay(table, table['Record'], ran(table))['identical']


def test_the_folder_reads_back_with_its_matrix_and_transformation(table, tmp_path, validate):
    added, _views = made_by(table, TABLE, states='3dof', state_rx='limited', **FIT)
    folder = tmp_path / 'reference'
    views = run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    wire_views(views, validate)
    want = straight(table, states=tc.motion_states('3dof', RX='limited'))
    back = reference_convert.read(folder)
    lines = np.round(want.reference.frequencies / back.df_hz).astype(int)
    # the controller's matrix is the conjugate of the project's
    assert np.allclose(np.conj(back.sdm[lines]), want.reference.matrix, rtol=1e-12)
    assert np.abs(want.reference.matrix.imag).max() > 0.01
    held = back.response_transformation
    assert np.allclose(held.matrix, want.reference.transform.matrix, rtol=1e-12)
    assert tuple(held.row_labels) == ('X', 'Y', 'Z') and tuple(held.col_labels) == tuple(TWELVE)
    assert any('is not enforced' in str(row) for row in views[0]['rows'])
    # and only once, and only while everything is as it was recorded
    with pytest.raises(ProtocolError, match='not empty'):
        run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    with pytest.raises(ProtocolError, match='full path'):
        run(table, WRITE, derivation='Record', specification=added, folder='here')
    table['Table'].ordinate[:] *= 2.0
    with pytest.raises(ProtocolError, match='not what'):
        run(table, WRITE, derivation='Record', specification=added,
            folder=str(tmp_path / 'again'))


def test_a_table_reference_from_a_mapped_matrix_says_so_down_to_its_folder(table, tmp_path):
    """The working order on several shakers, mapped, derived in table coordinates and written: the
    marks, the transformation and the limits file are all there, and the folder says it rests on
    a model."""
    lab = Geometry(node_id=np.arange(5, 9), node_xyz=CORNERS * 0.5 + 0.05)
    lab.length_unit = 'm'
    table.add('Lab', lab)
    points = {**dict(enumerate(CORNERS, 1)), **dict(zip(range(5, 9), lab.node_xyz, strict=True))}
    dofs = [f'{k}{a}+' for k in points for a in 'XYZ']
    sensors = tuple(tc.Sensor(d, tuple(points[int(d[0])]), tuple(np.eye(3)['XYZ'.index(d[1])]))
                    for d in dofs)
    moves = tc.RigidGeometry(sensors, (0.0, 0.0, 0.0), 'g', 'm').kinematic_matrix()
    table.add('Rigid Modes', ShapeSet(np.zeros(6), np.zeros(6), dofs, moves.T))
    simulated = table['Table']
    simulated.source = SIM
    mapped, _views = made_by(table, MAP, source='Table', shapes='Rigid Modes',
                             controls='5, 6, 7, 8', bands='20-200', rule='nearest', nearest=1,
                             allowed_db=1.0)
    added, views = made_by(table, TABLE, states='3dof', state_rx='limited',
                           **{**FIT, 'source': mapped, 'geometry': 'Lab'})
    assert {'rests_on_mapping', 'averages_inherited'} <= set(kinds(last(table)))
    assert 'a model\'s prediction, not a measurement' in str(views)
    assert table[added].source == SIM
    assert str(table[added].comment[0]).startswith('model prediction')
    folder = tmp_path / 'reference'
    views = run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    assert 'a model\'s prediction, not a measurement' in str(views)
    back = reference_convert.read(folder)
    held = ' '.join(back.provenance['assumptions'])
    assert 'model prediction' in held and 'leave-one-out check: ' in held
    assert back.provenance['source'].startswith('SIMULATED')
    controls = [f'{k}{a}+' for k in range(5, 9) for a in 'XYZ']
    assert tuple(back.response_transformation.col_labels) == tuple(controls)
    side = json.loads((folder / tc.GEOMETRY_FILE).read_text(encoding='utf-8'))
    assert set(side['ceilings_psd']) == set(side['limited_motions']) == {'RX'}
    # the motions are the ones the gauges themselves give
    want = straight(table, states=tc.motion_states('3dof', RX='limited'))
    lines = np.round(want.reference.frequencies / back.df_hz).astype(int)
    assert np.allclose(np.conj(back.sdm[lines]), want.reference.matrix, rtol=1e-6)
    assert np.allclose(side['ceilings_psd']['RX'], want.ceilings['RX'], rtol=1e-6)


def test_a_folder_from_measured_matrices_says_nothing_of_a_model(project, tmp_path):
    added, _views = made_by(project, ANNEX, source='Run 1', **SAME)
    folder = tmp_path / 'reference'
    views = run(project, WRITE, derivation='Record', specification=added, folder=str(folder))
    held = ' '.join(reference_convert.read(folder).provenance['assumptions'])
    assert 'model prediction' not in held and 'prediction' not in str(views)


def test_the_side_file_has_the_keys_the_controller_reads(table, tmp_path):
    """The members the controller takes a limited motion from, by name and form, and the weights
    and unit of each beside them."""
    added, _views = made_by(table, TABLE, states='3dof', state_rx='limited', state_rz='limited',
                            rotations='rad/s**2', ceilings='RX: 0.5', **FIT)
    folder = tmp_path / 'reference'
    run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    side = json.loads((folder / 'table_coordinates.json').read_text(encoding='utf-8'))
    reference = json.loads((folder / reference_convert.SIDECAR_FILE).read_text(encoding='utf-8'))
    assert side['content_hash'] == reference['payload']['content_hash']
    assert [set(each) for each in side['sensors']] == [{'label', 'position', 'direction'}] * 12
    assert [each['label'] for each in side['sensors']] == TWELVE
    assert side['reference_point'] == [0.2, 0.15, 0.0]
    assert (side['sensor_unit'], side['length_unit']) == ('g', 'm')
    assert side['units'] == {'X': 'g', 'Y': 'g', 'Z': 'g', **dict.fromkeys(('RX', 'RY', 'RZ'),
                                                                           'rad/s**2')}
    assert side['states'] == {'X': 'specified', 'Y': 'specified', 'Z': 'specified',
                              'RX': 'limited', 'RY': 'free', 'RZ': 'limited'}
    lines = side['frequencies_hz']
    assert lines == F.tolist() and set(side['ceilings_psd']) == {'RX', 'RZ'}
    assert side['ceilings_psd']['RX'] == [0.5] * len(lines)
    assert len(side['ceilings_psd']['RZ']) == len(lines) and min(side['ceilings_psd']['RZ']) > 0
    # the weights, worked out here from the sensors in the file alone, as the controller does
    rows = [[*each['direction'], *np.cross(np.subtract(each['position'], side['reference_point']),
                                           each['direction'])] for each in side['sensors']]
    inverse = np.linalg.pinv(np.array(rows))
    assert set(side['limited_motions']) == {'RX', 'RZ'}
    for motion, held in side['limited_motions'].items():
        assert set(held) == {'weights', 'unit'} and held['unit'] == side['units'][motion]
        assert np.allclose(held['weights'], inverse[tc.MOTIONS.index(motion)] * 9.80665,
                           rtol=1e-9, atol=1e-9)


def test_limits_on_sensors_that_do_not_resolve_six_motions_will_be_refused(table):
    flat = ['1Z+', '2Z+', '3Z+', '4Z+']
    table.add('Flat', rigid(flat)[0])
    given = {**FIT, 'source': 'Flat'}
    made_by(table, TABLE, states='3dof', state_x='free', state_y='free', state_rx='limited',
            **given)
    (finding,) = [e for e in found(last(table)) if e.kind == 'limits_refused_by_controller']
    assert finding.person_only and finding.measured < 6 and finding.limit == 6
    assert 'controller refuses' in finding.effect
    made_by(table, TABLE, states='3dof', state_x='free', state_y='free', **given)
    assert 'limits_refused_by_controller' not in kinds(last(table))


def test_an_issued_reference_seeds_the_random_module(project, tmp_path):
    added, _views = made_by(project, ANNEX, source='Run 1', more='Run 2', **SAME)
    want = rm.derive_annex(records_of(project, 'Run 1', 'Run 2'), **SAME)
    run(project, 'project.issue_derivation', derivation='Record', by='A. Person')
    issued = project['Record'].aliases.get(added, added)
    seeded = seeds.seed(project, issued, 'mimo_random')
    held = next(each['value'] for each in seeded['sets'] if each['path'] == 'reference')
    upper = np.triu_indices(3)
    assert np.allclose(held['freqs_hz'], F)
    # the module's matrix is the conjugate of the project's
    values = np.ravel(held['re']) + 1j * np.ravel(held['im'])
    assert np.allclose(values, np.conj(want.matrix[:, upper[0], upper[1]]).ravel(), rtol=1e-10)
    folder = tmp_path / 'issued'
    views = run(project, WRITE, derivation='Record', specification=issued, folder=str(folder))
    assert any('issued' in str(row) for row in views[0]['rows'])
    back = reference_convert.read(folder)
    lines = np.round(F / back.df_hz).astype(int)
    assert np.allclose(np.conj(back.sdm[lines]), want.matrix, rtol=1e-12)
    # an issued record takes no more steps
    with pytest.raises(ProtocolError):
        made_by(project, ANNEX, source='Run 1', **SAME)


def test_a_reference_changed_since_its_step_is_not_written(project, tmp_path):
    added, _views = made_by(project, ANNEX, source='Run 1', **SAME)
    project[added].ordinate[:] *= 2.0
    with pytest.raises(ProtocolError, match='not what its step made'):
        run(project, WRITE, derivation='Record', specification=added, folder=str(tmp_path / 'r'))


# ---- field to lab ---------------------------------------------------------------------------

FIELD_F = np.arange(300.0, 3001.0, 20.0)
BANDS = '300-900, 900-1800, 1800-3000'
NODES = [1, 4, 10, 15, 20, 25, 31, 36]
GAUGES = [f'{n}{a}+' for n in NODES for a in 'XYZ']
CONTROLS = [f'{n}{a}+' for n in (6, 23) for a in 'XYZ']
FORCES = ['2Y+', '9Z+', '27Y+', '34Z+', '17Y+', '22Z+']
SHAPED = {'shapes': 'Bar Modes', 'bands': BANDS, 'rule': 'nearest', 'nearest': 10}
MAPPED = dict(source='Field', controls='6, 23', allowed_db=3.0, **SHAPED)


def response(shapes, dofs, forces=None):
    """The response at `dofs` of the bar under independent forces, in g."""
    n = len(FORCES)
    psd = Psd(FIELD_F, np.array([np.full(FIELD_F.size, 1.0 if i == j else 0.0)
                                 for i in range(n) for j in range(n)]),
              response_dof=[a for a in FORCES for _b in FORCES],
              reference_dof=[b for _a in FORCES for b in FORCES],
              ordinate_dim='force**2/frequency')
    modal = np.asarray(modal_response_density(psd, shapes).ordinate).T
    modal = modal.reshape(FIELD_F.size, shapes.num_shapes, shapes.num_shapes)
    phi = matrix_at(shapes, dofs).values
    return phi @ modal @ phi.T / G ** 2


@pytest.fixture(scope='module')
def bar():
    p = Project('Bar')
    p.add('Bar', _cells())
    p.solve_modes('Bar', num_modes=12)
    p['Bar Modes'].damping[:] = 0.02
    p.element_shapes('Bar Modes', name='Bar Stress')
    return p


@pytest.fixture
def field(bar):
    p = Project('Field')
    for name in ('Bar', 'Bar Modes', 'Bar Stress'):
        p.add(name, bar[name])
    shapes = p['Bar Modes']
    p.add('Field', psd_of(FIELD_F, response(shapes, GAUGES), GAUGES))
    return started(p, ('Field',))


def direct(p, matrix, bands=((300., 900.), (900., 1800.), (1800., 3000.)), **more):
    shapes = p['Bar Modes']
    modes = np.where(shapes.frequency < 1.0, 0.0, shapes.frequency)
    return ftl.expand(FIELD_F, matrix, matrix_at(shapes, GAUGES).values,
                      matrix_at(shapes, CONTROLS).values, modes, list(bands),
                      ftl.ModeRule(nearest=10), allowed_db=3.0, gauges=GAUGES, targets=CONTROLS,
                      **more)


def matrix_of(obj, n):
    return obj.ordinate.T.reshape(len(obj.abscissa), n, n) / G ** 2


def test_the_field_is_mapped_through_the_shapes_and_said_to_be_a_prediction(field, validate):
    added, views = made_by(field, MAP, **MAPPED)
    wire_views(views, validate)
    want = direct(field, matrix_of(field['Field'], 24))
    assert np.allclose(matrix_of(field[added], 6), want.density, rtol=1e-9)
    # and the truth there, which no gauge read
    assert np.allclose(matrix_of(field[added], 6), response(field['Bar Modes'], CONTROLS),
                       rtol=1e-3, atol=1e-6 * np.abs(want.density).max())
    step = last(field)
    assert step['stage'] == 'check_issue'
    by_name = {each['name']: each for each in step['reads']}
    assert by_name['Bar Modes']['class'] == 'model' and by_name['Bar Modes']['predicted']
    assert by_name['Field'].get('class') != 'model'
    assert 'prediction' in step['note']
    assert any(str(c).startswith('model prediction') for c in field[added].comment)
    # the gauges were measured and the shapes say nothing, so the result is not called measured
    assert field['Field'].source == HARDWARE and field[added].source is None
    field.add('Simulated', psd_of(FIELD_F, matrix_of(field['Field'], 24), GAUGES, SIM))
    simulated, _views = made_by(field, MAP, **{**MAPPED, 'source': 'Simulated'})
    assert field[simulated].source == SIM
    assert replay(field, field['Record'], ran(field))['identical']
    assert 'model_band_failed' not in kinds(step)


def local(p, dof, low, level):
    """The field with a motion of one gauge that is not the model's, from `low` up."""
    matrix = matrix_of(p['Field'], 24).copy()
    k = GAUGES.index(dof)
    matrix[FIELD_F >= low, k, k] *= level
    return matrix


def test_the_model_stops_where_a_gauge_left_out_is_not_predicted(field):
    field.add('Local', psd_of(FIELD_F, local(field, '15Z+', 900.0, 1e3), GAUGES))
    added, views = made_by(field, MAP, **{**MAPPED, 'source': 'Local'})
    assert field[added].abscissa.max() < 900.0
    assert {'model_band_failed', 'model_limit'} <= set(kinds(last(field)))
    check = next(view for view in views if view['title'] == 'Leave-one-out check')
    assert 'Fail' in str(check['rows'])
    # above it, the zone's level, with no coherence
    level = np.full((2, FIELD_F.size), 0.5) * G ** 2
    zone = Psd(FIELD_F, level, response_dof=['1Z+', '2Z+'],
               ordinate_dim='acceleration**2/frequency')
    zone.source = HARDWARE
    field.add('Zone', zone)
    spliced, _views = made_by(field, MAP, zone='Zone', **{**MAPPED, 'source': 'Local'})
    out = matrix_of(field[spliced], 6)
    above = field[spliced].abscissa >= 900.0
    assert np.allclose(out[above], 0.5 * np.eye(6))
    # nothing is left where the model fails from the first band
    field.add('Bad', psd_of(FIELD_F, local(field, '15Z+', 0.0, 1e3), GAUGES))
    with pytest.raises(ProtocolError, match='not supported in any band'):
        made_by(field, MAP, **{**MAPPED, 'source': 'Bad'})


def test_the_checks_limits_are_in_the_help_and_the_result(field):
    op = next(op for op in mimo.OPERATIONS if op.id == MAP)
    for words in ('does not rank layouts within a band', '-0.34 to 0.35',
                  'not a bound', '23 percent of 120 random layout-bands',
                  '5 of 60 by point', '16 of 82 by channel', 'every-gauge rule 0 of 35'):
        assert words in op.summary
    _added, views = made_by(field, MAP, **MAPPED)
    said = json.dumps([view.get('rows') for view in views], default=str)
    assert all(each in said for each in mimo.CHECK_LIMITS)


def test_a_band_checked_in_part_is_used_only_as_accepted(field):
    """Four gauges for three modes, the first two alike: nothing predicts the other two."""
    phi = np.array([[1.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [0.1, 1, 1]])
    dofs = [f'{k}X+' for k in range(1, 6)]
    field.add('Three Modes', ShapeSet(np.array([10.0, 20.0, 30.0]), np.full(3, 0.02), dofs, phi.T))
    modal = density(3, 13, lines=20)
    f = np.arange(5.0, 105.0, 5.0)
    field.add('Four', psd_of(f, phi[:4] @ modal @ phi[:4].T, dofs[:4]))
    given = {'source': 'Four', 'shapes': 'Three Modes', 'controls': '5X+', 'bands': '5-100',
                 'rule': 'nearest', 'nearest': 3, 'allowed_db': 1.0}
    with pytest.raises(ProtocolError, match='checked in part.*accept by name'):
        made_by(field, MAP, **given)
    with pytest.raises(ProtocolError, match='acceptance'):
        made_by(field, MAP, accept_bands='5-100', **given)
    with pytest.raises(ProtocolError, match='not one of the bands'):
        made_by(field, MAP, accept_bands='5-50', **given)
    accept(field, mimo.band_acceptance(5.0, 100.0, 'Four'))
    added, _views = made_by(field, MAP, accept_bands='5-100', **given)
    assert np.allclose(field[added].ordinate[0] / G ** 2, (phi[4:] @ modal @ phi[4:].T)[:, 0, 0],
                       rtol=1e-6)
    (finding,) = [e for e in found(last(field)) if e.kind == 'model_band_in_part']
    assert '3X+, 4X+' in finding.effect and 'accepted by name' in finding.effect
    assert finding.default_action == 'accept_by_name'
    assert replay(field, field['Record'], ran(field))['identical']
    # with only the two that are not alike and one more, nothing can be checked
    field.add('Three', psd_of(f, phi[1:4] @ modal @ phi[1:4].T, dofs[1:4]))
    with pytest.raises(ProtocolError, match='not checked'):
        made_by(field, MAP, **{**given, 'source': 'Three'})
    # nor above a band that could be: the model stops, and says it was not checked there
    checked = ftl.expand(f, phi[1:4] @ modal @ phi[1:4].T, phi[1:4], phi[4:], [10, 20, 30],
                         [(5, 100)], ftl.ModeRule(nearest=3), allowed_db=1.0,
                         gauges=dofs[1:4])
    assert [e.kind for e in mimo._of_check(checked, 'Three')] \
        == ['model_band_unchecked', 'model_limit']


def test_a_reference_derived_before_its_mapping_is_told_the_order_that_works(field):
    """The derivation changes levels channel by channel and sets pairs to zero, so what it gives
    is no motion of the modes."""
    kept, _views = made_by(field, ANNEX, source='Field', coherence_confidence=0.0, **SAME)
    made_by(field, MAP, **{**MAPPED, 'source': kept})
    (finding,) = [each for each in found(last(field)) if each.kind == 'derived_before_mapping']
    assert finding.record_name == kept and finding.default_action == 'map_first'
    assert finding.severity == 'look'
    order = 'map each measured matrix to the control points first'
    assert order in finding.effect and 'Derive Reference Matrix' in finding.effect
    # where no band passes, the refusal names it too
    zeroed, _views = made_by(field, ANNEX, source='Field', coherence_floor=0.5, **SAME)
    with pytest.raises(ProtocolError, match='not supported in any band.*' + order):
        made_by(field, MAP, **{**MAPPED, 'source': zeroed})
    # a measured matrix is told nothing of it
    made_by(field, MAP, **MAPPED)
    assert 'derived_before_mapping' not in kinds(last(field))
    # Suggest says it before anything is run, and so does the help at both stages
    assert order in mimo.suggest_controls(field, {**MAPPED, 'source': kept})['reason']
    assert order not in mimo.suggest_controls(field, MAPPED)['reason']
    helps = {op.id: op.summary for op in mimo.OPERATIONS}
    assert all('map each' in helps[op].lower() for op in (ANNEX, LIMIT, TABLE, MAP))


@pytest.mark.parametrize('op, given', [(ANNEX, SAME), (LIMIT, {'statistic': 'envelope'})])
def test_a_reference_from_mapped_matrices_carries_their_check(field, op, given):
    field.add('Local', psd_of(FIELD_F, local(field, '15Z+', 900.0, 1e3), GAUGES))
    mapped, _views = made_by(field, MAP, **{**MAPPED, 'source': 'Local'})
    added, views = made_by(field, op, source=mapped, averages='200', **given)
    (finding,) = [each for each in found(last(field)) if each.kind == 'rests_on_mapping']
    assert finding.record_name == mapped and finding.severity == 'note'
    said = str(field[added].comment[0])
    for text in (finding.effect, said):
        assert 'used to 900 Hz' in text and '300 to 900 Hz pass' in text
        assert '900 to 1800 Hz fail' in text and 'dB at 20Z+' in text
    assert said.startswith('model prediction') and mapped in said
    assert 'a model\'s prediction' in str(views)
    assert replay(field, field['Record'], ran(field))['identical']
    # one made from what was measured there says nothing of a model
    made_by(field, op, source='Field', **given)
    assert 'rests_on_mapping' not in kinds(last(field))


def test_levels_taken_from_a_mapped_matrix_carry_its_check(field):
    mapped, _views = made_by(field, MAP, **MAPPED)
    added, _views = made_by(field, LEVELS, source=mapped, cross='none')
    assert 'rests_on_mapping' in kinds(last(field))
    assert 'used to 3000 Hz' in str(field[added].comment[0])


def test_a_mapped_matrix_carries_the_fields_averages_and_a_reference_says_so(field):
    """The count is the least of the gauges' own, and stands for the field's scatter alone."""
    field['Field'].statistical_dof[30] = 90.0
    mapped, views = made_by(field, MAP, **MAPPED)
    assert np.array_equal(field[mapped].statistical_dof, np.full(36, 90.0))
    assert '45 averages, inherited from Field' in str(views)
    added, _views = made_by(field, ANNEX, source=mapped, **SAME)
    want = rm.derive_annex([rm.RecordMatrix(
        FIELD_F, matrix_of(field[mapped], 6), tuple(CONTROLS), 45.0, 1.0, 'g', mapped)], **SAME)
    same(field[added], want)
    step = last(field)
    (finding,) = [each for each in found(step) if each.kind == 'averages_inherited']
    assert finding.measured == 45.0 and finding.unit == 'averages'
    assert finding.record_name == mapped and 'through a mapping' in finding.effect
    assert 'not the model\'s error' in finding.effect
    assert step['quality'][0]['equivalent_averages'] == 45.0
    assert replay(field, field['Record'], ran(field))['identical']
    # a count a person gives is theirs, and a measured matrix's is its own
    made_by(field, ANNEX, source=mapped, averages='20', **SAME)
    assert 'averages_inherited' not in kinds(last(field))
    made_by(field, ANNEX, source='Field', **SAME)
    assert 'averages_inherited' not in kinds(last(field))


def test_no_count_is_made_up_for_a_field_that_states_none(field):
    field.add('Uncounted', psd_of(FIELD_F, matrix_of(field['Field'], 24), GAUGES, dof=None))
    mapped, views = made_by(field, MAP, **{**MAPPED, 'source': 'Uncounted'})
    assert getattr(field[mapped], 'statistical_dof', None) is None
    assert 'Uncounted does not say how many averages' in str(views)
    with pytest.raises(ProtocolError, match='does not say how many averages'):
        made_by(field, ANNEX, source=mapped, **SAME)


def test_both_marks_survive_both_orders(field):
    field['Field'].source = SIM
    mapped, _views = made_by(field, MAP, **MAPPED)
    mapped_first, _views = made_by(field, ANNEX, source=mapped, **SAME)
    derived, _views = made_by(field, ANNEX, source='Field', coherence_confidence=0.0, **SAME)
    derived_first, _views = made_by(field, MAP, **{**MAPPED, 'source': derived})
    for name in (mapped, mapped_first, derived_first):
        assert field[name].source == SIM
        assert str(field[name].comment[0]).startswith('model prediction')
    assert not str(field[derived].comment[0]).startswith('model prediction')


# ---- choosing points, and the lab test ----------------------------------------------------------

def test_points_are_suggested_with_a_reason_and_nothing_is_applied(field, validate, monkeypatch):
    before, steps = list(field), len(field['Record'].steps)
    views = run(field, CHOOSE, gauges=6, controls=3, **SHAPED)
    wire_views(views, validate)
    rows = {row[0] if isinstance(row, (list, tuple)) else row['label']:
            row[1] if isinstance(row, (list, tuple)) else row['value'] for row in views[0]['rows']}
    gauges, controls = (set(rows[key].split(', ')) for key in ('Field gauges', 'Control points'))
    assert len(gauges) == 6 and len(controls) == 3 and not gauges & controls
    shapes = field['Bar Modes']
    nodes = list(range(1, 37))
    phi = matrix_at(shapes, [f'{n}{a}+' for n in nodes for a in 'XYZ']).values.reshape(36, 3, -1)
    modes = np.where(shapes.frequency < 1.0, 0.0, shapes.frequency)
    want = ftl.choose_gauges_and_controls(phi, 6, 3, modes, mimo._bands(BANDS, 'b'),
                                          ftl.ModeRule(nearest=10))
    assert [gauges, controls] == [{str(nodes[k]) for k in each.points} for each in want]
    assert 'Condition number' in rows['Field gauges, why']
    form = {**MAPPED, 'controls': '', 'count': 3}
    said = mimo.suggest_controls(field, form)
    assert set(said) == {'value', 'reason'} and 'Effective Independence' in said['reason']
    assert len(said['value'].split(', ')) == 3
    assert not set(said['value'].split(', ')) & {str(n) for n in NODES}
    assert projects.suggest_controls(projects.OpenProject(field), form) == said
    # what it gives is what the form takes
    made_by(field, MAP, **{**MAPPED, 'controls': said['value']})
    assert set(before) < set(field) and len(field['Record'].steps) == steps + 1
    param = next(p for op in mimo.OPERATIONS if op.id == MAP for p in op.params
                 if p.name == 'controls')
    assert param.suggest == 'project.suggest_controls'
    with pytest.raises(ProtocolError, match='needs "bands"'):
        mimo.suggest_controls(field, {**form, 'bands': ''})


@pytest.fixture
def lab(field):
    """The same bar in the lab under the forces the field had, one drive each."""
    shapes, rows = field['Bar Modes'], [*GAUGES, *CONTROLS]
    n = len(FORCES)
    h = shapes.synthesize_frf(FIELD_F, [a for a in rows for _b in FORCES],
                              [b for _a in rows for b in FORCES], power=2)
    h = np.asarray(h)
    h = h.T if h.shape[0] != FIELD_F.size else h
    field.add('Bar FRFs', frfs_of(FIELD_F, h.reshape(FIELD_F.size, len(rows), n) / G, rows,
                                  FORCES))
    field.add('Target', psd_of(FIELD_F, response(shapes, CONTROLS), CONTROLS))
    return field


GIVEN = {'target': 'Target', 'frfs': 'Bar FRFs', 'field': 'Field'}


def table_of(views, title):
    return next(view for view in views if view['title'].startswith(title))


def test_the_lab_test_is_previewed_by_all_four_methods(lab, validate):
    before = list(lab)
    views = run(lab, PREVIEW, **GIVEN)
    wire_views(views, validate)
    assert list(lab) == before and not lab['Record'].steps
    assert len(table_of(views, 'Drives')['rows']) == 4
    rows = table_of(views, 'Error by gauge')['rows']
    assert len(rows) == 4 * (len(CONTROLS) + len(GAUGES))
    h = lab['Bar FRFs'].ordinate.reshape(30, 6, FIELD_F.size).transpose(2, 0, 1) / G
    asd = np.full((FIELD_F.size, 30), np.nan)
    asd[:, :24] = np.real(np.einsum('kii->ki', matrix_of(lab['Field'], 24)))
    for method in ftl.METHODS:
        want = ftl.preview_lab_test(FIELD_F, h, matrix_of(lab['Target'], 6), list(range(24, 30)),
                                    method, field=asd, gauges=[*GAUGES, *CONTROLS],
                                    drives=FORCES)
        name = mimo.METHOD_NAMES[method]
        own = [row for row in rows if row[0] == name and row[2] == 'Not controlled']
        assert [row[3] for row in own] == [mimo._db(e['rms_db']) for e in want.gauge_error.rows()]
        drives = next(row for row in table_of(views, 'Drives')['rows'] if row[0] == name)[1]
        assert drives == ', '.join(f'{d}: {r:.4g}' for d, r in zip(FORCES, want.drive_rms))
    # the field's own forces give the field's own motion, cross terms the right way round
    exact = [row for row in rows if row[0] == 'Pseudo-inverse']
    assert max(float(row[3]) for row in exact) < 0.05


def test_the_lab_test_in_stress_is_the_fields_under_the_fields_forces(lab, validate):
    given = dict(method='pseudo_inverse', shapes='Bar Modes', stress='Bar Stress', **GIVEN)
    views = run(lab, PREVIEW, **given)
    wire_views(views, validate)
    rows = table_of(views, 'Stress by Pseudo-inverse')['rows']
    assert len(rows) == mimo.MOST_STRESSED and float(rows[0][1]) > 0
    assert max(abs(float(row[3])) for row in rows) < 0.05
    with pytest.raises(ProtocolError, match='needs the mode shapes and the stress shapes both'):
        run(lab, PREVIEW, stress='Bar Stress', **GIVEN)
    few = GAUGES[:6]
    lab.add('Few', psd_of(FIELD_F, response(lab['Bar Modes'], few), few))
    with pytest.raises(ProtocolError, match='do not tell the 12 modes'):
        run(lab, PREVIEW, **{**given, 'field': 'Few'})


def test_a_preview_says_when_a_source_is_simulated(lab):
    said = json.dumps(run(lab, PREVIEW, **GIVEN)[-2]['rows'], default=str)
    assert 'SIMULATED' not in said
    lab['Bar FRFs'].source = SIM
    views = run(lab, PREVIEW, **GIVEN)
    assert any('SIMULATED' in str(view.get('rows')) for view in views)


# ---- who may, and where -----------------------------------------------------------------------

def test_an_agent_may_draft_and_look_and_no_more():
    levels = {op.id: agent_levels.OPERATIONS[op.id] for op in mimo.OPERATIONS}
    drafts = {ANNEX, LIMIT, LEVELS, TABLE, MAP}
    assert {op for op, level in levels.items() if level == agent_levels.PLAN} == drafts
    assert {op for op, level in levels.items() if level == agent_levels.OBSERVE} \
        == {CHOOSE, PREVIEW}
    assert levels[WRITE] == agent_levels.PREPARE
    assert agent_levels.METHODS['project.suggest_controls'] == agent_levels.OBSERVE
    for op in drafts:
        with pytest.raises(ProtocolError):
            agent_levels.admit(agent_levels.OBSERVE, 'helper', 'op.run', {'op': op}, True)
        agent_levels.admit(agent_levels.PLAN, 'helper', 'op.run', {'op': op}, True)
    with pytest.raises(ProtocolError):
        agent_levels.admit(agent_levels.PLAN, 'helper', 'op.run', {'op': WRITE}, True)


def test_an_agents_values_are_the_agents_and_it_cannot_lift_the_cap(project):
    made_by(project, ANNEX, 'helper', source='Run 1', **SAME)
    assert last(project)['chosen']['exponent']['by'] == 'agent'
    with pytest.raises(ProtocolError, match='person\'s acceptance'):
        made_by(project, ANNEX, 'helper', source='Run 1', lift_cap=True, **SAME)
    with pytest.raises(ProtocolError, match='person\'s alone'):
        run(project, ACCEPT, 'helper', derivation='Record', by='A. Person', text='Fine.',
            finding=mimo.cap_acceptance(['Run 1']))


def test_each_is_offered_at_its_stage():
    for stage, ops in (('combine', (ANNEX, LIMIT, LEVELS)), ('shape', (TABLE,)),
                       ('check_issue', (MAP, CHOOSE, PREVIEW, WRITE))):
        for op in ops:
            assert op in env.offered_at(stage, 'random')
            assert op in env.offered_at(stage, 'random_and_tones')
            assert op not in env.offered_at(stage, 'shock')


def test_a_preview_shows_every_source_and_adds_nothing(project, monkeypatch):
    call = request(project, monkeypatch)
    before, steps = list(project), len(project['Record'].steps)
    out = call({'op': ANNEX, 'preview': True, 'params': {
        'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record', **SAME}})
    assert any('levels' in view['title'] for view in out['views'])
    assert list(project) == before and len(project['Record'].steps) == steps


def test_two_matrices_picked_fill_the_form(project):
    state = projects.OpenProject(project)
    out = projects.actions(state, {'objects': ['Run 1', 'Run 2'], 'records': {}, 'part': None})
    row = next(r for c in out['table']['columns'] for r in c['rows'] if r['id'] == ANNEX)
    assert row['fill'] == {'source': 'Run 1', 'more': 'Run 2'}


# ---- tailoring to an article on several shakers ---------------------------------------------


def tailored_to_shakers(p):
    """The mapped matrix tailored to an article whose six controls each follow one drive."""
    from hertzforge.core import article_model as am

    if 'Article' not in p:
        f = FIELD_F
        eye = np.broadcast_to(np.eye(6, dtype=complex), (f.size, 6, 6)).copy()
        gauges = [{'node': c[:-2], 'direction': c[-2:], 'role': 'control'} for c in CONTROLS]
        p.add('Article', am.simulated(f, eye, gauges, [
            {'node': str(900 + k), 'direction': 'Z+'} for k in range(6)],
            resonances=[(500.0, 0.02)], name='Bar',
            station={'voltage_peak_v': 1e9, 'voltage_rms_v': 1e9}))
    views = run(p, 'project.tailor_specification', derivation='Record', article_model='Article')
    return next(view for view in views if view['title'].startswith(('Tailored', 'Not tailored')))


def test_a_tailoring_says_whether_its_control_points_are_mapped_from_what_is_there(field):
    made_by(field, MAP, **MAPPED)
    view = tailored_to_shakers(field)
    assert 'are now' in str(view) and 'not mapped again' not in str(view)
    assert [s['operation'] for s in field['Record'].steps].count(MAP) == 1


def test_a_tailoring_maps_the_field_again_where_the_shapes_changed(field):
    first, _ = made_by(field, MAP, **MAPPED)
    field.rename('Field', 'Flight Field')
    changed = field['Flight Field']
    changed.ordinate = changed.ordinate * 2.0
    view = tailored_to_shakers(field)
    steps = field['Record'].steps
    again = [s for s in steps if s['operation'] == MAP]
    assert len(again) == 2 and steps[-1] is not again[0]
    made = again[1]['produced'][0]['name']
    assert np.allclose(field[made].ordinate, 2.0 * field[first].ordinate)
    assert made in str(view) and 'was not made from it' in str(view)
