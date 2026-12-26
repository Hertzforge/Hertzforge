"""A step that rests on what its derivation has since made again is stale: it is told, it holds the
issue, and nothing is written from what it made (`core.derivation.superseded_inputs`)."""

from __future__ import annotations

import copy
import itertools
import re

import pytest

from hertzforge import Project
from hertzforge.core.derivation import (
    open_findings,
    stale_product,
    superseded_findings,
    superseded_inputs,
)
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.service import specify_status

from . import test_specify_screen as scr
from .specify_states import RECORD, ask, done, flat, life_of, state

#: a step at each stage past the sources, each made from what the one before it made
WORK = (('screen', 'project.screen_data'), ('reduce', 'project.reduce_data'),
        ('combine', 'project.combine_sources'), ('shape', 'project.shape_profile'),
        ('margin_duration', 'project.add_margin'), ('check_issue', 'project.tailor_notches'))
PAIRS = list(itertools.combinations(range(len(WORK)), 2))


def _step(project: Project, k: int, read: str, level: float, name: str) -> str:
    """The work of stage `k` on `read`, giving a level under a name."""
    project[name] = flat(level)
    stage, operation = WORK[k]
    project.append_step('Record', stage, operation, {'source': read}, {'source': 'person'},
                        [read], [name])
    return name


def _chain() -> tuple[Project, list[str]]:
    project, made = life_of(flat(1.0)), ['S1']
    for k in range(len(WORK)):
        made.append(_step(project, k, made[-1], 2.0 + k, f'Made {k}'))
    return project, made


def _open(project: Project, specification: str | None = None) -> list:
    record, life = project['Record'], project['Life']
    return open_findings(project, record, life, life.event(record.event), specification)


def _stale(project: Project) -> list:
    return [each for each in _open(project)
            if ' is stale: it rests on ' in each.finding]


def _held(project: Project) -> set[int]:
    """The steps the findings say are stale or rest on one that is, from 0."""
    return {each.step for each in _stale(project)} | {
        int(number) - 1 for each in _stale(project)
        for number in re.findall(r'\d+', each.effect)}


@pytest.mark.parametrize('called', ['a new name', 'the same name'])
@pytest.mark.parametrize(('again', 'later'), PAIRS)
def test_every_later_stage_is_stale_once_an_earlier_one_is_done_again(again, later, called):
    project, made = _chain()
    assert not _stale(project)
    name = f'Again {again}' if called == 'a new name' else made[again + 1]
    _step(project, again, made[again], 50.0, name)
    if called == 'the same name' and WORK[again][0] == 'screen':
        # a record worked on again at Screen has its own finding, a step each, and not a second
        assert not _stale(project)
        assert later in {each.step for each in _open(project)
                         if 'as it was before it was worked on at Screen' in each.finding}
        return
    assert later in _held(project)
    (first,) = _stale(project)
    assert (first.step, first.severity, first.accepts) == (again + 1, 'blocks', False)
    assert f'Step {again + 2} ' in first.finding
    assert f'{made[again + 1]} (' in first.finding and f'step {len(WORK) + 1} ' in first.finding
    # done again as far as the later stage, that stage is not stale and what is after it is
    read = name
    for k in range(again + 1, later + 1):
        read = _step(project, k, read, 60.0 + k, f'Again {k}')
    assert {each.step for each in _stale(project)} == (
        {later + 1} if later + 1 < len(WORK) else set())


def test_a_step_done_again_with_the_same_result_replaces_nothing():
    project, made = _chain()
    _step(project, 2, made[2], 4.0, 'The Same')
    assert not _stale(project)


def test_a_step_that_read_both_used_both():
    project, made = _chain()
    second = _step(project, 1, made[1], 70.0, 'Another Reduction')
    project.append_step('Record', 'combine', 'project.combine_sources',
                        {'source': made[2], 'more': second},
                        {'source': 'person', 'more': 'person'}, [made[2], second], [made[3]])
    assert not [each for each in superseded_inputs(project, project['Record']) if each > 6]


def test_the_limit_of_another_channel_replaces_nothing():
    project = life_of(flat(1.0, 2.0, dof=['1X+', '1Z+']))
    for record, dof in (('1', '1X+'), ('2', '1Z+')):
        (limit,) = done(project, 'combine_sources', source='S1', records=record, dof=dof, statistic='envelope',
                        keep=True, **RECORD)
        done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)
    assert not _stale(project)


@pytest.fixture
def superseded():
    """A profile shaped on a limit at P95/50, and the limit then done again at P99/90."""
    project = life_of(flat(1.0, 1.4, 1.2, 1.1), flat(2.0, 2.2, 2.4, 1.9))
    given = {'source': 'S1', 'more': 'S2', 'keep': True, **RECORD}
    (limit,) = done(project, 'combine_sources', statistic='P95/50', **given)
    (spec,) = done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)
    done(project, 'combine_sources', statistic='P99/90', **given)
    return project, spec


def test_a_superseded_limit_holds_the_issue(superseded):
    project, spec = superseded
    assert 'Nothing found stands in the way' not in ask(project, 'open_findings', **RECORD).said
    (found,) = _stale(project)
    said = ask(project, 'issue_derivation', with_open=True, specification=spec, by='A. Person', **RECORD)
    assert said.kind == 'refused'
    names = {each.finding for each in _open(project, spec)
             if each.severity == 'blocks' and each.accepts} - {found.finding}
    for each in names:
        done(project, 'accept_derivation_finding', finding=each, by='A. Person', **RECORD)
    said = ask(project, 'issue_derivation', with_open=True, specification=spec, by='A. Person', **RECORD)
    assert said.kind == 'refused' and found.words in said.said
    # nobody takes it away by accepting it, and doing the step again does
    before = project['Record'].sha256
    for agent in ({'agent': 'helper'}, {}):
        said = ask(project, 'accept_derivation_finding', finding=found.finding, by='A. Person',
                   **agent, **RECORD)
        assert said.kind == 'refused' and project['Record'].sha256 == before
    assert found.why_not in said.said
    # nor does an acceptance a record already holds, as one from an earlier version may
    project['Record'].accept(found.finding, 'A. Person', 'It does not matter')
    assert stale_product(project, project['Record'], spec) == [found.words]
    assert _stale(project) == [found]
    said = ask(project, 'issue_derivation', with_open=True, specification=spec, by='A. Person', **RECORD)
    assert said.kind == 'refused' and found.words in said.said
    limit = [each for each in project['Record'].steps if each['stage'] == 'combine'][-1][
        'produced'][0]['name']
    done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)
    assert not _stale(project)
    for each in _open(project, spec):
        if each.severity == 'blocks':
            done(project, 'accept_derivation_finding', finding=each.finding, by='A. Person',
                 **RECORD)
    done(project, 'issue_derivation', with_open=True, specification=spec, by='A. Person', **RECORD)


def test_a_limit_over_one_source_more_replaces_the_limit():
    project = life_of(flat(1.0, 1.4), flat(2.0, 2.2), flat(5.0, 6.0))
    given = {'source': 'S1', 'statistic': 'envelope', 'keep': True, **RECORD}
    (limit,) = done(project, 'combine_sources', more='S2', **given)
    done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)
    done(project, 'combine_sources', more='S2\nS3', **given)
    assert [each.step for each in _stale(project)] == [1]


def test_a_record_reduced_and_then_screened_is_reduced_again():
    project = scr.project.__wrapped__() if hasattr(scr.project, '__wrapped__') \
        else scr.project._get_wrapped_function()()
    done(project, 'reduce_data', source='Flight', **RECORD)
    record = project['Record']
    assert not superseded_inputs(project, record)
    done(project, 'screen_data', source='Flight', **RECORD)
    ((at, inputs),) = superseded_inputs(project, record).items()
    assert at == len(record.steps) - 2 and inputs[0][0] == 'Flight'
    done(project, 'reduce_data', source=inputs[0][3], **RECORD)
    assert not _stale(project)


def test_no_folder_is_written_from_a_stale_reference(tmp_path):
    project, _names = state('mimo')

    def mapped(name: str, gain: float) -> str:
        field = copy.deepcopy(project['Run 1'])
        field.ordinate = field.ordinate * gain
        project.add(name, field)
        project.append_step('Record', 'reduce', 'project.expand_field', {'source': 'Run 1'},
                            {'source': 'person'}, ['Run 1'], [name])
        return name

    (spec,) = done(project, 'derive_reference_matrix', source=mapped('Mapped', 1.0), more='Run 2',
                   exponent=7.0, service_seconds=60.0, test_seconds=60.0, margin_db=0.0, **RECORD)
    folder = {'specification': spec, 'folder': str(tmp_path / 'reference'), **RECORD}
    mapped('Mapped With More Modes', 1.5)
    said = ask(project, 'write_reference_folder', **folder)
    assert said.kind == 'refused' and 'is stale' in said.said
    assert not (tmp_path / 'reference').exists()
    project['Record'].accept(_stale(project)[0].finding, 'A. Person')
    assert ask(project, 'write_reference_folder', **folder).kind == 'refused'
    # done again, it takes the place and the name of the first
    assert not done(project, 'derive_reference_matrix', source='Mapped With More Modes',
                    more='Run 2', exponent=7.0, service_seconds=60.0, test_seconds=60.0,
                    margin_db=0.0, **RECORD)
    done(project, 'write_reference_folder', **folder)


# ---- what a step found before it was replaced ------------------------------------------------


def _found(name: str, record: str) -> dict:
    """The quality of a step that found something of this record that blocks an issue."""
    return {'record': 'S1', 'findings': [SpecifyFinding.of(
        'profile_under_limit', record_name=record, measured=float(len(name)), unit='dB',
        effect=f'Found by {name}.').as_dict()]}


def _combined(project, level, name, found, **more):
    project[name] = flat(level)
    project.append_step('Record', 'combine', 'project.combine_sources', {'statistic': name},
                        {'statistic': 'person'}, ['S1'], [name], quality=[_found(found, name)],
                        **more)


def _shaped(project, limit, level, name):
    project[name] = flat(level)
    project.append_step('Record', 'shape', 'project.shape_profile', {}, {}, [limit], [name])


def test_what_a_replaced_step_found_is_history():
    project = life_of(flat(1.0))
    _combined(project, 2.0, 'Limit', 'first')
    _shaped(project, 'Limit', 3.0, 'Shaped')
    (old,) = [each for each in _open(project) if each.kind == 'profile_under_limit']
    _combined(project, 4.0, 'Limit Again', 'second')
    left = [each for each in _open(project) if each.kind == 'profile_under_limit']
    # the shape that rests on the old limit is stale, and what the old limit found is history
    assert [each.step for each in left] == [2] and [each.step for each in _stale(project)] == [1]
    assert superseded_findings(project, project['Record']) == [(old, 2)]
    said = specify_status.status(project, 'Record', suggestions=False)
    assert [(each['finding'], each['steps'], each['by_step']) for each in said['superseded']] \
        == [(old.finding, [1], 3)]
    assert old.finding not in {each['finding'] for each in said['findings']}
    views = ask(project, 'open_findings', **RECORD).views
    assert views[2]['title'] == 'Superseded findings'
    assert views[0]['rows'][1]['value'] == str(len(_open(project)))
    # the record holds both
    assert [step['quality'][0]['findings'][0]['effect'] for step in project['Record'].steps
            if step.get('quality')] == ['Found by first.', 'Found by second.']


def test_what_is_issued_keeps_what_its_own_steps_found():
    project = life_of(flat(1.0))
    _combined(project, 2.0, 'Limit', 'first')
    _shaped(project, 'Limit', 3.0, 'Shaped')
    _combined(project, 4.0, 'Limit Again', 'second')
    assert 0 in {each.step for each in _open(project, 'Shaped')
                 if each.kind == 'profile_under_limit'}


def test_a_margin_on_a_product_in_its_place_does_not_replace_what_made_it():
    project = life_of(flat(1.0))
    _combined(project, 2.0, 'Limit', 'first')
    project['Limit'] = flat(4.0)
    project.append_step('Record', 'margin_duration', 'project.add_margin', {}, {}, ['Limit'], ['Limit'])
    assert [each.step for each in _open(project) if each.kind == 'profile_under_limit'] == [0]
    assert not superseded_findings(project, project['Record'])


def test_an_agent_that_replaces_a_persons_step_clears_nothing_it_found():
    project = life_of(flat(1.0))
    _combined(project, 2.0, 'Limit', 'first')
    _combined(project, 4.0, 'Limit Again', 'second', recorded_by={'by': 'agent', 'name': 'helper'})
    assert {each.step for each in _open(project) if each.kind == 'profile_under_limit'} == {0, 1}
    assert not superseded_findings(project, project['Record'])


@pytest.mark.parametrize('copied', [True, False])
def test_a_step_recorded_by_hand_on_the_record_itself_is_not_stale(copied):
    """Screening it later, as a copy or in its place, changes nothing a hand did before."""
    project = life_of(flat(1.0))
    project.add('Read Elsewhere', flat(2.0))
    project.append_step('Record', 'reduce', 'read by eye', {}, {}, ['S1'], ['Read Elsewhere'],
                        by_hand=True, recorded_by={'by': 'person', 'name': 'A. Person'})
    name = 'S1 Screened' if copied else 'S1'
    project[name] = flat(1.5)
    project.append_step('Record', 'screen', 'project.screen_data', {}, {}, ['S1'], [name])
    assert not [each.finding for each in _open(project)
                if each.kind in ('step_stale', 'screened_since')]
    assert not stale_product(project, project['Record'], 'Read Elsewhere')
    # one an operation ran is
    project['Reduced'] = flat(3.0)
    project.append_step('Record', 'reduce', 'project.reduce_data', {}, {}, [name], ['Reduced'])
    project[name] = flat(1.7)
    project.append_step('Record', 'screen', 'project.screen_data', {}, {}, ['S1'], [name])
    assert [each.step for each in _open(project)
            if each.kind in ('step_stale', 'screened_since')] == [2]
