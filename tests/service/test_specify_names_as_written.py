"""A record named 'Drop 2 m' is renamed in answers shown in inches, and the prefilled step is refused."""

from __future__ import annotations

import re

import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import names_said
from hertzforge.core.derivation import open_findings
from hertzforge.core.ranges import quantities_said
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.report import derivation, shown
from hertzforge.service import display_units
from hertzforge.service.ops_environment import _life_now

from .specify_clients import RECORD, Client
from .specify_states import flat, state

NAMES = ['Drop 2 m', '5 g Sine', 'Run 10 Hz to 2 kHz', '3 in bracket', 'Flight-2', 'Peak 3 m/s²', 'Step 2 m (1)',
         'Rail 7 N/m', 'A | B* 4 m']

SI_ACCELERATION = [name for name in display_units.systems()
                   if display_units.quantities_in_words('5 m/s²', name) == '5 m/s²']


@pytest.mark.parametrize('units', ['m-kg-N-s (g)', 'in-slinch-lbf-s (g)'])
def test_a_name_is_the_same_in_every_unit_system(units):
    c = Client(Project('n'), units=units)
    for name, level in (('Drop 2 m', 1.0), ('S2', 2.0)):
        c.project.add(name, flat(level))
    c.do('new_environment', name='Life')
    c.do('add_environment_event', environment='Life', event='E', kind='random', duration_s=60.0)
    for name in ('Drop 2 m', 'S2'):
        c.do('add_environment_source', environment='Life', event='E', source=name,
             source_class='field')
    c.do('start_derivation', environment='Life', event='E', name='R')
    table = next(v for v in c.op('derivation_stages', derivation='R').result['views']
                 if v.get('title') == 'Sources each operation opens with')
    offered = {row[0]: row[1] for row in table['rows']}['project.combine_sources'].split('\n')
    answer = c.op('combine_sources', source=offered[0], more='\n'.join(offered[1:]), keep=True,
                  derivation='R', statistic='envelope')
    assert offered == ['Drop 2 m', 'S2'] and answer.ok, answer.said


@pytest.mark.parametrize('units', display_units.systems())
@pytest.mark.parametrize('name', NAMES)
def test_a_name_in_a_sentence_stays_and_the_quantity_beside_it_does_not(name, units):
    said = f'{name}, 5 m/s² at 0.5 m; the peak of {name} and 3 N/m is over 0.5 to 2 m/s² ({name})'
    plain = said.replace(name, 'X')
    with names_said.kept(lambda: [name, '5', 'm/s**2', 'g^2/Hz']):
        for convert in (lambda text: display_units.quantities_in_words(text, units),
                        lambda text: display_units.lengths_in_words(text, units), shown.readings):
            assert convert(said) == convert(plain).replace('X', name)
            assert convert('9 m/s**2 at 5 m') != '9 m/s**2 at 5 m' or units.startswith('m-kg-N-s')
        # one that only begins or ends as the name does is no name
        assert quantities_said('0.5 m of 12 m', lambda *_: '') == ' of '


@pytest.mark.parametrize('units', display_units.systems())
def test_what_is_called_like_a_quantity_is_called_that_in_every_answer(units):
    """The object, the event, the environment, the person, the file, what it is to be called and
    what is not there."""
    c = Client(Project('n'), units=units)
    c.project.add('Drop 2 m', flat(1.0))
    c.do('new_environment', name='Rail 7 m')
    of = {'environment': 'Rail 7 m', 'event': '5 g Sine'}
    c.do('add_environment_event', kind='random', duration_s=60.0, location='Shelf 3 m up', **of)
    c.do('add_environment_source', source='Drop 2 m', source_class='field', **of)
    c.do('start_derivation', name='R 4 m', **of)
    refused = c.op('combine_sources', source='Drop 9 m', derivation='R 4 m')
    assert not refused.ok and 'Drop 9 m' in refused.said
    answers = [c.op('derivation_stages', derivation='R 4 m').result, c.op('open_findings',
               derivation='R 4 m').result, c.op('combine_sources', source='Drop 2 m', keep=True,
               statistic='envelope', derivation='R 4 m').result]
    said = str([each['views'] for each in answers if each])
    assert 'Drop 2 m' in said
    for other in ('Drop 78', 'Drop 6.', 'Rail 27', 'Rail 22', 'Shelf 1', 'Shelf 9', 'R 157', 'R 13'):
        assert other not in said


@pytest.mark.parametrize('units', display_units.systems())
def test_a_finding_is_accepted_by_the_words_it_is_shown_in(units):
    """Its name as it is, and its size in the units shown."""
    project = Project('n')
    project.add('Drop 2 m', flat(1.0))
    c = Client(project, units=units)
    c.do('new_environment', name='Life')
    c.do('add_environment_event', environment='Life', event='E', kind='random', duration_s=60.0)
    c.do('add_environment_source', environment='Life', event='E', source='Drop 2 m',
         source_class='field')
    c.do('start_derivation', environment='Life', event='E', name='Record')
    found = SpecifyFinding.of('skew_not_determined', record_name='Drop 2 m', channel_name='1Z+',
                              measured=5.0, unit='m/s²', effect='How late it is could not be told.')
    project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['Drop 2 m'], [],
                        quality=[{'record': 'Drop 2 m', 'findings': [found.as_dict()]}])

    def waiting():
        tables = [view for view in c.op('open_findings', **RECORD).result['views']
                  if view.get('title') == 'Open findings']
        return [said for table in tables for row in table['rows'] if (said := dict(
            zip(table['columns'], row, strict=True))['Shown']).startswith('Skew')]

    (said,) = waiting()
    assert 'Drop 2 m' in said and ('5 m/s²' in said) == (units in SI_ACCELERATION)
    c.do('accept_derivation_finding', finding=said, by='A. Person', text='Seen.', **RECORD)
    assert not waiting()


def test_a_sheet_and_a_report_say_a_name_as_it_is():
    project, names = state('random')
    c = Client(project)
    c.do('edit_environment_event', environment=project['Record'].environment,
         event=project['Record'].event, new_name='5 g Sine', location='Shelf 3 m up')
    for each in open_findings(project, project['Record'], *_life_now(project, project['Record'])):
        if each.severity == 'blocks':
            c.do('accept_derivation_finding', finding=each.finding, by='A. Person', **RECORD)
    accept_no_check(project)
    c.do('issue_derivation', by='A. Person', with_open=True, name='Drop 2 m', **RECORD)
    said = str([derivation.sheet_report(project).blocks, derivation.derivation_blocks(project)])
    assert '5 g Sine' in said and 'Shelf 3 m up' in said and 'Drop 2 m' in said and names
    assert not re.search(r'\{\{si:[^{}]*\}\} (?:Sine|up)|Drop \{\{', said)
