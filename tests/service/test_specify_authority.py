"""What an agent may do to a project that holds a person's acts, asked as a client asks it."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import Frf
from hertzforge.core.environment import content_hash
from hertzforge.service import display_units, ops_environment
from hertzforge.service.server import OPERATIONS
from hertzforge.units import SYSTEMS

from . import specify_states as st
from .specify_clients import (
    Client,
    changed_since_issue,
    environment,
    field_issued,
    issue,
    sheet,
)


def test_a_refused_rename_leaves_the_record_as_it_was():
    project, person, _spec = field_issued()
    before = dict(project['Record'].aliases)
    assert not Client(project, 'Helper', 1).ask('project.rename', name='Bar Modes', to='X').ok
    assert dict(project['Record'].aliases) == before
    assert not changed_since_issue(person)


def test_an_issued_specification_is_not_removed_after_a_refused_rename():
    project, _person, spec = field_issued()
    agent = Client(project, 'Helper', 1)
    assert not agent.ask('project.remove', names=[spec]).ok
    assert not agent.ask('project.rename', name=spec, to='X').ok
    assert not agent.ask('project.remove', names=[spec]).ok
    assert spec in project


def test_a_refused_rename_leaves_a_series_as_it_was():
    project, _ = st.state('tailor')
    before = copy.deepcopy([test['specification'] for test in project['Series'].tests])
    assert not Client(project, 'Helper', 1).ask('project.rename', name='Spec', to='X').ok
    assert [test['specification'] for test in project['Series'].tests] == before


def with_an_frf(project: Project) -> None:
    """An FRF of the project's own modes, that a mode fit can start from."""
    modes = project['Bar Modes']
    modes.unscaled = False
    lines = np.linspace(100, 4500, 4401)
    dofs = [str(each) for each in modes.coordinate[:9]]
    frf = Frf(lines, modes.synthesize_frf(lines, dofs, [dofs[2]] * 9, power=2), response_dof=dofs,
              reference_dof=[dofs[2]] * 9, ordinate_dim='acceleration/force')
    frf.source = 'HARDWARE'
    project.add('Bench FRF', frf)


def test_an_agent_does_not_change_issued_modes_by_a_mode_fit():
    project, _person, _spec = field_issued()
    with_an_frf(project)
    agent, before = Client(project, 'Helper', 1), content_hash(project['Bar Modes'])
    assert not agent.ask('project.delete_parts', parts={'Bar Modes': [7]}).ok
    agent.ask('fit.start', frf='Bench FRF', shapes='Bar Modes')
    agent.ask('fit.delete', modes=[7])
    assert content_hash(project['Bar Modes']) == before


def test_an_import_does_not_bring_an_agent_a_standing_signature(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))     # where an agent names files
    project, _ = st.state('tailor')
    Client(project).do('sign_test_series', policy='Policy', series='Series',
                       phase='before_measuring', by='A. Person')
    source = Project('Source')
    source.add('Series', copy.deepcopy(project['Series']))
    source.add('Wide', copy.deepcopy(project['Full']))
    source.save(tmp_path / 'signed.hforge')
    other, _ = st.state('tailor')
    for name in ('Series', 'Policy', 'Full'):
        other.remove(name)
    agent = Client(other, 'Helper', 1)
    if agent.ask('project.import', path=str(tmp_path / 'signed.hforge')).ok:
        series = next(each for each in agent.project.values()
                      if type(each).__name__ == 'TestSeries')
        assert not series.signed('before_measuring') \
            or 'Helper' in json.dumps(series.chosen, default=str)


@pytest.mark.parametrize('typed', [1.0, '1 in'])
def test_a_step_run_from_add_step_reads_values_in_the_display_units(typed):
    units = 'in-slinch-lbf-s (g)'
    project, names = st.state('shock')
    values = {'requirement': names['spec'], 'sample_rate': 20000.0, 'velocity': 100.0,
              'stroke': typed}
    own = Client(copy.deepcopy(project), units=units).do('srs_synthesis', **values)
    assert 'against 0.5 in to the stop' in own.said     # the operation's own form reads inches
    person = Client(project, units=units)
    person.do('add_derivation_step', derivation='Record', stage='shape', run=True,
              operation='project.srs_synthesis', params=json.dumps(values))
    assert project['Record'].steps[-1]['params']['stroke'] == pytest.approx(0.0254)


def test_an_agent_previews_a_lab_test(tmp_path):
    project, params = st.request('preview_lab_test', tmp_path / 'x.bin')
    assert Client(copy.deepcopy(project)).op('preview_lab_test', **params).ok
    answer = Client(project, 'Helper', 2).op('preview_lab_test', **params)
    assert answer.ok, answer.said


def test_the_sheet_says_who_stated_an_own_margin():
    _project, person, made = environment(
        (0.1, 0.2), 'envelope', ('add_margin', {'margin_db': 2.5, 'reason': 'my reason'}),
        agent='Helper')
    issue(person, made)
    said = next(line for line in sheet(person, made) if line.startswith('| Margin'))
    assert 'agent' in said, said


def _physical():
    """Every param of the catalog whose bare number is in the project's display unit."""
    return [(op.id, param.name, param.dimension) for op in OPERATIONS
            for param in op.params if param.type == 'number' and param.dimension is not None]


@pytest.mark.parametrize('system', display_units.systems())
def test_a_step_by_hand_holds_every_physical_value_in_si(system):
    params = _physical()
    assert len(params) > 5

    def held(op_id, name):
        return ops_environment._in_si(Project('Units'), op_id, {name: 2.0})[0][name]

    wrong = [(op_id, name) for op_id, name, dimension in params
             if display_units.running_in(system, held, op_id, name)
             # a mass is typed in pounds in the inch and foot systems, 0.45359237 kg each
             != pytest.approx(2.0 * (0.45359237 if dimension == 'mass' and 'lbf' in system else
                                     SYSTEMS[system].transform(dimension)[0]), rel=1e-12)]
    assert wrong == []
