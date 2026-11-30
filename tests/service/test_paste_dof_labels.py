"""DOF labels copied from the channels picked under one object and pasted onto the channels
picked under others (`project.rename_dofs`, Paste Labels): the first label on the first
channel the tree lists, every object picked and what derives from it at once, so channels
can swap labels, and refused whole when any object cannot take them."""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.core.data import TimeHistory
from hertzforge.service import projects
from hertzforge.service.action_table import action_table
from hertzforge.service.ops_geometry import OPERATIONS, dof_labels
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views

OPS = {op.id: op for op in OPERATIONS}
RIGHT = ['101X+', '101Y+', '101Z+', '102X+']


def run(project, op_id, **given):
    op = OPS[op_id]
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()},
                        verbs={name: projects.verbs_of(project, name) for name in project})
    return op.run(project, values)


def _history(dofs, quantities=None):
    t = np.arange(400) / 100.0
    rows = np.random.default_rng(0).normal(size=(len(dofs), len(t)))
    return TimeHistory(t, rows, response_dof=list(dofs),
                       ordinate_dim=quantities or ['acceleration'] * len(dofs))


@pytest.fixture
def project():
    made = hertzforge.Project()
    made.add('Right', _history(RIGHT))
    # wired one channel off: each label is the next channel's
    made.add('Run 1', _history(['101Y+', '101Z+', '102X+', '101X+']))
    made.add('Run 2', _history(['101Y+', '101Z+', '102X+', '101X+']))
    return made


def test_labels_pasted_onto_a_whole_history_relabel_every_channel_at_once(project, validate):
    """Every label moves to a coordinate another channel held: one rename at a time is
    refused at the first, and the paste is made together."""
    table, reading = run(project, 'project.rename_dofs', source='Run 1',
                         dofs='\n'.join(RIGHT))
    wire_views([table, reading], validate)
    assert project['Run 1'].response_dof == RIGHT
    assert project['Run 2'].response_dof == ['101Y+', '101Z+', '102X+', '101X+']
    assert table['title'] == '4 DOF labels pasted onto Run 1'
    assert [row['value'] for row in reading['rows']] == ['Run 1']


def test_several_histories_take_the_labels_with_what_derives_from_them(project):
    psds = project.compute_psds('Run 2')
    run(project, 'project.rename_dofs', source='Run 1', more='Run 2', dofs=', '.join(RIGHT))
    for name in ('Run 1', 'Run 2'):
        assert project[name].response_dof == RIGHT, name
    assert list(project[psds].response_dof) == RIGHT


def test_the_channels_picked_take_the_labels_in_the_order_the_tree_lists_them(project):
    run(project, 'project.rename_dofs', source='Run 1', records='4, 1', dofs='201Z+ 202Z+')
    assert project['Run 1'].response_dof == ['201Z+', '101Z+', '102X+', '202Z+']


def test_a_force_and_an_accelerometer_at_one_dof_are_two_channels(project):
    project.add('Drive', _history(['1Z+', '1Z+', '2Z+'], ['force', 'acceleration',
                                                         'acceleration']))
    run(project, 'project.rename_dofs', source='Drive', records='2-3', dofs='2Z+\n1Z+')
    assert project['Drive'].response_dof == ['1Z+', '2Z+', '1Z+']
    assert project['Drive'].known_dim(0) == 'force'


def test_what_cannot_be_pasted_is_refused_and_nothing_changes(project):
    with pytest.raises(ProtocolError, match='3 DOF labels to paste and 4 channels picked under '
                                            'Run 1: pick as many channels as there are labels'):
        run(project, 'project.rename_dofs', source='Run 1', dofs='1X+ 2X+ 3X+')
    with pytest.raises(ProtocolError, match="label 2, 'Z9', is not a DOF"):
        run(project, 'project.rename_dofs', source='Run 1', records='1-2', dofs='1X+, Z9')
    with pytest.raises(ProtocolError, match='no DOF labels'):
        run(project, 'project.rename_dofs', source='Run 1', dofs='  ')
    # the second history cannot take the label, a channel not picked holds it, so the first
    # is left as it was too
    project['Run 2'].response_dof[3] = '9X+'
    with pytest.raises(ProtocolError, match='9X\\+ already has a acceleration record'):
        run(project, 'project.rename_dofs', source='Run 1', records='1', more='Run 2',
            more_records='1', dofs='9X+')
    assert project['Run 1'].response_dof == ['101Y+', '101Z+', '102X+', '101X+']


def test_two_channels_the_tree_tells_apart_only_by_order_are_refused(project):
    project.add('Twice', _history(['5X+', '5X+'], ['unknown', 'unknown']))
    with pytest.raises(ProtocolError, match='two unknown channels are at 5X\\+'):
        run(project, 'project.rename_dofs', source='Twice', dofs='5X+ 6X+')


def test_labels_are_read_from_a_column_or_a_row_as_a_spreadsheet_copies_them():
    assert dof_labels('101X+\r\n101Y+\n\n101Z+\n') == ['101X+', '101Y+', '101Z+']
    assert dof_labels('101X+\t101Y+;101Z+') == ['101X+', '101Y+', '101Z+']


def test_the_action_is_under_rename_dof_and_takes_several_histories(project):
    rows = {row['id']: row for row in
            action_table(project, ['Run 1', 'Run 2'], {'Run 2': [0, 1]})['columns'][0]['rows']}
    paste = rows['project.rename_dofs']
    assert paste['fill'] == {'source': 'Run 1', 'more': 'Run 2', 'records': '',
                             'more_records': '1-2'}
    one = {row['id']: row for row in
           action_table(project, ['Run 1'], {'Run 1': [2]})['columns'][0]['rows']}
    assert one['project.rename_dofs']['under'] == 'project.rename_dof'
    assert one['project.rename_dofs']['fill']['records'] == '3'
