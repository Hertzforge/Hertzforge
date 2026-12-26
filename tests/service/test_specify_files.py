"""What a Specify project reads from files and writes to them: a file that is wrong is refused in
words with the project as it was, and whatever is taken can be saved and opened again."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import threading

import h5py
import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.article_model import header_hash
from hertzforge.core.environment import content_hash
from hertzforge.recipes import recipe
from hertzforge.service import projects, run_logs
from hertzforge.service.protocol import ProtocolError

from .specify_states import STATES, ask, done, held, request, state

DEEP = '[' * 3000 + ']' * 3000
#: what a damaged or hand-written file may hold where another thing was meant, as its text
BAD = ('NaN', '1e400', '1e300', '"\\ud800"', 'null', '{}', '[]', '"nope"', '-1', '0.5', DEEP)
#: what only the text of an exception would say
CODE = re.compile(r"Traceback|object is not|has no attribute|codec|KeyError|invalid literal|"
                  r"NoneType|null byte|recursion|not subscriptable|unsupported operand")


def leaves(value, at=()):
    """The places of everything a JSON value holds, the whole of it among them, and the first two
    of each list."""
    yield at
    if isinstance(value, dict):
        for key, each in value.items():
            yield from leaves(each, (*at, key))
    elif isinstance(value, list):
        for k, each in enumerate(value[:2]):
            yield from leaves(each, (*at, k))


def written(value, at, text):
    """The JSON of `value` with `text` at one of its places."""
    if not at:
        return text
    whole = copy.deepcopy(value)
    where = whole
    for key in at[:-1]:
        where = where[key]
    where[at[-1]] = '@@'
    return json.dumps(whole).replace('"@@"', text)


def sealed(text):
    """An article model's header with its own hash made right, so what it says is what is read."""
    try:
        header = json.loads(text)
        header['content_hash'] = header_hash(header)
        return json.dumps(header)
    except Exception:  # noqa: BLE001 (what cannot be sealed is read as it is)
        return text


READERS = {'read_test_series': None, 'set_model_ledger': None, 'import_article_model': sealed}


def prepared(op, tmp_path):
    """(the project, its request, the JSON file it reads)."""
    path = tmp_path / ('Model' if op == 'import_article_model' else 'in.json')
    project, params = request(op, path)
    return project, params, next(path.glob('*.json')) if path.is_dir() else path


@pytest.mark.parametrize('op', READERS)
def test_whatever_a_reader_takes_can_be_saved_and_what_it_refuses_changes_nothing(op, tmp_path):
    project, params, file = prepared(op, tmp_path)
    whole, seal = json.loads(file.read_text()), READERS[op] or str
    names, was, wrong, refused = set(project), held(project), [], 0
    for at in leaves(whole):
        for text in BAD if op != 'import_article_model' else ('NaN', '"\\ud800"', '{}', '-1'):
            file.write_text(seal(written(whole, at, text)))
            answer = ask(project, op, **params)
            if answer.kind == 'refused':
                refused += 1
                if CODE.search(answer.said) or held(project) != was:
                    wrong.append((at, text[:9], answer.said[:120]))
                continue
            if answer.kind != 'ok':
                wrong.append((at, text[:9], answer.said[:120]))
                continue
            path = tmp_path / 'p.hforge'
            project.save(path, overwrite=True)
            if held(Project.open(path)) != held(project):
                wrong.append((at, text[:9], 'it opens as something else'))
            project, params, _file = prepared(op, tmp_path)
            assert set(project) == names
    assert not wrong and refused > 50


@pytest.mark.parametrize('op', ['read_test_series', 'set_model_ledger'])
def test_a_name_given_twice_is_refused(op, tmp_path):
    project, params, file = prepared(op, tmp_path)
    first = next(iter(json.loads(file.read_text())))
    file.write_text(f'{{{json.dumps(first)}: "Other", ' + file.read_text().lstrip()[1:])
    was, answer = held(project), ask(project, op, **params)
    assert answer.kind == 'refused' and first in answer.said and 'twice' in answer.said
    assert held(project) == was


def test_what_was_wrong_and_where_is_said(tmp_path):
    project, params, file = prepared('read_test_series', tmp_path)
    whole = json.loads(file.read_text())
    file.write_text(written(whole, ('tests', 0, 'required_s'), 'NaN'))
    said = ask(project, 'read_test_series', **params).said
    assert "'required_s' of item 1 of 'tests' is not a number" in said


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='no pipes here')
@pytest.mark.parametrize('op', ['read_test_series', 'set_model_ledger'])
def test_a_pipe_a_folder_and_a_path_that_cannot_be_are_refused_at_once(op, tmp_path):
    project, params, _file = prepared(op, tmp_path)
    pipe, was = tmp_path / 'pipe.json', held(project)
    os.mkfifo(pipe)
    for path in (str(pipe), str(tmp_path), 'a\0b.json', '\ud800.json', str(tmp_path / 'not there')):
        said = []
        asking = threading.Thread(target=lambda p=path, out=said: out.append(
            ask(project, op, **{**params, 'path': p})), daemon=True)
        asking.start()
        asking.join(20)
        if asking.is_alive():
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
            asking.join(20)
            pytest.fail(f'it waits for {path!r}')
        assert said[0].kind == 'refused' and not CODE.search(said[0].said), ascii(said[0].said)
    assert held(project) == was


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='no pipes here')
@pytest.mark.parametrize('ending', ['.hforge', '.mat', '.h5'])
def test_a_project_file_that_is_a_pipe_or_a_folder_is_refused_at_once(ending, tmp_path):
    pipe, folder = tmp_path / f'pipe{ending}', tmp_path / f'folder{ending}'
    os.mkfifo(pipe)
    folder.mkdir()
    for path in (pipe, folder):
        with pytest.raises(ProtocolError) as refused:
            projects.open_file({'path': str(path)})
        assert not CODE.search(refused.value.message)


def saved_recipe(folder, change):
    """A recipe of a person's own, its text put through `change`."""
    held = json.loads(next(recipe.BUILTIN.glob('specify.tailored_in_policy.json')).read_text())
    held['id'] = 'mine.one'
    path = folder / 'mine.one' / f'v{held["version"]}.json'
    path.parent.mkdir()
    path.write_text(change(held))
    return folder


@pytest.mark.parametrize('change', [
    lambda held: '[' * 200000,
    lambda held: written(held, ('title',), '"\\ud800"'),
    lambda held: written(held, ('operations', 0, 'op'), '[]'),
    lambda held: written(held, ('criteria', 0, 'limit'), 'NaN'),
    lambda held: '{"title": "Other", ' + json.dumps(held)[1:],
], ids=['nested', 'damaged text', 'a list', 'not a number', 'a name twice'])
def test_one_bad_recipe_is_said_and_does_not_take_the_others_away(change, tmp_path):
    others = {each.id for each in recipe.every(tmp_path)}
    folder = saved_recipe(tmp_path, change)
    assert {each.id for each in recipe.every(folder)} == others != set()
    assert recipe.problems(folder) and not CODE.search(str(recipe.problems(folder)))


def test_a_damaged_run_log_opens_without_its_damaged_entry_or_is_refused_in_words(tmp_path):
    lines = open('testdata/hflog_corpus/v1.hflog', 'rb').read().split(b'\n')  # noqa: SIM115
    path, opened, wrong = tmp_path / 'log.hflog', 0, []
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        whole = json.loads(line)
        for at in leaves(whole):
            for text in ('-1', 'NaN', '[{}]', '"\\ud800"', DEEP):
                path.write_bytes(b'\n'.join(
                    [*lines[:number], written(whole, at, text).encode(), *lines[number + 1:]]))
                try:
                    run_logs.request(run_logs.Keeper(), 'runlog.open', {'path': str(path)})
                    opened += 1
                except ProtocolError as error:
                    if CODE.search(error.message) or number:
                        wrong.append((number, at, text[:9], error.message[:120]))
    assert not wrong and opened


def test_each_value_of_a_project_file_damaged_is_said_or_harmless(tmp_path):
    """Every attribute and dataset in turn: the file is refused in words, or opens as a project
    that can be saved. None is an object under a name nobody gave it."""
    project, _ = state('issued')
    whole, hurt = tmp_path / 'p.hforge', tmp_path / 'q.hforge'
    project.save(whole)
    places, wrong = [], []

    def visit(name, item):
        places.extend((name, key) for key in item.attrs)

    with h5py.File(whole) as file:
        file.visititems(visit)
    for name, key in places:
        for bad in (-1, np.nan, np.bytes_(b'\xff\xfe'), '{"a": 1, "a": 2}', None):
            shutil.copy(whole, hurt)
            with h5py.File(hurt, 'r+') as file:
                if bad is None:
                    del file[name].attrs[key]
                else:
                    file[name].attrs[key] = bad
            try:
                found = projects.open_file({'path': str(hurt)}).project
            except ProtocolError as error:
                if CODE.search(error.message):
                    wrong.append((name, key, bad, error.message[:150]))
                continue
            found.save(tmp_path / 'r.hforge', overwrite=True)
            if key in ('name', 'title', 'source', 'interpolation') and bad is not None \
                    and not isinstance(bad, str):
                wrong.append((name, key, bad, 'taken for a name somebody gave'))
            Project.open(tmp_path / 'r.hforge')
    assert not wrong


@pytest.mark.parametrize('ending', ['.hforge', '.mat', '.h5'])
@pytest.mark.parametrize('name', sorted(STATES))
def test_a_specify_project_is_the_same_in_every_format(name, ending, tmp_path):
    project, _ = state(name)
    project.save(tmp_path / f'p{ending}')
    found = Project.open(tmp_path / f'p{ending}')
    assert list(found) == list(project)
    assert {each: content_hash(obj) for each, obj in found.items()} == \
        {each: content_hash(obj) for each, obj in project.items()}


def test_an_acceptance_of_what_nobody_raised_is_refused_and_names_the_nearest():
    project, _ = state('random')
    seen = 'Cannot be screened (Flight 1): It has no time history to look for faults in'
    given = {'derivation': 'Record', 'by': 'A. Person', 'text': 'Looked at'}
    was = held(project)
    answer = ask(project, 'accept_derivation_finding',
                 finding=seen.replace('screened', 'screend'), **given)
    assert answer.kind == 'refused' and seen in answer.said and held(project) == was
    done(project, 'accept_derivation_finding', finding=seen, **given)


def test_a_replay_of_no_steps_says_there_are_none():
    project, _ = state('begun')
    said = ask(project, 'replay_derivation', derivation='Begun').views[0]['rows']
    assert said[0]['value'].startswith('There is nothing to replay')
    assert 'does not give' not in str(said)


def test_a_start_that_is_no_number_is_refused_by_the_name_of_its_object(tmp_path):
    project, _said = state('tones issued')
    path = str(tmp_path / 'whole.hforge')
    project.save(path)
    with h5py.File(path, 'r+') as f:
        groups = [g for g in f['objects'].values() if 'averaging_start' in g.attrs]
        groups[0].attrs['averaging_start'] = np.nan
        name = groups[0].attrs['name']
    with pytest.raises(ValueError, match=f'averaging start of {name!r} is not a number'):
        Project.open(path)
    project.save(path, overwrite=True)
    with h5py.File(path, 'r+') as f:
        tone = next(g for g in f['objects'].values() if 'tones' in g)['tones']['0']
        tone.attrs['start_time'] = 'x'
    with pytest.raises(ValueError, match=r'start time of .* is not a number'):
        Project.open(path)


def test_what_one_derivation_asked_for_is_not_raised_in_another_begun_the_same_second():
    from hertzforge.core import derivation

    first, second = (derivation.DerivationRecord('L', 'E0') for _ in range(2))
    second.created = first.created
    derivation.asked_for(first, 'A finding')
    assert derivation.is_raised({}, copy.deepcopy(first), 'A finding')
    assert not derivation.is_raised({}, second, 'A finding')
