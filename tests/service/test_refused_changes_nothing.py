"""A request that is refused changes nothing, whoever asked and whatever refused it.

The operations and the requests are walked from what the service answers, so one that is added is
held to it, or fails here until it is said that it changes no project."""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest
from issue_checks import accept_no_check

from hertzforge.service import (
    agent_levels,
    fitting,
    project_files,
    project_tests,
    projects,
    reports,
)
from hertzforge.service.protocol import refused
from hertzforge.service.server import OPERATIONS, Service

from . import specify_states as st
from .specify_clients import Client
from .test_hand_edits_issued import GIVEN, HELD, _issued, _takes, issued  # noqa: F401
from .test_specify_authority import with_an_frf

LEVELS = (agent_levels.OBSERVE, agent_levels.PLAN, agent_levels.PREPARE, agent_levels.RUN)
WHO = [(None, 3), *(('helper', level) for level in LEVELS)]


def held(project):
    """All a project holds, and what it says of itself."""
    return {**st.held(project), 'journal': list(project.journal), 'name': project.name,
            'details': dict(project.details), 'tests': project.tests,
            'aliases': {name: dict(obj.aliases) for name, obj in project.items()
                        if hasattr(obj, 'aliases')}}


def unsettle(project):
    """Change something of every kind a project keeps, and no object a revision rests on."""
    record, life = project['Record'], project['Life']
    record.aliases['Flight'] = 'Elsewhere'
    life.events[0]['duration_s'] = 1.0
    life.events[0]['sources'].clear()
    project['Free'].set_cell('daq_range', 0, '7')
    project.add('Extra', copy.deepcopy(project['Free']))
    project.remove('Loose')
    project.object_groups.append({'name': 'Other', 'members': ['Free']})
    project.provenance['Free'] = {'made': 'otherwise'}
    project.name = 'Another'
    project.journal.append('project.nothing()')


@pytest.mark.parametrize('op', [op.id for op in OPERATIONS])
def test_an_operation_refused_after_changing_everything(issued, monkeypatch, op):  # noqa: F811
    """For a person and for an agent at every level, whichever operation it is."""
    ran: list[str] = []

    def edit(project, _values):
        unsettle(project)
        ran.append(op)
        raise refused('not after all')

    served = Service.operation
    # of what it takes, only what the service itself reads
    monkeypatch.setattr(Service, 'operation', lambda self, params: replace(
        served(self, params), run=edit, edits_when=None,
        params=tuple(each for each in served(self, params).params if each.name == 'units')))
    before, objects = held(issued), dict(issued)
    for agent, level in WHO:
        ran.clear()
        assert not Client(issued, agent, level).ask('op.run', op=op, params={}).ok
        least = agent_levels.OPERATIONS[op]
        assert bool(ran) == (agent is None or least is not None and level >= least)
        assert held(issued) == before
        # and each is the object it was, which a series or a mode fit under way follows
        assert all(issued[name] is obj for name, obj in objects.items())


@pytest.mark.parametrize('op', OPERATIONS, ids=lambda op: op.id)
def test_an_operation_refused_after_doing_its_work(issued, monkeypatch, op, tmp_path):  # noqa: F811
    """Each on every object it takes, run as it is and refused when it is done."""
    def late(project, values):
        op.run(project, values)
        raise refused('not after all')

    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))
    monkeypatch.setattr(Service, 'operation', lambda self, params: replace(op, run=late))
    before = held(issued)
    for name in HELD:
        for param in _takes(op, issued, name):
            given = {param: name, **GIVEN.get(op.id, {})}
            for each in op.params:
                if each.name in ('path', 'folder', 'out'):
                    given[each.name] = str(tmp_path / 'out')
            assert not Client(issued).ask('op.run', op=op.id, params=given).ok
            assert held(issued) == before, given


#: a request for each method that changes a project, and the function that does its work
CHANGES = {
    'project.import': (projects, 'import_file', {'path': '{path}'}),
    'project.retitle': (projects, 'retitle', {'title': 'Another'}),
    'project.set_details': (project_files, 'set_details', {'details': {'operator': 'Another'}}),
    'project.rename': (projects, 'rename', {'name': 'Free', 'to': 'Renamed'}),
    'project.remove': (projects, 'remove', {'names': ['Loose']}),
    'project.delete_parts': (projects, 'delete_parts', {'parts': {'Loose': [0]}}),
    'project.activate': (projects, 'activate', {'geometry': 'Solids'}),
    'project.duplicate': (projects, 'duplicate', {'names': ['Free']}),
    'project.refresh': (projects, 'refresh', {'names': ['Loose']}),
    'project.define_units': (projects, 'define_units', {'name': 'Loose', 'units': {}}),
    'project.new_test': (project_tests, 'new_test', {'module': 'random'}),
    'project.rename_test': (project_tests, 'rename_test', {'test': 'Random', 'name': 'Other'}),
    'project.remove_test': (project_tests, 'remove_test', {'test': 'Random'}),
    'project.apply_setup': (project_tests, 'apply_setup', {'setup': {}}),
    'project.add_run': (project_tests, 'add_run', {'path': '{path}'}),
    'project.save_setup': (projects, 'save_setup', {'name': 'Setup', 'setup': {}}),
    'project.put_channel_table': (projects, 'put_channel_table',
                                  {'name': 'Free', 'channels': [], 'replace': True}),
    'report.generate': (reports, 'generate', {'template': 'blank', 'name': 'Report'}),
    'report.operate': (reports, 'operate', {'name': 'Report', 'op': 'add', 'selected': None}),
    'report.issue': (reports, 'issue', {'name': 'Report', 'step': 'begin'}),
    'fit.publish': (fitting, 'publish', {'name': 'Modes'}),
    **{method: (fitting, 'act', {}) for method in (
        'fit.find', 'fit.move', 'fit.damping', 'fit.fit', 'fit.confirm', 'fit.refine',
        'fit.delete', 'fit.edit', 'fit.scale', 'fit.residual', 'fit.saved_set', 'fit.indicator',
        'fit.complex')},
}
#: change no project: they read it, put another in its place, or work on files and the run log.
#: `op.run` is every operation, above
CHANGE_NONE = {
    'catalog.list', 'units.system', 'op.cancel', 'op.run', 'files.choose',
    'project.claim', 'project.join', 'project.new', 'project.open', 'project.upload',
    'project.recovery', 'project.recover', 'project.station', 'project.rests_on',
    'project.describe', 'project.test_holds',
    'project.save', 'project.drag_out', 'project.units', 'project.children',
    'project.entity_rows', 'project.mesh_size', 'project.frame_length',
    'project.high_pass_corner', 'project.time_column', 'project.suggest_breakpoints',
    'project.suggest_shock_events',
    'project.suggest_tone_band', 'project.suggest_tone_classes', 'project.suggest_tone_follow',
    'project.suggest_taper',
    'project.suggest_controls', 'project.suggest_cross_terms', 'project.suggest_combination',
    'project.suggest_events', 'project.derivation_status', 'project.journal', 'project.show', 'project.element_values',
    'project.averaging', 'project.truncation', 'project.actions', 'project.setups',
    'project.open_setup', 'project.channel_table', 'project.seeds', 'project.checksums',
    'project.seed', 'project.plant_file', 'report.templates', 'report.render', 'report.views',
    'report.export', 'report.editor', 'report.print', 'fit.start', 'fit.end',
    'runlog.new', 'runlog.open', 'runlog.close', 'runlog.reload', 'runlog.state', 'runlog.form',
    'runlog.preview', 'runlog.write', 'runlog.export', 'runlog.run_events',
    'runlog.accept_event', 'runs.data_folder', 'runs.delete', 'tables.load', 'tables.save',
    'drive.inspect', 'drive.convert', 'drive.fix_ends', 'recipe.list', 'recipe.get',
    'recipe.run', 'recipe.report', 'recipe.verify', 'recipe.templates', 'recipe.save',
    'article_model.read', 'article_model.response', 'article_model.convert',
    'article_model.simulate', 'article_model.ledger', 'article_model.verdict',
    'article_model.levels', 'article_model.resonances', 'article_model.exposure',
    'article_model.directions', 'article_model.timeline',
}


def test_every_method_is_said_to_change_a_project_or_not():
    assert set(CHANGES) | CHANGE_NONE == set(agent_levels.METHODS)
    assert not set(CHANGES) & CHANGE_NONE


@pytest.mark.parametrize('method', sorted(CHANGES))
def test_a_request_refused_after_changing_everything(
        issued, monkeypatch, method, tmp_path):  # noqa: F811
    module, name, params = CHANGES[method]
    ran = []

    def edit(*_args, **_kwargs):
        unsettle(issued)
        ran.append(method)
        raise refused('not after all')

    monkeypatch.setattr(module, name, edit)
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))      # where an agent names files
    sent = {key: str(tmp_path / 'some.hforge') if value == '{path}' else value
            for key, value in params.items()}
    before = held(issued)
    for agent, level in WHO:
        client = Client(issued, agent, level)
        ran.clear()
        if method.startswith('fit.'):
            client.connection.fit = fitting.Fit(object.__new__(_Session), 'Run', None, {}, None)
        assert not client.ask(method, **sent).ok
        least = agent_levels.METHODS[method]
        assert bool(ran) == (agent is None or least is not None and level >= least)
        assert held(issued) == before


class _Session:
    """A mode fit's session, as far as a refusal reads it."""


def test_a_refused_step_of_a_mode_fit_is_no_step_of_it():
    """The fit under way keeps the modes the project does."""
    project, _ = st.state('field')
    with_an_frf(project)
    person = Client(project)
    person.do('expand_field', source='Field', controls='6, 23', allowed_db=3.0,
              shapes='Bar Modes', bands=st.mimo.BANDS, rule='nearest', nearest=10,
              derivation='Record')
    made = person.do('derive_reference_matrix', source='Field at Control Points', exponent=7.0,
                     service_seconds=60.0, test_seconds=60.0, margin_db=0.0,
                     derivation='Record').added[0]
    accept_no_check(person.project)
    person.do('issue_derivation', derivation='Record', by='A. Person', specification=made,
              with_open=True)
    agent = Client(project, 'helper', 1)
    assert agent.ask('fit.start', frf='Bench FRF', shapes='Bar Modes').ok
    modes = len(agent.connection.fit.session.modes)
    answer = agent.ask('fit.delete', modes=[7])
    assert not answer.ok and answer.error['reason'] == 'person_only'
    assert 'issued from Record' in answer.said
    assert len(agent.connection.fit.session.modes) == modes
    # a person's is taken, and the journal and the revision both say so
    person = Client(project)
    assert person.ask('fit.start', frf='Bench FRF', shapes='Bar Modes').ok
    assert person.ask('fit.delete', modes=[7]).ok
    assert any('a person changed \'Bar Modes\' (Mode Fit)' in line for line in project.journal)
    status = person.ask('project.derivation_status', derivation='Record').result
    assert any('Bar Modes' in said for said in status['issued']['inputs_changed'])
