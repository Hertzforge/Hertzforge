"""What the workspace is sent of each step beside what the step made: every step a finding is
about, and what a person has to know of a result, as fields and in words."""

from __future__ import annotations

from hertzforge.service import specify_status
from hertzforge.service.step_facts import CALLED

from . import test_specify_mimo as mimo
from .specify_states import ask, done, flat, life_of
from .test_specify_band_ends import ONE, banded
from .test_specify_random import COMBINE, SHAPE
from .test_specify_walk_fixes import three_flights  # noqa: F401 (a fixture)


def table(views, title):
    (held,) = [each for each in views if each['view'] == 'table' and each['title'] == title]
    return [dict(zip(held['columns'], row, strict=True)) for row in held['rows']]


def facts(project):
    """The facts of the record, the same as the table of the stages has them and as data."""
    shown = table(ask(project, 'derivation_stages', derivation='Record').views,
                  'What to know of a step')
    given = specify_status.status(project, 'Record', suggestions=False)['facts']
    assert [(int(row['Step']), row['Record'], row['Fact'], row['Shown']) for row in shown] == [
        (each['step'], each['record'], CALLED[each['fact']], each['said']) for each in given]
    return given


def test_ends_held_past_the_data_are_sent_with_their_step():
    project, name = banded(6)
    limit, _views = mimo.made_by(project, COMBINE, source=name, keep=True, **ONE)
    assert facts(project) == []
    mimo.made_by(project, SHAPE, max_breakpoints=12, limit=limit, low=15.0, high=2000.0, hold_ends=True, keep=True)
    (held,) = facts(project)
    assert (held['step'], held['record'], held['fact']) == (2, limit, 'ends_held')
    assert [(each['end'], each['to_hz']) for each in held['value']] == [
        ('first', 15.0), ('last', 2000.0)]
    assert 'no data behind it' in held['said'] and 'to 2000 Hz' in held['said']


def test_channels_pooled_are_sent_with_how_many_records_of_each(three_flights):  # noqa: F811
    project, given = three_flights
    mimo.run(project, COMBINE, **given, records='1-3', dof='101X+', pool_channels=True, keep=True)
    (pooled,) = facts(project)
    assert (pooled['step'], pooled['fact']) == (1, 'channels_pooled')
    assert pooled['value'] == {'101X+': 3, '101Y+': 3, '101Z+': 3}
    assert pooled['said'].startswith('Records of 3 channels pooled into one limit: 101X+ 3, ')


def findings(project):
    shown = table(ask(project, 'open_findings', derivation='Record').views, 'Open findings')
    given = specify_status.status(project, 'Record', suggestions=False)['findings']
    for row, each in zip(shown, given, strict=True):
        assert [int(k) for k in row['Steps'].split(', ') if k] == each['steps']
        assert row['Id'] == each['id']
    return shown


def test_a_finding_sends_every_step_it_is_about():
    project = life_of(flat(1.0), flat(2.0))
    for name in ('S1', 'S2'):
        done(project, 'combine_sources', source=name, derivation='Record',
             statistic='envelope', keep=True)
    done(project, 'edit_environment_event', environment='Life', event='E', duration_s=90.0)
    (row,) = [each for each in findings(project) if 'was changed after steps' in each['Finding']]
    assert (row['Step'], row['Steps']) == ('1', '1, 2')


def test_what_an_agent_chose_sends_every_step_it_chose_in():
    project = life_of(flat(1.0), flat(2.0))
    for name in ('S1', 'S2'):
        done(project, 'combine_sources', 'Helper', source=name, derivation='Record',
             statistic='envelope', keep=True)
    (row,) = [each for each in findings(project) if each['Finding'].startswith('An agent chose')
              and 'in step' in each['Finding']]
    assert row['Steps'] == '1, 2'
