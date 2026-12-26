"""An element stress and a comparison of two as objects a project keeps
(`Project.compute_element_stress`, `Project.compare_element_stresses`).

What is pinned: forces and their modal responses give the stress the core gives; the modes are
found by the numbers of the shape set the strain was read from, in whatever order they were read; a
result says when what it was read from has changed, refreshes to it, follows a rename and is saved
and opened whole; simulated data stays labeled; and a response that cannot be read is refused by
its cause.
"""

from __future__ import annotations

import copy
import re
import shlex
from pathlib import Path

import h5py
import numpy as np
import pytest
from test_element_shapes import _cells
from test_element_stress import _forces

import hertzforge as hz
from hertzforge.core import element_stress as est
from hertzforge.core.data import Psd
from hertzforge.io import native

LINES = np.arange(80.0, 151.0, 2.0)
SET, FORCES = 'Bar Modes Strain/Stress', 'Forces'


@pytest.fixture
def project():
    """The bar of bricks, wedges and tetrahedra, its modes solved and brought together near the
    forces' band so that they answer it, their strain read, and a force CPSD."""
    made = hz.Project('bar')
    made.add('Bar', _cells())
    made.solve_modes('Bar', num_modes=12)
    made['Bar Modes'].frequency[6:] = 100.0 + 6.0 * np.arange(6)
    made['Bar Modes'].damping[:] = 0.05
    made.element_shapes('Bar Modes')
    made.add(FORCES, _forces(LINES)[0])
    return made


def test_the_stress_is_the_cores_from_forces_and_from_modal_responses(project):
    held, modes = project[SET], project['Bar Modes']
    added = project.compute_element_stress(SET, FORCES)
    assert added == 'Forces RMS Stress'
    c, band = est.covariance_of_forces(project[FORCES], modes, range(6, 12))
    want = est.element_stress(held.kept(range(6, 12)), c, band)
    np.testing.assert_allclose(project[added].rms, want.rms, rtol=1e-12)
    assert project[added].rms.min() > 0
    # the elastic modes' displacements alone: a rigid-body mode strains nothing
    responses = project.compute_modal_responses(FORCES, 'Bar Modes', quantity='displacement',
                                                modes=range(6, 12))
    other = project.compute_element_stress(SET, responses, name='From responses')
    np.testing.assert_allclose(project[other].rms, want.rms, rtol=1e-9)
    part = project.compute_element_stress(SET, FORCES, band=(100, 120), name='Part')
    assert project[part].band == (100.0, 120.0)
    assert (project[part].rms < want.rms).all()
    # it is drawn on the model the strain was read on
    assert project.geometry_for(added)[0] == 'Bar'
    assert project.element_stresses[0] is project[added]


def test_modes_read_in_another_order_are_found_by_their_numbers(project):
    turned = project.element_shapes('Bar Modes', modes=[9, 2, 7, 11], name='Turned')
    source, picks = project.modes_of_elements(turned)
    assert (source, picks) == ('Bar Modes', [9, 2, 7, 11])
    straight = project.element_shapes('Bar Modes', modes=[7, 9, 11], name='Straight')
    stresses = [project[project.compute_element_stress(s, FORCES)].rms for s in (turned, straight)]
    np.testing.assert_allclose(*stresses, rtol=1e-12)
    responses = project.compute_modal_responses(FORCES, 'Bar Modes', quantity='displacement')
    from_responses = project[project.compute_element_stress(turned, responses)].rms
    np.testing.assert_allclose(from_responses, stresses[0], rtol=1e-9)


def _on_a_test(project, shift=0.0):
    """The forces again on a test geometry of its own, whose nodes carry the model's numbers at
    other places: its node 1 is where the model's last node is, and so on down."""
    model = project['Bar']
    ids = np.asarray(model.node_id)
    turned = dict(zip(ids.tolist(), ids[::-1].tolist(), strict=True))
    test = copy.deepcopy(model)
    test.node_id, test.node_xyz = ids[::-1].copy(), np.asarray(model.node_xyz) + shift
    project.add('Test', test)
    forces = copy.copy(project[FORCES])

    def renumbered(dof):
        return f'{turned[int(dof[:-2])]}{dof[-2:]}'

    forces.response_dof = [renumbered(d) for d in forces.response_dof]
    forces.reference_dof = [renumbered(d) for d in forces.reference_dof]
    project.add('Shakers', forces)
    project.link('Test', 'Shakers')
    return 'Shakers'


def test_forces_on_a_test_geometry_act_where_they_are_not_at_the_models_same_numbers(project):
    want = project[project.compute_element_stress(SET, FORCES)]
    shakers = _on_a_test(project, shift=1e-6)
    assert set(project[shakers].response_dof) != set(project[FORCES].response_dof)
    added = project.compute_element_stress(SET, shakers)
    np.testing.assert_allclose(project[added].rms, want.rms, rtol=1e-9)
    assert project[added].comment.endswith(
        'placed by Test at the nearest nodes, up to 1.7e-06 m away')
    # where the test's nodes are is part of what was read
    assert not project.stale()
    project['Test'].node_xyz = project['Test'].node_xyz + 2e-6
    assert set(project.stale()) == {added}
    # and forces that are nowhere on the model are not moved onto it
    project['Test'].node_xyz = project['Test'].node_xyz + 5.0
    with pytest.raises(ValueError, match='no test node has a FEM node|has no node near'):
        project.compute_element_stress(SET, shakers)
    one = np.flatnonzero(project['Test'].node_id == int(project[shakers].response_dof[0][:-2]))
    project['Test'].node_xyz = np.asarray(project['Bar'].node_xyz).copy()
    project['Test'].node_xyz[one] += 5.0
    with pytest.raises(ValueError, match='has no node near .* of Test, where Shakers has forces'):
        project.compute_element_stress(SET, shakers)


def test_a_force_the_modes_have_no_motion_at_is_refused_not_left_out(project):
    forces = copy.copy(project[FORCES])
    last = forces.response_dof[-1]
    forces.response_dof = ['999Z-' if d == last else d for d in forces.response_dof]
    forces.reference_dof = ['999Z-' if d == last else d for d in forces.reference_dof]
    project.add('Elsewhere', forces)
    with pytest.raises(ValueError, match='no motion at 999Z-, where the CPSD has forces'):
        project.compute_element_stress(SET, 'Elsewhere')


def test_a_result_says_when_what_it_was_read_from_changed_and_refreshes(project):
    stress = project.compute_element_stress(SET, FORCES, band=(90.0, 140.0))
    louder = copy.copy(project[FORCES])
    louder.ordinate = 4.0 * louder.ordinate
    project.add('Louder', louder)
    field = project.compute_element_stress(SET, 'Louder', band=(90.0, 140.0))
    ratio = project.compare_element_stresses(stress, field)
    assert ratio == f'{stress} over {field}'
    np.testing.assert_allclose(project[ratio].ratio_db, -20 * np.log10(2.0))
    assert not project.stale()

    was = project[stress].rms
    project[FORCES].ordinate = 9.0 * project[FORCES].ordinate
    assert set(project.stale()) == {stress}
    assert project.refresh_stale() == [stress, ratio], 'the comparison follows its test'
    np.testing.assert_allclose(project[stress].rms, 3.0 * was)
    np.testing.assert_allclose(project[ratio].ratio_db, 20 * np.log10(1.5))
    # a stiffer material, and the damping the forces are answered with
    project['Bar Modes'].damping[:] = 0.02
    assert stress in project.stale()
    assert set(project.refresh_stale()) == {SET, stress, field, ratio}
    assert not project.stale()

    project.rename(FORCES, 'Shakers')
    project.rename(field, 'Field')
    assert project.provenance[stress]['params']['response'] == 'Shakers'
    assert project.provenance[ratio]['params']['field'] == 'Field'
    project.refresh(ratio)
    project.remove('Shakers')
    assert not project.stale()
    with pytest.raises((KeyError, ValueError), match='Shakers'):
        project.refresh(stress)


def test_both_are_saved_and_opened_whole(project, tmp_path):
    stress = project.compute_element_stress(SET, FORCES)
    project[stress].source = 'SIM'
    quiet = copy.deepcopy(project[stress])
    quiet.rms[0], quiet.source = 0.0, None
    project.add('Quiet', quiet)
    ratio = project.compare_element_stresses(stress, 'Quiet', tolerance_db=2.5)
    assert np.isnan(project[ratio].ratio_db[0]) and project[ratio].source == 'SIM'
    path = project.save(tmp_path / 'bar.hforge')
    with h5py.File(path) as f:
        assert f.attrs[native.STAMP] == native.ELEMENT_STRESS_SCHEMA == 11
    again = hz.Project.open(path)
    for name in (stress, 'Quiet', ratio):
        assert again[name] == project[name] and again[name].source == project[name].source
        # equality tells the arrays apart, and the nan in the ratio is itself
        other = copy.deepcopy(again[name])
        other.volume[1] *= 2.0
        assert other != again[name]
    assert not again.stale()
    refreshed = again[again.refresh(ratio)]
    np.testing.assert_allclose(refreshed.ratio_db, project[ratio].ratio_db)
    assert refreshed.tolerance_db == 2.5, 'the tolerance it was compared at'
    # a file with none of them is stamped as it was
    for name in (ratio, 'Quiet', stress):
        project.remove(name)
    with h5py.File(project.save(tmp_path / 'without.hforge')) as f:
        assert f.attrs[native.STAMP] == native.STRAIN_SHAPES_SCHEMA


def test_a_build_that_knows_only_article_models_refuses_a_stress(project, tmp_path, monkeypatch):
    # an article model is schema 9, and a build that reads up to it holds no stress
    assert native.schema_for({'article_model', 'geometry'}) == 9
    for kind in ('element_stress', 'stress_comparison'):
        assert native.schema_for({'article_model', kind}) == 11
    project.compute_element_stress(SET, FORCES)
    path = project.save(tmp_path / 'bar.hforge')
    monkeypatch.setattr(native, 'SCHEMA_VERSION', native.ARTICLE_MODEL_SCHEMA)
    with pytest.raises(ValueError, match=r'newer Hertzforge \(schema 11; this build reads up to 9\)'):
        hz.Project.open(path)


def test_simulated_data_stays_labeled(project):
    made = {}
    # modes solved on a model are simulated, whatever the forces were
    for shapes, forces, label in (('SIM', 'HARDWARE', 'SIM'), ('HARDWARE', 'SIM', 'SIM'),
                                  ('HARDWARE', 'HARDWARE', 'HARDWARE'),
                                  ('HARDWARE', None, None), (None, 'HARDWARE', None)):
        project[SET].source, project[FORCES].source = shapes, forces
        # what the preview draws says what the stored one does
        assert project.read_element_stress(SET, FORCES).source == label
        made[label] = project.compute_element_stress(SET, FORCES)
        assert project[made[label]].source == label
    # by either of the two: a measured test over a simulated field is no hardware result
    for test, field, label in (('SIM', 'HARDWARE', 'SIM'), ('HARDWARE', 'SIM', 'SIM'),
                               ('HARDWARE', 'HARDWARE', 'HARDWARE'), ('HARDWARE', None, None)):
        pair = made[test], made[field]
        assert est.compare(*(project[each] for each in pair)).source == label
        assert project.read_stress_comparison(*pair).source == label
        assert project[project.compare_element_stresses(*pair)].source == label


def test_modes_solved_on_a_model_give_a_simulated_stress(project):
    project[FORCES].source = 'HARDWARE'
    assert project[project.compute_element_stress(SET, FORCES)].source == 'SIM'


def test_a_field_from_another_project_is_compared(project, tmp_path):
    stress = project.compute_element_stress(SET, FORCES)
    path = project.save(tmp_path / 'field.hforge')
    test = hz.Project('test')
    test.add('Mine', copy.deepcopy(project[stress]))
    test['Mine'].rms = test['Mine'].rms * 2.0
    test['Mine'].element = test['Mine'].element + 5000
    test.import_file(path)
    ratio = test[test.compare_element_stresses('Mine', stress)]
    np.testing.assert_allclose(ratio.ratio_db, 20 * np.log10(2.0))
    assert ratio.unmatched == (0, 0)


def test_what_cannot_be_read_is_refused_by_its_cause(project):
    with pytest.raises(TypeError, match='not an element shape set'):
        project.compute_element_stress('Bar Modes', FORCES)
    with pytest.raises(TypeError, match='not a CPSD'):
        project.compute_element_stress(SET, 'Bar Modes')
    with pytest.raises(TypeError, match='not an element stress'):
        project.compare_element_stresses(SET, SET)
    autos = Psd(LINES, np.ones((1, len(LINES))), response_dof=['1Z+'],
                ordinate_dim='force**2/frequency')
    project.add('Autospectra', autos)
    with pytest.raises(ValueError, match='autospectra alone'):
        project.compute_element_stress(SET, 'Autospectra')
    moved = Psd(LINES, np.ones((1, len(LINES))), response_dof=['1Z+'], reference_dof=['1Z+'],
                ordinate_dim='acceleration**2/frequency')
    project.add('Moved', moved)
    with pytest.raises(ValueError, match='neither forces nor modal responses'):
        project.compute_element_stress(SET, 'Moved')

    # responses of another shape set's modes, whose numbers mean other shapes
    project.solve_modes('Bar', num_modes=12, name='Other Modes')
    theirs = project.compute_modal_responses(FORCES, 'Other Modes', quantity='displacement')
    with pytest.raises(ValueError, match='of the modes of Other Modes, and .* from Bar Modes'):
        project.compute_element_stress(SET, theirs)

    # the shape set gone: its displacements still say what moved, forces do not
    ours = project.compute_modal_responses(FORCES, 'Bar Modes', quantity='displacement')
    want = project.read_element_stress(SET, ours).rms
    project.remove('Bar Modes')
    np.testing.assert_array_equal(project.read_element_stress(SET, ours).rms, want)
    with pytest.raises(ValueError, match='shape set the strain was read from is gone'):
        project.compute_element_stress(SET, FORCES)
    project.add('Loose', copy.copy(project[SET]))
    with pytest.raises(ValueError, match='nothing says which modes Loose was read from'):
        project.compute_element_stress('Loose', FORCES)


def test_the_verbs_are_offered_where_they_apply(project):
    def verbs(*names):
        return {verb for verb, _summary in project.selection_verbs(*names)}

    assert 'compute_element_stress' in verbs(SET, FORCES)
    assert 'compute_element_stress' not in verbs(SET) | verbs('Bar Modes', FORCES)
    stress = project.compute_element_stress(SET, FORCES)
    assert 'compare_element_stresses' in verbs(stress, stress)
    assert 'compare_element_stresses' not in verbs(stress, SET)


def _guide_code(language='python'):
    """The code of the guide's two random stress sections, one block after another."""
    text = (Path(__file__).resolve().parent.parent / 'docs'
            / 'strain-and-stress.md').read_text(encoding='utf-8')
    part = text.split('## RMS stress under a random response')[1]
    return re.findall(rf'```{language}\n(.*?)```', part, re.DOTALL)


def _guide_project(model, forces, scale):
    """A project of the guide's names: the bar under its groups' names there, and its forces."""
    made = hz.Project(model)
    geometry = _cells()
    geometry.group_name = ['right channel', 'left channel', 'beam']
    made.add(model, geometry)
    made.solve_modes(model, num_modes=12)
    modes = made[f'{model} Modes']
    modes.frequency[6:] = 100.0 + 6.0 * np.arange(6)
    modes.damping[:] = 0.05
    made.add(forces, _forces(LINES, scale=scale)[0])
    return made


def test_the_guides_code_runs_and_draws_what_it_says(monkeypatch, tmp_path, capsys):
    """Every Python block of the guide's random stress sections, run as written on a small model:
    four times the force CPSD is twice the stress, and the pictures' pages are what each names."""
    import hertzforge.figure
    import hertzforge.still
    from hertzforge.__main__ import main

    opened = {'service.hforge': _guide_project('BARC', 'Field Forces', 1.0),
              'plate test.hforge': _guide_project('RC Plate', 'Drive Forces', 4.0)}
    monkeypatch.setattr(hz.Project, 'open', staticmethod(lambda path, **_: opened[str(path)]))
    drawn = {}

    def still(project, asked, output):
        drawn[output] = hertzforge.still.still_view(project, asked)['element_map']

    monkeypatch.setattr(hertzforge.still, 'write_still', still)
    monkeypatch.setattr(hertzforge.figure, 'draw',
                        lambda page, output, *_size: drawn.setdefault(str(output), page))
    blocks, held = _guide_code(), {}
    assert len(blocks) == 2
    for block in blocks:
        exec(compile(block, 'docs/strain-and-stress.md', 'exec'), held)  # noqa: S102 - the guide's own code
    error, mean, within = map(float, capsys.readouterr().out.split())
    assert error == pytest.approx(20 * np.log10(2.0)) and mean == pytest.approx(error)
    assert within == 0.0
    assert held['project'][held['test']].band == (79.0, 151.0)
    assert drawn['stress.png']['unit'] == 'psi' and drawn['ratio.png']['unit'] == 'dB'
    assert drawn['ratio.png']['elements'] == 14 and 'scatter.png' in drawn
    # the same three from the command line, on the objects the code added
    opened['tests.hforge'] = held['project']
    from_python, commands = dict(drawn), _guide_code('bash')[0].splitlines()
    drawn.clear()
    for command in commands:
        assert main(shlex.split(command)[1:]) == 0, capsys.readouterr().out
    assert list(drawn) == ['stress.png', 'ratio.png', 'scatter.png']
    stress, ratio = drawn['stress.png'], drawn['ratio.png']
    assert (stress['unit'], stress['max'], stress['stated']) == ('psi', pytest.approx(500.0), True)
    np.testing.assert_allclose(stress['values'], from_python['stress.png']['values'])
    np.testing.assert_array_equal(ratio['values'], from_python['ratio.png']['values'])


def test_half_the_damping_is_1_4_times_the_stress(project):
    """The guide's rule, for a flat force CPSD across lightly damped resonances."""
    lines = np.arange(60.0, 180.0, 0.05)
    drives = ['1Z+', '18Y+', '33Z+']
    rows = [(a, b) for a in drives for b in drives]
    flat = np.array([np.full(len(lines), float(a == b)) for a, b in rows])
    project.add('Flat', Psd(lines, flat, response_dof=[a for a, _ in rows],
                            reference_dof=[b for _, b in rows],
                            ordinate_dim='force**2/frequency'))
    got = []
    for damping in (0.004, 0.002):
        project['Bar Modes'].damping[:] = damping
        got.append(project.read_element_stress(SET, 'Flat').rms)
    np.testing.assert_allclose(got[1] / got[0], np.sqrt(2.0), rtol=0.03)
