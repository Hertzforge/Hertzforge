"""A service life in a project: its events, its sources, what was issued
from it, and all of it after a save."""

import copy

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.author import SpecificationDraft
from hertzforge.core.canonical import choice, digest
from hertzforge.core.data import HARDWARE, SIM, Psd
from hertzforge.core.derivation import findings, replay
from hertzforge.core.environment import (
    CHANGED,
    KINDS,
    MISSING,
    PREDICTED,
    UNCHANGED,
    Environment,
    content_hash,
    source_hash,
)


def flight(level, label=HARDWARE, count=3):
    """`count` flat autospectra at one DOF, a decibel apart."""
    f = np.arange(20.0, 2001.0, 5.0)
    psd = Psd(f, [level * 10 ** (0.1 * k) * np.ones(f.size) for k in range(count)],
              response_dof=['1Z+'] * count, ordinate_dim='acceleration**2/frequency',
              ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
    return psd


def taken_as_it_is(project, record):
    """A person accepts that nobody screened these records, that what the event states of them
    was not applied and that nothing was checked: none of it is what is tested here."""
    held = project[record]
    life = project[held.environment]
    for _stage, finding, _action, _accepts in findings(project, held, life, life.event(held.event)):
        assert finding.startswith(('Record not screened', 'The event states what no step applied',
                                   'No check was made'))
        held.accept(finding, 'A. Person')


def step(project, record, sources, by='person'):
    """Derive from `sources` and record it: the specification's name."""
    made = project.derive_specification(list(sources), margin_db=3.0)
    project.append_step(record, 'combine', 'project.derive_specification',
                        {'source': sources[0], 'more': '\n'.join(sources[1:]), 'margin_db': 3.0},
                        {'source': by, 'more': by, 'margin_db': by},
                        [{'name': name, 'sha256': content_hash(project[name]),
                          'param': 'more' if k else 'source'}
                         for k, name in enumerate(sources)], [made])
    return made


@pytest.fixture
def two_lives():
    """Two environments sharing a source, and three specifications issued."""
    p = Project('Service')
    p.add('Flight 1', flight(1.0))
    p.add('Flight 2', flight(2.0))
    p.add('Model', flight(4.0, SIM))
    for life, events in (('Carriage', ('Cruise', 'Climb')), ('Transport', ('Truck',))):
        p.new_environment(life, title=f'{life} Life')
        for event in events:
            p[life].add_event(event, 'random', 60.0, 10, 'Bay 1')
            p.add_source(life, event, 'Flight 1', 'field')
            p.add_source(life, event, 'Model' if event == 'Climb' else 'Flight 2',
                         'model' if event == 'Climb' else 'lab', 0.5, 1.5)
            record = p.start_derivation(life, event)
            step(p, record, [s['object'] for s in p[life].event(event)['sources']])
            taken_as_it_is(p, record)
            assert p.issue_derivation(record, 'A. Person') == 'A'
    return p


def test_two_environments_and_three_specifications_survive_a_save(two_lives, tmp_path):
    p = two_lives
    assert len(p.specifications) == 3 and len(p.environments) == 2 and len(p.derivations) == 3
    p.save(tmp_path / 'service.hforge')
    held = Project.open(tmp_path / 'service.hforge')
    for name in ('Carriage', 'Transport', 'Cruise Derivation', 'Climb Derivation',
                 'Truck Derivation'):
        assert held[name] == p[name], name
    assert held.object_groups == p.object_groups
    source = held['Carriage'].event('Climb')['sources'][1]
    assert source == {'object': 'Model', 'class': 'model', 'label': SIM, 'weight': 0.5,
                      'uncertainty_db': 1.5, 'sha256': content_hash(p['Model']),
                      'inherited': False, 'predicted': True, 'chosen': source['chosen']}
    assert set(source['chosen']) == {'class', 'weight', 'uncertainty_db'}
    for life in held.environments:
        for issued in life.specifications:
            (revision,) = issued['revisions']
            assert content_hash(held[revision['specification']]) == revision['sha256']
            assert held[revision['record']].sha256 == revision['record_sha256']
            assert held[revision['record']].frozen and held[revision['record']].intact


def test_each_specification_is_grouped_with_its_own_environment(two_lives):
    p = two_lives
    carriage, transport = p.object_group_of('Carriage'), p.object_group_of('Transport')
    assert not set(carriage) & set(transport), 'a shared source does not join two lives'
    assert len([n for n in carriage if p[n] in p.specifications]) == 2
    assert len([n for n in transport if p[n] in p.specifications]) == 1


def test_a_specification_belongs_to_one_environment(two_lives):
    p = two_lives
    (issued,) = p['Transport'].specifications
    record = p.start_derivation('Carriage', 'Cruise')
    p.append_step(record, 'shape', 'any.thing', {}, {}, [], [issued['name']])
    with pytest.raises(ValueError, match='already issued from .Transport.'):
        p.issue_derivation(record, 'A. Person')
    assert not p[record].frozen


def test_a_changed_source_changes_its_hash_and_is_said(two_lives):
    p = two_lives
    life = p['Carriage']
    assert set(life.source_states(p).values()) == {UNCHANGED}
    p['Flight 2'].ordinate[0, 0] *= 1.0001
    assert life.source_states(p, 'Cruise') == {('Cruise', 'Flight 1'): UNCHANGED,
                                               ('Cruise', 'Flight 2'): CHANGED}
    p.remove('Model')
    assert life.source_states(p)['Climb', 'Model'] == MISSING


def test_a_later_source_changing_marks_the_specification_out_of_date(two_lives):
    p = two_lives
    name = p['Transport'].specifications[0]['name']
    assert name not in p.stale()
    was = content_hash(p[name])
    p['Flight 2'].ordinate[0, 0] *= 2.0
    draft = p.derive_specification(['Flight 2'], margin_db=3.0)
    p['Flight 2'].ordinate[0, 0] *= 2.0
    assert name in p.stale() and draft in p.stale()
    with pytest.raises(ValueError, match='was issued from .* as revision A'):
        p.refresh(name)
    assert p.refresh_stale() == [draft], 'an issued one stays as it was issued'
    assert content_hash(p[name]) == was and name in p.stale() and draft not in p.stale()


def test_a_rename_is_followed_everywhere(two_lives):
    p = two_lives
    name = p['Transport'].specifications[0]['name']
    p.rename('Flight 2', 'Flight Two')
    p.rename(name, 'Truck Random')
    life = p['Transport']
    assert [s['object'] for s in life.event('Truck')['sources']] == ['Flight 1', 'Flight Two']
    assert life.specifications[0]['name'] == 'Truck Random'
    assert life.specifications[0]['revisions'][0]['specification'] == 'Truck Random'
    assert set(life.source_states(p).values()) == {UNCHANGED}
    assert p['Truck Derivation'].intact, 'the issued record is not rewritten'


def test_a_copy_of_an_environment_lists_no_specifications(two_lives):
    (copied,) = two_lives.duplicate('Transport')
    assert two_lives[copied].specifications == []
    assert two_lives[copied].events == two_lives['Transport'].events


def test_events_are_added_edited_and_removed():
    life = Environment()
    life.add_event('Cruise', 'random', 60, 10, 'Bay 1')
    life.add_event('Landing', 'shock', 0.02)
    with pytest.raises(ValueError, match='already has an event'):
        life.edit_event('Landing', new_name='Cruise', duration_s=5.0)
    assert life.event('Landing')['duration_s'] == 0.02, 'a refused edit changes nothing'
    assert life.edit_event('Cruise', new_name='Loiter', occurrences=12) == 'Loiter'
    chosen = life.event('Loiter')['chosen']
    assert {key: held['by'] for key, held in chosen.items()} == dict.fromkeys(
        ('kind', 'duration_s', 'occurrences', 'location'), 'person')
    assert life.event('Loiter') == {
        'chosen': chosen, 'name': 'Loiter', 'kind': 'random', 'duration_s': 60.0, 'occurrences': 12,
        'location': 'Bay 1', 'sources': []}
    assert [each['total_s'] for each in life.plan()] == [720.0, 0.02]
    assert [each['needs'] for each in life.plan()] == ['it has no sources'] * 2
    life.remove_event('Landing')
    assert [event['name'] for event in life.events] == ['Loiter']
    with pytest.raises(ValueError, match="no event 'Landing'"):
        life.remove_event('Landing')


def test_an_event_a_specification_was_issued_from_stays(two_lives):
    with pytest.raises(ValueError, match='was issued from the event'):
        two_lives['Transport'].remove_event('Truck')
    two_lives['Transport'].edit_event('Truck', new_name='Road')
    assert two_lives['Transport'].specifications[0]['event'] == 'Road'


@pytest.mark.parametrize(('given', 'said'), [
    ({'kind': 'quasi_static'}, 'an event is one of'), ({'duration_s': 0}, 'above 0'),
    ({'duration_s': float('nan')}, 'finite'), ({'occurrences': 1.5}, 'whole number'),
    ({'occurrences': 0}, 'above 0'), ({'name': ' '}, 'needs a name')])
def test_an_event_that_says_nothing_usable_is_refused(given, said):
    with pytest.raises(ValueError, match=said):
        Environment().add_event(**{'name': 'E', 'kind': 'random', 'duration_s': 1.0, **given})


def test_a_source_is_named_once_and_classed():
    p = Project()
    p.add('Flight 1', flight(1.0))
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0)
    p.add_source('Life', 'Cruise', 'Flight 1', 'field')
    with pytest.raises(ValueError, match='already a source'):
        p.add_source('Life', 'Cruise', 'Flight 1', 'lab')
    with pytest.raises(ValueError, match='a source is one of'):
        p['Life'].add_source('Cruise', 'Other', p['Flight 1'], 'guess')
    with pytest.raises(ValueError, match='holds no data'):
        p.add_source('Life', 'Cruise', 'Life', 'field')
    p['Life'].remove_source('Cruise', 'Flight 1')
    assert p['Life'].event('Cruise')['sources'] == [] and 'Flight 1' in p


def test_a_source_says_which_unit_it_was_measured_on_only_where_it_is_stated(tmp_path):
    p = Project()
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0)
    for name, unit in (('Flight 1', ''), ('Flight 2', ' Vehicle 2 ')):
        p.add(name, flight(1.0))
        p.add_source('Life', 'Cruise', name, 'field', unit=unit)
    without, stated = p['Life'].event('Cruise')['sources']
    assert 'unit' not in without and 'unit' not in without['chosen']
    assert stated['unit'] == 'Vehicle 2' and stated['chosen']['unit']['by'] == 'person'
    assert source_hash(stated) != source_hash({**stated, 'unit': 'Vehicle 3'})
    # a source written before there was a unit is as it was, and so is the hash a step kept of it
    assert set(without) == {'object', 'class', 'label', 'inherited', 'predicted', 'sha256',
                            'weight', 'uncertainty_db', 'chosen'}
    assert source_hash(without) == digest({key: value for key, value in without.items()
                                           if key not in ('object', 'chosen')})
    p.save(tmp_path / 'units.hforge')
    assert Project.open(tmp_path / 'units.hforge')['Life'] == p['Life']


def test_every_kind_of_event_says_what_it_is_specified_as():
    life = Environment()
    for kind in KINDS:
        life.add_event(kind, kind, 1.0)
    assert [each['form'] for each in life.plan()] == list(KINDS.values())


@pytest.mark.parametrize('bad', ['\ud800', 'a\0b'])
def test_no_text_of_an_environment_is_one_a_file_cannot_hold(bad):
    """Found when the project was saved, it would keep the whole project from being saved."""
    life = Environment()
    life.add_event('Cruise', 'random', 60.0)
    for each in (lambda: Environment(bad), lambda: Environment(notes=bad),
                 lambda: life.add_event(bad, 'random', 1.0),
                 lambda: life.add_event('Other', 'random', 1.0, location=bad),
                 lambda: life.edit_event('Cruise', new_name=bad),
                 lambda: life.edit_event('Cruise', location=bad)):
        with pytest.raises(ValueError, match='a file cannot hold'):
            each()
    assert [event['name'] for event in life.events] == ['Cruise']


def test_a_models_result_is_known_by_the_comment_its_reader_gives_it():
    from hertzforge.io.exodus import PREDICTION

    assert PREDICTED == PREDICTION


def chained():
    """A project with an environment, an open derivation and an issued one over `X` and
    `X (2)`."""
    p = Project('Chained')
    p.add('X', flight(1.0))
    p.add('X (2)', flight(2.0))
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0)
    for name in ('X', 'X (2)'):
        p.add_source('Life', 'Cruise', name, 'field')
    for name in ('Issued', 'Open'):
        step(p, p.start_derivation('Life', 'Cruise', name), ['X', 'X (2)'])
    accept_no_check(p)
    p.issue_derivation('Issued', 'A. Person')
    return p


def test_an_import_whose_names_shift_by_one_keeps_two_sources_two(tmp_path):
    path = chained().save(tmp_path / 'two.hforge')
    p = Project('Host')
    p.add('X', flight(8.0))
    p.import_file(path)
    assert p['X'] is not p['X (2)'] and p['X'].ordinate[0, 0] == 8.0
    names = ['X (2)', 'X (2) (2)']
    assert [s['object'] for s in p['Life'].event('Cruise')['sources']] == names
    assert set(p['Life'].source_states(p).values()) == {UNCHANGED}
    assert [e['name'] for e in p['Open'].steps[0]['reads']] == names
    assert p['Open'].steps[0]['params']['source'] == names[0]
    assert p['Open'].steps[0]['params']['more'] == names[1]
    record = p['Issued']
    assert record.intact and [e['name'] for e in record.steps[0]['reads']] == ['X', 'X (2)']
    assert record.names_together()[0][:2] == names
    for each in ('Open', 'Issued'):
        assert replay(p, p[each])['matches'], each


def test_an_import_does_not_take_the_name_of_a_source_that_is_gone(tmp_path):
    """The file names `X (2)` and does not hold it, and its `X` needs another name here."""
    p = chained()
    p.remove('X (2)')
    path = p.save(tmp_path / 'gone.hforge')
    host = Project('Host')
    host.add('X', flight(8.0))
    host.import_file(path)
    assert [s['object'] for s in host['Life'].event('Cruise')['sources']] == ['X (3)', 'X (2)']
    assert host['Life'].source_states(host) == {('Cruise', 'X (3)'): UNCHANGED,
                                                ('Cruise', 'X (2)'): MISSING}


def test_a_rename_does_not_make_two_sources_one():
    p = chained()
    p.remove('X (2)')
    with pytest.raises(ValueError, match=r"names both 'X' and 'X \(2\)'"):
        p.rename('X', 'X (2)')
    assert 'X' in p and [s['object'] for s in p['Life'].event('Cruise')['sources']] == [
        'X', 'X (2)']
    p.add('Back', flight(2.0))
    assert p.rename('Back', 'X (2)') == 'X (2)', 'one put back under its name is that source'
    assert set(p['Life'].source_states(p).values()) == {UNCHANGED}


def test_a_replay_says_an_input_of_an_issued_record_is_gone_or_renamed():
    p = chained()
    p.rename('X', 'First')
    p.remove('X (2)')
    said = replay(p, p['Issued'])
    assert [(e['name'], e['now_called'], e['found'] is None) for e in said['inputs']] == [
        ('X', 'First', False), ('X (2)', 'X (2)', True)]
    assert not said['matches'] and p['Issued'].intact


def issued_kinds():
    """An issued specification of each kind a verb can work on, one recording linked."""
    from hertzforge import TimeHistory
    from hertzforge.core.data import Specification, TransientSpecification

    p = Project('Issued')
    f = np.arange(20.0, 201.0, 1.0)
    t = np.arange(4096) / 1000.0
    noise = np.random.default_rng(0).normal(size=(1, t.size))
    units = {'ordinate_dim': 'acceleration', 'ordinate_unit': 'm/s**2'}
    p.add('Flight', TimeHistory(t, noise, response_dof=['1Z+'], **units))
    p.add('Random', Specification(f, [np.ones(f.size)], response_dof=['1Z+'],
                                  reference_dof=['1Z+'], ordinate_unit='(m/s**2)**2/Hz',
                                  ordinate_dim='acceleration**2/frequency'))
    p.add('Waveform', TransientSpecification(t, noise.copy(), response_dof=['1Z+'], **units))
    p.new_environment('Life')
    for name, kind in (('Random', 'random'), ('Waveform', 'replication')):
        p['Life'].add_event(name, kind, 60.0)
        p.add_source('Life', name, 'Flight', 'field')
        record = p.start_derivation('Life', name)
        p.append_step(record, 'combine', 'any', {}, {}, ['Flight'], [name])
        taken_as_it_is(p, record)
        p.issue_derivation(record, 'A. Person')
    return p


def test_no_verb_and_no_operation_changes_an_issued_specification():
    """Every verb a project offers on one, every operation of the service that takes one and the
    verbs that write over an object: each refuses, or leaves it as it was issued."""
    from hertzforge.service import projects
    from hertzforge.service.server import OPERATIONS

    p = issued_kinds()
    was = {name: content_hash(p[name]) for name in ('Random', 'Waveform')}
    ran, refused = 0, []
    for name, first in was.items():
        for verb, _summary in p.verbs(name):
            try:
                getattr(p, verb)(name)
                ran += 1
            except (TypeError, ValueError, KeyError):
                pass
            assert content_hash(p[name]) == first, (name, verb)
        for op in OPERATIONS:
            for param in op.params:
                if param.type != 'enum' or not (param.kinds or param.verb):
                    continue
                for more in ({}, {'keep': True}):
                    if more and 'keep' not in {each.name for each in op.params}:
                        continue
                    trial = copy.deepcopy(p)
                    try:
                        values = op.resolve({param.name: name, **more}, objects={
                            each: projects.kind_of(obj) for each, obj in trial.items()},
                            verbs={each: projects.verbs_of(trial, each) for each in trial})
                        op.run(trial, values)
                        ran += 1
                    except Exception as error:              # noqa: BLE001 (refused, or it needs
                        refused.append(error)               # what this test does not give)
                    assert name not in trial or content_hash(trial[name]) == first, (name, op.id)
    assert ran > 20 and any('does not change' in str(each) for each in refused)


@pytest.mark.parametrize('change', [
    lambda p: p.__setitem__('Random', p['Random'].as_psd()),
    lambda p: p.convert_to_psd('Random'),
    lambda p: p.author_specification('Random', SpecificationDraft.from_specification(p['Random']), replace=True),
    lambda p: p.rename_dof('Random', '1Z+', '2Z+'),
    lambda p: p.detect_shocks('Waveform'),
    lambda p: p.rename_dof('Waveform', '1Z+', '2Z+')])
def test_a_verb_that_writes_over_an_issued_specification_is_refused(change):
    p = issued_kinds()
    was = {name: content_hash(p[name]) for name in ('Random', 'Waveform')}
    with pytest.raises(ValueError, match='and does not change; start the next revision'):
        change(p)
    assert {name: content_hash(p[name]) for name in was} == was


def test_settings_a_verb_chooses_are_not_left_on_an_issued_waveform():
    p = issued_kinds()
    was = content_hash(p['Waveform'])
    made = p.filter_data('Waveform')
    p.filter_histories('Waveform', 'Flight')
    assert made in p and p['Waveform'].filtering is None and p['Flight'].filtering is not None
    assert content_hash(p['Waveform']) == was and made not in p.stale()


def test_a_corrected_coordinate_is_not_carried_into_an_issued_specification(two_lives):
    p = two_lives
    name = p['Transport'].specifications[0]['name']
    was = content_hash(p[name])
    assert name not in p.rename_dof('Flight 1', '1Z+', '5Z+')
    assert content_hash(p[name]) == was


def test_the_services_own_edits_refuse_an_issued_specification():
    from hertzforge.service import projects
    from hertzforge.service.protocol import ProtocolError

    p = issued_kinds()
    state = projects.OpenProject(p)
    was = {name: content_hash(p[name]) for name in ('Random', 'Waveform')}
    p['Flight Two'] = p['Flight']
    for call, params in ((projects.define_units, {'name': 'Random', 'units': [
            {'side': 'channels', 'key': '1Z+|acceleration', 'unit': 'g'}]}),
            (projects.refresh, {'names': ['Random']})):
        with pytest.raises(ProtocolError, match='does not change'):
            call(state, params)
    assert {name: content_hash(p[name]) for name in was} == was


def test_a_renamed_source_is_still_the_one_a_step_used():
    p = chained()
    p.rename('X', 'First')
    p['Life'].edit_event('Cruise', new_name='Loiter')
    p['Open'].event = 'Loiter'
    assert findings(p, p['Open'], p['Life'], p['Life'].event('Loiter')) == []


def test_an_origin_is_stated_only_for_an_object_that_does_not_say():
    """As a person's statement, and one that changes what the event says of the source."""
    def source(label, **given):
        life = Environment()
        life.add_event('Cruise', 'random', 10.0)
        return life.add_source('Cruise', 'Flight', flight(1.0, label), 'field', **given)

    silent = source(None)
    stated = source(None, origin='measured', by=choice('person', 'A. Person'))
    assert silent['label'] is None and 'label' not in silent['chosen']
    assert stated['label'] == HARDWARE and stated['chosen']['label']['name'] == 'A. Person'
    assert source_hash(stated) != source_hash(silent)
    assert source(None, origin='simulated')['label'] == SIM
    assert 'label' not in source(SIM, origin='simulated')['chosen'], 'the object says it'
    for label, origin in ((SIM, 'measured'), (HARDWARE, 'simulated')):
        with pytest.raises(ValueError, match='says itself that it is not'):
            source(label, origin=origin)
    with pytest.raises(ValueError, match='an origin is one of'):
        source(None, origin='guessed')
