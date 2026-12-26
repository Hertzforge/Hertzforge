"""The time on test stated a second time takes the place of the first, in every revision, and a
check that read its peaks over another time than the test runs is out of date."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import open_findings
from hertzforge.core.specify_findings import with_unit
from hertzforge.service.stale_together import together

from .specify_requests import done, request
from .test_specify_issue_form import accepted, begun
from .test_specify_revisions_apart import derived, end, issue

DURATION, CHECK = 'project.set_test_duration', 'project.check_feasibility'


def lasting(project, seconds, record='R', **given):
    done(project, 'set_test_duration', specification=end(project, record), derivation=record,
         **{'test_duration': seconds, 'reason': 'ours', **given})


def checked(project, record='R', **given):
    done(project, 'check_feasibility', specification=end(project, record), derivation=record,
         acceleration=5000.0, **given)


def of_time(project, record='R'):
    held = project[record]
    life = project[held.environment]
    return [each for each in open_findings(project, held, life, life.event(held.event))
            if each.kind == 'check_time']


def operations(project, record='R'):
    return [each['operation'] for each in project[record].steps]


@pytest.fixture(params=['first', 'next'])
def timed(request):
    """A derivation with its time stated and its check made, and its name: the first of its
    specification, and the next revision of one issued."""
    project, record = derived(2.0), 'R'
    lasting(project, 90.0)
    checked(project)
    if request.param == 'next':
        issue(project, name='Truck')
        record = begun(project)
    return project, record


def test_the_time_done_again_replaces_its_step_and_the_check_before_it_is_out_of_date(timed):
    project, record = timed
    before = operations(project, record)
    assert not of_time(project, record)
    for seconds, given in ((180.0, {}), (240.0, {}), (0.0, {'preset': 'smc_acceptance'})):
        lasting(project, seconds, record, **given)
        assert operations(project, record) == before
        found, = of_time(project, record)
        assert 'over 90 s' in found.words and found.severity == 'blocks' and found.accepts
        if seconds:
            assert f'{seconds / 60:g} min' in found.words
    refused = request(project, 'issue_derivation', derivation=record, by='A. Person',
                      with_open=True)
    assert refused.kind == 'refused' and 'over 90 s' in refused.said
    checked(project, record)
    assert not of_time(project, record) and operations(project, record) == before
    issue(project, record)


def test_a_person_can_accept_the_check_as_it_was_and_of_that_time_alone(timed):
    project, record = timed
    lasting(project, 180.0, record)
    accepted(project, record)
    assert not of_time(project, record)
    lasting(project, 240.0, record)
    assert of_time(project, record), 'what was accepted is of 180 s'


def test_a_time_typed_for_the_check_is_held_to_the_time_the_test_runs():
    project = derived(2.0)
    lasting(project, 90.0)
    checked(project, duration=60.0)
    found, = of_time(project)
    assert 'over 60 s' in found.words and 'Duration' in found.action


def test_what_waits_is_counted_as_it_is_listed():
    """Several steps that wait to be run again are one finding in the list and one to settle."""
    project = accepted(derived(2.0))
    project['S1'].ordinate = project['S1'].ordinate * 2.0
    held = project['R']
    life = project[held.environment]
    found = open_findings(project, held, life, life.event(held.event))
    listed = [each for each in together(found)[0] if each.severity == 'blocks']
    assert len(listed) < sum(each.severity == 'blocks' for each in found)
    needs, = [each['needs'] for each in life.plan(project)]
    assert needs.startswith(f'settle {len(listed)} finding')


@pytest.mark.parametrize(('name', 'said'), [
    ('Overshoot (Flight, 1Z+): 12.9 dB over the limit at 237 Hz, against 3',
     'Overshoot (Flight, 1Z+): 12.9 dB over the limit at 237 Hz, against 3 dB'),
    ('Low share (Flight): 41.5 % of the record, against 90, at 1 to 2 s',
     'Low share (Flight): 41.5 % of the record, against 90 %, at 1 to 2 s'),
    ('Travel (Spec): 0.5 m/s peak, against 1.25 m/s', None),
    ('High kurtosis (Flight): 8.2 kurtosis, highest frame, against 4', None),
    ('No sources: 2 records, against 3', None)])
def test_an_accepted_finding_that_is_gone_is_still_read_with_its_unit(name, said):
    assert with_unit(name) == (said or name)


def test_a_level_and_a_margin_make_the_check_out_of_date_and_a_tolerance_does_not():
    for op, given, stale in (('scale_specification', {'decibels': 2.0}, True),
                             ('add_margin', {'margin_db': 6.0, 'reason': 'more'}, True),
                             ('set_tolerance', {'alarm_db': 2.0, 'abort_db': 4.0}, False)):
        project = derived(2.0)
        lasting(project, 90.0)
        checked(project)
        number = len(project['R'].steps)
        source = project['R'].steps[-3]['reads'][0]['name'] if op == 'add_margin' else end(project)
        done(project, op, specification=source, derivation='R', **given)
        held = project['R']
        life = project[held.environment]
        waits = [each for each in open_findings(project, held, life, life.event(held.event))
                 if each.severity == 'blocks' and number - 1 in (each.steps or (each.step,))]
        assert bool(waits) == stale, (op, [each.words for each in waits])
