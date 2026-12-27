"""From the System to the Component, in the report of a specification that rests on a map: what each route
could give, how the map was checked and how far down each level can be followed. Every matrix here is
simulated."""

from __future__ import annotations

from hertzforge.core import component_map as cm
from hertzforge.core import system_data
from hertzforge.core.data import SIM
from hertzforge.core.environment import content_hash
from hertzforge.report import derivation as told
from hertzforge.report import from_system
from hertzforge.service import acting

from .specify_states import done, state
from .test_specify_component_map import KEPT
from .test_specify_frf_map import held as _held  # noqa: F401  (a fixture)
from .test_specify_frf_map import made as by_frfs
from .test_specify_frf_map import mapped, with_one_more
from .test_specify_map_check import SPLIT, bends
from .test_specify_map_check import checked as really_checked
from .test_specify_sheet_lists import _limited, issue, limited  # noqa: F401  (two fixtures)
from .test_specify_single_axis import _flown  # noqa: F401  (a fixture)

HEADING = f'### {from_system.HEADING}'


def entry(p, name, **more):
    """What is kept at issue of a specification over this map, with the rest of it blank."""
    return {'derivation': '', 'environment': 'Life', 'event': 'Cruise', 'component': 'Box',
            'records': [], 'maps': [{**system_data._of_map(p, name, (0.0, float('inf'))), 'shares': [],
                                     **more}], 'allowances': []}


def rows(said, heading):
    """The rows of the table under a heading, by their first column."""
    part = said.split(f'#### {heading}')[1].split('\n#### ')[0]
    lines = [each.strip('| ').split(' | ') for each in part.splitlines() if each.startswith('| ')]
    return {each[0]: dict(zip(lines[0], each, strict=False)) for each in lines[2:]}


def test_the_report_says_the_way_from_the_system_after_the_sources_and_before_the_steps(limited):  # noqa: F811
    p, name, where = limited
    issue(p, name, where)
    heads = [each['text'].split('\n')[0] for each in told.specification_blocks(p, name)
             if each.get('text', '').startswith('### ')]
    at = heads.index(HEADING)
    assert heads[at - 1:at + 3] == ['### Sources', HEADING, '### Derivations It Rests On',
                                    '### What Each Step Did']
    (said,) = [each['text'] for each in told.specification_blocks(p, name)
               if each.get('text', '').startswith(HEADING)]
    routes = rows(said, 'What Each Route Could Give')
    assert set(routes) == set(cm.ROUTES.values())
    assert routes['Rigid body']['Can Run'] == 'Yes' and routes['Modal']['Can Run'].startswith('No: ')
    assert 'first elastic mode is not known' in rows(said, 'The Map, Band by Band')['Every line'][
        'What It Rests On']
    assert rows(said, 'The Check Against a Lab Test')['20 to 200 Hz'] == {
        'Band': '20 to 200 Hz', 'Route': 'Rigid body', 'Median error (dB)': '2', 'Worst (dB)': '5',
        'Worst point': '4Z+', 'Within what is allowed': 'no'}
    assert 'None was added' in said.split('#### The Allowance')[1]


def test_each_field_record_is_followed_down_by_name_and_hash(limited):  # noqa: F811
    p, name, where = limited
    issue(p, name, where)
    (said,) = [each['text'] for each in told.specification_blocks(p, name)
               if each.get('text', '').startswith(HEADING)]
    down = rows(said, 'Down to the Field Records')
    assert set(down) == {'`Table`', '`Run 2`'}
    row = down['`Run 2`']
    assert row['SHA-256'] == f'`{content_hash(p["Run 2"])}`' and row['Origin'] == 'measured'
    for column, each in (('Became', 'Run 2 at Box'), ('then', 'Run 2 at Box along Z')):
        assert row[column] == f'`{each}` `{content_hash(p[each])[:12]}`'


def test_a_specification_that_rests_on_no_map_has_no_such_section():
    p, names = state('issued')
    assert HEADING not in '\n'.join(each.get('text', '')
                                    for each in told.specification_blocks(p, names['spec']))


def test_a_map_that_changed_since_the_issue_is_not_described_as_the_one_that_was_issued(limited):  # noqa: F811
    p, name, where = limited
    issue(p, name, where)
    kept = p[where['derivation']].issued['system_data']
    p['Map'].bands[0]['why'] = 'Another reason'
    said = from_system.text(kept, p)
    assert '`Map` is not in the project as it was at the issue' in said
    assert 'What Each Route Could Give' not in said
    # what was kept at the issue is still said
    assert 'None was added' in said and '`Run 2 at Box`' in said


def test_routes_are_not_worked_out_from_a_region_that_changed_since(limited):  # noqa: F811
    p, name, where = limited
    issue(p, name, where)
    kept = p[where['derivation']].issued['system_data']
    p['Fixture'].node_xyz[0] += 0.1
    said = from_system.text(kept, p)
    assert 'What the map was made from is not in the project as it was' in said
    assert 'Can Run' not in said and rows(said, 'The Map, Band by Band')


def test_an_agent_that_makes_the_report_has_the_routes_of_a_map_a_person_stated_a_level_in():
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', basis='As the last test',
         bands='20-100: rigid\n100-200: stated 0.01 g^2/Hz', name='Two', **KEPT)
    said = acting.running_as('helper', from_system.text, [entry(p, 'Two')], p)
    assert rows(said, 'What Each Route Could Give')['Rigid body']['Can Run'] == 'Yes'


def test_a_check_against_a_simulated_lab_test_is_called_simulated():
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', bands=SPLIT, name='Two', **KEPT)
    bends(p, 2.0)
    p['Bends'].source = SIM
    really_checked(p, against='Bends')
    said = from_system.text([entry(p, 'Two')], p)
    assert 'Against `Bends`, which is simulated, at 4X+, 4Y+, 4Z+' in said
    wrong = rows(said, 'The Check Against a Lab Test')['100 to 200 Hz']
    assert wrong['Worst (dB)'] == '6.02' and wrong['Within what is allowed'] == 'no'


def test_the_share_of_the_field_a_map_by_frfs_carries_is_by_record_and_band(_held):  # noqa: F811
    p = _held
    by_frfs(p, frfs='Two Drives')
    with_one_more(p, 'Gust', 3.0)
    mapped(p, source='Gust')
    shares = system_data._shares([p['Record'].steps[-1]])
    assert [each['record'] for each in shares] == ['Gust'] * 3
    said = from_system.text([entry(p, 'Measured', shares=shares)], p)
    part = said.split('#### Share of the Field')[1]
    assert part.count('| Gust |') == 3 and '| 0.76 |' in part and cm.SHARE_IS_NOT_PROOF in part
