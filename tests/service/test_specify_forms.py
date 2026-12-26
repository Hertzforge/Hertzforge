"""What the forms and results of a derivation say: how a percentage was read, a frequency no data
is at, a stated origin, one record and a stated deviation, the time in service, and the shocks of
several records."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import environment
from hertzforge.core.data import TimeHistory
from hertzforge.core.derivation import open_findings
from hertzforge.io import import_file
from hertzforge.project import Project
from hertzforge.service import rests_on, typed_units
from hertzforge.service.ops_environment import unit_words
from hertzforge.service.server import OPERATIONS

from .specify_projects import _flight
from .specify_requests import done, request
from .specify_states import flat, life_of

OPS = {op.id: op for op in OPERATIONS}


def shares():
    """Every share of one a person types in a Specify form."""
    return [(op.id, param.name) for op in OPERATIONS if op.workspace == 'specify'
            for param in op.params if param.type == 'number' and param.unit is None
            and param.min == 0.5 and param.max is not None and 0.99 <= param.max < 1.0]


@pytest.mark.parametrize('op, name', shares())
@pytest.mark.parametrize('typed, share, said', [
    ('95 %', 0.95, '95 %'), ('0.95', 0.95, ''), (0.95, 0.95, ''), (95, 0.95, '95 %'),
    ('99.5%', 0.995, '99.5 %')])
def test_a_share_is_typed_either_way_and_said_back(op, name, typed, share, said):
    read = typed_units.Typed(OPS[op], {name: typed}, Project('P'), 'SI')
    assert read.given[name] == pytest.approx(share)
    assert (said in read.fractions[name][1]) if said else name not in read.fractions


def test_there_are_shares_to_ask():
    assert len(shares()) >= 6


def noise(rate=2048.0, label=None):
    rng = np.random.default_rng(3)
    out = TimeHistory(np.arange(8192) / rate, rng.standard_normal((1, 8192)),
                      response_dof=['1Z+'], ordinate_dim=['acceleration'])
    out.source = label
    return out


def flown():
    project = Project('Flown')
    project.add('S1', noise())
    done(project, 'new_environment', name='Life')
    done(project, 'add_environment_event', environment='Life', event='E', kind='random',
         duration_s=60.0, occurrences=3)
    done(project, 'add_environment_source', environment='Life', event='E', source='S1',
         source_class='model', origin='simulated')
    done(project, 'start_derivation', environment='Life', event='E', name='R')
    return project


@pytest.mark.parametrize('name', ['lowest_hz', 'highest_hz'])
def test_a_frequency_no_data_is_at_is_refused_and_zero_clears_one(name):
    project = flown()
    answer = request(project, 'screen_data', derivation='R', **{name: 5000.0})
    assert answer.kind == 'refused' and '1024 Hz' in answer.said and 'S1' in answer.said
    assert not project['R'].steps
    done(project, 'screen_data', derivation='R', **{name: 40.0})
    done(project, 'screen_data', derivation='R', **{name: 0.0})
    assert project['R'].steps[-1]['params'][name] == 0.0


def test_a_stated_origin_is_said_of_what_is_screened_and_reduced():
    project = flown()
    said = str(done(project, 'screen_data', derivation='R').views)
    assert 'simulated' in said.lower() and 'not stated' not in said.lower()
    said = str(done(project, 'reduce_data', derivation='R').views)
    assert 'simulated' in said.lower() and 'not stated' not in said.lower()


def test_a_limit_from_one_record_and_a_stated_deviation_says_so():
    project = life_of(flat(1.0))
    answer = done(project, 'combine_sources', source='S1', sigma_db=3.0, keep=True,
                  derivation='Record')
    assert '1 record and a standard deviation of 3 dB that was stated' in str(answer.views)
    step = project['Record'].steps[-1]
    assert [each['one_record_stated_db'] for each in step['quality']
            if 'one_record_stated_db' in each] == [3.0]
    assert '1 record' in project[step['produced'][0]['name']].comment[0]


def test_the_time_in_service_is_a_test_duration():
    project = life_of(flat(1.0), flat(2.0))
    done(project, 'edit_environment_event', environment='Life', event='E', occurrences=3)
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='Record')
    done(project, 'shape_profile', max_breakpoints=12, limit=project['Record'].steps[-1]['produced'][0]['name'],
         keep=True, derivation='Record')
    spec = project['Record'].steps[-1]['produced'][0]['name']
    done(project, 'set_test_duration', specification=spec, preset='service', derivation='Record')
    assert project['Record'].steps[-1]['params']['test_duration'] == 180.0


def test_shocks_are_proposed_in_several_records_at_once():
    project, _names = _flight()
    first, (second,) = 'Flight', project.duplicate('Flight')
    before = set(project)
    answer = done(project, 'propose_shocks_of_several', records=f'{first}\n{second}',
                  derivation='Record')
    rows = answer.views[0]['rows']
    assert [row[0] for row in rows] == [first, second] and all(row[1] for row in rows)
    assert len(set(project) - before) == 2


def test_a_rate_the_rounded_times_plainly_mean_is_that_rate(tmp_path):
    path = tmp_path / 'run.csv'
    values = np.random.default_rng(0).standard_normal(6000)
    path.write_text('Time (s),1Z+ (g)\n' + '\n'.join(
        f'{k / 2048:.10f},{value:.6f}' for k, value in enumerate(values)) + '\n')
    history = import_file(str(path))
    assert history.sample_rate == pytest.approx(2048.0, rel=1e-14)


def test_a_product_of_several_is_named_for_its_event():
    project = life_of(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='Record')
    assert project['Record'].steps[-1]['produced'][0]['name'] == 'E Limit'


def test_a_refusal_in_a_derivation_names_the_field_and_no_param():
    project = flown()
    said = request(project, 'screen_data', derivation='R', lowest_hz=-4.0).said
    assert 'Lowest frequency of interest' in said and 'lowest_hz' not in said \
        and 'param' not in said


def test_a_form_built_for_one_derivation_is_refused_while_another_is_open():
    from hertzforge.service.protocol import ProtocolError
    from hertzforge.service.server import Service
    service = Service()
    sent = {'op': 'project.screen_data', 'params': {'derivation': 'A'}}
    service.operation({**sent, 'derivation': {'built_for': 'A', 'open': 'A'}})
    for held in ({'built_for': 'B', 'open': 'A'}, {'built_for': 'A', 'open': 'B'},
                 {'built_for': 'B', 'open': 'B'}):
        with pytest.raises(ProtocolError, match='open the form again'):
            service.operation({**sent, 'derivation': held})


def test_only_a_shocks_form_asks_a_shocks_questions():
    asked = {(op, param['name']): param.get('event_kinds')
             for op in ('project.screen_data', 'project.reduce_data')
             for param in OPS[op].to_json()['params']}
    for name in ('per_octave', 'q', 'low_hz', 'high_hz'):
        assert asked['project.reduce_data', name] == ['shock']
    assert asked['project.screen_data', 'highest_hz'] == ['shock']
    assert 'shock' not in asked['project.reduce_data', 'frame_s']


def test_what_rests_on_an_object_is_said_before_it_goes():
    project = life_of(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='Record')
    held = rests_on.of(project, ['S1'])
    assert held == {'S1': ['a source of E in Life', 'read by step 1 of Record', *held['S1'][2:]]}
    done(project, 'shape_profile', max_breakpoints=12, limit='E Limit', keep=True, derivation='Record')
    assert 'read by step 2 of Record' in rests_on.of(project, ['E Limit'])['E Limit']
    assert not rests_on.of(project, ['Record', 'Life', 'S2', 'S1', *(
        name for name in project if name not in ('Record', 'Life', 'S1', 'S2'))])


def test_a_product_deleted_since_marks_the_steps_that_read_it():
    project = life_of(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='Record')
    done(project, 'shape_profile', max_breakpoints=12, limit='E Limit', keep=True, derivation='Record')
    assert "E Limit," not in str(open_findings(project, project["Record"], project["Life"],
                                               project["Life"].event("E")))
    project.remove('E Limit')
    told = [each for each in open_findings(project, project['Record'], project['Life'],
                                             project['Life'].event('E')) if each.finding.startswith('E Limit,')]
    assert len(told) == 1, told


def test_an_import_leaves_the_name_of_the_open_project(tmp_path):
    from hertzforge.service import projects
    other = Project('Example')
    other.add('S1', flat(1.0))
    path = tmp_path / 'example.hforge'
    other.save(str(path))
    state, added = projects.import_file(projects.new({'title': 'Mine'}), {'path': str(path)})
    assert added == ['S1'] and state.project.name == 'Mine'


def test_a_title_and_a_unit_are_said_once():
    project = Project('Life')
    done(project, 'new_environment', name='Life', title='Winter program')
    assert project['Life'].describe().startswith('Winter program')
    assert unit_words('Unit A') == unit_words('A') == 'unit A' and unit_words('unit') == 'unit unit'


def test_a_derivation_is_read_with_each_objects_content_hashed_once(monkeypatch):
    from hertzforge.io import seeds
    project = life_of(flat(1.0), flat(2.0), flat(3.0))
    done(project, 'combine_sources', source='S1', more='S2\nS3', keep=True, derivation='Record')
    asked, whole = [], seeds.checksum
    monkeypatch.setattr(seeds, 'checksum', lambda obj: asked.append(id(obj)) or whole(obj))
    for op in ('derivation_stages', 'open_findings'):
        asked.clear()
        environment.HASHES._held.clear()        # as for a project just opened
        done(project, op, derivation='Record')
        assert asked and len(asked) == len(set(asked)), op
    # and the next reading sees a change made between them
    project['S1'].ordinate[:] *= 2.0
    assert 'changed since' in str(done(project, 'open_findings', derivation='Record').views)


def test_a_refusal_calls_no_param_by_its_code_name():
    from hertzforge.service.whole_steps import _in_words
    said = _in_words(OPS['project.combine_sources'])
    assert said('state a standard deviation (sigma_db) or pool_channels') == (
        'state a standard deviation or Pool channels'.replace('Pool channels', next(
            each.label.split(',')[0].split(' (')[0]
            for each in OPS['project.combine_sources'].params if each.name == 'pool_channels')))
    for op in OPERATIONS:
        if op.workspace != 'specify':
            continue
        words = _in_words(op)
        for param in op.params:
            if '_' in param.name:
                assert param.name not in words(f'type {param.name} (or {param.name}), {param.name}'), op.id


def test_only_issued_specifications_are_offered_to_a_test():
    offered = [op for op in OPERATIONS if op.id.startswith('project.issue_to_')]
    assert offered and all(op.to_json()['params'][0]['issued'] is True for op in offered)


def test_a_line_of_several_values_names_each():
    from hertzforge.service.ops_specify_tailor import CHANGE_BAND, CROSS_BAND, NOTCH_BAND
    given = {'notch_bands': NOTCH_BAND, 'cross_bands': CROSS_BAND, 'change_bands': CHANGE_BAND}
    seen = set()
    for op in OPERATIONS:
        for param in op.params:
            if param.name in given and 'a band a line' in param.label:
                sent = param.to_json()
                assert len(sent['columns']) == len(given[param.name].split(';'))
                assert all(each['label'] for each in sent['columns'])
                seen.add(param.name)
    assert seen == set(given)


def test_a_named_limit_still_offers_the_standard_deviation_it_reads():
    """P95/50 is a tolerance limit by another name, and one record under it needs the deviation."""
    from hertzforge.core.profile_shape import STATISTIC_PRESETS
    params = {each.name: each for each in OPS['project.combine_sources'].params}
    assert {*STATISTIC_PRESETS, 'tolerance', 'mean_k'} == set(params['sigma_db'].shown_with[1:])
    assert set(params['coverage'].shown_with[1:]).isdisjoint(STATISTIC_PRESETS)
