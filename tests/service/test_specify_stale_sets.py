"""A step done again over other inputs than before, more of them or fewer, makes the product it
gave before out of date, whatever operation it is."""

from __future__ import annotations

import copy

import pytest

from hertzforge.core.derivation import _BESIDE, stale_in, stale_product

from . import specify_states as st
from . import test_specify_tones as tones
from .specify_clients import RECORD, Client
from .specify_projects import OPERATIONS, REQUESTS, asked


def last(project):
    return [each['name'] for each in project['Record'].steps[-1]['produced']]


def test_tones_lifted_again_over_more_runs():
    project = st._raw(tones.two_runs)()
    person = Client(project)
    person.do('lift_tones', source='Run 1', classes='100: sine; 406: narrowband', **RECORD)
    person.do('derive_specification', source='Run 1 Floor', statistic='envelope',
              max_breakpoints=4, **RECORD)
    person.do('mixed_specification', floor=last(project)[0], tones='Tones of Run 1',
              narrowbands='Narrowbands of Run 1', **RECORD)
    old = last(project)[0]
    person.do('lift_tones', source='Run 1', more='Run 2', classes=tones.CLASSES, **RECORD)
    assert stale_in(project, old)


def test_a_field_expanded_again_with_another_model():
    project, _ = st.state('field')
    person = Client(project)
    field = {'source': 'Field', 'controls': '6, 23', 'allowed_db': 3.0, 'bands': st.mimo.BANDS,
             'rule': 'nearest'}
    person.do('expand_field', shapes='Bar Modes', nearest=10, **field, **RECORD)
    old = person.do('derive_reference_matrix', source='Field at Control Points', exponent=7.0,
                    service_seconds=60.0, test_seconds=60.0, margin_db=0.0, **RECORD).added[0]
    person.ask('project.duplicate', names=['Bar Modes'])
    other = next(name for name in project if name.startswith('Bar Modes '))
    project[other].frequency = project[other].frequency * 1.03
    person.do('expand_field', shapes=other, nearest=9, **field, **RECORD)
    assert stale_in(project, old)


def test_a_mixed_specification_made_again_without_its_narrowbands():
    project, _ = st.state('tones')
    person = Client(project)
    floor = project['Record'].steps[-1]['reads'][0]['name']
    person.do('margin_on_tones', floor='Mixed Specification', tones='Mixed Specification Sines',
              margin_db=3.0, **RECORD)
    old = last(project)[0]
    person.do('mixed_specification', floor=floor, tones='Tones of Run 1', **RECORD)
    assert stale_in(project, old)


def test_a_damage_test_done_again_over_more_events_is_not_issued_as_it_was():
    project = st.life_of(st.flat(1.0), st.flat(2.0))
    person = Client(project)
    person.do('add_environment_event', environment='Life', event='E2', kind='random',
              duration_s=600.0)
    person.do('add_environment_source', environment='Life', event='E2', source='S2',
              source_class='field')
    damage = {'test_duration': 60.0, 'allowed_db': 20.0, 'b': 6.0, 'q': 10.0, 'basis': 'x',
              'steady_gaussian': True, 'keep': True, **RECORD}
    person.do('damage_test', spectra='S1', events='E', **damage)
    person.do('damage_test_margin', source=last(project)[0], preset='nasa_protoflight',
              keep=True, **RECORD)
    old = last(project)[0]
    person.do('damage_test', spectra='S1; S2', events='E; E2', **damage)
    answer = person.op('issue_derivation', specification=old, by='A. Person', **RECORD)
    assert not answer.ok
    assert stale_in(project, old)


def stale():
    """A profile whose limit was made again with another statistic, and the statistic."""
    project = st.life_of(st.flat(1.0), st.flat(2.0))
    person = Client(project)
    both = {'source': 'S1', 'more': 'S2', 'keep': True, **RECORD}
    limit = person.do('combine_sources', statistic='envelope', **both).added[0]
    made = person.do('shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD).added[0]
    person.do('combine_sources', statistic='P95/50', **both)
    assert stale_in(project, made)
    return project, person, made


def test_a_stale_specification_is_not_written_to_a_file(tmp_path):
    _project, person, made = stale()
    answer = person.op('save_as', object=made, format='hforge',
                       path=str(tmp_path / 'stale.hforge'))
    assert not answer.ok
    assert 'out of date' in answer.said or 'again' in answer.said, answer.said


#: the parameters that name what a step works on, against those it only reads beside (`_BESIDE`)
DATA = {'data', 'floor', 'limit', 'more', 'narrowbands', 'records', 'source', 'sources',
        'specification', 'spectra', 'tones'}


def of_step(op, path):
    """A project with the step an operation records last, the record and the step; None for one
    that records no product of its own."""
    project, params = asked(op, path)
    before = {name: len(obj.steps) for name, obj in project.items() if hasattr(obj, 'steps')}
    st.done(project, op, **params)
    for name, count in before.items():
        for step in reversed(project[name].steps[count:]):
            if step['produced'] and step['operation'] == f'project.{op}':
                return project, name, step
    return None


#: says something of the one specification it names, where that stands
OF_ONE = {'set_test_duration', 'set_number_of_shocks'}
MADE = sorted(op for op in REQUESTS
              if any(param.name == 'derivation' for param in OPERATIONS[op].params))


@pytest.fixture(scope='module')
def steps(tmp_path_factory):
    folder = tmp_path_factory.mktemp('steps')
    return {op: found for op in MADE if (found := of_step(op, folder / op)) is not None}


def test_every_object_a_step_reads_is_its_data_or_beside_it(steps):
    assert len(steps) > 20
    named = {param for _project, _name, step in steps.values() for each in step['reads']
             for param in each.get('param', '').split('\n') if param}
    assert named <= DATA | _BESIDE
    assert not DATA & _BESIDE


def again(project, record, step, data):
    """The step done again on `data`, {name: name of what is read in its place, '' for none, or
    more names}, giving another product."""
    def put(value):
        if not isinstance(value, str):
            return value
        parts = [value] if value in data else value.split('\n')
        return '\n'.join(each for part in parts for each in data.get(part, [part]))

    reads = [each for entry in step['reads'] for each in data.get(entry['name'], [entry['name']])]
    made = step['produced'][0]['name']
    project.add('Again', moved(project[made]))
    recorded(project, record, step['stage'], step['operation'],
             {key: put(value) for key, value in step['params'].items()}, reads, 'Again')


def recorded(project, record, stage, operation, params, reads, made):
    project.append_step(record, stage, operation, params, dict.fromkeys(params, 'person'), reads,
                        [made])


def moved(obj):
    """A copy of an object with other content."""
    out = copy.deepcopy(obj)
    if hasattr(out, 'tones'):
        out.tones[0].name = 'Moved'
    else:
        out.ordinate = out.ordinate * 1.5
    return out


@pytest.mark.parametrize('inputs', ['more', 'fewer', 'others', 'others beside'])
@pytest.mark.parametrize('op', MADE)
def test_what_rests_on_a_step_is_stale_once_it_is_done_over_other_inputs(steps, op, inputs):
    if op not in steps:
        pytest.skip('it records no product')
    project, record, step = steps[op]
    project = copy.deepcopy(project)
    made = step['produced'][0]
    data = [entry['name'] for entry in step['reads']
            if not set(entry.get('param', '').split('\n')) & _BESIDE
            and entry['name'] in made.get('of', [entry['name']])]
    beside = [entry['name'] for entry in step['reads']
              if set(entry.get('param', '').split('\n')) & _BESIDE]
    if inputs == 'fewer' and len(data) < 2 or inputs == 'others beside' and not beside:
        pytest.skip('it reads no more than one')
    if inputs == 'more' and step['stage'] == 'screen':
        pytest.skip('a screened copy is of one record')
    if inputs == 'more' and op in OF_ONE:
        pytest.skip('it is said of one specification')
    project.add('After', copy.deepcopy(project[made['name']]))
    project.append_step(record, 'check_issue', 'Used', {}, {}, [made['name']], ['After'],
                        by_hand=True, recorded_by='person')
    assert not stale_product(project, project[record], 'After')
    put = {}
    for name in beside if inputs == 'others beside' else data:
        project.add(f'Other {name}', copy.deepcopy(project[name]))
        put[name] = [f'Other {name}']
    if inputs == 'more':
        put = {data[0]: [data[0], *put[data[0]]]}
    elif inputs == 'fewer':
        put = {data[-1]: []}
    again(project, record, step, put)
    alone = inputs == 'others' and (step['stage'] in ('screen', 'reduce') or op == 'lift_tones')
    assert bool(stale_product(project, project[record], 'After')) != alone
    # and one that goes by another name is still the one its derivation made
    project.rename('After', 'Called Otherwise')
    assert bool(stale_in(project, 'Called Otherwise')) != alone


def test_one_step_over_two_sets_replaces_what_each_gave():
    project = st.life_of(st.flat(1.0), st.flat(2.0))
    person = Client(project)
    made = []
    work = ('Record', 'margin_duration', 'project.damage_test')
    for k, spectra in enumerate(('S1', 'S2')):
        project.add(f'Made of {spectra}', st.flat(3.0 + k))
        recorded(project, *work, {'spectra': spectra}, [spectra], f'Made of {spectra}')
        project.add(f'After {spectra}', st.flat(5.0 + k))
        recorded(project, 'Record', 'margin_duration', 'project.damage_test_margin',
                 {'source': f'Made of {spectra}'}, [f'Made of {spectra}'], f'After {spectra}')
        made.append(f'After {spectra}')
    project.add('Of Both', st.flat(7.0))
    recorded(project, *work, {'spectra': 'S1\nS2'}, ['S1', 'S2'], 'Of Both')
    assert [bool(stale_in(project, name)) for name in made] == [True, True]
    status = person.ask('project.derivation_status', derivation='Record')
    assert status.ok, status.said


def test_two_channels_renamed_are_two_pieces_of_work():
    """What a product is of is read by the name it has now."""
    project = st.life_of(st.flat(1.0, 2.0, dof=['1X+', '1Z+']), st.flat(1.0, 2.0,
                                                                        dof=['1X+', '1Z+']))
    person = Client(project)
    for source, record, dof in (('S1', '1', '1X+'), ('S2', '2', '1Z+')):
        limit = person.do('combine_sources', source=source, records=record, dof=dof,
                          statistic='envelope', keep=True, **RECORD).added[0]
        project.rename(limit, f'Limit {dof[-2]}')
        person.do('shape_profile', max_breakpoints=12, limit=f'Limit {dof[-2]}', keep=True, **RECORD)
    assert not any(stale_in(project, name) for name in project)
