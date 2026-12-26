"""A change made to a derivation's object outside the derivation, and read by a later step: it is
told by content whatever name it has, no later step or run clears it, and only a person accepting
it lets the specification be issued."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.service.protocol import ProtocolError

from .test_hand_edits import asked, project, run  # noqa: F401 (a fixture)
from .test_specify_shock import made_by, service
from .test_specify_tones import lifted, lifted_once, two_runs  # noqa: F401 (fixtures)

EDGE = {'specification': 'Made', 'kind': 'abort', 'side': 'upper', 'segments': '1',
        'decibels': 5.0, 'derivation': 'Record'}


def outside(p, specification=None):
    record = p['Record']
    life = p['Life']
    return [each for each in open_findings(p, record, life, life.event(record.event),
                                           specification)
            if 'changed outside the derivation' in each.finding]


def swapped(p, name, change, agent='helper'):
    """Other content put under the name of a derivation's product by requests alone: a copy
    changed, the product removed, and the copy given its name."""
    before = set(p)
    asked(p, method='project.duplicate', agent=agent, names=[name])
    (copied,) = set(p) - before
    change(p, copied)
    asked(p, method='project.remove', agent=agent, names=[name])
    asked(p, method='project.rename', agent=agent, name=copied, to=name)


def lowered(p, name):
    asked(p, 'project.scale_specification', 'helper', specification=name, decibels=-20.0)


def halved(p, name):
    data = p[name]
    data.ordinate = np.asarray(data.ordinate) * 0.5


def halved_tones(p, name):
    for tone in p[name].tones:
        tone.amplitude = tone.amplitude * 0.5


def accepted(p, finding):
    run(p, 'project.accept_derivation_finding', derivation='Record', finding=finding,
        by='A. Person', text='Looked at')


def test_a_hand_edit_a_later_step_reads_stays_open_until_accepted(project):  # noqa: F811
    asked(project, 'project.scale_specification', specification='Made', decibels=-20.0)
    edited = content_hash(project['Made'])
    asked(project, 'project.set_band_edge', **EDGE)
    (found,) = outside(project)
    assert found.finding.startswith('Made was changed outside the derivation after step 1')
    assert 'step 3 read it so' in found.finding and edited[:8] in found.finding
    assert (found.severity, found.accepts, found.step) == ('blocks', True, 2)
    # neither another step, nor the same one again, nor an approval takes it away
    asked(project, 'project.set_band_edge', **{**EDGE, 'decibels': 4.0})
    asked(project, 'project.set_band_edge', 'helper', **{**EDGE, 'decibels': 5.0})
    if project['Record'].unapproved():
        project['Record'].approve('A. Person')
    assert [each.finding for each in outside(project)] == [found.finding]
    with pytest.raises(ProtocolError, match='changed outside the derivation'):
        run(project, 'project.issue_derivation', with_open=True, derivation='Record', specification='Made',
            by='A. Person')
    accepted(project, found.finding)
    assert outside(project) == []


def test_a_derivation_done_again_still_says_what_was_read(project):  # noqa: F811
    asked(project, 'project.scale_specification', specification='Made', decibels=-20.0)
    asked(project, 'project.set_band_edge', **EDGE)
    run(project, 'project.derive_specification', source='Flight', derivation='Record')
    assert len(outside(project)) == 1


def test_an_agent_cannot_put_other_content_under_the_name(project):  # noqa: F811
    swapped(project, 'Made', lowered)
    asked(project, 'project.set_band_edge', 'helper', **EDGE)
    (found,) = outside(project)
    assert found.severity == 'blocks'
    with pytest.raises(ProtocolError, match="person's alone"):
        run(project, 'project.accept_derivation_finding', 'helper', derivation='Record',
            finding=found.finding, by='A. Person')
    assert outside(project) == [found]


def test_what_is_accepted_is_that_change_and_no_other(project):  # noqa: F811
    for decibels in (-20.0, -10.0):
        asked(project, 'project.scale_specification', specification='Made', decibels=decibels)
        asked(project, 'project.set_band_edge', **EDGE)
        (found,) = outside(project)
        accepted(project, found.finding)
        assert outside(project) == []


def test_a_change_nothing_read_is_told_as_it_was(project):  # noqa: F811
    made = copy.deepcopy(project['Made'])
    asked(project, 'project.scale_specification', specification='Made', decibels=-20.0)
    assert outside(project) == []
    project['Made'] = made
    asked(project, 'project.set_band_edge', **EDGE)
    assert outside(project) == []


@pytest.mark.parametrize('swap', [True, False])
def test_tones_changed_outside_are_told(lifted, swap):  # noqa: F811
    p, tones = lifted, 'Tones of Run 1'
    run(p, 'project.derive_specification', source='Run 1 Floor', more='Run 2 Floor',
        statistic='envelope', max_breakpoints=4, derivation='Record')
    shaped = p['Record'].steps[-1]['produced'][0]['name']
    (swapped if swap else lambda p, name, change: change(p, name))(p, tones, halved_tones)
    run(p, 'project.mixed_specification', floor=shaped, tones=tones,
        narrowbands='Narrowbands of Run 1', derivation='Record')
    run(p, 'project.margin_on_tones', floor='Mixed Specification',
        tones='Mixed Specification Sines', margin_db=1.0, derivation='Record')
    (found,) = outside(p)
    assert found.finding.startswith(f'{tones} was changed outside') and found.severity == 'blocks'
    accepted(p, found.finding)
    assert outside(p) == []


def test_a_shock_specification_changed_outside_is_told_or_refused():
    p = service()
    limit, _ = made_by(p, 'limit_shocks', source='Drop A', more='Drop B', per_octave='12',
                       low=25.0, high=2000.0, statistic='envelope', derivation='Record')
    was = np.array(p[limit].ordinate)
    halved(p, limit)
    with pytest.raises(ProtocolError, match='it was edited'):
        made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                derivation='Record')
    p[limit].ordinate = was
    made, _ = made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                      derivation='Record')
    p[made].comment = 'typed over'
    made_by(p, 'synthesize_shock_pulse', specification=made, derivation='Record')
    (found,) = outside(p)
    assert found.finding.startswith(f'{made} was changed outside') and found.severity == 'blocks'
    accepted(p, found.finding)
    assert outside(p) == []


def test_a_conditioned_shock_swapped_by_an_agent_is_told():
    p = service()
    held, _ = made_by(p, 'condition_shocks', source='Drop A', high_pass=1.0, derivation='Record')
    swapped(p, held, halved)
    p[held].shocks = p['Drop A'].shocks
    made_by(p, 'reduce_shocks', source=held, per_octave='12', low=25.0, high=2000.0,
            derivation='Record')
    (found,) = outside(p)
    assert found.finding.startswith(f'{held} was changed outside') and found.severity == 'blocks'


def test_what_another_derivation_made_and_a_hand_changed_is_told(project):  # noqa: F811
    asked(project, 'project.scale_specification', specification='Made', decibels=-20.0)
    run(project, 'project.start_derivation', event='Cruise', name='Other')
    before = open_findings(project, project['Other'], project['Life'])
    run(project, 'project.add_margin', specification='Made', preset='free', margin_db=3.0,
        reason='Told', derivation='Other')
    (found,) = [each for each in open_findings(project, project['Other'], project['Life'])
                if each not in before and 'changed outside' in each.finding]
    assert 'after step 1 of Record made it' in found.finding and found.severity == 'blocks'
    run(project, 'project.accept_derivation_finding', derivation='Other', by='A. Person',
        finding=found.finding)
    assert found.finding not in [each.finding for each in open_findings(
        project, project['Other'], project['Life'])]


@pytest.mark.parametrize('changes', [
    [3.0, -3.0], [-20.0, 20.0], [0.1, 0.2, -0.3], [1.0, 2.5, -7.0, 3.5]])
def test_a_level_raised_and_lowered_again_is_the_level_recorded(project, changes, tmp_path):  # noqa: F811
    """To the bit, its limits with it, so there is no change left to tell; and across a save."""
    before = copy.deepcopy(project['Made'])
    for k, decibels in enumerate(changes):
        asked(project, 'project.scale_specification', specification='Made', decibels=decibels)
        if k < len(changes) - 1:
            total = sum(changes[:k + 1])
            assert np.allclose(project['Made'].ordinate,
                               before.ordinate * 10 ** (total / 10), rtol=1e-12)
            assert content_hash(project['Made']) != content_hash(before)
        if k == 0:
            project.save(str(tmp_path / 'held.hforge'))
            project = type(project).open(str(tmp_path / 'held.hforge'))
    assert content_hash(project['Made']) == content_hash(before)
    asked(project, 'project.set_band_edge', **EDGE)
    assert outside(project) == []


def test_only_the_channels_named_are_scaled_and_an_edit_between_starts_anew(project):  # noqa: F811
    from hertzforge.core.data import Specification

    level = np.array([[1.0, 2.0], [3.0, 5.0], [0.3 + 0.4j, 0.5 - 0.1j]])
    project.add('Pair', Specification(
        [20.0, 2000.0], level, response_dof=['1Z+', '2Z+', '1Z+'],
        reference_dof=['1Z+', '2Z+', '2Z+'], ordinate_dim=['acceleration**2/frequency'] * 3))
    before = content_hash(project['Pair'])
    project.scale_levels('Pair', 6.0, ['1Z+'])
    raised = project['Pair'].ordinate
    assert np.allclose(raised[0], level[0] * 10 ** 0.6)
    assert np.array_equal(raised[1], level[1])
    # a cross term keeps its coherence
    assert np.allclose(abs(raised[2]) ** 2 / (raised[0] * raised[1]).real,
                       abs(level[2]) ** 2 / (level[0] * level[1]).real)
    project.scale_levels('Pair', -6.0, ['1Z+'])
    assert content_hash(project['Pair']) == before
    project.scale_levels('Pair', 6.0)
    project['Pair'].ordinate[1] *= 2.0
    edited = np.array(project['Pair'].ordinate)
    project.scale_levels('Pair', 3.0)
    assert np.allclose(project['Pair'].ordinate, edited * 10 ** 0.3)
    with pytest.raises(ValueError, match='no channel'):
        project.scale_levels('Pair', 3.0, ['9Z+'])
