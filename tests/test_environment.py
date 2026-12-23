"""A service life in a project: its events, its sources, what was issued
from it, and all of it after a save."""

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import HARDWARE, SIM, Psd
from hertzforge.core.environment import (
    CHANGED,
    KINDS,
    MISSING,
    PREDICTED,
    UNCHANGED,
    Environment,
    content_hash,
)


def flight(level, label=HARDWARE, count=3):
    """`count` flat autospectra at one DOF, a decibel apart."""
    f = np.arange(20.0, 2001.0, 5.0)
    psd = Psd(f, [level * 10 ** (0.1 * k) * np.ones(f.size) for k in range(count)],
              response_dof=['1Z+'] * count, ordinate_dim='acceleration**2/frequency',
              ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
    return psd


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
                      'inherited': False, 'predicted': True}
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
    p['Flight 2'].ordinate[0, 0] *= 2.0
    assert name in p.stale()
    p.refresh(name)
    assert name not in p.stale()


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
    assert life.event('Loiter') == {
        'name': 'Loiter', 'kind': 'random', 'duration_s': 60.0, 'occurrences': 12,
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
