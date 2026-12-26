"""What an issue takes and what it keeps: the end of a derivation's chain unless a person chooses
an earlier one, and every finding as it stood."""

from __future__ import annotations

import pytest
from issue_checks import accept_no_check

from hertzforge.core.derivation import (
    DerivationRecord,
    ends_of_chain,
    finding_id,
    open_findings,
    replay,
    stale_in,
)
from hertzforge.core.specify_findings import FindingName
from hertzforge.project import _ISSUED_KINDS

from .specify_states import RECORD, ask, done, state

ISSUE = {**RECORD, 'by': 'A. Person', 'approve_agent': True}


def accept_all(project):
    """Accept what blocks, as a person does before an issue."""
    record, life = project['Record'], project['Life']
    for each in open_findings(project, record, life, life.event(record.event)):
        if each.severity == 'blocks' and each.accepts:
            record.accept(each.finding, 'A. Person', 'Known, and lived with', each.of)


def short_of(project, name, test_s):
    done(project, 'compress_test', source=name, test_duration=test_s, exponent=6.0,
                   convention='rms_exponent', q=10.0, basis='stated', allowed_db=20.0,
                   steady_gaussian=True, keep=True, **RECORD)
    # done again, it takes the name and the place of the first
    step = next(each for each in reversed(project['Record'].steps)
                if each['operation'] == 'project.compress_test'
                and each['reads'][0]['name'] == name)
    return step['produced'][0]['name']


@pytest.fixture
def compressed():
    """A profile with a margin, and then in a shorter test."""
    project, names = state('random')
    (margin,) = done(project, 'add_margin', specification=names['spec'], margin_db='3',
                     reason='Unit to unit', **RECORD)
    short = short_of(project, margin, 60.0)
    accept_all(project)
    return project, names['spec'], margin, short


def test_an_issue_takes_the_end_of_the_chain(compressed):
    project, _spec, _margin, short = compressed
    assert [each.name for each in ends_of_chain(project, project['Record'], _ISSUED_KINDS)] \
        == [short]
    done(project, 'issue_derivation', with_open=True, **ISSUE)
    assert project['Record'].specification['name'] == short
    assert 'earlier' not in project['Record'].issued


@pytest.mark.parametrize('which', [1, 2])
def test_an_earlier_product_is_issued_only_by_choice_and_says_so(compressed, which):
    project, named, short = compressed[0], compressed[which], compressed[3]
    said = ask(project, 'issue_derivation', with_open=True, specification=named, **ISSUE)
    assert said.kind == 'refused' and short in said.said and 'by choice' in said.said
    assert not project['Record'].frozen
    accept_all(project)
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification=named, earlier=True, **ISSUE)
    record = DerivationRecord.from_json(project['Record'].to_json())
    after = record.issued['earlier']['made_after']
    assert short in [each['name'] for each in after]
    assert record.intact and all(each['sha256'] and each['step'] for each in after)


def test_a_choice_of_an_earlier_one_that_is_none_is_refused(compressed):
    project, _spec, _margin, short = compressed
    for named in ('', short):
        said = ask(project, 'issue_derivation', with_open=True, specification=named, earlier=True, **ISSUE)
        assert said.kind == 'refused' and 'leave out' in said.said


def test_a_step_done_again_is_the_end_and_two_chains_are_asked_about(compressed):
    project, spec, margin, short = compressed
    again = short_of(project, margin, 120.0)
    ends = [each.name for each in ends_of_chain(project, project['Record'], _ISSUED_KINDS)]
    assert ends == [again] == [short], 'it takes the place and the name of the one before it'
    # the same operation on the first profile starts a chain of its own
    other = short_of(project, spec, 60.0)
    accept_all(project)
    said = ask(project, 'issue_derivation', with_open=True, **ISSUE)
    assert said.kind == 'refused' and again in said.said and other in said.said
    done(project, 'issue_derivation', with_open=True, specification=other, **ISSUE)


def test_a_stale_chain_left_aside_does_not_hold_the_issue_of_another_and_is_not_issued():
    project, names = state('random')

    def one(op, name, **given):
        return done(project, op, specification=name, **given, **RECORD)[0]

    floor = {'floor': 'nasa_heavy'}
    margin = {'preset': 'nasa_qualification'}
    aside = one('add_margin', one('workmanship_floor', names['spec'], **floor), **margin)
    end = one('workmanship_floor', one('add_margin', names['spec'], **margin), **floor)
    # the two chains are of two things, until a step of the first is done again
    assert not stale_in(project, aside)
    done(project, 'workmanship_floor', specification=names['spec'], floor='nasa_component', **RECORD)
    accept_all(project)
    said = ask(project, 'issue_derivation', with_open=True, specification=aside, **ISSUE)
    assert said.kind == 'refused' and 'stale' in said.said
    done(project, 'issue_derivation', with_open=True, specification=end, **ISSUE)


def test_an_issue_keeps_every_finding_as_it_stood(compressed):
    project, *_rest, short = compressed
    record, life = project['Record'], project['Life']
    first = open_findings(project, record, life, life.event(record.event), short)[0]
    record.accept(first.finding, 'A. Person', 'Known, and lived with', first.of)
    before = open_findings(project, record, life, life.event(record.event), short)
    accepted = {each['finding'] for each in record.acceptances}
    assert before and accepted and first not in before
    done(project, 'issue_derivation', with_open=True, **ISSUE)
    held = DerivationRecord.from_json(record.to_json()).issued['findings']
    assert {each['finding'] for each in held if each['accepted'] is None} \
        == {each.finding for each in before}
    for each in held:
        assert each['id'] == finding_id(
            FindingName(each['finding'], each.get('key', ''))) and each['kind'] and each['stage']
        if each['accepted']:
            assert each['accepted']['by'] == 'A. Person' and each['accepted']['at']
            assert each['accepted']['text'] == 'Known, and lived with'
    assert {each['finding'] for each in held if each['accepted']} == accepted
    assert record.intact


def test_a_replay_compares_the_findings_with_those_of_the_issue(compressed):
    project, *_rest = compressed
    done(project, 'issue_derivation', with_open=True, **ISSUE)
    assert replay(project, project['Record'])['findings'] == {'new': [], 'gone': []}
    # a rename is no difference, and what became of a source is one
    project.rename('Flight 1', 'Again')
    assert replay(project, project['Record'])['findings'] == {'new': [], 'gone': []}
    project['Again'].ordinate[:] *= 2.0
    found = replay(project, project['Record'])['findings']
    assert any('Again changed since it was added' in each for each in found['new'])
    said = ask(project, 'replay_derivation', **RECORD)
    assert 'Found now and not at issue' in str(said.views)
