"""What was measured, held against what is asked of it: a part past a record's end, and levels
written at a DOF the records are not of."""

from __future__ import annotations

import json

import pytest

from hertzforge.service.ops_specify_issue import list_findings
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.specify_status import status

from .specify_requests import done, flat, lived, made
from .test_specify_tones import flown, run  # noqa: F401


@pytest.mark.parametrize('part', ['2-90', '100-200'])
def test_a_part_past_the_end_of_the_record_is_refused_with_its_length(flown, part):  # noqa: F811
    last = float(flown['Run'].abscissa[-1])
    with pytest.raises(ProtocolError, match=f'Run begins at 0 s and ends at {last:.6g} s') as no:
        run(flown, 'project.replication_reference', source='Run', trim=part, derivation='Record')
    assert no.value.detail['param'] == 'trim'
    assert flown['Record'].steps == []


def _elsewhere(project):
    return [each['effect'] for step in project['R'].steps for entry in step['quality']
            for each in entry.get('findings', ()) if each['kind'] == 'written_elsewhere']


@pytest.mark.parametrize('dof, told', [('1X+', True), ('7Z+', True), ('1Z-', False), ('', False)])
def test_levels_written_at_a_dof_the_records_are_not_of_are_a_finding(dof, told):
    project = lived(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', dof=dof, keep=True, derivation='R')
    said = _elsewhere(project)
    assert len(said) == told
    if told:
        assert f'The records are of 1Z, and the levels are written at {dof}.' in said[0]
    # and where the limit is of the record's own, the step that shapes it may name another
    before = len(said)
    done(project, 'shape_profile', max_breakpoints=12, limit=made(project), dof='2Y+', keep=True,
         derivation='R')
    assert len(_elsewhere(project)) == before + 1


@pytest.mark.parametrize('operation, params', [
    ('combine_sources', {'source': 'S1', 'more': 'S2'}), ('shape_profile', {'max_breakpoints': 12})])
def test_the_finding_names_the_field_that_clears_it_and_says_once_to_do_the_step_again(operation, params):
    """A screen opens the step on the field, and reads no words to find it."""
    project = lived(flat(1.0), flat(2.0))
    if operation == 'shape_profile':
        done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='R')
        params = {**params, 'limit': made(project)}
    done(project, operation, **params, dof='1X+', keep=True, derivation='R')
    step = len(project['R'].steps)
    said, = (each for each in status(project, 'R', suggestions=False)['findings']
             if each['finding'].startswith('Written at a DOF'))
    assert said['clears'].count('again') == 1 and f'do step {step} again' in said['clears']
    assert said['field'] == {'step': step, 'operation': f'project.{operation}', 'param': 'dof'}
    table = list_findings(project, {'derivation': 'R'})[1]
    row, = (dict(zip(table['columns'], each, strict=True)) for each in table['rows']
            if each[2] == said['finding'])
    assert json.loads(row['Field']) == said['field']
    assert {each['field'] is None for each in status(project, 'R', suggestions=False)['findings']
            if each is not said and not each['finding'].startswith('Written at a DOF')} <= {True}
