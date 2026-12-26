"""A specification held, whenever it is edited inside its derivation, against the statistical limit
it was derived from: any band taken under it waits for a person, and what is over it is said."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.derivation import open_findings
from hertzforge.service import ops_specify_random as rnd
from hertzforge.service.protocol import ProtocolError

from .test_hand_edits import project, run  # noqa: F401 (a fixture)

INSIDE = {'specification': 'Made', 'derivation': 'Record'}


def under(p):
    life = p['Life']
    return [each for each in open_findings(p, p['Record'], life, life.event('Cruise'), 'Made')
            if each.finding.startswith('Profile below its limit')]


def accept(p, finding, who=None):
    run(p, 'project.accept_derivation_finding', who, derivation='Record', finding=finding,
        by='A. Person', text='Looked at')


def said(p):
    return ' '.join(note for entry in p['Record'].steps[-1]['quality']
                    for note in entry.get('notes', ()))


def held(p):
    return [f for entry in p['Record'].steps[-1]['quality'] for f in entry.get('findings', ())]


def issue(p):
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', specification='Made',
        by='A. Person')


@pytest.mark.parametrize('agent', ['helper', None])
def test_a_derived_specification_edited_down_waits_for_a_person(project, agent):  # noqa: F811
    top = float(project['Made'].ordinate.real.max())
    run(project, 'project.edit_specification', agent, breakpoints='20 0.0001\n2000 0.0001',
        **INSIDE)
    (found,) = under(project)
    limit = project.source_limit('Flight', None, statistic='tolerance')
    assert found.severity == 'blocks' and '20 to 2000 Hz' in found.finding
    measured = held(project)[0]['measured']
    assert measured == pytest.approx(10 * np.log10(limit.levels.max() / 1e-4), abs=0.01)
    assert measured > 40.0 and top > 1.0
    with pytest.raises(ProtocolError, match="person's alone"):
        accept(project, found.finding, 'helper')
    if project['Record'].unapproved():
        project['Record'].approve('A. Person')
    with pytest.raises(ProtocolError, match='Profile below its limit'):
        issue(project)
    accept(project, found.finding)
    assert under(project) == []


def test_one_band_under_the_limit_is_named(project):  # noqa: F811
    top = float(project['Made'].ordinate.real.max())
    run(project, 'project.edit_specification', breakpoints='\n'.join(
        f'{f} {top * by}' for f, by in ((20, 2), (100, 2), (110, 0.1), (200, 0.1), (210, 2),
                                        (2000, 2))), **INSIDE)
    (found,) = under(project)
    (band,) = held(project)[0]['bands']
    assert 100.0 < band[0] <= 110.0 and 200.0 <= band[1] < 210.0
    assert f'{band[0]:.4g} to {band[1]:.4g} Hz' in found.finding


def test_an_edit_over_the_limit_is_said_and_holds_nothing(project):  # noqa: F811
    run(project, 'project.scale_specification', decibels=2.0, **INSIDE)
    assert under(project) == [] and 'dB over the limit over Flight' in said(project)


def test_it_stays_until_it_is_accepted_whatever_is_edited_next(project):  # noqa: F811
    run(project, 'project.edit_specification', breakpoints='20 0.0001\n2000 0.0001', **INSIDE)
    run(project, 'project.set_band_edge', kind='abort', side='upper', segments='1',
        decibels=5.0, **INSIDE)
    run(project, 'project.edit_specification', warning='-3 3', **INSIDE)
    run(project, 'project.scale_specification', decibels=60.0, **INSIDE)
    assert held(project) == []
    waiting = {each.finding for each in under(project)}
    assert waiting
    for finding in waiting:
        accept(project, finding)
    assert under(project) == []


def test_a_profile_let_down_to_keep_the_rms_is_not_under_its_own_limit(project):  # noqa: F811
    run(project, 'project.derive_specification', source='Flight', rms='conserve',
        derivation='Record')
    name = project['Record'].steps[-1]['produced'][0]['name']
    run(project, 'project.set_band_edge', kind='abort', side='upper', segments='1',
        decibels=5.0, specification=name, derivation='Record')
    assert rnd.under_limit(project, 'Record', name) == []


def test_a_limit_that_cannot_be_made_again_is_said(project):  # noqa: F811
    project['Flight'].ordinate = project['Flight'].ordinate * 2.0
    run(project, 'project.set_band_edge', kind='abort', side='upper', segments='1',
        decibels=5.0, **INSIDE)
    assert 'is not held against the limit over Flight: Flight is not as it was read' in \
        said(project)


def test_a_random_margin_below_zero_waits_for_a_person(project):  # noqa: F811
    given = {'preset': 'free', 'margin_db': -20.0, 'reason': 'Told', **INSIDE}
    with pytest.raises(ProtocolError, match='-20 dB') as refusal:
        run(project, 'project.add_margin', **given)
    finding = str(refusal.value).split('"')[1]
    with pytest.raises(ProtocolError, match="person's alone"):
        accept(project, finding, 'helper')
    with pytest.raises(ProtocolError, match='-20 dB'):
        run(project, 'project.add_margin', 'helper', **given)
    accept(project, finding)
    run(project, 'project.add_margin', **given)
    with pytest.raises(ProtocolError, match='-19 dB'):
        run(project, 'project.add_margin', **{**given, 'margin_db': -19.0})
