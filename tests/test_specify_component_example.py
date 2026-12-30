"""The two examples of a component's specification derived from records of the system it is on
(`examples/specify_component`): each runs from end to end, and what an issued record says on the
sheet and in the report is there. Every record is simulated."""

from __future__ import annotations

import copy
import importlib
import sys
from pathlib import Path

import pytest

from hertzforge.core.data import SIM
from hertzforge.figure import reading_views
from hertzforge.report import derivation as told
from hertzforge.report import from_system, sheet_lists, system_lines
from hertzforge.service import show

FOLDER = Path(__file__).resolve().parents[1] / 'examples' / 'specify_component'


@pytest.fixture(scope='module')
def examples():
    """The examples' own folder on the path, as Python puts it there when one is run."""
    sys.path.insert(0, str(FOLDER))
    yield importlib.import_module
    sys.path.remove(str(FOLDER))


@pytest.fixture(scope='module')
def one_axis(examples):
    example = examples('derive_one_axis')
    return example, *example.derive()


def sheet(session, name):
    return '\n'.join(each.get('text', '') for each in told.sheet_report(session.project, name).blocks)


def way(session, name):
    """The report's section From the System to the Component, of an issued specification."""
    (said,) = [each['text'] for each in told.specification_blocks(session.project, name)
               if each.get('text', '').startswith(f'### {from_system.HEADING}')]
    return said


def rows(said, heading):
    """The rows of the table under a heading, each by the names of its columns."""
    part = said.split(f'#### {heading}\n')[1].split('\n#### ')[0]
    lines = [each.strip('| ').split(' | ') for each in part.splitlines() if each.startswith('| ')]
    return [dict(zip(lines[0], each, strict=True)) for each in lines[2:]]


def all_simulated(session):
    """Every object that has numbers of a record is marked simulated."""
    marked = {name: each.source for name, each in session.project.items() if hasattr(each, 'ordinate')}
    assert marked and set(marked.values()) == {SIM}, marked


# ---- one axis ------------------------------------------------------------------------------------


def test_one_axis_is_issued_from_the_flights_and_every_number_is_marked_simulated(one_axis):
    example, session, results = one_axis
    project = session.project
    assert project[results['derivation']].issued and results['final'].startswith(example.TEST_NAME)
    all_simulated(session)
    final = project[results['final']]
    assert list(final.response_dof) == ['Z+']
    assert final.abscissa[0] == 20.0 and final.abscissa[-1] == 1000.0


def test_a_map_opens_on_the_matrix_of_each_record_and_not_on_the_record_it_was_reduced_from(one_axis):
    example, session, _results = one_axis
    views = reading_views('project.derivation_stages', session.project,
                          derivation=example.made_up.REDUCED)
    ticked = {row[0]: row[1].split('\n') for each in views if each['view'] == 'table'
              and [str(column) for column in each['columns']] == ['Operation', 'Sources'] for row in each['rows']}
    reduced = {f'{name} Screened CPSDs' for name in (*example.made_up.FLIGHTS, example.made_up.FIRST_RUN)}
    for operation in ('map_to_component', 'expand_field'):
        assert set(ticked[f'project.{operation}']) == {*reduced, example.made_up.LAB}, operation


def test_the_saved_map_opens_with_the_share_of_each_flight_and_what_stood(one_axis):
    example, session, _results = one_axis
    views, notes = show._alone(session.project, example.MAP, [])
    held = {each['title']: each['rows'] for each in views}
    assert not notes and len(held['Bands']) == 3
    shares = held['Share of the Field\'s Motion at the Gauges That the Map Carries']
    assert {row[0] for row in shares} >= {f'{name} Screened CPSDs' for name in example.made_up.FLIGHTS}
    assert all(0.0 < float(row[2]) <= 1.0 for row in shares)
    assert ['the component itself'] * 3 == [row[3] for row in held['What Stood in Its Place']
                                            if row[2] in example.made_up.FLIGHTS]


def test_the_map_of_one_axis_was_checked_by_the_operation_and_is_near_the_motion_there(one_axis):
    example, session, results = one_axis
    (check,) = session.project[example.MAP].checks
    assert {each['route'] for each in check['bands']} == {'rigid', 'modal', 'measured'}
    # what the model gave there, which the job itself cannot know
    for line, median, worst in example.true_error(session, results):
        assert abs(median) < 0.3 and abs(worst) < 0.65, line


def test_the_allowance_for_the_map_is_a_rung_of_its_own(one_axis):
    _example, session, _results = one_axis
    ladder = session.table('add_expansion_allowance', 'Ladder of Levels')
    names = [row[0] for row in ladder]
    assert names == ['Environment limit', 'Shaped profile', 'After expansion allowance']
    # 1 dB below 400 Hz and 2 dB above, so the overall level rises by something between
    assert 1.0 < float(ladder[-1][2]) < 2.0


def test_the_sheet_of_one_axis_says_what_it_rests_on(one_axis):
    example, session, results = one_axis
    said = sheet(session, results['final'])
    for heading in (system_lines.HEADING, system_lines.OF_AXIS, sheet_lists.HEADING):
        assert f'### {heading}' in said
    # flights carried to the component, a band of them by a measured map, are no model's records
    assert '| Sources | 3 mapped records, all simulated' in said and 'model record' not in said
    assert 'on test 20 min' in said and 'no step set a time on test' not in said
    from_data = said.split(f'### {system_lines.HEADING}')[1].split('\n### ')[0]
    assert '3, all simulated' in from_data and 'measured map, from simulated data, 400 to 1000 Hz' in from_data
    assert 'Against `Lab Run 2`, simulated' in from_data and example.BASIS in from_data
    assumed = said.split(f'### {sheet_lists.HEADING}')[1]
    assert f'{example.ASSUMED}. Added by `{example.ENGINEER}`' in assumed
    # the flights had the component, and the lab another unit of it: said once, for the three
    (known,) = [line for line in assumed.splitlines() if line.startswith('- **Known difference.**')]
    assert 'was another unit of the same design, and in each of the 3 records it was the component ' \
           'itself.' in known and 'Flight 1' not in known
    assert assumed.count('Each line holds for all 3 records, `Flight 1 Screened CPSDs`, '
                         '`Flight 2 Screened CPSDs`, `Flight 3 Screened CPSDs`, unless it names others') == 1
    # the map was off by more than the allowance along X alone, which is no error of this axis
    assert 'the allowance for it there' not in said
    # what the map missed is in the row of its check, and in no line beside it
    assert '; over what was allowed in ' in from_data and 'differed from a lab test by up to' not in said
    assert sum(line.startswith('- ') for line in said.splitlines()) == 15


def test_the_report_of_one_axis_has_the_check_and_the_share_from_the_issued_record(one_axis):
    example, session, results = one_axis
    said = way(session, results['final'])
    held = rows(said, 'The Check Against a Lab Test')
    found = session.project[example.MAP].checks[-1]['bands']
    assert len(held) == len(found) > 3 and 'which is simulated' in said
    for row, band in zip(held, found, strict=True):
        assert float(row['Worst (dB)']) == pytest.approx(band['worst_db'], abs=0.006)
        assert row['Worst point'] == band['worst_point']
    # the forces on the walls are none of the lab's, and the share says how much that took away
    shares = rows(said, 'Share of the Field That the Map Carries')
    assert [row['Field Record'] for row in shares] == [f'{each} Screened CPSDs' for each in (
        'Flight 1', 'Flight 2', 'Flight 3')]
    assert all(0.9 < float(row['Share']) < 1.0 for row in shares)
    assert '1 dB 20 to 400 Hz, 2 dB 400 to 1000 Hz' in said


# ---- six motions ---------------------------------------------------------------------------------


@pytest.fixture(scope='module')
def six_motions(examples):
    example = examples('derive_six_motions')
    return example, *example.derive()


def test_six_motions_are_issued_with_the_limits_of_the_response_point(six_motions):
    example, session, results = six_motions
    project = session.project
    record = project[results['derivation']]
    assert record.issued and results['final'].startswith(example.TEST_NAME)
    all_simulated(session)
    final = project[results['final']]
    assert set(final.response_dof) == {f'{each}+' for each in ('X', 'Y', 'Z', 'RX', 'RY', 'RZ')}
    beam = results['system'].at_beam
    limits = project[results['limits']]
    assert list(limits.response_dof) == beam and (limits.ordinate.real > 0).all()
    # as the issued derivation tells them
    said = '\n'.join(each.get('text', '') for each in told.specification_blocks(project, results['final']))
    held = said.split('#### Response limits and watched points')[1].split('\n#### ')[0]
    assert all(f'| `{each}` | `Ceiling` |' in held for each in beam)
    assert '| Motions | specified: X, Y, Z, RX, RY, RZ;' in sheet(session, results['final'])


def test_the_mapped_feet_and_beam_are_near_the_motion_there(six_motions):
    example, session, results = six_motions
    for line, median, worst in example.one_axis.true_error(session, results, example.BANDS):
        assert abs(median) < 0.3 and abs(worst) < 0.65, line


def test_the_test_in_six_motions_was_set_beside_the_field_at_the_response_point(six_motions):
    example, session, results = six_motions
    rows_of = session.table('compare_component_test', 'Over the Field')
    assert {row[0] for row in rows_of} == set(results['system'].at_beam)
    # the reference ends where the feet still move as one body, so the table gives the field's response
    # and what was added to it, in every band
    assert {row[1] for row in rows_of} == {'20 to 40 Hz', '40 to 80 Hz', '80 to 120 Hz'}
    assert all(0.0 < float(row[2]) < example.MARGIN_DB for row in rows_of) and len(rows_of) == 9


def test_the_guide_says_what_six_motions_pushed_past_the_first_mode_say(six_motions):
    example, session, results = six_motions
    pushed = copy.deepcopy(session)
    record = pushed.project[results['derivation']].revise(by='Somebody')
    pushed.project.add('Whole Band', record)
    event = example.made_up.EVENT
    first, *more = [each['object'] for each in pushed.project[results['at_component']].event(event)['sources']]
    times = {'exponent': example.EXPONENT, 'test_seconds': example.TEST_S, 'service_seconds': 1200.0}
    where = {'derivation': 'Whole Band'}
    (reference,) = pushed.run('derive_table_reference', source=first, more='\n'.join(more), region=example.FEET,
                              geometry=example.made_up.GEOMETRY, states='6dof', low=20.0, high=1000.0,
                              margin_db=example.MARGIN_DB, **where, **times)
    found = [each for entry in record.steps[-1]['quality'] for each in entry.get('findings', ())
             if each['kind'] == 'rigid_fit']
    guide = ' '.join((FOLDER.parents[1] / 'docs' / 'specify.md').read_text().replace('\n> ', ' ').split())
    assert found[0]['details']['sheet'] in guide
    held = min(each['details']['size']['band_held'][1] for each in found)
    assert f'fit a rigid motion up to {held:g} Hz in every flight' in guide and example.TOP_HZ < held
    pushed.run('compare_component_test', specification=reference, frfs=example.made_up.FIXTURE,
               field=results['limits'], **where, **times)
    bent = {row[0][-2]: float(row[2]) for row in pushed.table('compare_component_test', 'Over the Field')
            if row[1] == '160 to 320 Hz'}
    assert bent['X'] == pytest.approx(-13, abs=1) and bent['Y'] == pytest.approx(-13, abs=1)


def test_the_sheet_and_the_report_of_six_motions_say_what_they_rest_on(six_motions):
    example, session, results = six_motions
    said = sheet(session, results['final'])
    assert '| Sources | 3 mapped records, all simulated' in said
    from_data = said.split(f'### {system_lines.HEADING}')[1].split('\n### ')[0]
    assert 'easured map, from simulated data, 60 to 120 Hz' in from_data
    assert '| Expansion allowance | None was added |' in from_data
    assert f'| Response limits | Ceiling at {results["system"].at_beam[0]} ' in said
    assert 'through a measured map (from simulated data), Lab Run 1 H1 FRFs' in said
    assert f'### {system_lines.OF_AXIS}' not in said            # it is no test along one axis
    assumed = said.split(f'### {sheet_lists.HEADING}')[1]
    assert f'{example.ASSUMED}. Added by `{example.ENGINEER}`' in assumed
    # it ends below the first elastic mode, inside the band the gauges fit, and says what it leaves out
    assert '| Rigid misfit at the gauges | Within the limit: ' in said and 'do not all move as one' not in said
    assert f'- **Known difference.** {example.LEFT_OUT}. Added by `{example.ENGINEER}`' in assumed
    assert '0 accepted by a person' in said
    way_there = way(session, results['final'])
    assert len(rows(way_there, 'The Check Against a Lab Test')) == 6
    assert {row['Field Record'] for row in rows(way_there, 'Share of the Field That the Map Carries')} == {
        f'{each} Screened CPSDs' for each in ('Flight 1', 'Flight 2', 'Flight 3')}


def test_six_motions_print_what_they_made(six_motions, capsys):
    example, session, results = six_motions
    example.printed(session, results)
    said = capsys.readouterr().out
    assert said.startswith('Simulated') and 'RZ  Specified' in said


# ---- run as a script -----------------------------------------------------------------------------


def test_one_axis_prints_and_writes_what_it_made(one_axis, capsys, tmp_path):
    example, session, results = one_axis
    example.printed(session, results)
    said = capsys.readouterr().out
    assert said.startswith('Simulated') and 'After expansion allowance' in said
    pages = example.write(session, results, tmp_path / 'out')
    assert [each.suffix for each in pages] == ['.html', '.html', '.hforge']
    assert all(each.stat().st_size for each in pages)
