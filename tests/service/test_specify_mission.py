"""The mission and damage track of the Specify workspace: each operation against `core.mission`
called directly, what it records, what a replay makes of it, and what only a person may let
through."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import mission as ms
from hertzforge.core.data import HARDWARE, SIM, Psd, Specification, TimeHistory
from hertzforge.core.derivation import StageCache, findings, replay
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.srs import octave_frequencies
from hertzforge.io import native
from hertzforge.service import acting, projects
from hertzforge.service import ops_specify_mission as om
from hertzforge.service.ops_environment import param_label
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .specify_requests import made_since
from .test_environment_ops import request

OPS = {op.id: op for op in OPERATIONS}
BAND = np.append(octave_frequencies(20.0, 2000.0, 3)[:-1], 2000.0)
LIFE = {'b': 6.0, 'q': 10.0, 'basis': 'a stated value', 'per_octave': 3,
        'steady_gaussian': True}
TEST = {**LIFE, 'allowed_db': 12.0}
RULE = {'exponent': 6.0, 'convention': 'rms_exponent', 'q': 10.0, 'basis': 'a stated value',
        'per_octave': 3, 'steady_gaussian': True, 'allowed_db': 12.0}


def psd(level, label=HARDWARE, count=1, peak=1.0):
    f = np.arange(20.0, 2001.0, 5.0)
    values = level * (1.0 + (peak - 1.0) * np.exp(-((f - 300.0) / 20.0) ** 2))
    made = Psd(f, [values * (k + 1) for k in range(count)], response_dof=['1Z+'] * count,
               ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    made.source = label
    return made


def noise(on=1.0, seconds=10.0, rate=4096.0, label=HARDWARE):
    """Gaussian noise that is on for a share of its record: the kurtosis is 3 over the share."""
    values = np.random.default_rng(3).standard_normal(int(seconds * rate))
    values[int(on * values.size):] = 0.0
    made = TimeHistory(np.arange(values.size) / rate, values[None], response_dof=['1Z+'],
                       ordinate_dim='acceleration', ordinate_unit='m/s**2')
    made.source = label
    return made


def run(project, op_id, agent=None, **given):
    op = OPS[op_id]
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()})
    return acting.running_as(agent, op.run, project, values)


def make(project, op_id, agent=None, **given):
    """What an operation adds as a step of Record, and its views."""
    before = dict(project)
    views = run(project, op_id, agent, derivation='Record', keep=True, **given)
    added = made_since(project, before)
    return (added.pop() if added else None), views


@pytest.fixture
def project():
    """A life of two random events and a landing, a PSD reduced for each random one."""
    p = Project('Service')
    run(p, 'project.new_environment', name='Life')
    for name, level, seconds, times in (('Cruise', 1.0, 60.0, 10), ('Climb', 4.0, 30.0, 2)):
        p.add(f'{name} PSD', psd(level))
        run(p, 'project.add_environment_event', event=name, kind='random', duration_s=seconds,
            occurrences=times)
        run(p, 'project.add_environment_source', event=name, source=f'{name} PSD',
            source_class='field')
    run(p, 'project.add_environment_event', event='Landing', kind='shock', duration_s=0.02)
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


def direct(project, **given):
    """The life of `project` by the core alone."""
    events = tuple(ms.Event(name, project[f'{name} PSD'], seconds, times, steady_gaussian=True)
                   for name, seconds, times in (('Cruise', 60.0, 10), ('Climb', 30.0, 2)))
    return ms.mission_spectra(ms.Series('life', events), b=6.0, q=10.0, frequencies=BAND, **given)


def last(project):
    return project['Record'].steps[-1]


def said_of(step, key):
    return next(entry for entry in step['quality'] if key in entry)


def found_in(step):
    return [SpecifyFinding.from_dict(each) for entry in step['quality']
            for each in entry.get('findings', ())]


def accept(project, finding, text='seen'):
    run(project, 'project.accept_derivation_finding', derivation='Record', finding=finding,
        by='A. Person', text=text)


def refusal(project, op_id, **given):
    """The name of the finding an operation waits for."""
    with pytest.raises(ProtocolError) as refused:
        make(project, op_id, **given)
    message = str(refused.value.message)
    assert 'a person accepts the finding by this name' in message
    return message.split('. Give ')[0]


# ---- the life -------------------------------------------------------------------------------


def test_the_life_is_read_from_the_environment_and_recorded(project, validate):
    _none, views = make(project, om.LIFE, **LIFE)
    wire_views(views, validate)
    whole = direct(project)
    line = views[0]['series'][0]
    assert line['name'] == 'Life'
    np.testing.assert_allclose(line['y'], whole.fds, rtol=1e-12)
    np.testing.assert_allclose(views[1]['series'][0]['y'], whole.ers, rtol=1e-12)
    step = last(project)
    assert (step['stage'], step['operation'], step['produced']) == ('combine', om.LIFE, [])
    assert [e['name'] for e in step['reads']] == ['Cruise PSD', 'Climb PSD']
    assert step['chosen']['b'] == {'by': 'person'} and step['chosen']['low'] == {'by': 'default'}
    assert 'a stated value' in step['note'] and step['note'].startswith('Damage track')
    held = [entry['event'] for entry in step['quality'] if 'event' in entry]
    assert [(e['name'], e['duration_s'], e['occurrences']) for e in held] \
        == [('Cruise', 60.0, 10.0), ('Climb', 30.0, 2.0)]
    assert any('Landing (shock) is not in the damage' in note
               for entry in step['quality'] for note in entry['notes'])


def test_a_look_changes_nothing(project):
    record = project['Record'].as_dict()
    before = list(project)
    for op_id, given in ((om.LIFE, LIFE), (om.TEST, {**TEST, 'test_duration': 60.0})):
        run(project, op_id, derivation='Record', **given)
    run(project, om.COMPRESS, derivation='Record', source='Cruise PSD', test_duration=300.0, **RULE)
    run(project, om.MARGIN, derivation='Record', source='Cruise PSD', preset='nasa_protoflight')
    assert list(project) == before and project['Record'].as_dict() == record


@pytest.mark.parametrize('missing', ['b', 'q', 'basis'])
def test_the_exponent_q_and_their_basis_have_no_default(project, missing):
    given = {key: value for key, value in LIFE.items() if key != missing}
    with pytest.raises(ProtocolError, match='Life Damage and Response needs '):
        make(project, om.LIFE, **given)
    with pytest.raises(ProtocolError, match='rest on'):
        make(project, om.LIFE, **{**LIFE, 'basis': ' '})


def test_an_exponent_an_agent_gave_waits_for_a_persons_approval(project):
    added, _views = make(project, om.TEST, 'helper', test_duration=60.0, **TEST)
    assert last(project)['chosen']['b'] == {'by': 'agent', 'name': 'helper'}
    waiting = dict(map(reversed, project['Record'].unapproved()))
    assert {'b', 'q', 'basis'} <= set(waiting)
    with pytest.raises(ProtocolError, match='an agent chose .*Fatigue exponent.* in step 1'):
        run(project, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person',
            specification=added)


@pytest.mark.parametrize(('op_id', 'given', 'names'), [
    (om.LIFE, {}, ('b', 'q', 'basis')),
    (om.TEST, {'test_duration': 60.0}, ('b', 'q', 'basis')),
    (om.COMPRESS, {'source': 'Cruise PSD', 'test_duration': 150.0}, ('exponent', 'q', 'basis'))])
def test_what_an_agent_says_of_fatigue_is_approved_by_a_person_before_an_issue(
        project, op_id, given, names):
    rests_on = {om.LIFE: LIFE, om.TEST: TEST, om.COMPRESS: RULE}[op_id]
    make(project, op_id, 'helper', **{**rests_on, **given})
    assert {last(project)['chosen'][each]['name'] for each in names} == {'helper'}
    # a person's own step after it does not approve what the agent gave
    added, _views = make(project, om.TEST, test_duration=60.0, **TEST)
    assert {who['by'] for who in last(project)['chosen'].values()} == {'person', 'default'}
    if op_id == om.TEST:
        # the same work, so the person's stands in place of the agent's, which is kept apart
        record = project['Record']
        assert len(record.steps) == len(record.history) == 1 and not record.unapproved()
        return
    issue = {'derivation': 'Record', 'specification': added, 'by': 'A. Person'}
    with pytest.raises(ProtocolError, match='an agent chose') as refused:
        run(project, 'project.issue_derivation', **issue)
    for each in names:
        assert f'{param_label(op_id, each)} in step 1' in str(refused.value.message)
    with pytest.raises(ProtocolError, match='a person\'s alone'):
        run(project, 'project.issue_derivation', 'helper', approve_agent=True, **issue)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, approve_agent=True, **issue)
    assert {project['Record'].steps[0]['chosen'][each]['approved_by'] for each in names} == {
        'A. Person'}


def test_an_event_changed_since_the_life_was_read_waits_for_a_person(project):
    make(project, om.LIFE, **LIFE)
    life = project['Life']

    def waits():
        return [each[1] for each in findings(project, project['Record'], life,
                                             life.event('Cruise'))]

    assert waits() == []
    run(project, 'project.edit_environment_event', event='Climb', occurrences=4)
    (said,) = waits()
    assert 'The event Climb was changed after step 1' in said and '4 times' in said
    make(project, om.LIFE, **LIFE)
    assert waits() == []


def test_the_reduced_spectrum_is_taken_before_the_source_and_several_are_asked_about(project):
    project.add('Cruise Reduced', psd(2.0))
    project.append_step('Record', 'reduce', 'by hand', {}, {}, ['Cruise PSD'], ['Cruise Reduced'])
    make(project, om.LIFE, **LIFE)
    assert [e['name'] for e in last(project)['reads']] == ['Cruise Reduced', 'Climb PSD']
    project.add('Cruise Again', psd(3.0))
    project.append_step('Record', 'reduce', 'by hand', {}, {}, ['Cruise PSD'], ['Cruise Again'])
    with pytest.raises(ProtocolError, match='2 spectra to choose from'):
        make(project, om.LIFE, **LIFE)
    make(project, om.LIFE, spectra='Cruise Again\nClimb PSD', **LIFE)
    assert last(project)['reads'][0]['name'] == 'Cruise Again'


def test_a_spectrum_of_several_records_asks_which(project):
    project.add('Several', psd(1.0, count=3))
    with pytest.raises(ProtocolError, match='has 3 records'):
        make(project, om.LIFE, spectra='Several\nClimb PSD', **LIFE)
    make(project, om.LIFE, spectra='Several\nClimb PSD', records='2\n1', **LIFE)
    assert said_of(last(project), 'event')['event']['record'] == 1


# ---- the test of equal damage ---------------------------------------------------------------


def test_the_test_of_equal_damage_is_the_cores_and_replays(project, validate):
    added, views = make(project, om.TEST, test_duration=60.0, **TEST)
    wire_views(views, validate)
    want = ms.synthesize(direct(project), 60.0)
    np.testing.assert_allclose(project[added].ordinate, want.asd.ordinate, rtol=1e-12)
    assert isinstance(project[added], Specification) and project[added].source == HARDWARE
    step = last(project)
    assert step['stage'] == 'margin_duration' and step['note'].startswith('Damage track')
    held = said_of(step, 'edge_error_db')
    assert held['track'] == 'damage'
    assert held['edge_error_db'] == pytest.approx(want.edge_error_db)
    assert held['between_error_db'] == pytest.approx(want.between_error_db.min())
    assert held['asd_ratio'] == pytest.approx(want.asd_ratio)
    # the price is drawn: the test beside the life, in damage and in extreme response
    for view, line in ((views[1], want.test.fds), (views[2], want.test.ers)):
        assert view['series'][0]['name'] == 'Life'
        np.testing.assert_allclose(view['series'][-1]['y'], line, rtol=1e-12)
    said = replay(project, project['Record'])
    assert said['matches'] and said['steps'][0]['status'] == 'identical', said['steps']


def test_every_step_of_the_track_replays_and_fails_when_a_source_changes(project, tmp_path):
    test, _ = make(project, om.TEST, test_duration=300.0, **TEST)
    shorter, _ = make(project, om.COMPRESS, source=test, test_duration=150.0, **RULE)
    make(project, om.MARGIN, source=shorter, preset='nasa_protoflight')
    project = native.load(project.save(str(tmp_path / 'kept.hforge')))
    said = replay(project, project['Record'])
    assert said['matches'], [each['why'] for each in said['steps']]
    project['Climb PSD'].ordinate[:] *= 1.5
    said = replay(project, project['Record'])
    assert not said['matches'] and said['steps'][0]['status'] == 'differs'


def test_a_cached_step_is_not_served_for_another_life(project):
    make(project, om.TEST, test_duration=60.0, name='One', **TEST)
    cache = StageCache()
    assert replay(project, project['Record'], cache=cache)['matches']
    again = replay(project, project['Record'], cache=cache)
    assert again['matches'] and again['steps'][0]['cached']
    project['Record']._steps[0]['quality'][0]['event']['occurrences'] = 20.0
    other = replay(project, project['Record'], cache=cache)
    assert not other['steps'][0]['cached'] and not other['matches']


def test_the_shortfall_of_damage_is_found_and_said(project):
    make(project, om.TEST, test_duration=60.0, **TEST)
    low = next(f for f in found_in(last(project)) if f.kind == 'damage_under_target')
    want = ms.synthesize(direct(project), 60.0)
    assert low.measured == pytest.approx(-want.level_error_db.min())
    assert low.default_action == 'carry_on' and not low.person_only
    # a peak narrower than the spacing falls between the natural frequencies
    project['Cruise PSD'].ordinate[:] = psd(1.0, peak=40.0).ordinate
    make(project, om.TEST, test_duration=60.0, tolerance_db=0.001, **TEST)
    measures = [f.measure for f in found_in(last(project)) if f.kind == 'damage_under_target']
    assert any('between the natural frequencies' in each for each in measures)
    assert any('past the ends' in each for each in measures)


def test_the_extended_spectrum_is_held_to_the_caps_too(project):
    name = refusal(project, om.TEST, test_duration=60.0, span='extended', **TEST)
    assert name.startswith('Level over the caps') and 'service has none' in name
    accept(project, name)
    added, _ = make(project, om.TEST, test_duration=60.0, span='extended', **TEST)
    want = ms.synthesize(direct(project), 60.0)
    np.testing.assert_allclose(project[added].ordinate, want.extended.ordinate, rtol=1e-12)
    low = [f.measured for f in found_in(last(project)) if f.kind == 'damage_under_target']
    assert max(low) < 1.5 and -want.level_error_db.min() > 3.0
    assert not [f for f in found_in(last(project)) if f.default_action == 'carry_on']


def test_a_level_over_the_caps_waits_for_an_acceptance_by_name(project):
    given = {**TEST, 'test_duration': 0.5}
    views = run(project, om.TEST, derivation='Record', **given)
    (listed,) = [view for view in views if view['title'] == 'Findings']
    name = refusal(project, om.TEST, **given)
    assert name in [row[0] for row in listed['rows']], 'the look names what is to be accepted'
    assert len(project['Record'].steps) == 0
    with pytest.raises(ProtocolError, match='person'):
        run(project, 'project.accept_derivation_finding', 'helper', derivation='Record',
            finding=name, by='A. Person', text='')
    accept(project, name, 'a short life')
    # another duration is another finding
    refusal(project, om.TEST, **{**given, 'test_duration': 0.4})
    make(project, om.TEST, **given)
    step = last(project)
    (over,) = [f for f in found_in(step) if f.kind == 'test_over_caps']
    assert over.person_only and over.name == name
    assert any('accepted by A. Person (a short life)' in note
               for note in said_of(step, 'track')['notes'])
    assert replay(project, project['Record'])['matches']


def test_a_request_shows_then_makes_and_records_what_was_sent(project, monkeypatch):
    """Through a connection, as the workspace asks: Preview and then Apply."""
    call = request(project, monkeypatch)
    given = {**TEST, 'test_duration': 60.0, 'derivation': 'Record'}
    before = list(project)
    shown = call({'op': om.TEST, 'params': {**given, 'keep': False}})
    assert list(project) == before and shown['views'][0]['view'] == 'spectrum'
    call = request(project, monkeypatch, 'helper')
    call({'op': om.TEST, 'params': {**given, 'keep': True}})
    (added,) = set(project) - set(before)
    want = ms.synthesize(direct(project), 60.0)
    np.testing.assert_allclose(project[added].ordinate, want.asd.ordinate, rtol=1e-12)
    assert last(project)['chosen']['q'] == {'by': 'agent', 'name': 'helper'}
    assert last(project)['chosen']['form'] == {'by': 'default'}


def test_no_parameter_accepts_anything():
    for op_id in (om.LIFE, om.TEST, om.COMPRESS, om.MARGIN, om.SUGGEST):
        names = {param.name for param in OPS[op_id].params}
        assert not [each for each in names if 'accept' in each or each == 'by']


def test_a_response_over_what_is_allowed_is_a_persons_to_settle(project):
    make(project, om.TEST, test_duration=20.0, **{**TEST, 'allowed_db': 0.5})
    (over,) = [f for f in found_in(last(project)) if f.kind == 'extreme_response_over_service']
    want = ms.synthesize(direct(project), 20.0)
    assert over.measured == pytest.approx(want.price.largest_db)
    assert over.person_only and over.limit == 0.5


def test_a_test_longer_than_service_says_it_is_below_it(project):
    make(project, om.TEST, test_duration=6000.0, **TEST)
    (low,) = [f for f in found_in(last(project)) if f.kind == 'level_below_service']
    assert low.measured > 0.25 and not low.person_only


@pytest.mark.parametrize(('labels', 'want'), [((HARDWARE, SIM), SIM), ((HARDWARE, None), None),
                                              ((HARDWARE, HARDWARE), HARDWARE)])
def test_simulated_stays_marked(project, labels, want):
    for name, label in zip(('Cruise PSD', 'Climb PSD'), labels, strict=True):
        project[name].source = label
    test, _ = make(project, om.TEST, test_duration=300.0, **TEST)
    shorter, _ = make(project, om.COMPRESS, source=test, test_duration=200.0, **RULE)
    final, _ = make(project, om.MARGIN, source=shorter, preset='nasa_protoflight')
    assert [project[name].source for name in (test, shorter, final)] == [want] * 3


# ---- events that are not Gaussian -----------------------------------------------------------


@pytest.fixture
def bursts(project):
    """The life with a Climb that is on for a tenth of its record: a kurtosis near 30."""
    project.add('Climb Record', noise(0.1))
    run(project, 'project.add_environment_source', event='Climb', source='Climb Record',
        source_class='field')
    return project


@pytest.mark.parametrize('spectrum', ['Climb PSD', 'Climb Record'])
def test_an_event_that_is_not_gaussian_is_held_out_until_a_person_folds_it_in(bursts, spectrum):
    given = {**TEST, 'test_duration': 60.0, 'spectra': f'Cruise PSD\n{spectrum}', 'low': 20.0,
             'high': 200.0}
    make(bursts, om.TEST, **given)
    step = last(bursts)
    (held,) = [f for f in found_in(step) if f.kind == 'event_held_out']
    assert held.record_name == 'Climb' and held.measured > 10.0
    assert held.default_action == 'replicate' and OPS[om.REPLICATE].title in held.effect
    assert [e['event']['held_out'] for e in step['quality'] if 'event' in e] == [False, True]
    alone = bursts[step['produced'][0]['name']].ordinate.max()
    accept(bursts, held.name, 'it is a rare event')
    make(bursts, om.TEST, name='Folded', **given)
    folded = last(bursts)
    assert bursts['Folded'].ordinate.max() > alone
    assert not [f for f in found_in(folded) if f.kind == 'event_held_out']
    assert any('accepted in a Gaussian test by A. Person' in note
               for note in said_of(folded, 'track')['notes'])
    # the first step held it out and does so again, whatever was accepted since
    said = replay(bursts, bursts['Record'])
    assert said['matches'], [each['why'] for each in said['steps']]


def test_a_threshold_is_not_set_over_the_ceiling(bursts):
    with pytest.raises(ProtocolError):
        make(bursts, om.LIFE, kurtosis_threshold=ms.KURTOSIS_CEILING + 1.0, **LIFE)


def test_a_spectrum_with_no_time_history_is_said_to_be_gaussian_or_refused(project):
    with pytest.raises(ProtocolError, match='steady and Gaussian'):
        make(project, om.LIFE, **{**LIFE, 'steady_gaussian': False})
    with pytest.raises(ProtocolError, match='steady and Gaussian'):
        make(project, om.COMPRESS, source='Cruise PSD', test_duration=300.0,
             **{**RULE, 'steady_gaussian': False})


def test_an_event_that_is_not_gaussian_is_never_compressed(project):
    project.add('Cruise Record', noise(0.1))
    run(project, 'project.add_environment_source', event='Cruise', source='Cruise Record',
        source_class='field')
    with pytest.raises(ProtocolError, match='no acceptance lets it through') as refused:
        make(project, om.COMPRESS, source='Cruise PSD', test_duration=300.0, **RULE)
    with pytest.raises(ProtocolError, match='nothing in this derivation raised the finding'):
        accept(project, str(refused.value.message).split('. A Gaussian')[0])
    with pytest.raises(ProtocolError, match='no acceptance lets it through'):
        make(project, om.COMPRESS, source='Cruise PSD', test_duration=300.0, **RULE)


# ---- time compression -----------------------------------------------------------------------


def test_compression_is_the_cores_over_the_events_own_time(project, validate):
    added, views = make(project, om.COMPRESS, source='Cruise PSD', test_duration=150.0, **RULE)
    wire_views(views, validate)
    want = ms.compress_event(
        ms.Event('Cruise', project['Cruise PSD'], 600.0, steady_gaussian=True), exponent=6.0,
        convention='rms_exponent', q=10.0, frequencies=BAND, test_duration=150.0)
    np.testing.assert_allclose(project[added].ordinate, want.asd.ordinate, rtol=1e-12)
    held = said_of(last(project), 'service_duration')
    assert (held['service_duration'], held['test_duration']) == (600.0, 150.0)
    assert held['compression_db'] == pytest.approx(want.compression.total_db)
    assert replay(project, project['Record'])['matches']


def test_a_margin_before_the_compression_is_not_called_service(project):
    """600 s in 113.7 s is 2.41 dB at 6, on a level that has 3 dB of margin: 5.41 dB over the
    event."""
    def level(views):
        return next(row for view in views if view['view'] == 'reading' for row in view['rows']
                    if 'on the PSD, cap 4' in row['label'])

    seconds = 600.0 / 10.0 ** (0.241 * 3.0)
    _, views = make(project, om.COMPRESS, source='Cruise PSD', test_duration=seconds, **RULE)
    assert level(views)['value'].endswith("+2.41 dB over the event's own level")
    raised, _ = make(project, om.MARGIN, source='Cruise PSD', preset='nasa_protoflight')
    shorter, views = make(project, om.COMPRESS, source=raised, test_duration=seconds, **RULE)
    row = level(views)
    assert '+2.41 dB over the level with its 3 dB margin; ' \
        "+5.41 dB over the event's own level" in row['value']
    assert 'service' not in row['label'] and row['status'] == 'pass'
    assert said_of(last(project), 'compression_db')['over_events_own_level_db'] \
        == pytest.approx(5.41)
    # shortened again, the level it is held to still has the margin
    _, views = make(project, om.COMPRESS, source=shorter, test_duration=seconds / 1.2, **RULE)
    more = 10.0 * np.log10(1.2) / 3.0
    assert f'+{2.41 + more:.2f} dB over the service it first stood for, with its 3 dB margin; ' \
        f"+{5.41 + more:.2f} dB over the event's own level" in level(views)['value']
    assert replay(project, project['Record'])['matches']


@pytest.mark.parametrize('saved', [False, True])
def test_a_second_compression_is_judged_against_the_original_service(project, tmp_path, saved):
    """600 s in 30 is 20 to 1, 4.34 dB at 6; 30 s in 6 is 2.33 dB more: each is inside the
    6.02 dB cap and the two together are not."""
    first, _ = make(project, om.COMPRESS, source='Cruise PSD', test_duration=30.0, **RULE)
    if saved:
        project = native.load(project.save(str(tmp_path / 'kept.hforge')))
        assert not getattr(project[first], 'stands_for', ())
    name = refusal(project, om.COMPRESS, source=first, test_duration=6.0, **RULE)
    assert name.startswith('Level over the caps') and '4.642' in name
    accept(project, name)
    second, _ = make(project, om.COMPRESS, source=first, test_duration=6.0, **RULE)
    held = said_of(last(project), 'compression_db')
    assert held['compression_db'] == pytest.approx(10.0 * np.log10(100.0) / 3.0)
    assert held['level_db'] == pytest.approx(10.0 * np.log10(5.0) / 3.0)
    assert held['earlier_db'] == pytest.approx(held['compression_db'] - held['level_db'])
    assert held['earlier_db'] > 0.0
    assert held['service_duration'] == 30.0
    stands = said_of(last(project), 'stands_for')
    assert stands['record'] == 'Cruise PSD' and stands['stands_for']['duration_s'] == 600.0
    assert project[second].ordinate.max() == pytest.approx(100.0 ** (1.0 / 3.0))
    assert replay(project, project['Record'])['matches']


def test_the_original_is_found_through_a_margin_a_rename_and_an_edit(project, tmp_path):
    first, _ = make(project, om.COMPRESS, source='Cruise PSD', test_duration=30.0, **RULE)
    second, _ = make(project, om.MARGIN, source=first, preset=ms.FREE, decibels=1.0)
    project.rename(second, 'Renamed')
    project.rename('Cruise PSD', 'Flown')
    project = native.load(project.save(str(tmp_path / 'kept.hforge')))
    past = om._past(project, 'Renamed')
    ((service, held),) = past.services
    assert (service.duration, held, past.seconds) == (600.0, 'Flown', 30.0)
    assert [each.decibels for each in past.margins] == [1.0]
    project['Renamed'].ordinate[:] *= 1.01
    assert om._past(project, 'Renamed').services[0][1] == 'Flown'


def test_a_service_spectrum_that_changed_or_is_gone_leaves_no_cap_to_hold(project):
    first, _ = make(project, om.COMPRESS, source='Cruise PSD', test_duration=150.0, **RULE)
    project['Cruise PSD'].ordinate[:] *= 4.0
    with pytest.raises(ProtocolError, match='changed since'):
        make(project, om.COMPRESS, source=first, test_duration=100.0, **RULE)
    project.remove('Cruise PSD')
    with pytest.raises(ProtocolError, match='not in the project'):
        make(project, om.COMPRESS, source=first, test_duration=100.0, **RULE)


def test_a_test_made_from_a_time_history_keeps_its_service_through_a_save(project, tmp_path):
    project.add('Cruise Record', noise())
    test, _ = make(project, om.TEST, events='Cruise', spectra='Cruise Record', low=20.0,
                   high=200.0, test_duration=60.0, **TEST)
    want = {each.name: each for each in project[test].stands_for}
    project = native.load(project.save(str(tmp_path / 'kept.hforge')))
    ((service, held),) = om._past(project, test).services
    assert held == 'Cruise Record' and service.duration == 600.0
    np.testing.assert_allclose(service.asd.ordinate, want['Cruise'].asd.ordinate, rtol=1e-12)
    make(project, om.COMPRESS, source=test, test_duration=30.0, **RULE)
    assert replay(project, project['Record'])['matches']


def test_a_test_is_made_only_in_a_derivation(project):
    with pytest.raises(ProtocolError, match='step of a derivation'):
        run(project, om.COMPRESS, source='Cruise PSD', test_duration=150.0, keep=True, **RULE)


def test_an_issued_derivation_takes_no_step_and_its_specification_stays(project):
    added, _ = make(project, om.TEST, test_duration=300.0, **TEST)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person',
        specification=added)
    held = content_hash(project[added])
    with pytest.raises(ProtocolError, match='takes no more steps'):
        make(project, om.MARGIN, source=added, preset='nasa_protoflight')
    assert content_hash(project[added]) == held


# ---- margin ---------------------------------------------------------------------------------


def test_one_margin_is_added_with_its_reference(project, validate):
    added, views = make(project, om.MARGIN, source='Cruise PSD', preset='nasa_protoflight')
    wire_views(views, validate)
    want = ms.with_margin(project['Cruise PSD'], 'nasa_protoflight')
    np.testing.assert_allclose(project[added].ordinate, want.ordinate, rtol=1e-12)
    (preset,) = last(project)['presets']
    assert preset['name'] == 'nasa_protoflight' and 'NASA-STD-7001C' in preset['reference']
    assert preset['sets'] == {'decibels': 3.0}


def test_a_second_preset_is_refused_after_a_save_as_well(project, tmp_path):
    first, _ = make(project, om.MARGIN, source='Cruise PSD', preset='nasa_protoflight')
    project = native.load(project.save(str(tmp_path / 'kept.hforge')))
    with pytest.raises(ProtocolError, match='Margins from more than one preset'):
        make(project, om.MARGIN, source=first, preset='smc_qualification')
    # a preset given twice, and after a compression
    with pytest.raises(ProtocolError, match='already carries nasa_protoflight'):
        make(project, om.MARGIN, source=first, preset='nasa_protoflight')
    shorter, _ = make(project, om.COMPRESS, source=first, test_duration=300.0, **RULE)
    with pytest.raises(ProtocolError, match='Margins from more than one preset'):
        make(project, om.MARGIN, source=shorter, preset='smc_qualification')
    make(project, om.MARGIN, source=first, preset=ms.FREE, decibels=1.0)


def test_margins_of_two_documents_met_in_one_life_are_found(project):
    one, _ = make(project, om.MARGIN, source='Cruise PSD', preset='nasa_protoflight')
    two, _ = make(project, om.MARGIN, source='Climb PSD', preset='smc_qualification')
    make(project, om.TEST, spectra=f'{one}\n{two}', test_duration=300.0, **TEST)
    (found,) = [f for f in found_in(last(project)) if f.kind == 'margins_stacked']
    assert found.person_only and 'SMC-S-016 qualification' in found.effect


def test_a_margin_another_step_added_is_known(project):
    before = set(project)
    run(project, 'project.derive_specification', source='Cruise PSD', derivation='Record',
        statistic='envelope', margin_db=2.0)
    (made,) = set(project) - before
    assert [(each.name, each.decibels) for each in om._past(project, made).margins] \
        == [(ms.FREE, 2.0)]
    project.append_step('Record', 'margin_duration', 'project.any', {}, {}, [made], ['Climb PSD'],
                        presets=[{'name': 'smc_qualification', 'reference': 'SMC-S-016',
                                  'sets': {'margin_db': 6.0}}])
    with pytest.raises(ProtocolError, match='Margins from more than one preset'):
        make(project, om.MARGIN, source='Climb PSD', preset='nasa_protoflight')


def test_a_margin_below_zero_waits_for_a_person(project):
    given = {'source': 'Cruise PSD', 'preset': ms.FREE, 'decibels': -2.0}
    with pytest.raises(ProtocolError, match='lowers the test under its environment') as refused:
        make(project, om.MARGIN, **given)
    name = str(refused.value.message).split('"')[1]
    accept(project, name)
    added, _ = make(project, om.MARGIN, **given)
    assert project[added].ordinate.max() == pytest.approx(10.0 ** -0.2)
    assert [f.kind for f in found_in(last(project))] == ['margin_below_zero']
    assert replay(project, project['Record'])['matches']


# ---- which track ----------------------------------------------------------------------------


@pytest.mark.parametrize(('events', 'exposure', 'kurtosis', 'track'), [
    (1, 60.0, 3.0, 'Envelope'), (3, 60.0, None, 'Envelope'), (1, 600.0, 3.0, 'Exponent rule'),
    (2, 600.0, 3.0, 'Damage equivalence'), (2, 600.0, 4.5, 'Replication')])
def test_the_track_follows_from_time_count_and_kurtosis(events, exposure, kurtosis, track):
    said, reason = om.track_for(events, exposure, 60.0, kurtosis)
    assert said == track and reason


def test_what_somebody_is_pointed_to_is_an_operation_the_service_offers():
    titles = {op.title for op in OPS.values()}
    for track in ('Envelope', 'Exponent rule', 'Damage equivalence', 'Replication'):
        assert om._starts_with(track).split(',')[0] in titles
    assert om._starts_with('Replication').startswith('Replication Reference, on an event')
    with pytest.raises(KeyError, match='not offered to an event of the kind shock'):
        om._start(om.REPLICATE, 'shock')
    with pytest.raises(KeyError, match='replicate_it'):
        om._start('project.replicate_it', 'replication')


def test_the_suggestion_reads_the_record_and_changes_nothing(bursts, validate):
    before = bursts['Record'].as_dict()
    (view,) = run(bursts, om.SUGGEST, environment='Life', event='Cruise')
    wire_views([view], validate)
    rows = {row['label']: row['value'] for row in view['rows']}
    assert rows['Track'] == 'Damage equivalence' and 'last 11 min' in rows['Because']
    assert rows['Start with'] == OPS[om.TEST].title and 'no kurtosis was read' in str(view['rows']).lower()
    (view,) = run(bursts, om.SUGGEST, environment='Life', event='Climb')
    rows = {row['label']: row['value'] for row in view['rows']}
    # two sources, neither reduced: no one spectrum stands for the event yet
    assert '2 spectra to choose from' in str(view['rows'])
    bursts.append_step('Record', 'reduce', 'by hand', {}, {}, ['Climb Record'], ['Climb PSD'])
    assert bursts['Record'].as_dict() != before


# ---- what a report reads from the steps -----------------------------------------------------

def test_the_test_of_equal_damage_records_the_service_it_is_for_and_who_said_it(project):
    run(project, 'project.edit_environment_event', agent='helper', event='Climb', occurrences=3)
    make(project, om.TEST, test_duration=60.0, **TEST)
    (held,) = [each for each in last(project)['quality'] if 'service_duration' in each]
    # ten flights of a minute, and three climbs of half of one
    assert held['service_duration'] == 690.0 and held['service_duration_unit'] == 's'
    cruise, climb = held['service_events']
    assert (cruise['name'], cruise['duration_s'], cruise['occurrences']) == ('Cruise', 60.0, 10.0)
    assert (climb['name'], climb['duration_s'], climb['occurrences']) == ('Climb', 30.0, 3.0)
    assert {key: who['by'] for key, who in cruise['chosen'].items()} \
        == {'duration_s': 'person', 'occurrences': 'person'}
    assert climb['chosen']['duration_s']['by'] == 'person'
    assert climb['chosen']['occurrences']['by'] == 'agent'
    assert replay(project, project['Record'])['matches']


def with_a_pulse(project, seconds=0.011):
    """The life with a half sine that fills its record, on an offset of 60 m/s²."""
    t = np.arange(int(seconds * 20000.0)) / 20000.0
    pulse = TimeHistory(t, 60.0 + 300.0 * np.sin(np.pi * t / seconds)[None], response_dof=['1Z+'],
                        ordinate_dim='acceleration', ordinate_unit='m/s**2')
    pulse.source = HARDWARE
    project.add('Bump', pulse)
    return {**LIFE, 'events': 'Climb', 'spectra': 'Bump', 'low': 200.0, 'high': 1000.0}


@pytest.mark.parametrize('op', [om.LIFE, om.TEST])
def test_a_level_at_rest_is_asked_for_where_the_record_does_not_show_it(project, op):
    given = with_a_pulse(project)
    if op == om.TEST:
        given = {**given, 'test_duration': 60.0, 'allowed_db': 60.0, 'tolerance_db': 6.0}
    # the life makes no object, so a replay runs it again and has nothing to compare
    again = 'not_compared' if op == om.LIFE else 'identical'

    def replayed():
        return {each['status'] for each in replay(project, project['Record'])['steps']}
    make(project, op, **given)
    said, = (each for each in found_in(last(project)) if each.kind == 'rest_level_not_found')
    assert said.record_name == 'Climb' and 'start or end is quiet' in said.effect
    assert replayed() == {again}
    for typed in ('Climb: 60', 'Climb: 0.06 km/s^2'):
        make(project, op, **given, rest_levels=typed)
        step = last(project)
        assert not [each for each in found_in(step) if each.kind == 'rest_level_not_found']
        assert step['params']['rest_levels'] == typed
        assert step['chosen']['rest_levels']['by'] == 'person'
        assert any('rests at (60 m/s²)' in note for entry in step['quality']
                   for note in entry.get('notes', ()))
        assert replayed() == {again}


@pytest.mark.parametrize(('typed', 'why'), [
    ('Landing: 1', 'not one of the events read'), ('Cruise: 1', 'no level it rests at'),
    ('Climb: soon', 'not a number'), ('Climb: 3 kg', 'not a unit of it')])
def test_a_level_at_rest_that_cannot_be_used_is_refused(project, typed, why):
    with pytest.raises(ProtocolError, match=why):
        make(project, om.LIFE, **LIFE, rest_levels=typed)
    assert project['Record'].steps == []


def test_a_compressed_test_records_the_service_it_is_for_and_who_said_it(project):
    run(project, 'project.edit_environment_event', agent='helper', event='Cruise', occurrences=5)
    first, _ = make(project, om.COMPRESS, source='Cruise PSD', test_duration=30.0, **RULE)
    held = said_of(last(project), 'service_duration')
    assert held['service_duration'] == 300.0 and held['service_duration_unit'] == 's'
    (cruise,) = held['service_events']
    assert (cruise['name'], cruise['duration_s'], cruise['occurrences']) == ('Cruise', 60.0, 5.0)
    assert cruise['chosen']['duration_s']['by'] == 'person'
    assert cruise['chosen']['occurrences']['by'] == 'agent'
    # one shortened again is for the seconds of the test it was, as whoever set that said
    make(project, om.COMPRESS, source=first, test_duration=25.0, **RULE)
    held = said_of(last(project), 'service_duration')
    assert held['service_duration'] == 30.0 and held['service_duration_unit'] == 's'
    (was,) = held['service_events']
    assert (was['name'], was['duration_s'], was['occurrences']) == (first, 30.0, 1.0)
    assert was['chosen']['duration_s']['by'] == 'person'
    assert replay(project, project['Record'])['matches']


@pytest.mark.parametrize(('op', 'given'), [
    (om.MARGIN, {'source': 'Cruise PSD'}),
    ('project.add_margin', {'specification': 'Written', 'reason': 'Thin data'})])
@pytest.mark.parametrize('preset', ['nasa_protoflight', ms.FREE])
def test_a_margin_step_records_the_words_that_were_picked(project, op, given, preset):
    if 'specification' in given:
        given = {**given, 'specification': _written(project)}
    param = next(each for each in OPS[op].params if each.name == 'preset')
    label = next(each.label for each in param.options if each.value == preset)
    own = {'decibels' if op == om.MARGIN else 'margin_db': 2.0} if preset == ms.FREE else {}
    run(project, op, derivation='Record', preset=preset, **given, **own,
        **({'keep': True} if op == om.MARGIN else {}))
    step = last(project)
    (margin,) = [each['margin'] for each in step['quality'] if 'margin' in each]
    assert margin['label'] == label and margin['name'] == preset
    assert margin['decibels'] == (2.0 if preset == ms.FREE else 3.0)
    assert bool(margin['reference'])
    # a developer's name for it is nowhere in the sentence
    assert preset == ms.FREE or preset not in step['note']
    assert replay(project, project['Record'])['matches']


def _written(project):
    before = set(project)
    run(project, 'project.derive_specification', source='Cruise PSD', derivation='Record',
        statistic='envelope')
    return (set(project) - before).pop()


def test_a_test_of_a_life_records_the_class_of_every_events_sources(project):
    from hertzforge.report.derivation import derivation_blocks

    run(project, 'project.remove_environment_source', event='Climb', name='Climb PSD')
    run(project, 'project.add_environment_source', event='Climb', source='Climb PSD',
        source_class='lab')
    added, _views = make(project, om.TEST, test_duration=60.0, **TEST)
    said = {entry['record']: entry.get('class') for entry in last(project)['quality']
            if 'event' in entry}
    assert said == {'Cruise PSD': 'field', 'Climb PSD': 'lab'}
    assert replay(project, project['Record'])['matches']
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person',
        specification=added)
    text = '\n'.join(each['text'] for each in derivation_blocks(project) if each['kind'] == 'text')
    assert 'of no class stated' not in text and '2 records: 1 field, 1 lab' in text
