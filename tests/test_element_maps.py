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
from test_element_shapes import _cells

import hertzforge as hz
from hertzforge.core import element_shapes as es
from hertzforge.core import element_stress as est
from hertzforge.core.fem import Model
from hertzforge.service import element_maps, frames
from hertzforge.still import Still, StillError, still_view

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
    pa = still_view(project, Still('Bar', stress=stress))['element_map']
    psi = still_view(project, Still('Bar', stress=stress, units='in-slinch-lbf-s'))['element_map']
    assert psi['unit'] == 'psi'
    si = pa['max'] * {'Pa': 1.0, 'MPa': 1e6}[pa['unit']]
    assert si == pytest.approx(stress.rms.max())
    np.testing.assert_allclose(psi['values'], stress.rms / PSI, rtol=1e-5)
    assert psi['max'] == pytest.approx(stress.rms.max() / PSI) and 'stated' not in psi
    assert psi['label'] == 'RMS von Mises stress, 20 to 2000 Hz'
    stated = still_view(project, Still('Bar', stress=stress, units='in-slinch-lbf-s', color_max=500.0))
    assert stated['element_map']['max'] == pytest.approx(500.0)
    assert stated['element_map']['stated'] is True
    ratio = est.compare(_scaled(stress, 2.0), stress)
    held = still_view(project, Still('Bar', stress=ratio, units='in-slinch-lbf-s'))['element_map']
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


def test_what_cannot_be_drawn_is_refused(model):
    project, _geometry, stress = model
    elsewhere = est.ElementStress(stress.element + 100_000, stress.xyz, stress.volume, stress.rms,
                                  BAND)
    with pytest.raises(StillError, match=f'Bar has no element {elsewhere.element[0]}'):
        still_view(project, Still('Bar', stress=elsewhere))
    ratio = est.compare(stress, stress)
    with pytest.raises(StillError, match='set by its tolerance'):
        still_view(project, Still('Bar', stress=ratio, color_max=3.0))
    for bad in (0.0, -1.0, np.nan):
        with pytest.raises(StillError, match='above 0'):
            still_view(project, Still('Bar', stress=stress, color_max=bad))
    with pytest.raises(StillError, match="not 'furlongs'"):
        still_view(project, Still('Bar', stress=stress, units='furlongs'))
    for setting in ({'alone': True}, {'color_max': 5.0}, {'units': 'in-slinch-lbf-s'}):
        with pytest.raises(StillError, match='need a stress'):
            still_view(project, Still('Bar', **setting))


def test_the_view_is_one_the_protocol_allows(model):
    project, _geometry, stress = model
    schema = json.loads((Path(__file__).resolve().parent.parent / 'schema'
                         / 'protocol.schema.json').read_text(encoding='utf-8'))
    check = jsonschema.Draft202012Validator(
        {'$schema': schema['$schema'], '$defs': schema['$defs'], '$ref': '#/$defs/views'})
    for drawn, top in ((stress, 2e6), (est.compare(stress, _scaled(stress, 0.5)), None)):
        view = still_view(project, Still('Bar', stress=drawn, color_max=top, alone=True))
        wire, _arrays = frames.to_wire({'views': [view]})
        check.validate(wire['views'])
        wire['views'][0]['element_map']['max'] = 'high'
        with pytest.raises(jsonschema.ValidationError):
            check.validate(wire['views'])
