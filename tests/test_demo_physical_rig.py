"""The low-cost physical benchmark rig (`hertzforge.demo.physical_rig`).

What is pinned: every build the design file's `check` holds (industrial
gauges and boards, joints over the whole lap and near the bolt) weighs and
rings as the design's own research model does on the same parameters, which
is exported into that block with the design; they agreed to 3e-12 of their
frequency when this was written. The block's modes have been solved again
since with this example, for a change to the quad plate both models are made
of, so until the design is next exported they hold the example to itself.
Nothing here names a frequency, so a new revision of the design passes or
fails on whether the two models still agree. Beyond that: the gauges keep their rotary inertia; the channel table
is the design's test (drives, control channels, limit responses, a control
loop); a changed design passed in changes the model; and a saved project
solves to the same modes.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge import fem
from hertzforge.demo import physical_rig

DESIGN = physical_rig.design()
N_ARMS = len(DESIGN['arms']['arms'])
N_GAUGES = N_ARMS + len(DESIGN['seats']['hub_gauges'])


def _flexible(model, top):
    return [f for f in model.eigensolution(maximum_frequency=top).frequency if f > 1.0]


@pytest.fixture(scope='module')
def industrial():
    return fem.Model.from_geometry(physical_rig.build('industrial', 'whole lap'))


@pytest.fixture(scope='module')
def built():
    return physical_rig.project(solved=True)


@pytest.mark.parametrize('case', DESIGN['check']['builds'],
                         ids=lambda c: f"{c['gauges']}, {c['joint']}")
def test_each_build_weighs_and_rings_as_the_designs_research_model(case):
    model = fem.Model.from_geometry(physical_rig.build(case['gauges'], case['joint']))
    assert model.total_mass == pytest.approx(case['mass_kg'], rel=1e-9)
    modes = _flexible(model, DESIGN['check']['to_hz'])
    assert len(modes) == len(case['modes_hz'])
    assert modes == pytest.approx(case['modes_hz'], rel=1e-8)


def test_the_check_covers_both_gauges_and_both_joints():
    covered = {(c['gauges'], c['joint']) for c in DESIGN['check']['builds']}
    assert covered == {(g, j) for g in ('industrial', 'board') for j in physical_rig.JOINTS}


def test_a_cloud_has_the_mass_and_the_inertia_it_stands_for():
    mass, inertia = 0.145, (1.7e-5, 2.4e-5, 2.3e-5)
    offsets = np.array(physical_rig._cloud(mass, inertia))
    assert len(offsets) == 8 and offsets.mean(axis=0) == pytest.approx([0, 0, 0], abs=1e-15)
    x, y, z = (offsets ** 2).T * mass / 8
    assert [sum(y + z), sum(x + z), sum(x + y)] == pytest.approx(inertia, rel=1e-12)


def test_the_gauges_inertia_is_in_the_model(industrial, monkeypatch):
    # the same masses with every cloud collapsed onto its centre, so they
    # carry no inertia: the modes from about 100 Hz move by several percent,
    # which is why the clouds are there
    monkeypatch.setattr(physical_rig, '_cloud', lambda mass, inertia: [(0.0, 0.0, 0.0)] * 8)
    point = fem.Model.from_geometry(physical_rig.build('industrial', 'whole lap'))
    assert point.total_mass == pytest.approx(industrial.total_mass)
    with_inertia, without = _flexible(industrial, 160.0), _flexible(point, 160.0)
    assert max(abs(b / a - 1) for a, b in zip(with_inertia, without)) > 0.05


def test_a_changed_design_changes_the_model(industrial):
    heavier = physical_rig.design()
    heavier['exciter']['magnet_kg'] += 0.020
    model = fem.Model.from_geometry(physical_rig.build(design=heavier))
    assert model.total_mass == pytest.approx(industrial.total_mass + N_ARMS * 0.020)
    assert _flexible(model, 60.0)[0] < _flexible(industrial, 60.0)[0]
    # and the file's own design is left as it was
    assert physical_rig.design() == DESIGN


def test_the_channel_table_is_the_designs_test(built):
    test, gauge = DESIGN['test'], DESIGN['gauges']['industrial']
    table = built['Physical Rig Channels']
    frame = table.frame
    assert list(frame['channel']) == list(range(1, N_ARMS + N_GAUGES + 1))
    drives = frame[frame['drive'] == 'True']
    assert list(drives['channel']) == list(range(1, N_ARMS + 1))
    assert set(drives['role']) == {'reference'} and set(drives['unit']) == {'N'}
    controls = frame[frame['control'] == 'True']
    expected = [N_ARMS + 1 + k for k in test['controls']]
    assert list(controls['channel']) == expected and set(controls['control_group']) == {'1'}
    abort = test['abort_fraction_of_range'] * gauge['range_g']
    assert {float(a) for a in controls['abort_accel_g']} == {abort}
    limits = frame[frame['limit'] == 'True']
    assert list(limits['channel']) == [N_ARMS + 1 + k for k in test['limits']]
    assert set(limits['role']) == {'response'}
    gauges = frame[frame['drive'] == 'False']
    assert {float(s) for s in gauges['sensitivity']} == {gauge['sensitivity_mv_per_g']}
    assert set(gauges['iepe']) == {str(gauge['iepe'])}
    assert set(frame['direction']) == {'Z+'}
    assert table.rule_errors() == []
    loop = table.environments['MIMO Random']
    assert loop.controls == expected and loop.drives == list(range(1, N_ARMS + 1))
    assert loop.kind == 'random'


def test_the_board_build_carries_the_boards_settings():
    model = physical_rig.build('board')
    _geometry, table = physical_rig.channels(model, 'board')
    gauges = table.frame[table.frame['drive'] == 'False']
    board = DESIGN['gauges']['board']
    assert {float(s) for s in gauges['sensitivity']} == {board['sensitivity_mv_per_g']}
    assert set(gauges['iepe']) == {str(board['iepe'])}
    assert table.rule_errors() == []


def test_the_channels_sit_at_the_pads_and_the_seats(built):
    model, geometry = built['Physical Rig'], built['Physical Rig Test Geometry']
    xyz = dict(zip(geometry.node_id.tolist(), geometry.node_xyz / physical_rig.MM))
    drives, gauges = physical_rig.drives(), physical_rig.gauges()
    assert len(drives) == N_ARMS and len(gauges) == N_GAUGES
    for node, point in zip(range(physical_rig.DRIVE_IDS, physical_rig.DRIVE_IDS + N_ARMS),
                           drives.values(), strict=True):
        assert xyz[node] == pytest.approx(point, abs=1e-9)
    for node, point in zip(range(physical_rig.GAUGE_IDS, physical_rig.GAUGE_IDS + N_GAUGES),
                           gauges.values(), strict=True):
        assert xyz[node] == pytest.approx(point, abs=1e-9)
    # every channel is on a node of the model
    for point in [*drives.values(), *gauges.values()]:
        physical_rig.node_at(model, point)


def test_the_saved_project_solves_to_the_same_modes(built, tmp_path):
    built.save(tmp_path / 'physical-benchmark-rig.hforge')
    project = hertzforge.load(tmp_path / 'physical-benchmark-rig.hforge')
    shown = project['Physical Rig Modes @ Test DOFs']
    assert np.shape(shown.shape_matrix)[1] == N_ARMS + N_GAUGES
    again = hertzforge.Project('again')
    again.add('Rig', project['Physical Rig'])
    name = again.solve_modes('Rig', maximum_frequency=200.0, damping=DESIGN['test']['damping'])
    stored = [f for f in project['Physical Rig Modes'].frequency if 1.0 < f < 200.0]
    assert [f for f in again[name].frequency if f > 1.0] == pytest.approx(stored, rel=1e-9)
    loop = project['Physical Rig Channels'].environments['MIMO Random']
    assert loop.drives == list(range(1, N_ARMS + 1))


def test_a_choice_it_does_not_have_is_refused():
    with pytest.raises(ValueError, match='gauges'):
        physical_rig.build('triaxial')
    with pytest.raises(ValueError, match='joint'):
        physical_rig.build(joint='glued')
    turned = physical_rig.design()
    turned['arms']['arms'][0]['angle_deg'] = 45
    with pytest.raises(ValueError, match='multiples of 90'):
        physical_rig.build(design=turned)
    beyond = physical_rig.design()
    beyond['test']['limits'] = [N_GAUGES]
    with pytest.raises(ValueError, match='names gauge'):
        physical_rig.channels(physical_rig.build(), design=beyond)
