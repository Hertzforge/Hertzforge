"""The operations on a service life: its events and sources, a derivation from it, issuing a
revision, replaying it, and what an agent may do of that."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import HARDWARE, SIM, Psd
from hertzforge.report import derivation as told
from hertzforge.service import acting, action_table, agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views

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


def derived(project, agent=None, more='Flight 2', **given):
    before = set(project)
    views = run(project, DERIVE, agent, source='Flight 1', more=more, derivation='Record',
                **given)
    (added,) = set(project) - before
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
    mixed, _ = derived(project, more='Flight 2\nModel')
    assert project[measured].source == HARDWARE and project[mixed].source == SIM


def test_one_source_outside_a_derivation_records_nothing(project):
    (view,) = run(project, DERIVE, source='Flight 1')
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


def test_a_weight_that_was_not_applied_is_said(project):
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', weight=0.5)
    _added, views = derived(project, more='Model')
    assert 'Model were not applied' in views[1]['rows'][0]['value']
    assert 'Model were not applied' in project['Record'].steps[0]['note']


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
    assert 'data/' in steps['rows'][0][steps['columns'].index('Why')]


def test_a_replay_says_the_tolerance_it_held_to(project, validate):
    derived(project)
    project['Flight 2'].ordinate[:] *= 1.0 + 1e-12
    views = run(project, 'project.replay_derivation')
    wire_views(views, validate)
    result, inputs, steps = views
    assert result['rows'][0]['status'] == 'pass' and '1e-09' in result['rows'][0]['value']
    assert [row[1] for row in inputs['rows']] == ['As recorded', 'Same within 1e-09']
    assert steps['rows'][0][3] == 'Same within tolerance'
    assert float(steps['rows'][0][4]) == pytest.approx(1e-12, rel=0.1)
    assert run(project, 'project.replay_derivation', tolerance=0.0)[0]['rows'][0]['status'] == 'warn'


def test_a_person_issues_and_the_revision_is_listed(project, validate):
    added, _ = derived(project)
    views = run(project, 'project.issue_derivation', by='A. Person')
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
    views = run(project, accept, finding='Few averages', by='A. Person', text='All there were.')
    wire_views(views, validate)
    assert views[0]['rows'][0][:2] == ['Few averages', 'A. Person']
    assert "project['Record'].accept('Few averages', 'A. Person'" in project.journal[-1]
    for given in ({'finding': ' ', 'by': 'A. Person'}, {'finding': 'x', 'by': ''}):
        with pytest.raises(ProtocolError, match='names the finding and the person'):
            run(project, accept, **given)
    run(project, 'project.issue_derivation', by='A. Person')
    (held,) = told.content(project['Record'], project['Life'], project)['acceptances']
    assert (held['finding'], held['by'], held['text']) == (
        'Few averages', 'A. Person', 'All there were.')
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
    with pytest.raises(ProtocolError, match='margin_db in step 1'):
        run(project, 'project.issue_derivation', by='A. Person')
    run(project, 'project.issue_derivation', by='A. Person', approve_agent=True)
    assert project['Record'].steps[0]['chosen']['margin_db']['approved_by'] == 'A. Person'


@pytest.mark.parametrize('claim', ['"person"', '{"by": "agent", "approved_by": "A. Person"}',
                                   '{"by": "agent", "name": "other"}', '3'])
def test_an_agent_may_not_say_who_else_chose(project, claim):
    given = {'derivation': 'Record', 'stage': 'screen', 'operation': 'a.b',
             'params': '{"x": 1}'}
    with pytest.raises(ProtocolError, match='may not say who else'):
        run(project, 'project.add_derivation_step', 'helper', chosen=f'{{"x": {claim}}}', **given)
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
    """The rows of the selection's own column that can run, by id."""
    out = projects.actions(projects.OpenProject(project), {
        'objects': list(objects), 'records': picked.get('records', {}), 'part': None})
    kinds = sorted(projects.kind_of(project[name]) for name in objects)
    (own,) = [c for c in out['table']['columns']
              if sorted(c['kinds']) == kinds and any(r.get('fill') for r in c['rows'])]
    return {row['id']: row for row in own['rows'] if row['ready']}


def test_several_spectra_picked_are_offered_one_derivation(project):
    row = offered(project, 'Flight 1', 'Record', 'Flight 2',
                  records={'Flight 2': [0, 2]})[DERIVE]
    assert row['fill'] == {'source': 'Flight 1', 'more': 'Flight 2', 'records': '',
                           'more_records': '1, 3', 'derivation': 'Record'}
    assert DERIVE in offered(project, 'Flight 1', 'Flight 2')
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
    run(project, 'project.issue_derivation', by='A. Person', specification=added,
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
    assert held['references'] == ['A standard, 2nd edition']
    assert 'No step of the stage Data quality was recorded.' in held['limits']
    assert held['reproduce']['sha256'] == project['Record'].seal
    report = project[project.generate_report('specify', name='Report')]
    text = '\n'.join(b['text'] for b in report.blocks if b['kind'] == 'text')
    for said in ('Revision A', 'Simulated data is in it: `Model`', project['Record'].seal,
                 'approved by `A. Person`', 'Few averages', 'A standard, 2nd edition'):
        assert said in text, said


def test_a_project_with_no_derivation_reports_as_before(project):
    report = project[project.generate_report('specify', name='Report')]
    assert not any('Derivation of' in b.get('text', '') for b in report.blocks)
