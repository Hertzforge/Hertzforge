"""The component and the region as they are declared, and what a step reads through a region."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge.core.environment import content_hash
from hertzforge.service import show, typed_units
from hertzforge.service.protocol import ProtocolError

from .specify_states import ask, done, state
from .test_specify_mimo import (  # noqa: F401 (three are fixtures)
    FIT,
    MAP,
    MAPPED,
    TABLE,
    TWELVE,
    bar,
    field,
    last,
    made_by,
    rigid,
    table,
)


def cut(p, name, channels):
    """The object with the records between these channels alone, by its own arithmetic."""
    data = p[name]
    keep = [k for k, pair in enumerate(zip(data.response_dof, data.reference_dof, strict=True))
            if set(pair) <= set(channels)]
    return np.asarray(data.ordinate)[keep]


def test_points_are_typed_as_nodes_or_as_places_with_their_unit():
    project, _names = state('table')
    (box,) = done(project, 'declare_component', name='Box', geometry='Fixture',
                  interface_points='Bolt 1: 2\nBolt 2: 100, 0, 0 mm\n0, 200, 0 mm')
    held = project[box]
    assert [each['label'] for each in held.interface] == ['Bolt 1', 'Bolt 2', 'Point 3']
    assert held.interface[0]['node'] == 2 and held.interface[1]['xyz'] == pytest.approx([0.1, 0, 0])
    assert held.reference is None and held.mass_kg is None
    said = ask(project, 'declare_component', name='Box', geometry='Fixture', interface_points='77')
    assert said.kind == 'refused' and 'no node 77' in said.said


def test_a_place_beside_a_geometry_with_no_unit_is_refused_and_its_nodes_are_taken():
    project, _names = state('table')
    project['Fixture'].length_unit = None
    given = {'name': 'Box', 'geometry': 'Fixture'}
    said = ask(project, 'declare_component', interface_points='1\n0, 0, 0', **given)
    assert said.kind == 'refused' and 'no declared length unit' in said.said
    said = ask(project, 'declare_component', interface_points='1\n2', **given)
    assert said.kind == 'ok' and 'units are not defined' in said.said


def test_a_bare_place_is_in_the_unit_the_project_displays():
    text, said = typed_units._points('Foot: 10, 0, 0', 'in-slinch-lbf-s', 'Interface points')
    assert text.startswith('Foot: 0.254, ') and '10 in' in said[0]


def test_what_stood_is_stated_of_a_source_of_the_event_and_the_rest_shown_as_not_stated():
    project, _names = state('component')
    asked = {'component': 'Box', 'environment': 'Life', 'event': 'Cruise'}
    said = ask(project, 'state_stood', source='Flight 1', stood='nothing', **asked)
    assert said.kind == 'ok' and 'not stated' in said.said
    (one,) = project['Box'].stood
    source = next(each for each in project['Life'].event('Cruise')['sources']
                  if each['object'] == 'Flight 1')
    assert one['sha256'] == source['sha256'] and one['chosen']['by'] == 'person'
    done(project, 'state_stood', source='Flight 1', stood='component', **asked)
    assert [each['stood'] for each in project['Box'].stood] == ['component']
    # there is no default to take
    assert ask(project, 'state_stood', source='Flight 1', **asked).kind == 'refused'


def test_a_table_reference_reads_the_channels_of_its_region_and_no_other(table):  # noqa: F811
    # a matrix no rigid motion fits, so that which channels are read is seen in the answer
    nine = TWELVE[:9]
    table.add('Bent', rigid(bent='4Z+')[0])
    fit = {**FIT, 'source': 'Bent', 'rigid_share': 0.5}
    table.new_region('Plate', [*nine, '9X+'])
    whole, _ = made_by(table, TABLE, states='6dof', **fit)
    step = last(table)
    assert 'region' not in step['params'] and 'region' not in step['chosen']
    assert [each['name'] for each in step['reads']] == ['Bent', 'Fixture']
    narrow, views = made_by(table, TABLE, states='6dof', region='Plate', **fit)
    # another region is another reference, beside the first
    assert whole in table and narrow != whole
    step = last(table)
    read = {each['name']: each['sha256'] for each in step['reads']}
    assert read['Plate'] == content_hash(table['Plate'])
    assert step['quality'][0]['channels'] == nine
    assert '9X+' in str(views)

    # the same numbers as from a matrix that holds those channels alone
    alone = table['Bent'].__class__(
        table['Bent'].abscissa, cut(table, 'Bent', nine),
        response_dof=[a for a in nine for _b in nine], reference_dof=[b for _a in nine for b in nine],
        ordinate_dim='acceleration**2/frequency')
    alone.source, alone.statistical_dof = table['Bent'].source, np.full(81, 2e6)
    table.add('Alone', alone)
    other, _ = made_by(table, TABLE, states='6dof', **{**fit, 'source': 'Alone'})
    assert np.allclose(table[other].ordinate, table[narrow].ordinate, rtol=1e-9, atol=0)
    assert not np.allclose(table[whole].ordinate, table[narrow].ordinate, rtol=1e-9, atol=0)

    views = ask(table, 'replay_derivation', derivation='Record')
    assert views.kind == 'ok' and 'Differs' not in views.said and 'Failed' not in views.said


def test_a_field_is_mapped_from_the_gauges_of_its_region(field):  # noqa: F811
    gauges = list(dict.fromkeys(field['Field'].response_dof))
    field.new_region('Skin', gauges[:-2])
    made_by(field, MAP, region='Skin', **MAPPED)
    step = last(field)
    assert [each['name'] for each in step['reads']][-1] == 'Skin'
    assert step['quality'][0]['channels'] == gauges[:-2]


def test_a_component_and_a_region_picked_in_the_tree_show_what_they_hold():
    project, _names = state('component')
    done(project, 'state_stood', source='Flight 1', stood='component', component='Box',
         environment='Life', event='Cruise')
    project.new_region('Face', ['1X+', '2Z+'], 'the near side')
    views, notes = show._alone(project, 'Box', [])
    said = {row['label']: str(row['value']) for row in views[0]['rows']}
    assert not notes and any(each.startswith('Interface: ') for each in said)
    assert 'Reference point' in said and 'Mass' in said
    assert ['Life', 'Cruise', 'Flight 1', 'the component itself'] in [row[:4] for row in views[1]['rows']]
    (region,), notes = show._alone(project, 'Face', [])
    assert not notes and [row['value'] for row in region['rows']] == ['2 channels', '1X+, 2Z+', 'the near side']
    assert project['Face'].describe() == '2 channels: 1X+, 2Z+'
    project.new_region('Whole', TWELVE)
    assert project['Whole'].describe().startswith('12 channels: 1X+')


def test_a_component_whose_geometry_is_gone_still_opens_and_says_so():
    project, _names = state('table')
    (box,) = done(project, 'declare_component', name='Box', geometry='Fixture', interface_points='Foot: 2')
    project.remove('Fixture')
    views, _notes = show._alone(project, box, [])
    said = {row['label']: str(row['value']) for row in views[0]['rows']}
    assert said['Interface: Foot'].startswith('Not placed: ')
    assert 'not in the project' in said['Interface: Foot'], said


def test_a_region_with_no_channel_in_the_source_is_refused_with_both_lists(table):  # noqa: F811
    table.new_region('Elsewhere', ['88Z+'])
    with pytest.raises(ProtocolError, match=r'none of the channels.*88Z\+.*1X\+'):
        made_by(table, TABLE, states='6dof', region='Elsewhere', **FIT)


def test_a_step_with_another_region_is_another_and_the_same_one_again_takes_its_place(table):  # noqa: F811
    table.new_region('Plate', TWELVE[:9])
    given = {**FIT, 'states': '6dof', 'derivation': 'Record'}
    (whole,) = done(table, 'derive_table_reference', **given)
    (narrow,) = done(table, 'derive_table_reference', region='Plate', **given)
    assert whole in table and narrow in table
    assert not done(table, 'derive_table_reference', region='Plate', margin_db=3.0,
                    **{key: value for key, value in given.items() if key != 'margin_db'})


def test_a_row_two_matrices_share_outside_the_region_does_not_hold_the_step_up(table):  # noqa: F811
    """One measurement under two names is refused where it is read, and only there."""
    other = copy.deepcopy(table['Table'])
    shared = [k for k, pair in enumerate(zip(other.response_dof, other.reference_dof, strict=True))
              if pair == ('4Z+', '4Z+')]
    changed = np.setdiff1d(np.arange(other.num_records), shared)
    other.ordinate[changed] = other.ordinate[changed] * 1.2
    table.add('Again', other)
    table.new_region('Plate', TWELVE[:9])
    given = {**FIT, 'states': '6dof', 'more': 'Again'}
    whole = ask(table, 'derive_table_reference', **given)
    assert whole.kind == 'refused' and 'at 4Z,' in whole.said
    assert ask(table, 'derive_table_reference', region='Plate', **given).kind == 'ok'
