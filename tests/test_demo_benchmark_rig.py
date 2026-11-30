"""The printed benchmark rig (`hertzforge.demo.benchmark_rig`).

What is pinned: the model weighs and rings as the rig's design model did
(2026-11-22, built on `fem.Model` directly: 2.388 kg and first flexible modes
at 27.86 and 45.48 Hz with the industrial gauges, 1.329 kg and 38.00 and
59.05 Hz with the boards), which this geometry-built model matched to 1e-10
of a percent when it was written; the gauges keep their rotary inertia; the
channel table is set up as a test (drives, control channels, limit
responses, a control loop); and a saved project solves to the same modes.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge import fem
from hertzforge.demo import benchmark_rig


def _flexible(model, top=200.0):
    return [f for f in model.eigensolution(maximum_frequency=top).frequency if f > 1.0]


@pytest.fixture(scope='module')
def industrial():
    return fem.Model.from_geometry(benchmark_rig.build('industrial', 'whole lap'))


@pytest.fixture(scope='module')
def built():
    return benchmark_rig.project(solved=True)


def test_the_rig_weighs_and_rings_as_its_design_model(industrial):
    assert industrial.total_mass == pytest.approx(2.3877, abs=5e-4)
    assert _flexible(industrial)[:2] == pytest.approx([27.86, 45.48], abs=0.01)
    boards = fem.Model.from_geometry(benchmark_rig.build('board', 'whole lap'))
    assert boards.total_mass == pytest.approx(1.3293, abs=5e-4)
    assert _flexible(boards)[:2] == pytest.approx([38.00, 59.05], abs=0.01)


def test_a_joint_held_near_the_bolt_is_softer_than_one_held_over_the_lap(industrial):
    loose = fem.Model.from_geometry(benchmark_rig.build('industrial', 'near the bolt'))
    assert loose.total_mass == pytest.approx(industrial.total_mass)
    assert _flexible(loose)[:2] == pytest.approx([21.21, 34.08], abs=0.01)


def test_a_cloud_has_the_mass_and_the_inertia_it_stands_for():
    mass, inertia = 0.145, (1.7e-5, 2.4e-5, 2.3e-5)
    offsets = np.array(benchmark_rig._cloud(mass, inertia))
    assert len(offsets) == 8 and offsets.mean(axis=0) == pytest.approx([0, 0, 0], abs=1e-15)
    x, y, z = (offsets ** 2).T * mass / 8
    assert [sum(y + z), sum(x + z), sum(x + y)] == pytest.approx(inertia, rel=1e-12)


def test_the_gauges_inertia_is_in_the_model(industrial, monkeypatch):
    # the same masses with every cloud collapsed onto its centre, so they
    # carry no inertia: the modes from about 100 Hz move by several percent,
    # which is why the clouds are there
    monkeypatch.setattr(benchmark_rig, '_cloud', lambda mass, inertia: [(0.0, 0.0, 0.0)] * 8)
    point = fem.Model.from_geometry(benchmark_rig.build('industrial', 'whole lap'))
    assert point.total_mass == pytest.approx(industrial.total_mass)
    with_inertia, without = _flexible(industrial, 160.0), _flexible(point, 160.0)
    assert max(abs(b / a - 1) for a, b in zip(with_inertia, without)) > 0.05


def test_the_channel_table_is_set_up_as_a_four_exciter_test(built):
    table = built['Benchmark Rig Channels']
    frame = table.frame
    assert list(frame['channel']) == list(range(1, 11))
    drives = frame[frame['drive'] == 'True']
    assert list(drives['role']) == ['reference'] * 4 and set(drives['unit']) == {'N'}
    controls = frame[frame['control'] == 'True']
    assert list(controls['channel']) == [5, 6, 7, 8]
    assert set(controls['control_group']) == {'1'} and set(controls['abort_accel_g']) == {'40'}
    limits = frame[frame['limit'] == 'True']
    assert list(limits['channel']) == [9, 10] and set(limits['role']) == {'response'}
    assert set(frame['direction']) == {'Z+'}
    assert table.rule_errors() == []
    loop = table.environments['MIMO Random']
    assert loop.controls == [5, 6, 7, 8] and loop.drives == [1, 2, 3, 4]
    assert loop.kind == 'random'


def test_the_channels_sit_at_the_pads_and_the_seats(built):
    model, geometry = built['Benchmark Rig'], built['Benchmark Rig Test Geometry']
    xyz = dict(zip(geometry.node_id.tolist(), geometry.node_xyz / benchmark_rig.MM))
    for node, point in zip(range(benchmark_rig.DRIVE_IDS, benchmark_rig.DRIVE_IDS + 4),
                           benchmark_rig.drives().values(), strict=True):
        assert xyz[node] == pytest.approx(point, abs=1e-9)
    for node, point in zip(range(benchmark_rig.GAUGE_IDS, benchmark_rig.GAUGE_IDS + 6),
                           benchmark_rig.gauges().values(), strict=True):
        assert xyz[node] == pytest.approx(point, abs=1e-9)
    # every channel is on a node of the model
    for point in [*benchmark_rig.drives().values(), *benchmark_rig.gauges().values()]:
        benchmark_rig.node_at(model, point)


def test_the_saved_project_solves_to_the_same_modes(built, tmp_path):
    built.save(tmp_path / 'benchmark-rig.hforge')
    project = hertzforge.load(tmp_path / 'benchmark-rig.hforge')
    shown = project['Benchmark Rig Modes @ Test DOFs']
    assert np.shape(shown.shape_matrix)[1] == 10
    again = hertzforge.Project('again')
    again.add('Rig', project['Benchmark Rig'])
    name = again.solve_modes('Rig', maximum_frequency=200.0, damping=benchmark_rig.DAMPING)
    stored = [f for f in project['Benchmark Rig Modes'].frequency if 1.0 < f < 200.0]
    assert [f for f in again[name].frequency if f > 1.0] == pytest.approx(stored, rel=1e-9)
    assert project['Benchmark Rig Channels'].environments['MIMO Random'].drives == [1, 2, 3, 4]


def test_a_choice_it_does_not_have_is_refused():
    with pytest.raises(ValueError, match='gauges'):
        benchmark_rig.build('triaxial')
    with pytest.raises(ValueError, match='joint'):
        benchmark_rig.build(joint='glued')
