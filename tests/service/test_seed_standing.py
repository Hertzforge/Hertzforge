"""A setup seeded from a specification that is not issued, was superseded or was changed since its
issue says so in words, in the seed, in the setup and in the run's record."""

from __future__ import annotations

import json
import shutil

import jsonschema
import pytest

from hertzforge import Project
from hertzforge.core.test_setup import TestSetup, origin
from hertzforge.io import run_convert, seeds

from .specify_clients import Client
from .test_seeds import RUNS, SOURCES, _project
from .test_specify_issue import issued_from


def standing(project, name, module='random'):
    return seeds.seed(project, name, module)['origin']['standing']


def test_a_specification_never_issued_says_so():
    project, name = _project('random')
    found = standing(project, name)
    assert found == {'state': 'not_issued', 'words': (
        f'Setup seeded from "{name}", a specification that is not issued.')}
    record, called = _project('twr')
    assert 'a time history that is not issued' in standing(record, called, 'twr')['words']


def test_an_issued_one_names_its_revision():
    project, name = issued_from('random')
    found = standing(project, name)
    assert found['state'] == 'issued' and f'"{name}", revision ' in found['words']


def test_one_changed_since_its_issue_says_so():
    project, name = issued_from('random')
    project[name].ordinate[0] *= 1.5
    found = standing(project, name)
    assert found['state'] == 'changed'
    assert f'"{name}", revision ' in found['words'] and 'changed since it was issued' in found['words']
    assert found['words'].casefold().count('changed since') == 1, 'said once'


def test_one_with_a_later_revision_says_which(monkeypatch):
    project, name = issued_from('random')
    was = seeds.issue_of(project, name)
    monkeypatch.setattr(seeds, 'issue_of', lambda *_: {**was, 'latest': 'B', 'state': []})
    found = standing(project, name)
    assert found['state'] == 'superseded'
    assert f'revision {was["revision"]}, which is superseded by revision B' in found['words']


@pytest.mark.parametrize('module', ['random', 'mimo_random', 'mimo_shock', 'mimo_twr'])
def test_a_saved_run_says_what_its_setup_was_seeded_from(module, tmp_path):
    """The run is the one the simulator played from the seed on file. Its notes are what the test
    was configured with, where the shell writes the sentence as it takes the seed."""
    words = f'Setup seeded from "{SOURCES[module][0]}", a specification that is not issued.'
    folder = tmp_path / 'run'
    shutil.copytree(RUNS / module, folder)
    for file in ('run.json', 'setup.json'):
        held = json.loads((folder / file).read_text(encoding='utf-8'))
        at = held if file == 'run.json' else held.get('config') or held.get('setup') or held
        assert 'notes' in at, file
        at['notes'] = f'{words}\n{at["notes"]}'
        (folder / file).write_text(json.dumps(held), encoding='utf-8')
    project = Project.open(run_convert.convert(str(folder)).path)
    (record,) = [each for each in project.values() if type(each).__name__ == 'RunRecord']
    assert seeds.standing_in(record.manifest['notes']) == words
    setup = TestSetup.from_run(record)
    assert setup.origin['standing']['words'] == words and words in setup.notes
    project.add('Again', setup)
    out = tmp_path / 'again.hforge'
    project.save(str(out))
    assert Project.open(str(out))['Again'].origin['standing']['words'] == words


def test_a_run_that_was_not_seeded_says_nothing(tmp_path):
    folder = tmp_path / 'run'
    shutil.copytree(RUNS / 'random', folder)
    project = Project.open(run_convert.convert(str(folder)).path)
    (record,) = [each for each in project.values() if type(each).__name__ == 'RunRecord']
    assert 'standing' not in TestSetup.from_run(record).origin


def test_an_object_no_derivation_made_says_that_it_states_no_run():
    project, name = _project('random')
    (left,) = seeds.seed(project, name, 'random')['not_filled']
    assert left['label'] == 'How the test is run' and 'states no levels' in left['lines'][0]


def test_an_answer_with_its_standing_holds_to_the_schema(validate):
    project, name = _project('random')
    found = seeds.seed(project, name, 'random')
    validate({**found, 'shown': seeds.shown(found)}, 'projectSeedResult')


def test_a_saved_setup_keeps_which_controls_its_seed_made(validate):
    kept = origin('setup', name='Kept', made_controls=[5],
                  standing={'state': 'not_issued', 'words': 'Setup seeded from "A".'})
    setup = {'module': 'mimo_shock', 'protocol': '1', 'config': {'title': 'T'}, 'table': {},
             'title': 'T', 'notes': '', 'origin': kept}
    validate(setup, 'testSetup')
    assert kept['made_controls'] == [5]
    with pytest.raises(jsonschema.ValidationError):
        validate({**setup, 'origin': {**kept, 'made_controls': ['5']}}, 'testSetup')


def test_a_saved_setup_says_what_its_specification_is_when_it_is_opened_again(monkeypatch):
    # issued when the seed was taken, superseded by the time the setup is opened
    from hertzforge.service import projects

    project, name = issued_from('random')
    taken = seeds.seed(project, name, 'random')['origin']
    kept = {'kind': 'typed', 'edited': True,
            **{key: taken[key] for key in ('object', 'checksum', 'standing')}}
    project.add('Kept', TestSetup('random', {'title': 'T'}, origin=kept))
    state = type('Open', (), {'project': project})()

    def said():
        opened = projects.open_setup(state, {'name': 'Kept'})['origin']
        (listed,) = projects.setups(state, {})['setups']
        assert listed['origin'] == opened and opened['edited']
        assert listed['holds'] == f'random setup, seeded from {name}, then changed'
        return opened['standing']

    assert said() == taken['standing'] and taken['standing']['state'] == 'issued'
    was = seeds.issue_of(project, name)
    monkeypatch.setattr(seeds, 'issue_of', lambda *_: {**was, 'latest': 'B', 'state': []})
    assert said()['state'] == 'superseded'
    # the title of a run seeded now says it, and the document stays the revision's own name
    sets = {each['path']: each['value'] for each in seeds.seed(project, name, 'random')['sets']}
    assert sets['title'] == f'{sets["specification.document"]}, superseded'
    monkeypatch.undo()
    project[name].ordinate[0] *= 1.5
    assert said()['state'] == 'changed'


def test_the_origin_of_a_setup_on_a_screen_is_answered_as_it_is_now():
    project, name = issued_from('random')
    person = Client(project)
    taken = seeds.seed(project, name, 'random')['origin']
    assert person.ask('project.setups', origin=taken).result['origin'] == taken
    project[name].ordinate[0] *= 1.5
    now = person.ask('project.setups', origin=taken).result
    assert now['origin']['standing']['state'] == 'changed' and not now['setups']
    assert 'origin' not in person.ask('project.setups').result
    (offer,) = [each for each in seeds.offers(project, 'random') if each['name'] == name]
    assert offer['issued']['label'].endswith('changed since issue')


def test_a_specification_a_run_brought_is_offered_as_that_runs_copy(tmp_path):
    folder = tmp_path / 'run'
    shutil.copytree(RUNS / 'random', folder)
    path = run_convert.convert(str(folder)).path
    project = Project('Life')
    project.import_file(path)
    offers = [each for each in seeds.offers(project, 'random') if 'pecification' in each['kind']]
    assert offers and all(each['of_run'] and 'issued' not in each for each in offers)


def test_a_run_of_an_issued_specification_opens_as_issued():
    """The notes of a run say how its specification stood in every state, as issued too."""
    words = 'Setup seeded from "Ascent", revision A, as issued.'
    record = type('Run', (), {'test': 'random', 'config': {'title': 'Ascent'}, 'title': 'Ascent',
                              'manifest': {'notes': f'{words}\nTyped'}, 'table': {},
                              'run_uid': '', 'run_id': 'r-1'})()
    assert TestSetup.from_run(record).origin['standing'] == {'state': 'issued', 'words': words}
