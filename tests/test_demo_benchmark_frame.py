"""The simulated benchmark rig (`hertzforge.demo.benchmark_frame`).

What is pinned: built with Hertzforge's own elements from the Open Benchmark
Set's definition of `frame-12x6-realistic_s00`, the structure solves to the
set's 125 modes to 4000 Hz, the elastic ones to 1e-6 of their frequency and
the six rigid-body modes on the suspension to 1e-3 (they agreed to 2.6e-7
and 1.2e-4 when this was written); the lumped masses keep their rotary
inertia; the channel table is the problem's test (drives, control channels,
held-out gauges, component tips, a control loop); and a saved project
carries the set's damping and solves again to the same modes. The
reference is the set's matrix with each term conjugated to Hertzforge's
convention, which the MIMO Random import turns back into the set's exactly
(checked on the set's own file where OBS_SET names it).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge import fem
from hertzforge.demo import benchmark_frame


@pytest.fixture(scope='module')
def solved():
    model = fem.Model.from_geometry(benchmark_frame.build())
    return model, model.eigensolution(maximum_frequency=benchmark_frame.SOLVE_TO)


@pytest.fixture(scope='module')
def built():
    return benchmark_frame.project(solved=True)


def test_the_frame_solves_to_the_sets_modes(solved):
    _model, shapes = solved
    published = np.asarray(benchmark_frame.definition()['modes']['f_hz'])
    assert len(shapes.frequency) == len(published) == 125
    rigid, elastic = slice(0, 6), slice(6, None)
    assert shapes.frequency[elastic] == pytest.approx(published[elastic], rel=1e-6)
    assert shapes.frequency[rigid] == pytest.approx(published[rigid], rel=1e-3)
    assert 1.5 < shapes.frequency[0] and shapes.frequency[5] < 5.5


def test_the_lumped_masses_keep_their_rotary_inertia(solved, monkeypatch):
    # every cloud collapsed onto its node carries the same mass and no
    # inertia, and the modes then leave the set's
    model, shapes = solved
    monkeypatch.setattr(benchmark_frame, '_cloud', lambda mass, inertia: [(0.0, 0.0, 0.0)] * 8)
    point = fem.Model.from_geometry(benchmark_frame.build())
    assert point.total_mass == pytest.approx(model.total_mass)
    moved = point.eigensolution(maximum_frequency=500.0).frequency
    n = len(moved)
    assert np.max(np.abs(moved[6:n] / shapes.frequency[6:n] - 1)) > 1e-3


def test_the_cloud_has_the_mass_and_the_inertia_it_stands_for():
    mass, inertia = 0.15, (2e-5, 7e-5, 8e-5)
    offsets = np.array(benchmark_frame._cloud(mass, inertia))
    x, y, z = (offsets ** 2).T * mass / 8
    assert [sum(y + z), sum(x + z), sum(x + y)] == pytest.approx(inertia, rel=1e-12)


def test_the_channel_table_is_the_problems_test(built):
    table = built['Benchmark Frame Channels']
    frame = table.frame
    assert list(frame['channel']) == list(range(1, 43))
    drives = frame[frame['drive'] == 'True']
    assert list(drives['channel']) == list(range(1, 7)) and set(drives['role']) == {'reference'}
    controls = frame[frame['control'] == 'True']
    assert list(controls['channel']) == list(range(7, 19)) and set(controls['control_group']) == {'1'}
    rest = frame[(frame['control'] == 'False') & (frame['drive'] == 'False')]
    assert len(rest) == 24 and set(rest['role']) == {'response'}
    assert sum(c.startswith('held-out gauge') for c in rest['comment']) == 12
    assert sum(c.startswith('component tip') for c in rest['comment']) == 12
    assert sum("stiffening member's block" in c for c in rest['comment']) == 3
    assert table.rule_errors() == []
    loop = table.environments['MIMO Random']
    assert loop.controls == list(range(7, 19)) and loop.drives == list(range(1, 7))
    # each channel's node and direction is the set's
    data = benchmark_frame.definition()
    named = [*data['drives'], *data['outputs']]
    assert [int(n) for n in frame['node']] == [benchmark_frame.TEST_IDS + o['node'] for o in named]
    assert list(frame['direction']) == [o['direction'].upper() + '+' for o in named]


def test_the_test_geometry_is_at_the_sets_nodes(built):
    geometry = built['Benchmark Frame Test Geometry']
    nodes = benchmark_frame.definition()['nodes']
    for node, xyz in zip(geometry.node_id.tolist(), geometry.node_xyz, strict=True):
        assert xyz == pytest.approx(nodes[node - benchmark_frame.TEST_IDS], abs=1e-12)


def test_the_saved_project_carries_the_sets_damping_and_solves_again(built, tmp_path):
    built.save(tmp_path / 'benchmark-frame.hforge')
    project = hertzforge.load(tmp_path / 'benchmark-frame.hforge')
    modes = project['Benchmark Frame Modes']
    assert modes.damping == pytest.approx(benchmark_frame.definition()['modes']['zeta'])
    assert np.shape(project['Benchmark Frame Modes @ Test DOFs'].shape_matrix) == (125, 42)
    again = hertzforge.Project('again')
    again.add('Frame', project['Benchmark Frame'])
    name = again.solve_modes('Frame', maximum_frequency=benchmark_frame.SOLVE_TO)
    assert again[name].frequency[6:] == pytest.approx(modes.frequency[6:], rel=1e-9)
    assert project['Benchmark Frame Channels'].environments['MIMO Random'].drives == list(range(1, 7))


def _fake_problem(folder: Path, target: np.ndarray, monkeypatch) -> None:
    """A problem folder holding `target` as the set's reference file, with
    the definition's hash and shape made to match it."""
    data = target.astype('<c16').tobytes()
    (folder / 'target_line.c16').write_bytes(data)
    meta = dict(benchmark_frame.definition()['reference'], shape=list(target.shape),
                sha256=hashlib.sha256(data).hexdigest())
    patched = dict(benchmark_frame.definition(), reference=meta)
    monkeypatch.setattr(benchmark_frame, 'definition', lambda: patched)


def test_the_reference_is_the_sets_matrix_in_hertzforges_convention(built, tmp_path, monkeypatch):
    rng = np.random.default_rng(7)
    y = rng.standard_normal((5, 12, 3)) + 1j * rng.standard_normal((5, 12, 3))
    target = y @ np.conj(y).transpose(0, 2, 1)          # the set's E[Y_i conj(Y_j)]
    _fake_problem(tmp_path, target, monkeypatch)
    table = built['Benchmark Frame Channels']
    spec = benchmark_frame.reference(tmp_path, table)
    controls = table.dof_strings()[6:18]
    k = spec.response_dof.index(controls[0]) + 4        # response c01 against reference c05
    assert spec.reference_dof[k] == controls[4]
    assert spec.ordinate[k] == pytest.approx(np.conj(target[:, 0, 4]) / benchmark_frame.G0 ** 2)
    assert spec.abscissa[0] == 20.0 and spec.limits == {}


def test_a_reference_file_that_is_not_the_sets_is_refused(built, tmp_path):
    (tmp_path / 'target_line.c16').write_bytes(np.zeros((3, 12, 12), '<c16').tobytes())
    with pytest.raises(ValueError, match='SHA-256'):
        benchmark_frame.reference(tmp_path, built['Benchmark Frame Channels'])


@pytest.mark.skipif(not os.environ.get('OBS_SET'), reason='needs the Open Benchmark Set (OBS_SET)')
def test_the_controller_receives_the_sets_reference(built, tmp_path):
    from hertzforge.io import native, reference_convert
    problem = Path(os.environ['OBS_SET']) / 'problems' / benchmark_frame.definition()['problem']
    spec = benchmark_frame.reference(problem, built['Benchmark Frame Channels'])
    native.save(spec, tmp_path / 'reference.hforge')
    reference_convert.from_hforge(tmp_path / 'reference.hforge', tmp_path / 'reference',
                                  df_hz=0.5, lines=8193)
    received = reference_convert.read(tmp_path / 'reference')
    meta = benchmark_frame.definition()['reference']
    target = np.fromfile(problem / meta['file'], '<c16').reshape(meta['shape'])
    lo = int(meta['first_hz'] / meta['df_hz'])
    assert received.band == (lo, lo + meta['shape'][0])
    assert received.sdm[lo:lo + meta['shape'][0]] == pytest.approx(
        target / benchmark_frame.G0 ** 2, rel=1e-12, abs=0)
