"""A stress, or two compared, drawn on the model (`service.element_maps`) and in a still.

What is pinned: each face is drawn in its own element's value and lies on that element, with the
rest of the model there or left out; a stress is in the units asked for and a ratio is in dB in
every one; the legend says the scores the comparison holds, and says when nothing was judged; the
view is one the protocol allows; and a setting that would do nothing is refused.
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from pictures import chrome
from test_element_shapes import _cells
from test_record_stress import _pixels

import hertzforge as hz
from hertzforge.core import element_shapes as es
from hertzforge.core import element_stress as est
from hertzforge.core.fem import Model
from hertzforge.service import element_maps, frames
from hertzforge.still import Still, StillError, still_view, write_still

BAND = (20.0, 2000.0)
PSI = 6894.757293168


@pytest.fixture(scope='module')
def model():
    """The bar of bricks, wedges and tetrahedra in a project, and the rms stress of every other
    element under modal displacements that do not move together."""
    geometry = _cells()
    shapes = Model.from_geometry(geometry).eigensolution(num_modes=10)
    read = es.element_shapes(geometry, shapes)
    stress = est.element_stress(read, np.diag(np.r_[np.zeros(6), 4.0, 3.0, 2.0, 1.0]), BAND)
    some = slice(0, len(stress.element), 2)
    stress = est.ElementStress(stress.element[some], stress.xyz[some], stress.volume[some],
                               stress.rms[some], BAND)
    project = hz.Project('cells')
    project.add('Bar', geometry)
    return project, geometry, stress


def _still(project, stress=None, **settings):
    """The view of a still of `stress`, added to the project for it."""
    name = None if stress is None else project.add('Drawn', stress)
    try:
        return still_view(project, Still('Bar', stress=name, **settings))
    finally:
        if name:
            project.remove(name)


def _scaled(stress, factors):
    return est.ElementStress(stress.element, stress.xyz, stress.volume,
                             stress.rms * np.asarray(factors), stress.band)


def test_each_face_is_its_own_elements(model):
    _project, geometry, stress = model
    conn = {int(e): set(c.tolist()) for e, c in zip(geometry.elem_id, geometry.elem_conn, strict=True)}
    for alone in (False, True):
        view = element_maps.map_view(geometry, 'Bar', stress, alone=alone)
        held, ids = view['element_map'], np.asarray(view['node_ids'])
        assert len(held['triangles']) == len(held['owner']) > 0
        for corners, owner in zip(held['triangles'], held['owner'], strict=True):
            assert set(ids[corners].tolist()) <= conn[int(stress.element[owner])]
        assert set(held['owner'].tolist()) == set(range(len(stress.element)))
        np.testing.assert_array_equal(held['values'], stress.rms.astype(np.float32))
        # the lines stand on the same nodes, and the places are those nodes' own
        rows = np.searchsorted(geometry.node_id, ids)
        np.testing.assert_allclose(np.reshape(view['nodes'], (-1, 3)), geometry.node_xyz[rows],
                                   atol=1e-7)


def test_alone_draws_the_elements_and_nothing_else(model):
    _project, geometry, stress = model
    own = set()
    for e, c in zip(geometry.elem_id, geometry.elem_conn, strict=True):
        own |= set(c.tolist()) if e in stress.element else set()
    alone = element_maps.map_view(geometry, 'Bar', stress, alone=True)
    whole = element_maps.map_view(geometry, 'Bar', stress)
    assert set(np.asarray(alone['node_ids']).tolist()) == own
    assert set(np.asarray(whole['node_ids']).tolist()) == set(geometry.node_id.tolist()) > own
    # see-through or with its colors off, the surface under them is the same faces
    np.testing.assert_array_equal(np.reshape(alone['triangles'], (-1, 3)),
                                  alone['element_map']['triangles'])
    assert np.reshape(alone['lines'], (-1, 2)).max() < len(own)


def test_a_stress_is_in_the_units_asked_for_and_a_ratio_in_db(model):
    project, _geometry, stress = model
    pa = _still(project, stress)['element_map']
    psi = _still(project, stress, units='in-slinch-lbf-s')['element_map']
    assert psi['unit'] == 'psi'
    si = pa['max'] * {'Pa': 1.0, 'MPa': 1e6}[pa['unit']]
    assert si == pytest.approx(stress.rms.max())
    np.testing.assert_allclose(psi['values'], stress.rms / PSI, rtol=1e-5)
    assert psi['max'] == pytest.approx(stress.rms.max() / PSI) and 'stated' not in psi
    assert psi['label'] == 'RMS von Mises stress, 20 to 2000 Hz'
    stated = _still(project, stress, units='in-slinch-lbf-s', color_max=500.0)
    assert stated['element_map']['max'] == pytest.approx(500.0)
    assert stated['element_map']['stated'] is True
    ratio = est.compare(_scaled(stress, 2.0), stress)
    held = _still(project, ratio, units='in-slinch-lbf-s')['element_map']
    assert held['unit'] == 'dB' and held['tolerance_db'] == 3.0
    np.testing.assert_allclose(held['values'], 20 * np.log10(2.0), rtol=1e-6)


def test_the_legend_says_the_scores_and_what_was_not_judged(model):
    _project, _geometry, stress = model
    ratio = est.compare(_scaled(stress, 2.0), stress, tolerance_db=2.5)
    assert element_maps.score_lines(ratio) == ['RMS error 6.0 dB, mean +6.0 dB',
                                               '0 % of the volume within ±2.5 dB']
    assert element_maps.score_lines(est.compare(_scaled(stress, 0.5), stress))[0].endswith(
        'mean -6.0 dB')
    quiet = np.ones(len(stress.element))
    quiet[0] = 0.0
    part = est.compare(stress, _scaled(stress, quiet))
    assert element_maps.score_lines(part)[1:] == [
        '100 % of the volume within ±3 dB', '1 element with no field stress not judged']
    assert np.isnan(element_maps.element_map(part)['values'][0])
    none = est.compare(stress, _scaled(stress, 0.0))
    assert element_maps.score_lines(none) == [
        'No element was judged: the field has no stress in any of them']


@pytest.mark.parametrize('numbers', ['others', 'reversed'])
def test_a_stress_of_another_model_is_drawn_where_its_elements_are(model, numbers):
    """Read on a model that numbers the elements otherwise: not in this one at all, or, what no
    missing number would show, each number another element's."""
    project, _geometry, stress = model
    ids = stress.element + 100_000 if numbers == 'others' else stress.element[::-1].copy()
    other = est.ElementStress(ids, stress.xyz, stress.volume, stress.rms, BAND)
    for drawn, same in ((other, stress), (est.compare(other, _scaled(stress, 0.5)),
                                          est.compare(stress, _scaled(stress, 0.5)))):
        got, want = (_still(project, each)['element_map'] for each in (drawn, same))
        for part in ('triangles', 'owner', 'values'):
            np.testing.assert_array_equal(got[part], want[part])


def test_what_cannot_be_drawn_is_refused(model):
    project, _geometry, stress = model
    for moved in (est.ElementStress(stress.element, stress.xyz + 0.05, stress.volume, stress.rms,
                                    BAND),
                  est.ElementStress(stress.element, stress.xyz, 1.1 * stress.volume, stress.rms,
                                    BAND)):
        with pytest.raises(StillError, match='on Bar, no element is where element '
                                             f'{stress.element[0]} of the stress is'):
            _still(project, moved)
    ratio = est.compare(stress, stress)
    with pytest.raises(StillError, match='set by its tolerance'):
        _still(project, ratio, color_max=3.0)
    for bad in (0.0, -1.0, np.nan):
        with pytest.raises(StillError, match='above 0'):
            _still(project, stress, color_max=bad)
    with pytest.raises(StillError, match="not 'furlongs'"):
        _still(project, stress, units='furlongs')
    with pytest.raises(StillError, match='Bar is not an element stress'):
        still_view(project, Still('Bar', stress='Bar'))
    with pytest.raises(StillError, match='Gone'):
        still_view(project, Still('Bar', stress='Gone'))
    for setting in ({'alone': True}, {'color_max': 5.0}, {'units': 'in-slinch-lbf-s'}):
        with pytest.raises(StillError, match='need a stress'):
            _still(project, **setting)


def _allowed():
    schema = json.loads((Path(__file__).resolve().parent.parent / 'schema'
                         / 'protocol.schema.json').read_text(encoding='utf-8'))
    return jsonschema.Draft202012Validator(
        {'$schema': schema['$schema'], '$defs': schema['$defs'], '$ref': '#/$defs/views'})


def test_the_scatter_is_a_figure_in_the_units_asked_for(model):
    """`save_figure` of a comparison: the scatter alone, in psi as every figure opens or in the
    system named, and refused with a setting that would do nothing."""
    from hertzforge.figure import FigureError, figure_block, figure_page
    from hertzforge.units import SYSTEMS

    _project, _geometry, stress = model
    compared = est.compare(stress, _scaled(stress, 0.5))
    block = figure_block(compared, name='Law A over Field', caption='Every element')
    [view] = block['views']
    assert (view['view'], view['title'], view['y']['unit']) == ('scatter', 'Law A over Field', 'psi')
    np.testing.assert_allclose(view['y_values'], compared.test / PSI, rtol=1e-6)
    assert 'Every element' == block['caption'] and figure_page(block, 600, 600, 'light')
    [plain] = figure_block(compared, unit_system=SYSTEMS['m-kg-N-s'])['views']
    np.testing.assert_array_equal(plain['x_values'], compared.field)
    for setting in ({'grid': True}, {'mode': 'mac'}, {'channel': '1X+'}, {'channels': ['1X+']},
                    {'component': 'phase'}, {'max_points': 100}):
        with pytest.raises(FigureError, match='does not change'):
            figure_block(compared, **setting)


def test_the_scatter_is_one_the_protocol_allows(model):
    _project, _geometry, stress = model
    check = _allowed()
    view = element_maps.stress_scatter(est.compare(stress, _scaled(stress, 0.5)))
    wire, _arrays = frames.to_wire({'views': [view]})
    check.validate(wire['views'])
    wire['views'][0]['lines'][0]['factors'] = [0]
    with pytest.raises(jsonschema.ValidationError):
        check.validate(wire['views'])


def test_the_still_command_takes_a_stress(model, tmp_path, capsys, monkeypatch):
    """Every option of the command reaches the still, and one that would do nothing beside
    `--stress`, or `--stress` beside a frame of an animation, is refused by its name."""
    import hertzforge.still
    from hertzforge.__main__ import main

    _project, geometry, stress = model
    project = hz.Project('cells')
    project.add('Bar', geometry)
    project.add('Drawn', stress)
    path, out = tmp_path / 'cells.hforge', tmp_path / 'a.png'
    project.save(path)
    asked = []
    monkeypatch.setattr(hertzforge.still, 'write_still',
                        lambda opened, still, _output: asked.append((opened, still)))
    base = ['still', str(path), '-o', str(out), '--geometry', 'Bar']
    assert main([*base, '--stress', 'Drawn', '--alone', '--color-max', '3', '--units',
                 'mm-kg-N-s', '--theme', 'light']) == 0
    [(opened, still)] = asked
    assert (still.stress, still.alone, still.color_max, still.units, still.theme) == (
        'Drawn', True, 3.0, 'mm-kg-N-s', 'light')
    assert still_view(opened, still)['element_map']['max'] == pytest.approx(3.0)
    assert main([*base, '--stress', 'Drawn']) == 0
    assert (asked[1][1].alone, asked[1][1].color_max) == (False, None)
    capsys.readouterr()
    for extra, said in ((['--stress', 'Drawn', '--at', '0.1'], '--at set up a frame'),
                        (['--stress', 'Drawn', '--color', 'tresca'], '--color set up a frame'),
                        (['--stress', 'Drawn', '--mode', '2'], 'leave them out to draw --stress'),
                        (['--color-max', '3'], '--color-max set up a frame'),
                        (['--units', 'mm-kg-N-s'], 'leave them out to draw DOF arrows'),
                        (['--alone'], '--alone draws the elements of --stress'),
                        (['--stress', 'Drawn', '--data', 'x'], '--stress is a picture of its own'),
                        (['--alone', '--shapes', 'x'], '--stress is a picture of its own')):
        assert main([*base, *extra]) == 1
        assert said in capsys.readouterr().out, extra
    assert len(asked) == 2


@pytest.mark.slow
@pytest.mark.skipif(chrome() is None, reason='needs Chrome')
@pytest.mark.parametrize('compared', [False, True])
def test_a_still_keeps_its_model_out_from_under_the_legend(model, tmp_path, compared):
    """A bar drawn from the bottom left corner to the top right runs under the legend, so it is
    drawn above it, in a picture of the size asked for; one from the top left to the bottom right
    is clear of the legend and keeps the whole height."""
    _project, geometry, stress = model
    project = hz.Project('cells')
    project.add('Bar', geometry)
    drawn = est.compare(_scaled(stress, 3.0), stress) if compared else stress
    name = project.add('Drawn', drawn)
    # the legend's height: a line of text for the title, and one for each score above it
    strip = 95 if compared else 64
    lowest = {}
    for way, up in (('under', (1.0, 0.0, 1.0)), ('clear', (-1.0, 0.0, 1.0))):
        image = _pixels(write_still(project, Still(
            'Bar', stress=name, eye=(0.0, -1.0, 0.0), up=up, width=640, height=360,
            theme='light'), tmp_path / f'{way}.png'))
        assert image.shape == (360, 640, 3)
        ground = image[0, 0]
        other = np.any(np.abs(image - ground) > 3, axis=2)
        # right of the legend only the model is drawn; left of it, both
        lowest[way] = int(np.flatnonzero(other[:, 260:].any(axis=1))[-1])
        assert other[:360 - strip].any(), 'the model is drawn above the legend'
        if way == 'under':
            assert not other[360 - strip:360 - strip + 5].any(), 'a clear line over the legend'
            assert not other[360 - strip:, 260:].any()
    assert lowest['under'] < 360 - strip < lowest['clear']


def test_the_view_is_one_the_protocol_allows(model):
    project, _geometry, stress = model
    check = _allowed()
    for drawn, top in ((stress, 2e6), (est.compare(stress, _scaled(stress, 0.5)), None)):
        view = _still(project, drawn, color_max=top, alone=True)
        wire, _arrays = frames.to_wire({'views': [view]})
        check.validate(wire['views'])
        wire['views'][0]['element_map']['max'] = 'high'
        with pytest.raises(jsonschema.ValidationError):
            check.validate(wire['views'])
