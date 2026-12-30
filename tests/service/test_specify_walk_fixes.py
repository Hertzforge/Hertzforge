"""What a walk through the running application found wrong, each held to by the exact case it was
found in: one fact is one finding, a limit is over one channel, a list has no name twice, a run
goes as far as it said, a stage opens on the event's sources, and nothing written for a developer
reaches the screen."""

from __future__ import annotations

import re

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import reference_matrix as rm
from hertzforge.core.derivation import open_findings
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.wording import unmarked
from hertzforge.service import ops_specify_mimo as mimo_ops
from hertzforge.service.made_names import after
from hertzforge.service.protocol import ProtocolError

from . import test_specify_mimo as mimo
from .test_specify_end_to_end import (
    RATE,
    WEIGHED,
    Served,
    SyncClient,
    Walk,
    flights,
    said,
    tables,
)
from .test_specify_flow import runs

LEVELS = 'project.reference_from_levels'


@pytest.fixture
def matrices():
    return mimo.project.__wrapped__()


# ---- one fact, one finding ----------------------------------------------------------------------


def listed(project):
    return tables(mimo.run(project, 'project.open_findings', derivation='Record'))['Open findings']


def test_what_two_steps_find_alike_of_one_object_is_one_finding_with_an_id_of_its_own(matrices):
    mapped = matrices['Run 1']
    mapped.comment = [(f'{mimo.mimo.PREDICTED} by Shapes; {mimo.mimo.CHECKED}used to 540 Hz; '
                      '400 to 540 Hz pass, 2.56 dB at 113X+')]
    mimo.made_by(matrices, mimo.ANNEX, source='Run 1', **mimo.SAME)
    mimo.made_by(matrices, LEVELS, source='Run 1', cross='none')
    rows = listed(matrices)
    words = [row['Finding'] for row in rows]
    assert len(set(words)) == len(words) and len({row['Id'] for row in rows}) == len(rows)
    (rests,) = [row for row in rows if row['Finding'].startswith('Rests on a mapping')]
    # another operation gave a reference beside the first, which stands: it is a finding of both
    assert rests['What clears it'] == (
        'Add gauges and do steps 1 and 2 again, or accept it as it is') \
        and rests['Steps'] == '1, 2'
    record, life = matrices['Record'], matrices['Life']
    (both,) = [each for each in open_findings(
        matrices, record, life, life.event(record.event), record.steps[0]['produced'][0]['name'])
        if each.finding == rests['Finding']]
    assert both.action == 'Add gauges and do steps 1 and 2 again' and both.steps == (0, 1)
    waits = mimo.run(matrices, 'project.derivation_stages', derivation='Record')
    waits = tables(waits)['Waiting for a person']
    assert {row['Id'] for row in waits} <= {row['Id'] for row in rows}
    # it is accepted once, for both
    mimo.accept(matrices, rests['Finding'])
    assert rests['Finding'] not in [row['Finding'] for row in listed(matrices)]


def test_a_rule_that_acts_on_many_pairs_or_channels_is_one_finding_that_names_them(matrices):
    mimo.made_by(matrices, mimo.ANNEX, source='Run 1', cross_bands='20-100',
                 **{**mimo.SAME, 'margin_db': 6.0})
    held = mimo.found(mimo.last(matrices))
    (pairs,) = [each for each in held if each.kind == 'pair_zeroed']
    (caps,) = [each for each in held if each.kind == 'cap_held']
    assert [each['pair'] for each in pairs.details['pairs']] == [
        '1X+ and 2Y+', '1X+ and 3Z+', '2Y+ and 3Z+']
    assert set(caps.channel_name.split(', ')) == {
        each['channel'] for each in caps.details['channels']} and 'dB is delivered' in caps.effect
    many = mimo.mimo.first_few([f'{k}X+' for k in range(12)])
    assert many == '12 channels: 0X+, 1X+, 2X+ and 9 more'


# ---- a limit is over the records of one channel -------------------------------------------------


COMBINE = 'project.combine_sources'
CHANNELS = [f'{node}{axis}+' for node in (101, 102, 103, 104, 105, 106, 107, 113) for axis in 'XYZ']


@pytest.fixture
def three_flights():
    """Three sources of 24 channels each, and a derivation of the event they are of."""
    p = Project('Flights')
    f = np.arange(20.0, 420.0, 20.0)
    for k in (1, 2, 3):
        p.add(f'Cruise {k} PSDs', mimo.Psd(
            f, np.full((24, f.size), 0.01 * k) * 9.80665 ** 2, response_dof=CHANNELS,
            ordinate_dim='acceleration**2/frequency'))
    names = [f'Cruise {k} PSDs' for k in (1, 2, 3)]
    mimo.started(p, names)
    return p, {'source': names[0], 'more': '\n'.join(names[1:]), 'derivation': 'Record'}


def test_records_typed_are_read_from_every_source_and_a_limit_is_over_one_channel(three_flights):
    project, given = three_flights
    views = mimo.run(project, COMBINE, **given, records='12', dof='104Z+')
    rows = said(views)
    assert rows['Records']['value'] == '3' and views[0]['title'].startswith(
        'Cruise 104Z+ Limit over 3 records')
    assert rows['Read']['value'] == ('record 12 (104Z+) of each source')
    # a line for each of the others says otherwise, and a blank one is as Records
    views = mimo.run(project, COMBINE, **given, records='12', more_records='\n12')
    assert said(views)['Records']['value'] == '3'
    with pytest.raises(ProtocolError, match='Cruise 2 PSDs.*24'):
        mimo.run(project, COMBINE, **given, records='12', more_records='40')


@pytest.mark.parametrize('typed', [
    {}, {'dof': '104Z+'}, {'records': '1-3', 'dof': '101X+'},
    {'records': '12', 'more_records': '1-24\n1-24', 'dof': '104Z+'}])
def test_records_of_several_channels_are_refused_until_a_person_says_to_pool_them(
        three_flights, typed):
    project, given = three_flights
    with pytest.raises(ProtocolError) as refusal:
        mimo.run(project, COMBINE, **given, **typed)
    assert 'Pool different channels' in str(refusal.value)
    assert '`' not in str(refusal.value) and 'pool_channels' not in str(refusal.value)
    assert 'channels' in str(refusal.value) and '101X+' in str(refusal.value)
    asked = {**given, 'dof': '104Z+', **typed, 'pool_channels': True}
    views = mimo.run(project, COMBINE, **asked)
    counts = said(views)['Channels pooled']
    assert counts['status'] == 'warn' and '101X+' in counts['value']
    mimo.run(project, COMBINE, **asked, keep=True)
    step = mimo.last(project)
    assert 'were pooled into one limit' in step['note']
    (pooled,) = [each['channels_pooled'] for each in step['quality'] if 'channels_pooled' in each]
    assert sum(pooled.values()) == sum(
        len(each['records_read']) for each in step['quality'] if 'records_read' in each)


def test_records_typed_of_another_quantity_are_refused_and_not_left_out(three_flights):
    project, _given = three_flights
    f = np.arange(20.0, 420.0, 20.0)
    project.add('Mixed', mimo.Psd(f, np.ones((2, f.size)), response_dof=['1X+', '1X+'],
                                  ordinate_dim=['acceleration**2/frequency', 'strain**2/frequency']))
    with pytest.raises(ProtocolError, match='another quantity'):
        mimo.run(project, COMBINE, source='Mixed', records='1-2')


# ---- what a module is offered as a seed ---------------------------------------------------------


def test_a_matrix_is_offered_to_the_module_that_takes_one_with_each_control_once(matrices):
    from hertzforge.io import seeds

    name, _views = mimo.made_by(matrices, mimo.ANNEX, source='Run 1', **mimo.SAME)
    (offered,) = seeds.offers(matrices, 'mimo_random')
    assert (offered['name'], offered['channels']) == (name, mimo.THREE)
    for module in ('random', 'mixed'):
        assert not seeds.offers(matrices, module)
        with pytest.raises(seeds.SeedRefused, match='cross terms.*MIMO Random'):
            seeds.seed(matrices, name, module)
    accept_no_check(matrices)
    mimo.run(matrices, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person',
             specification=name)
    with pytest.raises(ProtocolError, match='cross terms.*it seeds MIMO Random'):
        mimo.run(matrices, 'project.issue_to_random', specification=name)


# ---- a stage reads the event's sources ----------------------------------------------------------


@pytest.fixture
def served():
    service = Served()
    yield service
    service.close()


@pytest.fixture
def walk(served, tmp_path):
    client = SyncClient(served.url)
    yield Walk(client, tmp_path)
    client.close()


@pytest.mark.parametrize('named', [
    {}, {'source': 'Flight 1 Screened', 'more': 'Flight 2 Screened\nModel Screened'},
    {'source': 'Flight 1 Screened', 'more': 'Flight 1\nFlight 2\nModel'}])
def test_screening_again_screens_the_sources_and_not_their_screened_copies(walk, named):
    walk.open(flights()).begin('random', WEIGHED)
    walk.do('screen_data')
    walk.do('apply_finding_action', data='Flight 1 Screened', findings='1,2', action='mask')
    before = sorted(walk.objects)
    _made, views = walk.do('screen_data', **named)
    assert sorted(walk.objects) == before, 'each copy takes the place of the one there was'
    assert not [name for name in walk.objects if 'Screened Screened' in name]
    assert not walk.open_findings('Blocks issue'), 'and keeps what a person decided'
    if named:
        assert 'Flight 1 Screened is what screening Flight 1 gave' in str(views)
    made, _views = walk.do('reduce_data')
    _limit, _views = walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                            low=20.0, high=800.0, keep=True)
    # any other operation done again puts what it makes in place of what it made before, and its
    # step in place of the first
    names = set(walk.objects)
    walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                            statistic='P99/90', low=20.0, high=800.0, keep=True)
    assert set(walk.objects) == names and 'P99/90' in str(walk.stages())
    assert [row['Step'] for row in walk.open_findings() if row['Stage'] == 'Combine'
            and 'Fewer records' in row['Finding']] == ['4'], 'two of Screen, one of Reduce, this one'


# ---- Run All Stages does what it said it would --------------------------------------------------


def words(views):
    held = said(views)
    return {key: held[key]['value'] for key in ('Stopped at', 'Why', 'Finding', 'A person supplies')
            if key in held}


def test_what_would_run_names_the_findings_that_then_stop_the_run(walk):
    unread = flights()                 # with a value lost in every second, no frame can be checked
    for name in ('Flight 1', 'Flight 2'):
        unread[name].ordinate[0, ::int(RATE / 2)] = np.nan
    walk.open(unread).begin('random', WEIGHED)
    told = walk.look('run_all_stages', derivation=walk.record)
    assert not [
        name for name in walk.objects if name.endswith('Screened')], 'nothing was run'
    done = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert words(told) == words(done) and words(told)['Stopped at'] == 'Screen'
    for views, table in ((told, 'What it would run'), (done, 'What it ran')):
        assert [row['Stage'] for row in tables(views)[table]] == ['Screen']
    first, second = tables(told)['Findings that stop it'], tables(done)['Findings that stop it']
    assert first == second and [row['Finding'].split(' (')[0] for row in first] == [
        'Check not made', 'Check not made']
    assert words(told)['Finding'] == unmarked(first[0]['Finding'])
    assert 'and 1 more' in words(told)['Why'] and 'Open Findings' in words(told)['A person supplies']


def test_a_finding_the_next_stage_clears_does_not_stop_the_run_short_of_it(walk):
    """A source with an uncertainty stated: until Combine applies it, its spectrum lacks it."""
    walk.open(runs(3)).begin('random', {
        'Run 1': {'source_class': 'field'}, 'Run 3': {'source_class': 'field'},
        'Run 2': {'source_class': 'lab', 'uncertainty_db': 1.0}})
    walk.do('screen_data', source='Run 1', more='Run 3')
    walk.do('screen_data', source='Run 2')
    open_now = walk.open_findings('Blocks issue')
    assert [row['Finding'].split(' to ')[0] for row in open_now] == [
        'The event states what no step applied'], 'which only a Combine step clears'
    views = walk.look('run_all_stages', derivation=walk.record)
    assert [row['Stage'] for row in tables(views)['What it would run']] == [
        'Reduce', 'Combine', 'Shape']
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert [row['Stage'] for row in tables(views)['What it ran']] == ['Reduce', 'Combine', 'Shape']
    assert words(views)['Stopped at'] == 'Margin and duration'
    assert not walk.open_findings('Blocks issue')


# ---- what a step and an answer say of the values it was run with --------------------------------


def understood(views):
    return {row['label']: row['value'] for view in views
            if view.get('title') == 'Values as understood' for row in view['rows']}


def chosen(walk, step):
    return {row['Param']: row['Chosen by'].split(' ')[0].lower()
            for row in walk.stages()['Who chose each value'] if row['Step'] == str(step)}


def test_the_sources_a_form_opens_with_are_a_default_until_somebody_changes_them(walk):
    walk.open(runs(3)).begin('random', {
        name: {'source_class': 'field'} for name in ('Run 1', 'Run 2', 'Run 3')})
    walk.do('screen_data', source='Run 1', more='Run 2\nRun 3', lowest_hz=20.0)
    said = chosen(walk, 1)
    assert said['more'] == said['source'] == 'default' and said['lowest_hz'] == 'person'
    screened = [f'Run {k} Screened' for k in (1, 2, 3)]
    walk.do('reduce_data', source=screened[0], more=screened[1])
    said = chosen(walk, 2)
    assert said['more'] == said['source'] == 'person', 'one source was left out'


def test_every_number_typed_is_said_back(walk):
    walk.open(flights())
    walk.look('new_environment', name='Another')
    views = walk.look('add_environment_event', environment='Another', event='Climb',
                      kind='random', duration_s='2 min', occurrences=3)
    assert understood(views) == {'Duration, each time': '2 min', 'Occurrences': '3'}
    views = walk.look('add_environment_source', environment='Another', event='Climb',
                      source='Flight 1', source_class='field', weight=2.0, uncertainty_db='1 dB')
    assert understood(views) == {'Weight': '2', 'Uncertainty adder': '1 dB'}


def test_the_matrixs_margin_and_exponent_are_said_back(served, tmp_path, matrices):
    client = SyncClient(served.url)
    walk = Walk(client, tmp_path)
    walk.open(matrices)
    views = walk.look('derive_reference_matrix', source='Run 1', margin_db=3.0,
                      exponent=5.0, service_seconds=600.0, test_seconds=60.0)
    said = understood(views)
    client.close()
    assert '3 dB' in said.values() and '5' in said.values() and '10 min' in said.values()


def test_an_import_says_the_origin_is_not_stated_and_where_to_state_it(walk, tmp_path):
    walk.open(flights())
    path = tmp_path / 'flight.csv'
    path.write_text('time,1Z+\n' + ''.join(f'{k / 100},{k % 7}\n' for k in range(200)))
    want = 'origin not stated: state it when adding it as a source'
    answer = walk.client.call('project.import', {'path': str(path)})
    # after what the reader could not tell from the file, which is to be looked at first
    clock, *_units, origin = answer['notes']
    assert 'names no unit: read as seconds' in clock
    assert answer['added'][0] in origin and want in origin
    assert want in str(walk.look('import_text', path=str(path)))


def test_no_fatigue_exponent_enters_a_derivation_by_default(matrices):
    """Every operation that takes one as a step of a derivation: none fills it in, the one whose
    other method takes none refuses to go on without it, and the step says who chose it."""
    from hertzforge.service import ops_specify_mimo
    from hertzforge.service.descriptors import REQUIRED
    from hertzforge.service.server import OPERATIONS

    named = {op.id: param for op in OPERATIONS for param in op.params
             if param.label.startswith('Fatigue exponent')
             and any(each.name == 'derivation' for each in op.params)}
    assert sorted(named) == ['project.compare_component_test', 'project.compress_test',
                             'project.damage_test',
                             'project.derive_reference_matrix', 'project.derive_table_reference',
                             'project.life_damage']
    assert {op_id for op_id, param in named.items() if param.default is not REQUIRED} \
        == {'project.derive_table_reference'}
    with pytest.raises(ValueError, match='needs a fatigue exponent above zero; there is no default'):
        ops_specify_mimo._annex_rule(matrices, {'exponent': 0.0}, ['Run 1'])
    for agent, by in ((None, 'person'), ('helper', 'agent')):
        mimo.made_by(matrices, mimo.ANNEX, agent, source='Run 1', **mimo.SAME)
        step = mimo.last(matrices)
        assert step['chosen']['exponent']['by'] == by
        assert step['params']['exponent'] == mimo.SAME['exponent']


def test_a_field_of_lines_says_so_and_what_a_line_holds():
    from hertzforge.service.server import OPERATIONS

    sent = {(op.id, each['name']): each for op in OPERATIONS
            for each in op.to_json()['params']}
    for (op_id, name), each in sent.items():
        asks = re.search(r'\b(per|a|to a) line\b', each['label']) and each['type'] == 'string'
        assert not asks or each.get('multiline') is True, (op_id, name)
        assert 'structured' not in each or each['multiline'] is True, (op_id, name)
    for name in ('params', 'chosen'):
        assert sent['project.add_derivation_step', name]['structured'] == 'json_object'
    for name in ('reads', 'produced'):
        assert sent['project.add_derivation_step', name]['multiline'] is True
    for op_id in ('project.combine_sources', 'project.limit_shocks'):
        assert {sent[op_id, name]['structured'] for name in ('weights', 'adders')} == {'name_value'}
    assert 'multiline' not in sent['project.add_derivation_step', 'note']


# ---- a product is named after its source once ---------------------------------------------------


@pytest.mark.parametrize(('source', 'what', 'name'), [
    ('Flight 1', 'Screened', 'Flight 1 Screened'),
    ('Flight 1 Screened', 'Screened', 'Flight 1 Screened'),
    ('Flight 1 Screened (2)', 'Screened', 'Flight 1 Screened'),
    ('Run 1 Reference (Levels Only)', 'Reference (Buzz Test)', 'Run 1 Reference (Buzz Test)'),
    ('Unscreened', 'Screened', 'Unscreened Screened'),
    ('Sine', 'Sine Limit', 'Sine Limit'),
    ('Truck Sine', 'Sine Profile', 'Truck Sine Profile'),
    ('Cosine', 'Sine Limit', 'Cosine Sine Limit')])
def test_what_was_done_is_said_once_in_a_name(source, what, name):
    assert after(source, what) == name


def test_no_name_is_doubled_by_a_step_done_twice_or_a_product_chosen_as_a_source(walk, matrices):
    walk.open(flights()).begin('random', WEIGHED)
    walk.do('screen_data')
    for source in ('Flight 1 Screened', 'Flight 1 Screened'):
        walk.do('screen_data', source=source, more='')
        walk.do('reduce_data', source=source, more='')
    limit, _views = walk.do('combine_sources', source='Flight 1 Screened PSDs', more='',
                            statistic='envelope', low=20.0, high=800.0, keep=True)
    again, _views = walk.do('combine_sources', source=limit, more='', statistic='envelope',
                            low=20.0, high=800.0, keep=True)
    assert again == f'{limit} (2)'
    for _time in range(2):
        mimo.made_by(matrices, mimo.ANNEX, None, source='Run 1', **mimo.SAME)
    for name in (*walk.objects, *matrices):
        assert not re.search(r'\b(\w+(?: \w+)?)(?: \(\d+\))? \1\b', name), name


# ---- a matrix as it is drawn --------------------------------------------------------------------


def _of_controls(n):
    f = np.array([20.0, 25.0, 40.0])
    held = np.full((3, n, n), 0.1 + 0.05j) + np.eye(n)
    held = (held + np.conj(np.swapaxes(held, 1, 2))) / 2
    return rm.ReferenceMatrix(f, held, tuple(f'{k}Z+' for k in range(1, n + 1)), ('m/s^2',) * n,
                              'annex', rm.CROSS_AVERAGE, {})


def test_every_pair_of_a_matrix_is_sent_and_its_map_has_a_title_and_its_edges():
    views = {view['title']: view for view in mimo_ops.matrix_views('Made', _of_controls(12))}
    for title in ('Made: coherence', 'Made: phase'):
        names = [each['name'] for each in views[title]['series']]
        assert len(names) == 66 and names[-1] == '11Z+ and 12Z+'
    drawn = views['Made: coherence of every pair']
    assert drawn['view'] == 'heatmap' and len(drawn['rows']['ticks']) == 66
    assert drawn['edges'].tolist() == [17.5, 22.5, 32.5, 47.5]


def test_a_simulated_source_is_said_in_a_whole_sentence(matrices):
    _added, views = mimo.made_by(matrices, mimo.ANNEX, None, source='Run 1', more='Model',
                                 **mimo.SAME)
    said_ = [row['value'] for view in views for row in view.get('rows', ())
             if isinstance(row, dict) and row.get('label') == 'Data']
    assert said_ == ['SIMULATED: made from simulated data, not from a measurement alone']


def test_a_stored_reference_matrix_says_it_opens_as_its_grid(matrices):
    from hertzforge.service.show import show

    added, _views = mimo.made_by(matrices, mimo.ANNEX, None, source='Run 1', **mimo.SAME)
    assert show(matrices, [added], {}, None)['offers']['opens_as'] == 'matrix_grid'
    for objects, records in ((['Run 1'], {}), ([added], {added: [0]}), ([added, 'Run 1'], {})):
        assert 'opens_as' not in show(matrices, objects, records, None)['offers'], objects


# ---- what a finding says of its size ------------------------------------------------------------


def test_a_size_in_decibels_is_said_alike_everywhere_in_a_finding():
    found = SpecifyFinding.of('extreme_response_over_service', measured=2.7149, unit='dB',
                              measure='over the highest response in service', limit=1.0,
                              effect='The test reaches a response 2.71 dB above the highest.')
    assert ': 2.715 dB over' in found.name and found.measured == 2.7149
    assert ': 2.71 dB over' in found.in_words(found.name)
    assert set(re.findall(r'(\d\.\d+) dB', found.describe())) == {'2.71'}


@pytest.mark.parametrize(('given', 'against'), [
    ({'measured': 2.5, 'unit': 'dB', 'limit': 1.0}, 'against 1 dB'),
    ({'measured': 2.0, 'measure': 'records in all', 'limit': 3.0}, 'against 3'),
    ({'measured': 9.0, 'unit': '%', 'limit': 5.0}, 'against 5 %'),
    ({'measured': 9.0, 'unit': 'm/s**2', 'limit': 5.0}, 'against 5 m/s²')])
def test_what_a_size_is_held_against_has_its_unit(given, against):
    found = SpecifyFinding.of('gap', effect='One.', **given)
    assert f', {against}. One.' in found.describe()
    assert found.in_words(found.name).endswith(against)
    assert found.name.endswith(f'against {given["limit"]:g}'), 'an acceptance goes by this'


def test_an_open_finding_is_shown_with_the_unit_and_accepted_by_its_name(walk):
    walk.open(flights()).begin('random', WEIGHED)
    walk.do('screen_data')
    made, _views = walk.do('reduce_data')
    walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]), low=20.0, high=800.0,
            keep=True)
    held = [row for row in walk.open_findings() if 'against' in row['Finding']]
    assert held
    for row in held:
        # a unit that is a symbol is given again, and one that is words is said once
        assert re.search(r'against [\d.e+-]+', row['Shown']), row['Shown']
        assert not re.search(r'\b([a-z]{4,})\b.*, against [\d.e+-]+ \1', row['Shown'])
    few = next(row for row in held if 'records' in row['Finding'])
    walk.do('accept_derivation_finding', finding=few['Finding'], by='A. Person', text='Seen.')
    assert few['Id'] not in [row['Id'] for row in walk.open_findings()]


def test_derive_specification_says_the_channels_it_pooled(three_flights):
    """In its preview, in a run outside a derivation and in the title of what it made."""
    project, given = three_flights
    asked = {'source': given['source'], 'max_breakpoints': 12, 'dof': '104Z+'}
    looked = mimo.run(project, 'project.derive_specification', **asked, keep=False)
    assert 'were pooled into one limit: ' in str(looked)
    made = mimo.run(project, 'project.derive_specification', **asked)
    assert 'were pooled into one limit: ' in str(made)
    assert ' channels of ' in made[0]['title']
