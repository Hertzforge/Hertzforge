"""Merging several objects of one type into one.

The option appears only when the merge is legitimate — same type, and
none of the refusals below — which is `mergeable`'s answer; `merge`
builds the combination. The rules are Brandon's: geometries refuse
colliding node numbers, FRFs refuse duplicate response/reference pairs,
repeated time-history DOFs become averaging columns, channel tables
merge when their rows agree.
"""

from __future__ import annotations

import numpy as np
import pytest
from conftest import fixture_path

import hertzforge
from hertzforge.core.data import Frf, TimeHistory
from hertzforge.core.merge import merge, mergeable
from hertzforge.core.shapes import ShapeSet


def frf_by_reference(frfs):
    """The survey FRFs split into one set per reference — how a modal
    test often arrives."""
    rows = {}
    for i in range(frfs.num_records):
        rows.setdefault(frfs.reference_dof[i], []).append(i)
    return [Frf(frfs.abscissa, frfs.ordinate[picked],
                response_dof=[frfs.response_dof[i] for i in picked],
                reference_dof=[reference] * len(picked))
            for reference, picked in rows.items()]


def test_per_reference_frf_sets_merge_back_whole(survey):
    _shapes, frfs = survey
    parts = frf_by_reference(frfs)
    assert len(parts) == 4 and mergeable(parts) is None
    whole = merge(parts)
    assert whole.num_records == frfs.num_records
    assert set(zip(whole.response_dof, whole.reference_dof)) == \
        set(zip(frfs.response_dof, frfs.reference_dof))
    row = list(zip(whole.response_dof, whole.reference_dof)).index(
        (frfs.response_dof[7], frfs.reference_dof[7]))
    assert np.allclose(whole.ordinate[row], frfs.ordinate[7])


def test_duplicate_pairs_refuse(survey):
    _shapes, frfs = survey
    parts = frf_by_reference(frfs)
    assert 'appears more than once' in mergeable([parts[0], parts[0]])


def test_different_abscissas_refuse(survey):
    _shapes, frfs = survey
    parts = frf_by_reference(frfs)
    other = Frf(parts[1].abscissa * 2.0, parts[1].ordinate,
                response_dof=parts[1].response_dof,
                reference_dof=parts[1].reference_dof)
    assert 'abscissas differ' in mergeable([parts[0], other])


def test_disjoint_time_dofs_merge_without_blocks():
    a = TimeHistory(np.linspace(0, 1, 8), np.ones((1, 8)),
                    response_dof=['1X+'])
    b = TimeHistory(np.linspace(0, 1, 8), np.ones((1, 8)),
                    response_dof=['2X+'])
    assert merge([a, b]).block is None


def test_a_mixture_of_shared_and_unshared_channels_refuses():
    """The roving-survey case (Brandon, 2026-08-29): passes share their
    references and nothing else, and merging them builds an object
    whose force/response pairing survives only as row order — a record
    that could never have been measured."""
    t = np.linspace(0, 1, 8)
    passes = [TimeHistory(t, np.ones((2, 8)),
                          response_dof=[dof, '9001X+'],
                          ordinate_dim=['acceleration', 'force'])
              for dof in ('1Z+', '2Z+')]
    said = mergeable(passes)
    assert 'neither' in said and '9001X+' in said, said


def test_disjoint_channels_with_unequal_captures_refuse():
    """No shared channel, but one side holds twenty captures and the
    other five: merging claims they played at the same time, and the
    counts say they did not."""
    t = np.linspace(0, 1, 8)
    a = TimeHistory(t, np.ones((20, 8)), response_dof=['1X+'] * 20)
    b = TimeHistory(t, np.ones((5, 8)), response_dof=['2X+'] * 5)
    said = mergeable([a, b])
    assert 'same number of captures' in said and '20' in said, said


def test_repeat_runs_of_unequal_length_still_merge():
    """Twenty captures of a setup plus five more of the same setup is
    twenty-five averages per channel — uniform, honest, allowed."""
    t = np.linspace(0, 1, 8)
    a = TimeHistory(t, np.ones((4, 8)), response_dof=['1X+', '2X+'] * 2)
    b = TimeHistory(t, np.ones((2, 8)), response_dof=['1X+', '2X+'])
    assert mergeable([a, b]) is None
    assert merge([a, b]).num_records == 6


def test_mixed_types_refuse(survey):
    shapes, frfs = survey
    assert 'same type' in mergeable([shapes, frfs])


def _pass_table(nodes, first_channel=1):
    """A pass's table: response rows for `nodes`, then the shared
    reference rows every pass carries verbatim."""
    rows = [{'channel': first_channel + k, 'node': node,
             'direction': 'Z+', 'role': 'response', 'unit': 'm/s**2',
             'sensitivity': '10.0'} for k, node in enumerate(nodes)]
    rows += [{'channel': first_channel + len(nodes) + k, 'node': node,
              'direction': 'Z+', 'role': 'reference', 'unit': 'N',
              'sensitivity': '2.0'} for k, node in enumerate((901, 902))]
    from hertzforge.core.channel_table import ChannelTable

    return ChannelTable({key: [row[key] for row in rows]
                         for key in rows[0]})


def test_pass_tables_merge_collapsing_the_shared_references():
    """One table per roving pass: disjoint responses, identical
    reference rows. The merge keeps every response once, the
    references once, and renumbers — channel numbers are the wiring
    of one acquisition, not the identity of a point."""
    a, b = _pass_table([101, 102]), _pass_table([103, 104])
    assert mergeable([a, b]) is None
    merged = merge([a, b])
    frame = merged.frame
    assert len(frame) == 6, 'four responses and the two shared references'
    assert list(frame['channel']) == [1, 2, 3, 4, 5, 6], 'renumbered'
    responses = frame[frame['role'] == 'response']['node']
    assert sorted(int(n) for n in responses) == [101, 102, 103, 104]
    references = frame[frame['role'] == 'reference']['node']
    assert [int(n) for n in references] == [901, 902]


def test_identical_tables_merge_to_one_of_themselves():
    a, b = _pass_table([101, 102]), _pass_table([101, 102])
    merged = merge([a, b])
    assert len(merged.frame) == len(a.frame)


def test_tables_that_disagree_about_a_point_refuse():
    """The same point in the same role with two descriptions is a
    disagreement to resolve, not a table to build."""
    a, b = _pass_table([101, 102]), _pass_table([101, 102])
    b.frame.loc[0, 'sensitivity'] = '99.0'
    reason = mergeable([a, b])
    assert reason is not None and '101Z+' in reason


def test_geometries_with_colliding_nodes_refuse(survey):
    geometry = hertzforge.import_file(fixture_path('plate',
                                             'geometry.npz'))
    assert 'node numbers collide' in mergeable([geometry, geometry])


def test_disjoint_geometries_merge_whole():
    from hertzforge.core.geometry import Geometry

    left = Geometry(node_id=[1, 2], node_xyz=[[0, 0, 0], [1, 0, 0]])
    left.add_beams([1, 2])
    right = Geometry(node_id=[11, 12], node_xyz=[[0, 1, 0], [1, 1, 0]])
    right.add_beams([11, 12])
    both = merge([left, right])
    assert sorted(both.node_id.tolist()) == [1, 2, 11, 12]
    assert len(both.elem_conn) == 2
    both.validate()


def test_mixed_unit_states_refuse():
    from hertzforge.core.geometry import Geometry

    defined = Geometry(node_id=[1], node_xyz=[[0, 0, 0]])
    defined.define_units('m')
    raw = Geometry(node_id=[2], node_xyz=[[1, 0, 0]])
    assert 'units defined' in mergeable([defined, raw])


def test_shape_sets_merge_sorted_by_frequency(survey):
    truth, _frfs = survey
    low = ShapeSet(truth.frequency[:5], truth.damping[:5], truth.coordinate,
                   truth.shape_matrix[:5])
    high = ShapeSet(truth.frequency[5:9], truth.damping[5:9],
                    truth.coordinate, truth.shape_matrix[5:9])
    both = merge([high, low])       # deliberately out of order
    assert both.num_shapes == 9
    assert (np.diff(both.frequency) >= 0).all()
    lookup = truth.coordinate.index('101X+')
    row = int(np.argmin(np.abs(both.frequency - truth.frequency[6])))
    assert both.shape_matrix[row, both.coordinate.index('101X+')] == \
        pytest.approx(float(truth.shape_matrix[6, lookup]))


def test_shape_sets_over_different_dofs_refuse(survey):
    truth, _frfs = survey
    partial = ShapeSet(truth.frequency[:3], truth.damping[:3],
                       truth.coordinate[:10], truth.shape_matrix[:3, :10])
    assert 'different DOFs' in mergeable([truth, partial])


def test_shape_sets_of_as_many_dofs_merge_on_the_same_dofs_in_any_order(survey):
    # the counts are compared first and the lists in order next, so the two cases a count
    # cannot tell are pinned: the same DOFs in another order, and as many other DOFs
    truth, _frfs = survey
    turned = list(reversed(range(len(truth.coordinate))))
    reordered = ShapeSet(truth.frequency[:3], truth.damping[:3],
                         [truth.coordinate[i] for i in turned], truth.shape_matrix[:3, turned])
    assert mergeable([truth, reordered]) is None
    one_other = [*truth.coordinate[:-1], '999999X+']
    other = ShapeSet(truth.frequency[:3], truth.damping[:3], one_other,
                     truth.shape_matrix[:3])
    assert 'different DOFs' in mergeable([truth, other])
