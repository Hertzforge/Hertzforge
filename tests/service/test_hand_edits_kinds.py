"""The rule for an edit in place of a derivation's product (`test_hand_edits`), on the kinds of
product besides a random specification: an agent names the derivation, a person's is recorded."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core import article_model as am
from hertzforge.core.data import Specification, TransientSpecification
from hertzforge.core.environment import content_hash
from hertzforge.core.sine import LOG, SineSweepSpecification, SineTone
from hertzforge.service import acting, hand_edits
from hertzforge.service.protocol import ProtocolError

from .test_hand_edits import asked, project, run  # noqa: F401 (a fixture)
from .test_specify_tailor import article


def made(p, name, obj):
    """An object the open derivation is recorded as having made."""
    p.add(name, obj)
    p.append_step('Record', 'shape', 'Made elsewhere', {}, {}, [], [name], by_hand=True,
                  recorded_by='person')


def held_to_the_rule(p, name, edit, match='made in Record', reason='needs_derivation'):
    """`edit(agent)` is refused for an agent and leaves the object, and is a step for a person."""
    was, steps = content_hash(p[name]), len(p['Record'].steps)
    with pytest.raises(ProtocolError, match=match) as refusal:
        edit('helper')
    assert refusal.value.reason == reason
    assert content_hash(p[name]) == was and len(p['Record'].steps) == steps
    edit(None)
    assert content_hash(p[name]) != was
    step = p['Record'].steps[-1]
    assert len(p['Record'].steps) == steps + 1 and step['by_hand']
    assert [(each['name'], each['sha256']) for each in step['reads']] == [(name, was)]
    assert step['produced'][0]['sha256'] == content_hash(p[name])


def test_a_sine_specification(project):  # noqa: F811
    def sweep(level):
        return SineSweepSpecification([SineTone('Sweep', 0.0, [20.0, 200.0], [[level], [level]],
                                                [LOG], [2.0])], ['1Z+'],
                                      ordinate_dim='acceleration', ordinate_unit='m/s**2')

    made(project, 'Tones', sweep(1.0))

    def edit(agent):
        # no operation changes one where it stands: another is put under its name
        acting.running_as(agent, hand_edits.running, 'Replace', {},
                          lambda p: p.__setitem__('Tones', sweep(2.0)), project)

    held_to_the_rule(project, 'Tones', edit)


def test_a_transient_specification(project):  # noqa: F811
    t = np.arange(1024) / 1024.0
    made(project, 'Pulse', TransientSpecification(
        t, [np.sin(60.0 * t)], response_dof=['1Z+'], ordinate_dim=['acceleration'],
        ordinate_unit=['m/s**2']))
    held_to_the_rule(project, 'Pulse', lambda agent: asked(
        project, 'project.rename_dof', agent, source='Pulse', old='1Z+', new='2Z+'))


def test_a_matrix_of_several_channels(project):  # noqa: F811
    f = np.array([20.0, 2000.0])
    made(project, 'Matrix', Specification(
        f, [np.ones(2), 0.5 * np.ones(2), 0.5 * np.ones(2), np.ones(2)],
        response_dof=['1Z+', '1Z+', '2Z+', '2Z+'], reference_dof=['1Z+', '2Z+', '1Z+', '2Z+'],
        ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz'))
    held_to_the_rule(project, 'Matrix', lambda agent: asked(
        project, 'project.edit_specification', agent, specification='Matrix',
        pairs='1Z+, 2Z+, 0.1, 0'))


def test_an_article_model(project, tmp_path):  # noqa: F811
    model = article(checked=False)
    model.set_ledger(am.checked_now(model, 'current'))
    made(project, 'Bracket', copy.deepcopy(model))
    model.set_ledger(am.checked_now(model, 'drifted'))
    path = tmp_path / 'ledger.json'
    path.write_text(json.dumps(model.ledger))

    with pytest.raises(ProtocolError) as refusal:
        asked(project, 'project.set_model_ledger', 'helper', article_model='Bracket',
              path=str(path))
    assert refusal.value.reason == 'person_only'
    steps = len(project['Record'].steps)
    asked(project, 'project.set_model_ledger', article_model='Bracket', path=str(path))
    assert not project['Bracket'].last_check.current
    assert len(project['Record'].steps) == steps, 'a check changes nothing that was measured'

    # what was measured is changed only by another model under the name
    def edit(agent):
        acting.running_as(agent, hand_edits.running, 'Replace', {},
                          lambda p: p.__setitem__('Bracket', article(gain=10.0)), project)

    held_to_the_rule(project, 'Bracket', edit)


def test_a_test_series(project):  # noqa: F811
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', specification='Made',
        by='A. Person')
    run(project, 'project.new_test_series', environment='Life', name='Series')
    project.rename('Record', 'First')
    run(project, 'project.start_derivation', event='Cruise', name='Record')
    series = project['Series']
    project.remove('Series')
    made(project, 'Series', series)
    held_to_the_rule(project, 'Series', lambda agent: asked(
        project, 'project.edit_series_test', agent, series='Series', test='Made', axis='Z'))
    held_to_the_rule(project, 'Series', lambda agent: asked(
        project, 'project.remove_series_test', agent, series='Series', test='Made'),
        # refused before that: nobody signed the series
        'takes the test Made out of the series Series', 'person_only')
