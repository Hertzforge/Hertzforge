"""From the System to the Component, in the report of a specification that rests on a map: what each route
could give, how the map was checked and how far down each level can be followed. Every matrix here is
simulated."""

from __future__ import annotations

import copy
import time

import numpy as np
import pytest

from hertzforge.core import component_map as cm
from hertzforge.core import system_data
from hertzforge.core.data import SIM
from hertzforge.core.environment import content_hash
from hertzforge.core.report import Report
from hertzforge.record import RecordError, _Chrome, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report import derivation_figures as figures
from hertzforge.report import from_system, identity, render_html
from hertzforge.report.views import page_blocks
from hertzforge.service import acting

from .specify_states import done, state
from .test_specify_component_map import KEPT, SAME
from .test_specify_frf_map import held as _held  # noqa: F401  (a fixture)
from .test_specify_frf_map import made as by_frfs
from .test_specify_frf_map import mapped, with_one_more
from .test_specify_map_check import SPLIT, bends
from .test_specify_map_check import checked as really_checked
from .test_specify_report_every_kind import INCHES
from .test_specify_sheet_lists import _limited, issue, limited  # noqa: F401  (two fixtures)
from .test_specify_single_axis import OWN, _flown  # noqa: F401  (a fixture)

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


def test_a_mapped_record_an_axis_was_taken_of_is_a_mapped_source_on_the_sheet(limited):  # noqa: F811
    p, name, where = limited
    issue(p, name, where)
    (row,) = [line for line in told.sheet_report(p, name).blocks[0]['text'].splitlines()
              if line.startswith('| Sources |')]
    # as the component's own environment lists it, though the axis has an environment of its own
    assert 'no class stated' not in row and row.startswith('| Sources | 2 mapped records')
    said = '\n'.join(each.get('text', '') for each in told.specification_blocks(p, name))
    assert said.count('| mapped, from measured data, an estimate at the points mapped to |') == 2


def test_a_field_record_mapped_in_the_derivation_itself_is_a_mapped_record_on_the_sheet(_flown):  # noqa: F811
    p = copy.deepcopy(_flown)
    (where,) = [{'derivation': name} for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == OWN]
    (first, *more) = [each['object'] for each in p[OWN].event('Cruise')['sources']]
    (name,) = done(p, 'derive_reference_matrix', source=first, more='\n'.join(more), **SAME, **where)
    issue(p, name, where)
    (row,) = [line for line in told.sheet_report(p, name).blocks[0]['text'].splitlines()
              if line.startswith('| Sources |')]
    assert '2 mapped records' in row


def test_the_report_gives_the_rms_of_a_response_limit_its_unit(_flown):  # noqa: F811
    p = copy.deepcopy(_flown)
    (where,) = [{'derivation': name} for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == OWN]
    (first, *more) = [each['object'] for each in p[OWN].event('Cruise')['sources']]
    read = {'source': first, 'more': '\n'.join(more), **where}
    (name,) = done(p, 'derive_reference_matrix', **read, **SAME)
    done(p, 'response_limits', **read, limited='1Z+')
    issue(p, name, where)
    (row,) = [line for each in told.specification_blocks(p, name)
              for line in each.get('text', '').splitlines() if line.startswith('| `1Z+` | `Ceiling` |')]
    assert ':acceleration' in row.split('|')[3]


def test_response_limits_have_a_row_on_the_sheet_and_their_step_is_said_to_have_made_them(_flown):  # noqa: F811
    p = copy.deepcopy(_flown)
    (where,) = [{'derivation': name} for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == OWN]
    (first, *more) = [each['object'] for each in p[OWN].event('Cruise')['sources']]
    read = {'source': first, 'more': '\n'.join(more), **where}
    (name,) = done(p, 'derive_reference_matrix', **read, **SAME)
    # at other points each is beside the one before it; at the same point the later one replaces it
    alone = {'statistic': 'envelope', **where}
    (gone,) = done(p, 'response_limits', source=first, limited='1Z+', **alone)
    (ceiling,) = done(p, 'response_limits', **read, limited='1Z+\n2Z+')
    (watched,) = done(p, 'response_limits', source=more[0], watched='3Z+', **alone)
    issue(p, name, where)
    page = told.sheet_report(p, name).blocks[0]['text'].splitlines()
    (row,) = [line for line in page if line.startswith('| Response limits |')]
    assert row.count('acceleration}} rms') == 3 and 'no test module holds a ceiling' in row
    assert row.startswith('| Response limits | Ceiling at 1Z+ ')
    assert row.index('2Z+') < row.index('; Watched, with no ceiling, at 3Z+ ')
    assert f'`{ceiling}`, `{watched}`' in row and f'`{gone}`' not in row
    steps = [line for each in told.specification_blocks(p, name) for line in each.get('text', '').splitlines()
             if 'Response Limits read' in line]
    beside = 'A step that made the response limits beside this specification.'
    assert [beside in line for line in steps] == [False, True, True]
    assert 'that was done again' in steps[0]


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


@pytest.fixture
def bent():
    """A map checked against a lab test whose fourth foot moves twice as much as a rigid body from
    100 Hz up."""
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', bands=SPLIT, name='Two', **KEPT)
    really_checked(p, against=bends(p, 2.0))
    return p


def test_each_check_point_is_drawn_with_two_lines_told_apart_without_their_color(bent):
    _text, block = from_system.blocks([entry(bent, 'Two')], bent)
    assert [each['label'] for each in block['panels']] == bent['Two'].checks[-1]['points']
    built = figures.checked_block(block, INCHES)
    cells = [cell for row in built['rows'] for (cell,) in row['cells']]
    for cell in cells:
        lab, given = cell['curves']
        assert (lab['dash'], lab['marker']) != (given['dash'], given['marker'])
        assert lab['dash'] != given['dash'] and lab['marker'] != given['marker']
    assert built['panels'] == [['Measured in the lab test', '', 'circle'],
                               ['Given by the map', 'dashed', 'square']]
    # the levels are the ones the check compared: apart by 6.02 dB from 100 Hz, and not under it
    (foot,) = [each for each in block['panels'] if each['label'] == '4Z+']
    (f, lab), (_f, given) = (np.asarray(foot[of]) for of in ('lab', 'map'))
    off = 10.0 * np.log10(lab / given)
    np.testing.assert_allclose(off[f >= 100.0], 20.0 * np.log10(2.0), atol=1e-3)
    np.testing.assert_allclose(off[f < 100.0], 0.0, atol=1e-3)
    np.testing.assert_allclose(10.0 ** np.array(cells[-1]['curves'][0]['y']).max(),
                               INCHES.from_si(lab.max(), 'acceleration**2/frequency'), rtol=1e-3)


def test_a_simulated_lab_test_is_drawn_as_simulated_and_the_page_names_the_markers(bent):
    bent['Bends'].source = SIM
    bent['Two'].checks.clear()
    really_checked(bent, against='Bends')
    blocks = from_system.blocks([entry(bent, 'Two')], bent)
    assert figures.checked_block(blocks[1], INCHES)['panels'][0][0] == 'Simulated, in the lab test'
    page_of = render_html(Report('Check', blocks), bent, INCHES)
    assert '"marker": "square"' in page_of or '"marker":"square"' in page_of
    assert 'curveMarks(g, curve' in page_of
    # the shell is sent the same markers, of the legend and of each line, and an issued report that
    # was hashed without them is the report it was
    (figure,) = [each for each in page_blocks(Report('Check', blocks), bent, INCHES)
                 if each['kind'] == 'figure']
    assert [each[1:] for each in figure['panels']] == [['', 'circle'], ['dashed', 'square']]
    lines = [line for view in figure['views'] for line in view['series']]
    assert [line['marker'] for line in lines] == ['circle', 'square'] * len(figure['views'])
    bare = [{key: value for key, value in line.items() if key != 'marker'} for line in lines]
    assert identity._said({'series': lines}, ()) == identity._said({'series': bare}, ())


#: counts the open markers a page's plots draw, before any is drawn
COUNTED = """window.marks = {circle: 0, square: 0};
const of = CanvasRenderingContext2D.prototype, arc = of.arc, rect = of.rect;
of.arc = function (x, y, r, ...more) { if (r === 3.2) marks.circle++; return arc.call(this, x, y, r, ...more); };
of.rect = function (x, y, w, h) { if (w === 6 && h === 6) marks.square++; return rect.call(this, x, y, w, h); };
"""


def test_the_page_draws_both_markers_on_every_plot_and_says_which_is_which(bent, tmp_path):
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    page_of = tmp_path / 'page.html'
    page_of.write_text(render_html(Report('Check', from_system.blocks([entry(bent, 'Two')], bent)),
                                   bent, INCHES), encoding='utf-8')
    browser = _Chrome(chrome, 1000, 1400)
    try:
        browser.call('Page.enable')
        browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': COUNTED})
        browser.call('Page.navigate', {'url': page_of.as_uri()})
        deadline, last = time.monotonic() + 30, None
        while (now := browser.evaluate('window.marks && {...window.marks, key: '
                                       '(document.querySelector(".legend.lines") || {}).innerText}')
               ) != last or not now or not now['circle']:
            assert time.monotonic() < deadline, f'the page did not draw: {now}'
            last = now
            time.sleep(0.4)
    finally:
        browser.close()
    points = len(bent['Two'].checks[-1]['points'])
    assert min(now['circle'], now['square']) >= 3 * points
    assert 'Measured in the lab test, solid with circles' in now['key']
    assert 'Given by the map, dashed with squares' in now['key']


def test_a_check_that_cannot_be_drawn_as_it_was_is_said_not_to_be(bent):
    held = entry(bent, 'Two')
    bent['Bends'].ordinate[:] *= 2.0
    (block,) = from_system.blocks([held], bent)
    assert 'Not drawn' in block['text'] and '`Bends`' in block['text'].split('Not drawn')[1]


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
