"""The specification sheet prints what the steps and the issue recorded, read from the record and
not worked out again: each value is changed in a record, and the sheet says the changed one."""

from __future__ import annotations

import copy

import pytest

from hertzforge.core.acts import PERSON
from hertzforge.core.derivation import open_findings
from hertzforge.core.mission import MARGIN_FIRST, ORDER_WORDS
from hertzforge.core.ranges import lasting
from hertzforge.report import derivation as told
from hertzforge.report.shown import in_units
from hertzforge.service import projects, reports
from hertzforge.service.protocol import ProtocolError
from hertzforge.units import SYSTEMS

from .specify_projects import asked
from .specify_states import ask, done

RECORD = {'derivation': 'Record'}


def issued(project, specification, **given):
    """The project with the specification issued, everything that blocks it accepted."""
    record = project['Record']
    life = project[record.environment]
    for each in open_findings(project, record, life, life.event(record.event), specification):
        if each.severity == 'blocks':
            done(project, 'accept_derivation_finding', finding=each.finding, by='A. Person', **RECORD)
    done(project, 'issue_derivation', with_open=True, specification=specification, by='A. Person', **given,
         **RECORD)
    return project


def made_by(operation, **given):
    """A project a request to the operation was answered in, and the specification it ends in."""
    project, params = asked(operation)
    done(project, operation, **{**params, **given})
    # done again, it keeps the name of the first
    made = next(step for step in reversed(project['Record'].steps)
                if step['operation'] == f'project.{operation}')['produced'][0]['name']
    if operation == 'compress_test':
        (made,) = done(project, 'shape_profile', max_breakpoints=12, limit=made, shape='lines', keep=True, **RECORD)
    return project, made


def facts(project, name='Record'):
    record = project[name]
    return dict(told.sheet(record, project[record.environment], project)['facts'])


def with_quality(project, key, change):
    """The project with the quality entries of the issued record that have `key` changed."""
    record = project['Record']
    entries = [entry for step in record._steps for entry in step['quality'] if key in entry]
    assert entries, key
    for entry in entries:
        change(entry)
    return project


def test_a_mix_says_the_tolerance_and_the_level_of_its_tones_in_the_units_of_the_page():
    project, params = asked('mixed_specification')
    made = done(project, 'mixed_specification', **{**params, 'tolerance_db': 1.5})[0]
    issued(project, made)
    assert facts(project)['Tone tolerance'] == '±1.5 dB, chosen by a person'
    (tone, *_rest), = [entry['tones'] for step in project['Record'].steps
                       for entry in step['quality'] if entry.get('tones')]
    assert tone['unit'] == 'm/s²'
    text = '\n'.join(in_units(block['text'], SYSTEMS['m-kg-N-s (g)'])
                     for block in told.derivation_blocks(project) if block['kind'] == 'text')
    assert f'| {tone["level"] / 9.80665:.4g} | envelope |' in text


def test_the_number_of_shocks_is_of_the_last_step_that_stated_it():
    project, made = made_by('shape_shock', shocks=2, directions='both')
    done(project, 'set_number_of_shocks', specification=made, number_of_shocks=5, **RECORD)
    assert facts(issued(project, made))['Shocks'] == '5 shocks each axis and direction'


@pytest.mark.parametrize('operation, track, exponent', [
    ('damage_test', 'damage', 'exponent 6 on the rms'),
    ('compress_test', 'exponent rule', 'exponent 6 on the rms')])
def test_the_time_in_service_is_the_one_the_step_recorded(operation, track, exponent):
    project = issued(*made_by(operation))
    entry = [entry for step in project['Record'].steps for entry in step['quality']
             if entry.get('track') == track][-1]
    lasted = entry['service_duration']
    # in minutes, and in the seconds a controller is set to
    seconds = f'{lasting(lasted)} ({lasted:.4g} s) of service'
    said = facts(project)['Duration']
    assert seconds in said
    # who chose the exponent is said, as is who chose the time
    assert f'{exponent}: both chosen by {PERSON}' in said
    with_quality(project, 'service_duration', lambda each: each.update(service_duration=4321.0))
    assert f'{lasting(4321.0)} (4,321 s) of service' in facts(project)['Duration']
    assert seconds not in facts(project)['Duration']


def test_an_exponent_an_agent_chose_is_said_to_be_the_agents():
    project = issued(*made_by('compress_test'))
    (step,) = [each for each in project['Record']._steps if 'exponent' in each['params']]
    step['chosen']['exponent'] = {'by': 'agent', 'name': 'helper'}
    assert facts(project)['Duration'].endswith(
        f': chosen by {PERSON}; at exponent 6 on the rms: chosen by an agent')


def test_a_margin_is_named_by_the_words_its_step_recorded():
    project = issued(*made_by('add_margin', preset='nasa_protoflight'))
    (margin,) = [entry['margin'] for step in project['Record'].steps
                 for entry in step['quality'] if 'margin' in entry]
    assert facts(project)['Margin'].startswith(f'{margin["label"]}: ')
    with_quality(project, 'margin', lambda each: each['margin'].update(label='Words of then'))
    assert facts(project)['Margin'].startswith('Words of then: ')
    page = '\n'.join(block.get('text', '') for block in told.derivation_blocks(project))
    assert margin['name'] not in page and 'Words of then' in page


def test_the_open_findings_are_those_the_issue_recorded():
    project = issued(*made_by('add_margin'))
    record = project['Record']
    then = copy.deepcopy(record.issued['findings'])
    entry = {'id': '0', 'kind': 'origin_not_stated', 'stage': 'sources', 'step': None, 'steps': [],
             'said': 'Seen at issue', 'effect': '', 'action': '', 'severity': 'look',
             'finding': 'Seen at issue', 'accepted': None}
    given = {'by': 'A. Person', 'at': '2026-01-01T00:00:00+00:00', 'text': 'Seen'}
    for held, words in (([entry], '1 open, needs a look: Seen at issue'),
                        ([{**entry, 'accepted': given}], 'none open'), ([], 'none open')):
        record.issued['findings'] = held
        assert facts(project)['Findings'].endswith(f'accepted by a person; {words}')
    # one kept by no version before this is worked out as it was
    del record.issued['findings']
    assert 'accepted by a person' in facts(project)['Findings']
    record.issued['findings'] = then


def test_an_earlier_product_issued_by_choice_says_what_was_made_after_it():
    project, made = made_by('add_margin')
    before = next(entry['name'] for step in project['Record'].steps
                  if step['operation'] == 'project.add_margin' for entry in step['reads'])
    at = 1 + next(k for k, step in enumerate(project['Record'].steps)
                  if step['operation'] == 'project.add_margin')
    issued(project, before, earlier=True)
    assert facts(project)['Issued by choice'] == (
        f'An earlier specification than the derivation ends in. Made after it: `{made}` '
        f'(step {at})')
    text = '\n'.join(block.get('text', '') for block in told.derivation_blocks(project))
    assert f'Issued by choice, and not where the derivation ends. Made after it: `{made}`' in text
    assert 'Issued by choice' not in facts(issued(*made_by('add_margin')))


def test_a_floor_says_the_order_it_and_the_margin_were_applied_in():
    project, made = made_by('add_margin')
    (made,) = done(project, 'workmanship_floor', **{
        **asked('workmanship_floor')[1], 'specification': made,
        'order': MARGIN_FIRST})
    issued(project, made)
    said = facts(project)['Margin']
    (order,) = [each['order'] for each in told.content(
        project['Record'], project['Life'], project)['orders']]
    assert order == MARGIN_FIRST and f'Order: {ORDER_WORDS[order]}' in said


def test_the_sheet_alone_is_a_template_of_its_own(tmp_path):
    project = issued(*made_by('add_margin'))
    name = project['Record'].specification['name']
    assert ['specify_sheet', 'Specification sheet'] in reports.templates(project, {})['templates']
    for given in ({}, {'specification': name}):
        made = reports.generate(project, {'template': 'specify_sheet', 'name': 'Sheet', **given})
        assert project[made].blocks == told.sheet_report(project, name).blocks
        text = '\n'.join(block.get('text', '') for block in project[made].blocks)
        assert 'Specification Sheet' in project[made].title
        assert '## Derivation of' not in text and 'Specification Summary' not in text
        out = tmp_path / 'sheet.html'
        assert reports.export(projects.OpenProject(project).project,
                              {'name': made, 'path': str(out)})['path'] and out.stat().st_size


def test_a_sheet_is_only_of_what_a_derivation_issued():
    project, made = made_by('add_margin')
    for given, words in (({}, 'none is issued'), ({'specification': made}, 'no derivation issued')):
        with pytest.raises(ProtocolError, match=words):
            reports.generate(project, {'template': 'specify_sheet', **given})
    assert ask(project, 'issue_derivation', with_open=True, specification='Nothing', by='A. Person',
               **RECORD).kind == 'refused'
