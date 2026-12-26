"""The operations on a service life: its events and sources, a derivation from it, issuing a
revision, replaying it, and what an agent may do of that."""

from __future__ import annotations

import asyncio
import re

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.data import HARDWARE, SIM, Psd
from hertzforge.core.derivation import findings, open_findings
from hertzforge.core.environment import content_hash
from hertzforge.core.geometry import Geometry
from hertzforge.report import derivation as told
from hertzforge.service import acting, action_table, agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .specify_requests import made_since

OPS = {op.id: op for op in OPERATIONS}
DERIVE = 'project.derive_specification'


def flight(level, label=HARDWARE, count=3):
    f = np.arange(20.0, 2001.0, 5.0)
    psd = Psd(f, [level * 10 ** (0.1 * k) * np.ones(f.size) for k in range(count)],
              response_dof=['1Z+'] * count, ordinate_dim='acceleration**2/frequency',
              ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
    return psd


def run(project, op_id, agent=None, **given):
    op = OPS[op_id]
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()})
    return acting.running_as(agent, op.run, project, values)


def request(project, monkeypatch, agent=None):
    """A connection to the service with `project` open, and a call of its `op.run`."""
    from types import SimpleNamespace

    from hertzforge.service.server import Connection, Service

    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)
    connection.agent = None if agent is None else SimpleNamespace(name=agent)

    async def still(_op):
        return None

    monkeypatch.setattr(connection, 'heartbeat', still)

    def call(params):
        try:
            return asyncio.run(connection.project_op(params))
        finally:
            connection.service.close()
    return call


@pytest.fixture
def project():
    p = Project('Service')
    p.add('Flight 1', flight(1.0))
    p.add('Flight 2', flight(2.0))
    p.add('Model', flight(4.0, SIM))
    run(p, 'project.new_environment', name='Life', title='Carriage Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0,
        occurrences=10, location='Bay 1')
    for source, kind in (('Flight 1', 'field'), ('Flight 2', 'lab')):
        run(p, 'project.add_environment_source', event='Cruise', source=source, source_class=kind)
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


def unscreened(name):
    """The finding on a record nobody screened."""
    return (f'Record not screened ({name}): Nobody looked for faults in it: a spike or a clipped '
            'stretch in it is in the specification')


def derived(project, agent=None, more='Flight 2', **given):
    before = dict(project)
    views = run(project, DERIVE, agent, source='Flight 1', more=more, derivation='Record',
                **given)
    (added,) = made_since(project, before)
    return added, views


def test_a_life_is_built_edited_and_listed(project, validate):
    life = project['Life']
    (view,) = run(project, 'project.edit_environment_event', event='Cruise', occurrences=12)
    wire_views([view], validate)
    assert life.event('Cruise')['occurrences'] == 12
    assert life.event('Cruise')['location'] == 'Bay 1', 'what is left alone stays'
    run(project, 'project.edit_environment_event', event='Cruise', clear_location=True)
    assert life.event('Cruise')['location'] == ''
    with pytest.raises(ProtocolError, match='nothing was given'):
        run(project, 'project.edit_environment_event', event='Cruise')
    run(project, 'project.remove_environment_source', event='Cruise', name='Flight 2')
    assert [s['object'] for s in life.event('Cruise')['sources']] == ['Flight 1']
    run(project, 'project.add_environment_event', event='Landing', kind='shock', duration_s=0.02)
    coming, issued = run(project, 'project.plan_specifications')
    wire_views([coming, issued], validate)
    assert [row[0] for row in coming['rows']] == ['Cruise', 'Landing']
    assert coming['rows'][1][-1] == 'it has no sources' and issued['rows'] == []
    run(project, 'project.remove_environment_event', event='Landing')
    assert len(life.events) == 1


def test_a_script_of_the_session_builds_the_same_life(project):
    lines = [line for line in project.journal if 'add_event' in line or 'new_environment' in line]
    again = Project()
    for line in lines:
        exec(line, {'project': again})                  # noqa: S102 (the journal is a script)
    assert [e['name'] for e in again['Life'].events] == ['Cruise']


def test_several_sources_are_read_as_one_set_and_recorded(project, validate):
    added, views = derived(project, margin_db=3.0, statistic='envelope')
    wire_views(views, validate)
    assert [s['role'] for s in views[0]['series']].count('measured') == 6
    # the envelope of both flights, not of the first
    top = 2.0 * 10 ** 0.2 * 10 ** 0.3
    assert project[added].ordinate.max() == pytest.approx(top, rel=1e-6)
    (step,) = project['Record'].steps
    assert (step['stage'], step['operation']) == ('combine', DERIVE)
    assert [entry['name'] for entry in step['reads']] == ['Flight 1', 'Flight 2']
    assert step['produced'][0]['name'] == added
    assert 'derivation' not in step['params']
    assert step['chosen']['margin_db'] == {'by': 'person'}
    assert step['chosen']['coverage'] == {'by': 'default'}


@pytest.mark.parametrize(('agent', 'who'), [
    (None, {'by': 'person'}), ('helper', {'by': 'agent', 'name': 'helper'})])
def test_a_default_that_was_sent_was_chosen_and_one_left_out_was_not(project, monkeypatch, agent,
                                                                     who):
    """Through a request, as a client makes one: only there is what was sent known."""
    op = request(project, monkeypatch, agent)
    defaults = {p.name: p.default for p in OPS[DERIVE].params}
    params = {'source': 'Flight 1', 'derivation': 'Record', 'margin_db': defaults['margin_db'],
              'statistic': defaults['statistic'], 'confidence': 0.9}
    op({'op': DERIVE, 'params': params})
    (step,) = project['Record'].steps
    assert step['params']['margin_db'] == defaults['margin_db']
    sent = {name for name, by in step['chosen'].items() if by == who}
    assert sent == {'source', 'margin_db', 'statistic', 'confidence'}
    assert all(by == {'by': 'default'} for name, by in step['chosen'].items()
               if name not in sent)
    assert step['params']['coverage'] == defaults['coverage'], 'left out, and still recorded'


def test_a_step_is_not_recorded_from_params_that_do_not_say_what_was_sent(project):
    with pytest.raises(TypeError, match='what was sent'), \
            env.step_of(project, DERIVE, {'derivation': 'Record'}, 'combine', {}):
        pass


def test_lengths_typed_in_other_units_keep_what_was_sent():
    from hertzforge.service import display_units
    from hertzforge.service.descriptors import Operation, Param

    op = Operation('a.b', 'A', 'specify', '', (
        Param('size', 'Size', 'number', default=1.0, length=True),
        Param('count', 'Count', 'integer', default=2)), (), lambda *_: [])
    values = op.resolve({'size': 1.0})
    scaled = display_units.typed_lengths(op.params, values, 'in-slinch-lbf-s', None)
    assert scaled['size'] == pytest.approx(0.0254) and values['size'] == 1.0
    assert scaled.given == {'size'}


def test_a_result_of_several_sources_is_simulated_when_any_is(project):
    measured, _ = derived(project)
    assert project[measured].source == HARDWARE
    mixed, _ = derived(project, more='Flight 2\nModel')
    assert project[mixed].source == SIM


def test_one_source_outside_a_derivation_records_nothing(project):
    view, _count = run(project, DERIVE, source='Flight 1')
    assert view['title'].endswith('over 3 records of Flight 1')
    assert project['Record'].steps == []


@pytest.mark.parametrize(('given', 'said'), [
    ({'more': 'Nothing'}, 'no object'), ({'more': 'Life'}, 'not a set of PSDs'),
    ({'more': 'Flight 1'}, 'named twice'),
    ({'more': 'Flight 2', 'more_records': '1\n2'}, 'records are said for 2')])
def test_a_set_that_cannot_be_read_is_refused_and_not_recorded(project, given, said):
    with pytest.raises(ProtocolError, match=said):
        run(project, DERIVE, source='Flight 1', derivation='Record', **given)
    assert project['Record'].steps == []


def test_the_records_of_each_source_are_its_own(project):
    _added, views = derived(project, records='1-2', more_records='3')
    measured = [s['name'] for s in views[0]['series'] if s['role'] == 'measured']
    assert [name.split(',')[0] for name in measured] == ['Flight 1', 'Flight 1', 'Flight 2']


def test_a_weight_the_event_states_is_applied_and_said(project):
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', weight=0.5)
    _added, views = derived(project, more='Model')
    (step,) = project['Record'].steps
    for said in (views[1]['rows'][0]['value'], step['note']):
        assert 'Weighted as the event states: Flight 1 1, Model 0.5.' in said
    assert step['params']['weights'] == 'Flight 1: 1.0\nModel: 0.5\n'
    # the largest record is the largest whatever it weighs, so it waits for a person
    with pytest.raises(ProtocolError, match='the largest whatever it weighs') as waits:
        derived(project, more='Model', statistic='envelope')
    assert len(project['Record'].steps) == 1
    run(project, 'project.accept_derivation_finding', derivation='Record',
        finding=str(waits.value.message).split('"')[1], by='A. Person')
    derived(project, more='Model', statistic='envelope')
    assert 'terms_not_applied' in str(project['Record'].steps[0]['quality'])


def test_a_replay_matches_and_then_names_the_changed_source(project, validate):
    derived(project)
    before = list(project)
    views = run(project, 'project.replay_derivation')
    wire_views(views, validate)
    assert views[0]['rows'][0]['status'] == 'pass' and list(project) == before
    project['Flight 2'].ordinate[:] *= 2.0
    result, inputs, steps = run(project, 'project.replay_derivation')
    assert result['rows'][0]['status'] == 'warn'
    assert [row[:2] for row in inputs['rows']] == [['Flight 1', 'As recorded'],
                                                  ['Flight 2', 'Changed']]
    assert steps['rows'][0][3] == 'Differs'
    assert 'limit abort lower at [0, 0]: it was' in (
        steps['rows'][0][steps['columns'].index('Why')])


def test_a_replay_says_the_tolerance_it_held_to(project, validate):
    derived(project)
    project['Flight 2'].ordinate[:] *= 1.0 + 1e-12
    views = run(project, 'project.replay_derivation')
    wire_views(views, validate)
    result, inputs, steps = views
    assert result['rows'][0]['status'] == 'pass' and '1e-09' in result['rows'][0]['value']
    assert [row[1] for row in inputs['rows']] == [
        'As recorded', 'Same within 1e-09, by the sums over all its values']
    assert steps['rows'][0][3] == 'Same within tolerance'
    assert float(steps['rows'][0][4]) == pytest.approx(1e-12, rel=0.1)
    assert run(project, 'project.replay_derivation', tolerance=0.0)[0]['rows'][0]['status'] == 'warn'


def test_a_person_issues_and_the_revision_is_listed(project, validate):
    added, _ = derived(project)
    accept_no_check(project)
    views = run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    wire_views(views, validate)
    assert project['Record'].revision == 'A'
    assert project['Record'].event_held['occurrences'] == 10
    assert views[2]['rows'][0][:4] == [added, 'Cruise', 'A', added]
    assert views[2]['rows'][0][-1] == 'As issued'
    with pytest.raises(ProtocolError, match='was issued as revision A'):
        run(project, DERIVE, source='Flight 1', derivation='Record')
    assert len(project.specifications) == 1, 'refused before it ran'


def test_an_agent_is_refused_issue(project):
    derived(project)
    with pytest.raises(ProtocolError, match='project.issue_derivation is a person') as error:
        agent_levels.admit(agent_levels.RUN, 'helper', 'op.run',
                           {'op': 'project.issue_derivation'}, True)
    assert error.value.reason == 'person_only'
    with pytest.raises(ProtocolError, match='person\'s alone'):
        run(project, 'project.issue_derivation', 'helper', by='A. Person')
    assert not project['Record'].frozen


def test_a_person_accepts_a_finding_and_the_report_has_it(project, validate):
    derived(project)
    accept = 'project.accept_derivation_finding'
    seen = 'Cannot be screened (Flight 2): It has no time history to look for faults in'
    views = run(project, accept, finding=seen, by='A. Person', text='All there were.')
    wire_views(views, validate)
    assert views[0]['rows'][0][:2] == [seen, 'A. Person']
    assert f"project['Record'].accept({seen!r}, 'A. Person'" in project.journal[-1]
    for given in ({'finding': ' ', 'by': 'A. Person'}, {'finding': seen, 'by': ''}):
        with pytest.raises(ProtocolError, match='names the finding and the person'):
            run(project, accept, **given)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    (held, unchecked) = told.content(project['Record'], project['Life'], project)['acceptances']
    assert unchecked['finding'].startswith('No check was made')
    assert (held['finding'], held['by'], held['text']) == (
        seen, 'A. Person', 'All there were.')
    with pytest.raises(ProtocolError, match='was issued and does not change'):
        run(project, accept, finding='Another', by='A. Person')


def test_an_agent_is_refused_an_acceptance(project):
    accept = 'project.accept_derivation_finding'
    with pytest.raises(ProtocolError, match=f'{accept} is a person') as error:
        agent_levels.admit(agent_levels.RUN, 'helper', 'op.run', {'op': accept}, True)
    assert error.value.reason == 'person_only'
    with pytest.raises(ProtocolError, match='person\'s alone'):
        run(project, accept, 'helper', finding='Few averages', by='A. Person')
    with pytest.raises(ProtocolError, match='only computes'):
        env.run_operation(project, accept, {'finding': 'x', 'by': 'A. Person'})
    assert project['Record'].acceptances == []


def test_what_an_agent_chose_is_said_and_approved_by_who_issues(project):
    derived(project, agent='helper', margin_db=6.0)
    chosen = project['Record'].steps[0]['chosen']
    assert chosen['margin_db'] == {'by': 'agent', 'name': 'helper'}
    assert chosen['coverage'] == {'by': 'default'}
    with pytest.raises(ProtocolError, match='Margin in step 1'):
        run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person', approve_agent=True)
    assert project['Record'].steps[0]['chosen']['margin_db']['approved_by'] == 'A. Person'


@pytest.mark.parametrize('claim', ['"person"', '"default"', '{"by": "default"}', '{"by": "agent", "approved_by": "A. Person"}',
                                   '{"by": "agent", "name": "other"}', '3'])
def test_an_agent_may_not_say_who_chose(project, claim):
    given = {'derivation': 'Record', 'stage': 'screen', 'operation': 'a.b',
             'params': '{"x": 1}'}
    with pytest.raises(ProtocolError, match='may not say who chose x'):
        run(project, 'project.add_derivation_step', 'helper', chosen=f'{{"x": {claim}}}', **given)
    assert project['Record'].steps == []
    run(project, 'project.add_derivation_step', 'helper', **given)
    assert project['Record'].steps[0]['chosen']['x'] == {'by': 'agent', 'name': 'helper'}


def test_a_replay_only_computes(project, tmp_path):
    path = tmp_path / 'out.csv'
    for op_id, params in (('project.save_as', {'path': str(path)}),
                          ('project.replay_derivation', {}), ('project.issue_derivation', {})):
        with pytest.raises(ProtocolError, match='only computes'):
            env.run_operation(project, op_id, params)
    with pytest.raises(KeyError):
        env.run_operation(project, 'no.such', {})
    with pytest.raises(ProtocolError) as error:
        acting.running_as('helper', env.run_operation, project, 'project.import_text',
                          {'path': '/etc/hosts'})
    assert error.value.reason == 'path_outside_data_root'
    assert not path.exists()


def offered(project, *objects, **picked):
    """The rows of the selection that can run, by id."""
    out = projects.actions(projects.OpenProject(project), {
        'objects': list(objects), 'records': picked.get('records', {}), 'part': None})
    return {row['id']: row for row in out['table']['rows'] if row['ready']}


def test_several_spectra_picked_are_offered_one_derivation(project):
    row = offered(project, 'Flight 1', 'Record', 'Flight 2',
                  records={'Flight 2': [0, 2]})[DERIVE]
    assert row['fill'] == {'source': 'Flight 1', 'more': 'Flight 2', 'records': '',
                           'more_records': '1, 3', 'derivation': 'Record'}
    # one left in the form from another time is not a step of what is picked now
    assert offered(project, 'Flight 1', 'Flight 2')[DERIVE]['fill']['derivation'] == ''
    assert DERIVE in offered(project, 'Flight 1')
    op = OPS[DERIVE]
    assert action_table._spectra_row(op, ['A', 'B'], ['psd', 'srs'], {}) is None


def test_a_life_and_a_record_are_offered_what_acts_on_them(project):
    assert {'project.add_environment_event', 'project.edit_environment_event',
            'project.remove_environment_event', 'project.plan_specifications',
            'project.start_derivation'} <= set(offered(project, 'Life'))
    assert 'project.add_environment_source' in offered(project, 'Life', 'Flight 1')
    assert {'project.issue_derivation', 'project.replay_derivation'} \
        <= set(offered(project, 'Record'))


def test_the_report_says_what_the_record_does(project):
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model')
    added, _ = derived(project, agent='helper', more='Flight 2\nModel', margin_db=6.0)
    project.append_step('Record', 'check_issue', 'any.check', {'limit': 3}, {'limit': 'person'},
                        [added], references=['A standard, 2nd edition'])
    project['Record'].accept('Few averages', 'A. Person', 'All there were.')
    with pytest.raises(ValueError, match='issue it first'):
        told.content(project['Record'])
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person', specification=added,
        approve_agent=True)
    # an edit after the issue is not what was issued
    run(project, 'project.edit_environment_event', event='Cruise', occurrences=99)
    held = told.content(project['Record'], project['Life'], project)
    assert held['title']['environment'] == 'Carriage Life'
    assert held['title']['occurrences'] == 10 and held['title']['simulated'] == ['Model']
    assert [(i['name'], i['class'], i['label'], i['records']) for i in held['inputs']] == [
        ('Flight 1', 'field', HARDWARE, 3), ('Flight 2', 'lab', HARDWARE, 3),
        ('Model', 'model', SIM, 3)]
    assert {(c['param'], c['by']) for c in held['choices']} >= {('margin_db', 'agent'),
                                                               ('limit', 'person')}
    assert 'coverage' in {c['param'] for c in held['defaults']}
    # the statistic's own source, then the reference the later step gives
    assert held['references'] == [('NASA-STD-7001C (2026), 4.5.2 (the maximum expected flight level); SMC-S-016 '
                                  '(2014), 3.27 (the maximum predicted environment, random vibration) and 3.51 (the '
                                  'statistic, not its fixed 4.9 dB)'),
                                  'A standard, 2nd edition']
    assert any(each.startswith('No step was recorded of: Screen, ') for each in held['limits'])
    assert held['reproduce']['sha256'] == project['Record'].seal
    report = project[project.generate_report('specify', name='Report')]
    text = '\n'.join(b['text'] for b in report.blocks if b['kind'] == 'text')
    for said in ('Revision A', 'Simulated data is in it: `Model`', project['Record'].seal,
                 'approved by `A. Person`', 'Few averages', 'A standard, 2nd edition'):
        assert said in text, said


QUALITY = {'record': 'Flight 1', 'channels': ['1Z+'], 'share_used': 0.625, 'share_valid': 0.7,
           'frames': 40, 'frames_unmasked': 64, 'equivalent_frames': 22.0,
           'repairs': [{'kind': 'fill', 'channel': '1Z+', 'samples': 12}],
           'bands_not_valid': {'1Z+': [[20.0, 35.0]]}, 'notes': ['A cable moved.']}
PRESET = {'name': 'P95/50', 'reference': 'A handbook, 3rd edition', 'sets': {'coverage': 0.95}}


def specification(points=3, channels=2, **limits):
    from hertzforge.core.data import Specification

    level = np.full((channels, points), 9.80665 ** 2)
    spec = Specification(
        np.linspace(20.0, 2000.0, points), level,
        response_dof=[f'{k + 1}Z+' for k in range(channels)],
        reference_dof=[f'{k + 1}Z+' for k in range(channels)],
        ordinate_dim='acceleration**2/frequency', ordinate_unit='g**2/Hz',
        **{name: factor * level for name, factor in limits.items()})
    spec.source = HARDWARE
    return spec


def issued(project, spec, **said):
    """`spec` issued from a derivation of three steps, the first saying `said`."""
    project.add('Spec', spec)
    project.append_step('Record', 'reduce', 'any.reduce', {}, {}, ['Flight 1'], ['Flight 2'],
                        **said)
    project.append_step('Record', 'combine', 'any.combine', {'coverage': 0.95},
                        {'coverage': 'person'}, ['Flight 2'], [])
    project.append_step('Record', 'margin_duration', 'any.margin', {'margin_db': 3.0},
                        {'margin_db': 'person'}, ['Flight 2'], ['Spec'])
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    return project['Record']


def test_the_report_says_what_the_records_were_worth_and_the_presets(project):
    record = issued(project, specification(), quality=[QUALITY], presets=[PRESET])
    held = told.content(record, project['Life'], project)
    (source,) = held['inputs']
    assert source['share_used'] == 0.625
    assert held['quality'] == [{'step': 1, 'operation': 'any.reduce', **QUALITY}]
    assert held['presets'] == [{'step': 1, 'operation': 'any.reduce', **PRESET}]
    assert held['references'] == ['A handbook, 3rd edition']
    assert 'Some bands are not valid, and Data Quality says which: `Flight 1`.' in held['limits']
    assert 'No source file is recorded for: `Flight 1`.' in held['limits']
    assert not any('not recorded for step' in each for each in held['limits'])
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    for said in ('62.5 % of the record used', '40 frames averaged of 64, worth 22 independent',
                 'repair `fill` of `1Z+`, 12 samples changed', 'A cable moved',
                 '`1Z+` not valid from 20 to 35 Hz', 'A handbook, 3rd edition'):
        assert said in text, said


def test_a_step_that_says_nothing_of_its_quality_is_a_limit(project):
    held = told.content(issued(project, specification()), project['Life'], project)
    assert any('not recorded for step 1.' in each for each in held['limits'])
    assert 'quality' not in project['Record'].steps[0] and 'presets' not in \
        project['Record'].steps[0]


@pytest.mark.parametrize('wrong', [{'share_used': 0.5}, {'record': 'Flight 2'},
                                   {'record': 'Flight 1', 'share_used': 62.5}])
def test_a_quality_names_a_record_read_and_its_share_is_a_share(project, wrong):
    with pytest.raises(ValueError, match='quality entry|from 0 to 1'):
        project.append_step('Record', 'reduce', 'any', {}, {}, ['Flight 1'], quality=[wrong])
    with pytest.raises(ValueError, match='a preset is'):
        project.append_step('Record', 'reduce', 'any', {}, {}, presets=[{'name': 'P95/50'}])
    assert project['Record'].steps == []


def test_a_rename_and_a_save_keep_a_steps_quality(project, tmp_path):
    from hertzforge.io import native

    project.append_step('Record', 'reduce', 'any', {}, {}, ['Flight 1'], quality=[QUALITY],
                        presets=[PRESET])
    project.rename('Flight 1', 'First Flight')
    back = native.load(project.save(str(tmp_path / 'kept.hforge')))['Record']
    assert back.steps[0]['quality'] == [{**QUALITY, 'record': 'First Flight'}]
    assert back.steps[0]['presets'] == [PRESET]


def test_an_operation_records_the_quality_it_gives_its_step(project):
    values = OPS['project.derive_specification'].resolve(
        {'derivation': 'Record', 'source': 'Flight 1'},
        objects={name: projects.kind_of(obj) for name, obj in project.items()})
    with env.step_of(project, 'any.reduce', values, 'reduce', {'source': ['Flight 1']}) as step:
        step.quality.append({**QUALITY, 'share_used': np.float64(0.625)})
        step.presets.append(PRESET)
    (kept,) = project['Record'].steps
    assert (kept['quality'], kept['presets']) == ([QUALITY], [PRESET])


def test_the_files_a_source_came_from_are_named(project, tmp_path):
    path = tmp_path / 'flight_1.dat'
    path.write_bytes(b'counts')
    project.index_file(str(path), holds='3 records', objects=['Flight 1'])
    project.provenance['Flight 2'] = {'verb': 'scale', 'source': 'Flight 1', 'params': {}}
    project.append_step('Record', 'reduce', 'any', {}, {}, ['Flight 2'])
    record = issued(project, specification())
    first, second = sorted(told.content(record, None, project)['inputs'],
                           key=lambda each: each['name'])
    assert [(f['name'], f['through']) for f in first['files']] == [('flight_1.dat', None)]
    assert [(f['name'], f['through']) for f in second['files']] == [('flight_1.dat', 'Flight 1')]
    limits = told.content(record, None, project)['limits']
    assert 'Not checked again since it was read: `flight_1.dat`.' in limits
    # an object that is not what was read says nothing of files
    project['Flight 1'].ordinate[0, 0] *= 2.0
    changed = told.content(record, None, project)
    assert [each['files'] for each in changed['inputs'] if each['name'] == 'Flight 1'] == [[]]
    assert any(each.startswith('Not in the project as it was read') and 'Flight 1' in each
               for each in changed['limits'])


def test_the_one_page_holds_the_table_the_plot_and_the_hash(project):
    record = issued(project, specification(abort_lower=0.5, abort_upper=2.0), presets=[PRESET])
    page = told.sheet(record, project['Life'], project)
    assert page['table']['columns'] == ['Channel', 'Frequency (Hz)', 'Level', 'Unit',
                                        'Abort low', 'Abort high']
    # two channels held to one level are one set of rows, in g
    assert [row[0] for row in page['table']['rows']] == ['1Z+, 2Z+'] * 3
    assert page['table']['rows'][0][1:3] == pytest.approx([20.0, 1.0])
    assert page['table']['rows'][0][4:] == pytest.approx([0.5, 2.0])
    # drawn in the units the page is, as the table is; its limits said by their dash
    assert {key: page['plot'][key] for key in ('source', 'limits')} == {
        'source': 'Spec', 'limits': ['abort limits dotted']}
    assert [each['label'] for each in page['plot']['panels']] == ['1Z+', '2Z+']
    assert [(s['param'], s['value']) for s in page['statistic'] + page['margin']] == [
        ('coverage', 0.95), ('margin_db', 3.0)]
    assert (page['duration_s'], page['occurrences']) == (60.0, 10)
    assert page['sha256'] == record.seal and page['marks'] == [
        ('No simulated data or inherited tables or model predictions in it: every source and '
        'step says so')]
    # more points than a page holds, or another specification of the name, is said
    assert told.sheet(record, None, project, rows=2)['table']['rows'] == []
    assert 'more than a page holds' in told.sheet(record, None, project, rows=2)['table']['why']
    assert 'not in the project as it was issued' in told.sheet(record)['table']['why']


def test_the_one_page_is_marked_for_simulated_and_inherited_data(project):
    project['Flight 1'].source = SIM
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='table')
    project.append_step('Record', 'sources', 'any', {}, {}, ['Model'])
    (changed,) = [each[1] for each in findings(
        project, project['Record'], project['Life'], project['Life'].event('Cruise'))]
    project['Record'].accept(changed, 'A. Person')
    marks = told.sheet(issued(project, specification()), None, project)['marks']
    # Flight 1 is not what the event listed any more, so nothing says what it is
    assert marks == ['Simulated data is in it: `Model`, `Flight 1`',
                     ('Inherited tables are in it: `Model`. Whether more is, is not recorded: '
                     '`Flight 1` does not say'),
                     ('Model predictions: not recorded whether any is in it: `Flight 1` does not '
                     'say')]


ABSENT = 'every source and step says so'


def test_a_step_that_names_no_source_is_not_said_to_be_free_of_simulated_data(project):
    """The specification is simulated and says so, and the step that made it recorded nothing it
    read: the report may not say that no simulated data is in it."""
    spec = specification()
    spec.source = SIM
    project.add('Spec', spec)
    project.append_step('Record', 'combine', 'any.combine', {}, {}, [], ['Spec'])
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    held = told.content(project['Record'], project['Life'], project)
    assert held['title']['simulated'] == ['Spec']
    assert 'What it read is not recorded for step 1.' in held['limits']
    marks = told.sheet(project['Record'], None, project)['marks']
    assert marks[0] == ('Simulated data is in it: `Spec`. Whether more is, is not recorded: '
                        'step 1 does not say what it read')
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    assert ABSENT not in text and 'step 1 does not say what it read' in text


def test_nothing_is_said_to_be_absent_that_something_leaves_open(project):
    """One thing at a time that does not say: an unlabeled specification, a step with no reads, a
    simulated source of the event that no step names, an event with no sources."""
    def marks(spec, reads):
        fresh = Project('Other')
        for name in ('Flight 1', 'Flight 2', 'Model', 'Life'):
            fresh.add(name, project[name])
        fresh.start_derivation('Life', 'Cruise', 'Record')
        fresh.add('Spec', spec)
        fresh.append_step('Record', 'combine', 'any', {}, {}, reads, ['Spec'])
        accept_no_check(fresh)
        for each in findings(fresh, fresh['Record'], fresh['Life'], fresh['Life'].event('Cruise')):
            assert each[1].startswith('Not a source of the event'), 'only where none is listed'
            fresh['Record'].accept(each[1], 'A. Person')
        fresh.issue_derivation('Record', 'A. Person')
        fresh['Life'].specifications.clear()
        return told.sheet(fresh['Record'], None, fresh)['marks']

    assert ABSENT in marks(specification(), ['Flight 1'])[0]
    unlabeled = specification()
    unlabeled.source = None
    assert 'the specification does not say' in marks(unlabeled, ['Flight 1'])[0]
    assert not any(ABSENT in each for each in marks(specification(), []))
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='field')
    # a source that is only listed is not in what was issued, and is still said
    unread = marks(specification(), ['Flight 1'])
    assert unread[0] == ('Simulated data: none in it. `Model` is a source of the event, and no '
                         'step read it')
    assert any('`Model`' in each and 'not recorded' in each for each in marks(specification(), []))
    project['Life'].events[0]['sources'].clear()
    assert 'the event lists no sources' in marks(specification(), ['Flight 1'])[0]


@pytest.mark.parametrize('later', ['comment', 'gone', 'source'])
def test_a_mark_is_what_the_source_was_when_it_was_read(project, later):
    """Classed as a lab's and inherited by its comment alone, then edited or taken away."""
    project['Model'].source = HARDWARE
    project['Model'].comment = ['inherited table: an older program'] * 3
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='lab')
    project.append_step('Record', 'sources', 'any', {}, {}, ['Model'])
    (read,) = project['Record'].steps[0]['reads']
    assert (read['class'], read['inherited'], read['predicted']) == ('lab', True, False)
    record = issued(project, specification())
    before = told.sheet(record, None, project)['marks']
    assert before[0] == 'Inherited tables are in it: `Model`'
    if later == 'comment':
        project['Model'].comment = [''] * 3
    elif later == 'gone':
        project.remove('Model')
    else:
        project['Life'].remove_source('Cruise', 'Model')
    assert told.sheet(record, None, project)['marks'] == before
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    assert 'lab, measured, an inherited table' in text


def test_what_a_source_was_computed_from_gives_it_its_marks(project):
    """A result has a comment of its own; the prediction it was made from says what it is."""
    project['Model'].comment = ['model prediction: S'] * 3
    project['Model'].source = HARDWARE
    made = project.derive_specification(['Model'], margin_db=3.0)
    run(project, 'project.add_environment_source', event='Cruise', source=made,
        source_class='lab')
    source = project['Life'].event('Cruise')['sources'][-1]
    assert source['predicted'] and not source['inherited']


def test_a_sine_and_a_shock_have_a_table_and_a_waveform_says_why_not(project):
    from hertzforge.core.data import ShockSpecification
    from hertzforge.core.sine import SineSweepSpecification, SineTone
    from hertzforge.units import DEFAULT_SYSTEM

    sine = SineSweepSpecification(
        [SineTone(name, 0.0, [10.0, 100.0], [[9.80665], [9.80665]], [0], [10.0])
         for name in ('A', 'B')], ['1Z+'], ordinate_unit='m/s**2')
    rows = told._table(sine, DEFAULT_SYSTEM, 24)['rows']
    assert [row[0] for row in rows] == ['1Z+ (A), 1Z+ (B)'] * 2 and rows[0][2] == pytest.approx(1.0)
    shock = ShockSpecification.from_breakpoints([10.0, 100.0], [10.0, 100.0], '1Z+', q=10.0,
                                                ordinate_unit='g', abort=(-3.0, 6.0))
    held = told._table(shock, DEFAULT_SYSTEM, 100)
    assert held['rows'][0][1:4] == [pytest.approx(10.0), pytest.approx(10.0), 'g']


def test_both_lengths_are_in_the_report_and_its_page_draws_the_table(project):
    from hertzforge.report import _report_payload

    issued(project, specification(), quality=[QUALITY])
    name = project.generate_report('specify', name='Report')
    headings = [b['text'].split('\n')[0] for b in project[name].blocks if b['kind'] == 'text']
    # the sheets are last, a page each, so no other section leaves a page unfinished for one
    assert headings.index('## Derivation of `Spec`, Revision A') \
        < headings.index('## Specification Sheet: `Spec`, Revision A')
    drawn = _report_payload(project[name], project)['blocks']
    assert sum('>Frequency (Hz)</th>' in b.get('html', '') for b in drawn) == 1
    assert not any('tables' in b for b in drawn)


def test_the_sheet_is_on_a_printed_page_of_its_own(project):
    from hertzforge.report import _report_payload

    issued(project, specification())
    name = project.generate_report('specify', name='Report')
    drawn = _report_payload(project[name], project)['blocks']
    turned = [b['html'] for b in drawn if 'break-before: page' in b.get('html', '')]
    (sheet,) = turned
    assert 'Specification Sheet' in sheet
    assert not any('new_page' in b for b in drawn)


def test_a_project_with_no_derivation_reports_as_before(project):
    report = project[project.generate_report('specify', name='Report')]
    assert not any('Derivation of' in b.get('text', '') for b in report.blocks)


# ---- the stages ------------------------------------------------------------------------------


def stage_rows(project, agent=None, **given):
    """What the operation says: {stage: its row by heading}, and the other tables' rows."""
    said = run(project, 'project.derivation_stages', agent, **given)
    tables = [[dict(zip(view['columns'], row, strict=True)) for row in view['rows']]
              for view in said]
    return {row['Stage']: row for row in tables[0]}, *tables[1:]


def test_the_stages_of_an_event_before_any_derivation(project, validate):
    wire_views(run(project, 'project.derivation_stages', environment='Life', event='Cruise'),
               validate)
    stages, waiting, *_rest = stage_rows(project, environment='Life', event='Cruise')
    assert list(stages) == ['Sources', 'Screen', 'Reduce', 'Combine', 'Shape',
                            'Margin and duration', 'Check and issue']
    assert stages['Sources']['State'] == 'In work'
    assert stages['Sources']['Summary'] == '2 sources: Flight 1, Flight 2'
    assert {row['State'] for name, row in stages.items() if name != 'Sources'} == {'Not started'}
    assert waiting == []
    for given in ({}, {'environment': 'Life'}, {'derivation': 'Record', 'event': 'Cruise'}):
        with pytest.raises(ProtocolError, match='environment and'):
            run(project, 'project.derivation_stages', **given)
    with pytest.raises(ProtocolError, match='has no event'):
        run(project, 'project.derivation_stages', environment='Life', event='Climb')


def test_the_stages_follow_the_record_to_its_issue(project, validate):
    added, _ = derived(project, margin_db=3.0)
    wire_views(run(project, 'project.derivation_stages', derivation='Record'), validate)
    stages, waiting, steps, chosen, became, *_rest = stage_rows(project, derivation='Record')
    assert [row['Step'] for row in became if row['Object'] == row['Of']] == [''] * len(became)
    assert [stages[name]['State'] for name in ('Sources', 'Screen', 'Combine', 'Shape')] == [
        'Done', 'Not started', 'In work', 'Not started']
    assert stages['Combine']['Summary'] == f'Derive Specification made {added}'
    assert [row['Finding'] for row in waiting] == [f'No check was made of {added}']
    assert [step['Done'] for step in steps] == ['Derive Specification']
    who = {row['Parameter']: (row['Value'], row['Chosen by']) for row in chosen}
    assert who['Margin'] == ('3.0', 'PERSON') and who['Coverage'][1] == 'DEFAULT'
    assert next(row['Param'] for row in chosen if row['Parameter'] == 'Margin') == 'margin_db'
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    stages, waiting, *_ = stage_rows(project, derivation='Record')
    assert stages['Check and issue']['State'] == 'Done'
    assert stages['Check and issue']['Summary'] == \
        'Not checked; Issued as revision A by A. Person'
    assert stages['Combine']['State'] == 'Done' and stages['Screen']['State'] == 'Not started'
    # an edit after the issue asks nothing of what was issued
    project['Flight 1'].ordinate[:] *= 2.0
    assert stage_rows(project, derivation='Record')[1] == []


def test_what_an_agent_chose_waits_for_a_person_and_is_then_approved(project):
    derived(project, agent='helper', margin_db=6.0)
    stages, waiting, _, chosen, *_ = stage_rows(project, 'helper', derivation='Record')
    assert stages['Check and issue']['State'] == 'Needs a person'
    assert stages['Check and issue']['Waiting'] == '2'
    unchecked, chose = waiting
    assert unchecked['Finding'].startswith('No check was made')
    assert 'step 1' in chose['Finding'] and 'Margin 6 dB' in chose['Finding']
    assert chose['Can be accepted'] == 'No'
    assert ('AGENT', 'helper') in {(row['Chosen by'], row['Name']) for row in chosen}
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person', approve_agent=True)
    _, waiting, _, chosen, *_ = stage_rows(project, derivation='Record')
    assert waiting == []
    assert ('APPROVED', 'A. Person') in {(row['Chosen by'], row['Name']) for row in chosen}


def test_the_status_says_that_a_person_who_chose_was_not_named(project):
    """In the words of the report, where nothing named the person; the record keeps `person`."""
    made, _views = derived(project, margin_db=6.0)
    run(project, 'project.add_derivation_step', derivation='Record', stage='margin_duration',
        operation='By hand', reads=made, produced=made)
    views = run(project, 'project.derivation_stages', derivation='Record')
    did, chosen = views[2], views[3]
    assert project['Record'].steps[0]['chosen']['margin_db'] == {'by': 'person'}
    assert ['PERSON', 'at the station, not named'] in [row[3:5] for row in chosen['rows']]
    assert {row[4] for row in chosen['rows'] if row[3] == 'DEFAULT'} == {''}
    assert 'Recorded by hand by a person at the station, not named' in str(did['rows'])
    accept_no_check(project)
    steps = run(project, 'project.issue_derivation', with_open=True, by='A. Person')[0]
    assert 'Margin (a person at the station, not named)' in str(steps['rows'])


def test_a_source_that_changed_waits_until_it_is_accepted_or_the_step_is_done_again(project,
                                                                                    validate):
    derived(project)
    project['Flight 1'].ordinate[:] *= 2.0
    stages, waiting, *_ = stage_rows(project, derivation='Record')
    assert stages['Sources']['State'] == stages['Combine']['State'] == 'Needs a person'
    # one change is one finding, with one action, beside that no check was made
    assert [row['Stage'] for row in waiting] == ['Sources', 'Check and issue']
    assert waiting[0]['Default action'] == 'Bring everything up to date'
    # the press answers it, so accepting it is not offered; a person can still do so by name
    assert [row['Can be accepted'] for row in waiting] == ['No', 'Yes']
    assert waiting[0]['Why it cannot be accepted'].startswith('Accept is not offered: ')
    for row in waiting:
        run(project, 'project.accept_derivation_finding', finding=row['Finding'],
            by='A. Person')
    assert stage_rows(project, derivation='Record')[1] == []
    entry = next(each for each in projects.summary(projects.OpenProject(project))['objects']
                 if each['name'] == 'Record')
    validate(entry, 'projectObject')
    assert [(each['finding'], each['by']) for each in entry['derives']['accepted']] \
        == [(each['finding'], 'A. Person') for each in project['Record'].acceptances], \
        'who accepted each is still said'
    # what was accepted was that change, not the next one
    project['Flight 1'].ordinate[:] *= 2.0
    assert len(stage_rows(project, derivation='Record')[1]) == 1
    run(project, 'project.remove_environment_source', event='Cruise', name='Flight 1')
    run(project, 'project.add_environment_source', event='Cruise', source='Flight 1',
        source_class='field')
    derived(project)
    # the change is answered, and the levels made of it are others, which nobody has checked
    row, = stage_rows(project, derivation='Record')[1]
    assert row['Finding'].startswith('No check was made of')


def test_a_specification_edited_outside_its_record_waits(project):
    added, _ = derived(project)
    run(project, 'project.scale_specification', specification=added, decibels=3.0)
    _, waiting, *_ = stage_rows(project, derivation='Record')
    assert [(row['Stage'], row['Finding'].split(' (')[0]) for row in waiting] == [
        ('Combine', f'{added} changed since step 1 made it'),
        ('Check and issue', f'No check was made of {added}')]
    assert waiting[0]['Can be accepted'] == 'No', 'issuing refuses it whatever was accepted'


def test_the_table_of_stages_offers_what_exists_and_leaves_no_specify_operation_out():
    assert tuple(env.STAGE_OPERATIONS) == env.STAGES
    offered_ids = [each.op for stage in env.STAGE_OPERATIONS.values() for each in stage]
    assert set(offered_ids) <= set(OPS)
    assert {op.id for op in OPERATIONS if op.workspace == 'specify'} - set(offered_ids) \
        == {'project.derivation_stages', 'project.run_all_stages'}, 'both are of every stage'
    by_hand = 'project.add_derivation_step'
    assert len([op for op in offered_ids if op != by_hand]) \
        == len({op for op in offered_ids if op != by_hand}), 'an operation is at one stage'
    kinds = {kind for stage in env.STAGE_OPERATIONS.values() for each in stage
             for kind in each.kinds or ()}
    assert kinds <= set(env.KINDS)


def test_the_operations_offered_go_by_the_kind_of_event(project):
    run(project, 'project.add_environment_event', event='Landing', kind='shock', duration_s=0.02)
    random, *_ = stage_rows(project, environment='Life', event='Cruise')
    shock, *_ = stage_rows(project, environment='Life', event='Landing')
    assert DERIVE in random['Combine']['Operations'].split(', ')
    assert DERIVE in shock['Combine']['Operations'].split(', ')
    assert 'project.fatigue' in random['Margin and duration']['Operations']
    assert 'project.fatigue' not in shock['Margin and duration']['Operations']


def test_the_summary_lists_the_events_and_what_a_record_derives(project, validate):
    said = {each['name']: each
            for each in projects.summary(projects.OpenProject(project))['objects']}
    validate(said['Life'], 'projectObject')
    validate(said['Record'], 'projectObject')
    (event,) = said['Life']['events']
    assert (event['name'], event['kind'], event['total_s']) == ('Cruise', 'random', 600.0)
    assert event['sources'][1] == {'object': 'Flight 2', 'class': 'lab', 'label': HARDWARE}
    # the unit is there where it is stated
    run(project, 'project.remove_environment_source', event='Cruise', name='Flight 2')
    (_events,) = run(project, 'project.add_environment_source', event='Cruise', source='Flight 2',
                     source_class='lab', unit='Vehicle 7')
    assert 'Flight 2 (lab, measured, unit Vehicle 7)' in str(_events['rows'])
    held = next(each for each in projects.summary(projects.OpenProject(project))['objects']
                if each['name'] == 'Life')
    validate(held, 'projectObject')
    assert held['events'][0]['sources'][1]['unit'] == 'Vehicle 7'
    assert said['Record']['derives'] == {'environment': 'Life', 'event': 'Cruise',
                                         'revision': None}


def test_what_the_specify_form_leaves_out_is_recorded_as_a_default(project, monkeypatch):
    """The params are the ones `ui/src/lib/app/specify.test.ts` holds that form to sending."""
    params = {'source': 'Flight 1', 'more': 'Flight 2', 'margin_db': 6, 'derivation': 'Record'}
    request(project, monkeypatch)({'op': DERIVE, 'params': params})
    chosen = project['Record'].steps[0]['chosen']
    # the sources are the event's own, every one: what the form opens with ticked
    assert {name for name, by in chosen.items() if by == {'by': 'person'}} == {'margin_db'}
    assert {by['by'] for name, by in chosen.items() if name != 'margin_db'} == {'default'}


def resealed(record):
    """The record with its margin changed and an acceptance added, sealed again by its reader."""
    import json

    from hertzforge.core.derivation import DerivationRecord

    held = json.loads(record.to_json())
    held['steps'][-1]['params']['margin_db'] = 0.0
    held['acceptances'].append({'finding': 'f', 'by': 'A. Person', 'text': '', 'at': ''})
    return DerivationRecord.from_json(json.dumps(held))


def now_column(project):
    return [row[-1] for row in run(project, 'project.plan_specifications')[1]['rows']]


def test_a_record_that_was_sealed_again_is_not_as_issued(project):
    issued(project, specification())
    assert now_column(project) == ['As issued']
    other = resealed(project['Record'])
    assert other.intact, 'by itself it cannot tell'
    project['Record'] = other
    assert now_column(project) == ['Its derivation is not the one issued']
    held = told.content(other, project['Life'], project)
    assert held['title']['listed'] is False
    assert held['limits'][0].startswith('The environment does not list this record')
    assert told.sheet(other, project['Life'], project)['marks'][0] == \
        'The environment does not list this record as one it issued'
    assert 'not at hand' in told.content(other, None, project)['limits'][0]
    with pytest.raises(ProtocolError, match='names who starts it'):
        run(project, 'project.start_derivation', event='Cruise', revises='Record')


def test_a_record_that_is_gone_is_said_and_its_name_is_not_taken(project):
    issued(project, specification())
    project.remove('Record')
    assert now_column(project) == ['Its derivation is gone']
    run(project, 'project.start_derivation', event='Cruise', name='Record')
    assert 'Record' not in project and 'Record (2)' in project
    project.rename('Record (2)', 'Record')      # by hand, it is still not the one issued
    assert now_column(project) == ['Its derivation is not the one issued']
    project.add('Other', specification())
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1'], ['Other'])
    with pytest.raises(ValueError, match='is also the name of the derivation that revision A of'):
        project.issue_derivation('Record', 'A. Person')
    assert not project['Record'].frozen


@pytest.mark.parametrize('agent', [None, 'helper'])
def test_a_revision_of_a_record_that_was_changed_says_so_and_by_whom(project, agent):
    record = issued(project, specification())
    record._steps[2]['params']['margin_db'] = 0.0
    assert now_column(project) == ['Its derivation was changed after it was issued']
    given = {'event': 'Cruise', 'revises': 'Record', 'steps_kept': '1-3', 'name': 'Next'}
    if agent is None:
        with pytest.raises(ProtocolError, match='names who starts it'):
            run(project, 'project.start_derivation', **given)
        assert 'Next' not in project
    run(project, 'project.start_derivation', agent, by='A. Person', **given)
    who = {'by': 'person', 'name': 'A. Person'} if agent is None else {'by': 'agent',
                                                                      'name': 'helper'}
    before = project['Next'].supersedes
    assert before == {'specification': 'Spec', 'revision': 'A', 'sha256': record.seal,
                      'intact': False, 'found': record.sha256, 'revised_by': who}
    project.add('Spec B', specification())
    project.append_step('Next', 'margin_duration', 'any', {}, {}, ['Flight 2'], ['Spec B'])
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Next', specification='Spec B',
        by='A. Person')
    said = told.content(project['Next'], project['Life'], project)
    assert said['limits'][0].startswith('Started from revision A when that record was not as')
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    assert 'Started from a revision A that was not as issued, by ' + (
        'a person (`A. Person`)' if agent is None else 'an agent (`helper`)') in text


def test_a_revision_of_a_record_as_issued_says_nothing_of_it(project):
    record = issued(project, specification())
    run(project, 'project.start_derivation', event='Cruise', revises='Record', name='Next')
    assert project['Next'].supersedes == {'specification': 'Spec', 'revision': 'A',
                                          'sha256': record.seal}


def waiting(project, name='Record'):
    record, life = project[name], project['Life']
    return [each[1] for each in findings(project, record, life, life.event('Cruise'))
            if not each[1].startswith('No check was made')]        # held by tests of its own


def test_what_an_agent_sets_on_an_event_is_its_own_and_waits_for_a_person(project):
    run(project, 'project.edit_environment_event', 'helper', event='Cruise', duration_s=7.0,
        occurrences=3)
    run(project, 'project.remove_environment_source', 'helper', event='Cruise', name='Flight 2')
    run(project, 'project.add_environment_source', 'helper', event='Cruise', source='Flight 2',
        source_class='field', weight=0.1)
    event = project['Life'].event('Cruise')
    assert {key: (held['by'], held.get('name')) for key, held in event['chosen'].items()} == {
        'kind': ('person', None), 'location': ('person', None),
        'duration_s': ('agent', 'helper'), 'occurrences': ('agent', 'helper')}
    chosen = event['sources'][1]['chosen']
    assert [chosen[key]['by'] for key in ('class', 'weight', 'uncertainty_db')] == [
        'agent', 'agent', 'default']
    assert all(held['at'] for held in chosen.values())
    assert any('duration of Cruise' in each and 'weight of Flight 2' in each
               for each in waiting(project))
    project.add('Spec', specification())
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1', 'Flight 2'], ['Spec'],
                        quality=[{'record': name, 'applied': {'weight': weight,
                                                              'uncertainty_db': 0.0}}
                                 for name, weight in (('Flight 1', 1.0), ('Flight 2', 0.1))])
    with pytest.raises(ProtocolError, match='an agent chose duration of Cruise'):
        run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    accept_no_check(project)
    with pytest.raises(ValueError, match='no person has approved it'):
        project.issue_derivation('Record', 'A. Person')
    assert project['Life'].unapproved('Cruise') and not project['Record'].frozen
    run(project, 'project.issue_derivation', with_open=True, by='A. Person', approve_agent=True)
    held = project['Record'].event_held
    assert held['chosen']['duration_s'] == {**event['chosen']['duration_s'],
                                            'approved_by': 'A. Person'}
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    settings = text.split('### Settings')[1]
    assert ('Where the last column names nobody, set by an agent (`helper`), approved by '
            '`A. Person`') in settings
    assert re.search(r'\| Event `Cruise` \|[^\n]*(\n\|  \|[^\n]*)*\n\|  \| Duration, each time '
                     r'\| 7 s \| 2', settings) or (
        re.search(r'\| Event `Cruise` \| Duration, each time \| 7 s \| 2', settings))
    second = settings.split('| Source `Flight 2` |')[1]
    assert re.search(r'\|  \| Weight \| 0\.1 \| 2', second)
    assert '| Uncertainty adder | 0 dB | default |' in second


def test_an_event_changed_after_a_step_used_it_blocks_the_issue(project):
    project.add('Spec', specification())
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1'], ['Spec'])
    used = project['Record'].steps[0]['environment']
    assert set(used['sources']) == {'Flight 1'} and waiting(project) == []
    run(project, 'project.edit_environment_event', event='Cruise', duration_s=7.0)
    (said,) = waiting(project)
    assert said.startswith('The event Cruise was changed after step 1 used it (')
    with pytest.raises(ProtocolError, match='The event Cruise was changed after step 1'):
        run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    assert not project['Record'].frozen
    # put back as it was, nothing has changed
    run(project, 'project.edit_environment_event', event='Cruise', duration_s=60.0)
    assert waiting(project) == []
    run(project, 'project.edit_environment_event', event='Cruise', duration_s=7.0)
    project['Record'].accept(said, 'A. Person', 'The levels do not depend on it.')
    assert waiting(project) == []
    run(project, 'project.edit_environment_event', event='Cruise', duration_s=8.0)
    assert len(waiting(project)) == 1, 'accepting one change does not accept the next'
    run(project, 'project.edit_environment_event', event='Cruise', duration_s=7.0)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    assert said in str(told.content(project['Record'], project['Life'], project)['acceptances'])


def test_a_source_reweighed_after_a_step_used_it_blocks_until_the_step_is_done_again(project):
    project.add('Spec', specification())
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1'], ['Spec'])
    project['Life'].remove_source('Cruise', 'Flight 1')
    assert 'not listed now' in waiting(project)[0]
    run(project, 'project.add_environment_source', event='Cruise', source='Flight 1',
        source_class='field', weight=0.5)
    (said,) = waiting(project)
    assert said.startswith('What the event says of Flight 1 was changed after step 1 used it (')
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1'], ['Spec'])
    assert waiting(project) == []
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')


def test_a_step_on_what_a_changed_step_made_waits_with_it(project):
    project.add('Spec', specification())
    project.append_step('Record', 'reduce', 'any.reduce', {}, {}, ['Flight 1'], ['Flight 2'])
    project.append_step('Record', 'combine', 'any.combine', {}, {}, ['Flight 2'], ['Spec'])
    project['Life'].remove_source('Cruise', 'Flight 1')
    assert 'after steps 1, 2 used it' in waiting(project)[0]


def test_a_source_changed_after_it_was_listed_blocks_the_issue(project):
    project['Flight 1'].ordinate[0, 0] *= 2.0
    project.add('Spec', specification())
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1'], ['Spec'])
    (said,) = waiting(project)
    assert said.startswith('Flight 1 changed since it was added')
    with pytest.raises(ProtocolError, match='Flight 1 changed since it was added'):
        run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    project['Record'].accept(said, 'A. Person')
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    limits = told.content(project['Record'], project['Life'], project)['limits']
    assert any('another content than the source the event lists' in each for each in limits)


def test_a_second_revision_of_a_says_that_b_was_issued_since(project):
    issued(project, specification())
    for name in ('One', 'Two'):
        run(project, 'project.start_derivation', event='Cruise', revises='Record', name=name,
            steps_kept='none')
        project.add(f'Spec {name}', specification())
        project.append_step(name, 'combine', 'any', {}, {}, ['Flight 1'], [f'Spec {name}'])
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='One', by='A. Person')
    (said,) = waiting(project, 'Two')
    assert said == 'Revision B was issued after revision A, which this one starts from'
    with pytest.raises(ProtocolError, match='Revision B was issued after revision A'):
        run(project, 'project.issue_derivation', with_open=True, derivation='Two', by='A. Person')
    project['Two'].accept(said, 'A. Person', 'Its change is made here as well.')
    run(project, 'project.issue_derivation', with_open=True, derivation='Two', by='A. Person',
        unchanged=True)
    assert project['Two'].revision == 'C'


def test_a_step_recorded_before_the_environment_was_kept_waits_for_nothing(project):
    project.add('Spec', specification())
    project.append_step('Record', 'combine', 'any', {}, {}, ['Flight 1'], ['Spec'])
    del project['Record']._steps[0]['environment']
    for each in project['Life'].event('Cruise')['sources']:
        del each['chosen']
    del project['Life'].event('Cruise')['chosen']
    run(project, 'project.edit_environment_event', event='Cruise', duration_s=7.0)
    assert waiting(project) == []
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, by='A. Person')
    assert told.derivation_blocks(project)


def test_the_report_does_not_call_the_hash_a_signature(project):
    issued(project, specification())
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    assert 'It is not a signature, and does not prove who issued the record' in text


def test_a_replay_names_a_linked_object_that_changed_and_a_source_changed_in_place(project):
    from hertzforge.core.geometry import Geometry

    project.add('Article', Geometry([1, 2], [[0, 0, 0], [1, 0, 0]]))
    project.link('Flight 1', 'Article')
    was = ('Flight 1', content_hash(project['Flight 1']))
    project['Flight 1'].ordinate[:] *= 2.0
    project.append_step('Record', 'reduce', 'gone', {}, {}, [was], ['Flight 1'])
    project.append_step('Record', 'reduce', 'gone.too', {}, {}, ['Flight 1'], ['Flight 2'])
    project['Article'].node_xyz[:] += 1.0
    out = run(project, 'project.replay_derivation', derivation='Record')
    tables = {each['title']: each['rows'] for each in out if each['view'] == 'table'}
    assert tables['Linked objects not as recorded'][0][0] == 'Article'
    assert tables['Inputs'][0][1] == 'Changed: step 1 changed it in place'
    assert tables['Steps'][0][3] == 'Changed in place since'


def test_a_source_that_does_not_say_where_it_is_from_is_found_until_a_person_states_it(project):
    """At Sources, by name, with how to state it; it asks for a look and stops no issue. A geometry
    listed as a source holds no data, so it is not asked about."""
    def look():
        return [each for each in open_findings(project, project['Record'], project['Life'],
                                               project['Life'].event('Cruise'))
                if each.finding.startswith('Origin not stated')]

    assert look() == []
    project.add('Import', flight(1.0, None))
    project.add('Shape', Geometry([1, 2], np.zeros((2, 3))))
    for name in ('Import', 'Shape'):
        project.add_source('Life', 'Cruise', name, 'field')
    (found,) = look()
    assert (found.stage, found.severity) == ('sources', 'look')
    assert found.finding == 'Origin not stated: Import' and 'measured or simulated' in found.action
    run(project, 'project.remove_environment_source', event='Cruise', name='Import')
    run(project, 'project.add_environment_source', event='Cruise', source='Import',
        source_class='field', origin='measured')
    assert look() == []
    held = project['Life'].event('Cruise')['sources'][-1]
    assert held['label'] == HARDWARE and held['chosen']['label']['by'] == 'person'


def test_an_agents_statement_of_an_origin_waits_for_a_person(project):
    project.add('Import', flight(1.0, None))
    run(project, 'project.add_environment_source', 'An agent', event='Cruise', source='Import',
        source_class='field', origin='measured')
    assert ('Import', 'label') in project['Life'].unapproved('Cruise')


def test_a_step_reads_a_source_with_the_origin_that_was_stated(project):
    project.add('Import', flight(1.0, None))
    run(project, 'project.add_environment_source', event='Cruise', source='Import',
        source_class='field', origin='simulated')
    project.append_step('Record', 'combine', 'any', {}, {}, ['Import'])
    assert project['Record'].steps[-1]['reads'][0]['label'] == SIM


def test_the_sources_are_done_once_a_derivation_is_started(project):
    stages, *_ = stage_rows(project, derivation='Record')
    assert stages['Sources']['State'] == 'Done'


def test_the_summary_says_which_derivation_made_an_object(project):
    added, _views = derived(project)
    run(project, 'project.start_derivation', event='Cruise', name='Second')
    held = {each['name']: each.get('made_in')
            for each in projects.summary(projects.OpenProject(project))['objects']}
    assert held[added] == ['Record']
    assert held['Flight 1'] is None


def test_a_service_life_and_its_derivation_can_be_looked_at_where_data_is(project, validate):
    from hertzforge.service import show

    derived(project)
    for name, words in (('Life', 'Cruise'), ('Record', 'Specify workspace')):
        views, notes = show._alone(project, name, [], None)
        assert words in str(views) and not any('no view' in note for note in notes)
        wire_views(views, validate)

