"""The written forms of a test series and a tailoring policy: what each holds,
how it is hashed, and what becomes of one written before."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import shutil

import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import derivation, environment
from hertzforge.core import test_series as ts
from hertzforge.core.canonical import digest, shared_digest
from hertzforge.core.data import SIM, Specification
from hertzforge.core.series_setup import modules_for, setup_of
from hertzforge.core.tailoring_policy import SIGN_AGAIN, TailoringPolicy
from hertzforge.core.test_series import TestSeries
from hertzforge.io import seeds
from hertzforge.recipes.recipe import every

THEN = '2026-12-01T00:00:00+00:00'
#: the derivations of `data/derivations_issued_on_main.hforge`, by the hash each was issued with
ISSUED_BEFORE = {
    'Of Cruise': '675d91c09e6d725acd566535b4ade2e34827713ad7d404fd1ccbb66f8eb4eeda',
    'Of Cruise B': 'a1e3e8a899f03d22abfa350973cb04b935181adc8b16c6012eff943f559a71ab',
    'Of Handling': 'e9a803611415d7d27e7128a2fa04f2740f9f29fdcd62947ae936452a9a412385'}


def spec(level=1.0, dofs=('1Z+',)):
    made = Specification([20.0, 2000.0], [[level, level]] * len(dofs), list(dofs),
                         ordinate_dim='acceleration**2/frequency')
    made.source = SIM
    return made


# ---- what does not change --------------------------------------------------------------------


def test_the_hashes_of_what_specify_issues_are_as_they_were(monkeypatch):
    """A specification, its derivation record and its issued revision keep the
    hashes they had before the series and the policy took another form."""
    for module in (derivation, environment):
        monkeypatch.setattr(module, 'now', lambda: THEN)
    monkeypatch.setattr(derivation, 'software', lambda: 'hertzforge 0')
    p = Project('Pinned')
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0, 10)
    p.add('Level', spec(0.1))
    record = p.start_derivation('Life', 'Cruise')
    p.append_step(record, 'combine', 'by hand', {'margin_db': 1e-07}, {'margin_db': 'person'}, [],
                  ['Level'])
    monkeypatch.setattr(derivation, '_unchecked', lambda *_args: [])     # not what is pinned here
    p.issue_derivation(record, 'A. Person')
    (revision,) = p['Life'].specifications[0]['revisions']
    assert environment.content_hash(p['Level']) == revision['sha256'] == \
        '69c5808359d665ac77e42bb9f1b8e2d63bd8175192c26549212e7a11429f44ef'
    assert p[record].sha256 == revision['record_sha256']
    # an issue keeps the findings that stood at it, each with its key, so the record has another hash, and with it
    # the revision and a series that tests it
    # a step recorded from 2026-12-26 on also says which sources its event listed (`listed`), so that one
    # added later is told from one left out; that is all that is new in it, and a record without it has the
    # hash it had (`test_what_was_issued_before_reads_as_it_was_issued`)
    assert p[record].sha256 == \
        '3cd156a0aeffc10b718f382d3577a55df141c1c1decca1f1eef3e137009367d1'
    held = p[record].as_dict()
    assert [step['environment'].pop('listed') for step in held['steps']] == [[]]
    assert digest(held) == \
        '51d76094928565f177e6a68ea86e422b6139161eb710d60b3544aa7816a9e5f0'
    assert digest({**revision, 'record_sha256': digest(held)}) == \
        'f88c504f5e5ec60d4aeff8eb8d9e7657d7b65ed2a69c75870908f7b1e2d99d62'
    # but for those, the hashes are what they were
    assert [each['kind'] for each in held['issued'].pop('findings')] == ['no_test_time']
    # and a record issued before keeps the hash it had, with nothing put in
    assert derivation.DerivationRecord.from_json(json.dumps(held)).sha256 == digest(held)
    assert digest(held) == '229570e5e3b6df162f9108deeef143032e637520028aaa12e077f36806e851f3'
    assert digest({**revision, 'record_sha256': digest(held)}) == \
        '94fa23db62715ca266798da7f34d5a4e5ec49baca71ad93e8f30904e2daafd18'


def test_what_was_issued_before_reads_as_it_was_issued(tmp_path):
    """A file of issued specifications written by the code of commit 11946667c
    (`testdata/generate_issued_derivations.py`), whose steps say nothing of the sources
    their event listed, one of them left out: each hash is the one that code gave."""
    earlier = pathlib.Path(__file__).parent / 'data' / 'derivations_issued_on_main.hforge'
    p = Project.open(shutil.copy(earlier, tmp_path / 'earlier.hforge'))
    p.save(tmp_path / 'again.hforge')
    for project in (p, Project.open(tmp_path / 'again.hforge')):
        life = project['Life']
        for name, sha256 in ISSUED_BEFORE.items():
            record = project[name]
            assert all('listed' not in step['environment'] for step in record.steps)
            assert record.sha256 == sha256 and record.intact and record.frozen
            assert not derivation.open_findings(project, record, life, life.event(record.event))
        revisions = {each['record']: each for held in life.specifications
                     for each in held['revisions']}
        assert {name: each['record_sha256'] for name, each in revisions.items()} == ISSUED_BEFORE
        for each in revisions.values():
            assert not life.issued_state(each, project)
        said = {name: seeds.standing_of(project, each['specification'], seeds.issue_of(
            project, each['specification'])) for name, each in revisions.items()}
        assert {name: each['state'] for name, each in said.items()} == {
            'Of Cruise': 'superseded', 'Of Cruise B': 'issued', 'Of Handling': 'issued'}
        assert not any('changed' in each['words'] for each in said.values())


# ---- the terms -------------------------------------------------------------------------------


@pytest.fixture
def project():
    p = Project('Series')
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0, 10)
    p.add('Level', spec())
    record = p.start_derivation('Life', 'Cruise')
    p.append_step(record, 'combine', 'by hand', {}, {}, [], ['Level'])
    accept_no_check(p)
    p.issue_derivation(record, 'A. Person')
    p['Policy'] = TailoringPolicy('A. Person')
    return p


def whole(project, **terms):
    """A series with everything said, under a policy."""
    series = project['Series'] = TestSeries('Life', **terms)
    series.add(project, 'Level', module='random', axis='Vertical', levels=[(0, 60)],
               pass_conditions=['No crack'], start_mode='hold for the operator',
               recipes=[named(RECIPE)])
    series.set_policy(project, 'Policy')
    return series


RECIPE = next(each for each in every() if each.id == 'specify.tailored_in_policy')


def named(recipe, **other):
    return {'name': recipe.id, 'version': recipe.version, 'digest': recipe.digest, **other}


def signed(project, **terms):
    series = whole(project, **terms)
    series.sign(project, 'before_measuring', 'A. Person')
    series.sign(project, 'tailored_setups', 'B. Person')
    assert series.covered(project, 'Level')
    return series


def test_a_file_that_does_not_say_a_term_reads_as_a_person():
    held = TestSeries('Life', on_drifted='step', on_compared='step', run_by='runner').as_dict()
    assert TestSeries.from_dict(held).terms == {
        'on_drifted': 'step', 'on_compared': 'step', 'run_by': 'runner'}
    for term in ts.TERMS:
        assert TestSeries.from_dict({key: value for key, value in held.items()
                                     if key != term}).terms[term] == 'person'
    with pytest.raises(ValueError, match='step or person'):
        TestSeries.from_dict({**held, 'on_drifted': 'runner'})


@pytest.mark.parametrize('term, value', [('on_drifted', 'step'), ('on_compared', 'step'),
                                         ('run_by', 'runner')])
def test_a_term_changed_after_signing_leaves_the_series_unsigned(project, term, value):
    series = signed(project)
    series.set_terms(**{term: value})
    assert not series.covered(project, 'Level')
    assert series.changed_since() == ['its terms are not the ones signed before measuring']
    with pytest.raises(ValueError, match='terms are not the ones signed'):
        series.sign(project, 'tailored_setups', 'B. Person')


# ---- what a runner needs of a test -----------------------------------------------------------


@pytest.mark.parametrize('change', [
    {'start_mode': 'at once'}, {'recipes': []}, {'module': 'mixed'}])
def test_what_a_runner_needs_is_covered_by_the_first_signature(project, change):
    series = signed(project)
    if 'module' in change:
        # with tones it would be Mixed Mode's; the hash alone is what is held here
        series.test('Level').update(module='mixed', setup=None)
    else:
        series.edit('Level', **change)
    assert not series.covered(project, 'Level')
    assert 'changed since the series was signed' in series.changed_since()[0]


def test_a_recipe_the_project_does_not_have_is_said_and_not_signed(project):
    series = whole(project)
    assert series.states(project) == {'Level': []}
    for other, why in (({'digest': 'x'}, 'its digest is another'), ({'version': 99}, 'there is no'),
                       ({'name': 'nobody.wrote'}, 'there is no')):
        series.edit('Level', recipes=[named(RECIPE, **other)])
        (said,) = series.states(project)['Level']
        assert why in said
        with pytest.raises(ValueError, match=why):
            series.sign(project, 'before_measuring', 'A. Person')


def test_a_recipe_is_missing_only_of_a_series_a_runner_runs(project):
    series = TestSeries('Life')
    series.add(project, 'Level', axis='Vertical', levels=[(0, 60)], pass_conditions=['No crack'])
    assert series.missing('Level') == ['the module that runs it']
    series.set_module(project, 'Level', 'random')
    assert series.missing('Level') == []
    series.set_terms(run_by='runner')
    assert series.missing('Level') == ['the recipes that judge it', 'how it is started']


def test_a_module_is_chosen_only_where_one_alone_can_run_it(project):
    several = spec(1.0, ('1Z+', '2Z+'))
    assert modules_for(spec(), ['1Z+']) == ('random', 'mixed')
    assert modules_for(spec(), ['1Z+'], tones=True) == ('mixed',)
    assert modules_for(several, ['1Z+', '2Z+']) == ('random', 'mixed', 'mimo_random', 'mimo_mixed')
    series = TestSeries('Life')
    series.add(project, 'Level')
    assert (series.test('Level')['module'], series.test('Level')['setup']) == ('', None)
    with pytest.raises(ValueError, match='is run by Random or Mixed Mode, not SRS'):
        series.set_module(project, 'Level', 'srs')


def test_a_file_holds_each_setup_whole_and_the_project_its_hash(project, tmp_path):
    series = whole(project)
    held = series.test('Level')['setup']
    assert set(held) == {'object', 'sha256'}
    path = ts.write(series, tmp_path / 's.json', project)
    whole_file = json.loads((tmp_path / 's.json').read_text())
    content = whole_file['tests'][0]['setup']['content']
    assert content == setup_of(project, 'Level', 'random')
    assert shared_digest(content) == held['sha256'] and content['sets']
    assert ts.read(path) == series and ts.read(path).sha256 == series.sha256
    content['sets'] = []
    (tmp_path / 's.json').write_text(json.dumps(whole_file))
    with pytest.raises(ValueError, match='not the one its hash names'):
        ts.read(path)
    with pytest.raises(ValueError, match='give the project'):
        ts.write(series, path)


def test_a_setup_is_named_by_what_it_says_and_not_by_a_name(project):
    before = whole(project).test('Level')['setup']['sha256']
    project.rename('Level', 'Another Name')
    test = project['Series'].test('Level')
    assert test['setup'] == {'object': 'Another Name', 'sha256': before}
    assert project['Series'].states(project) == {'Level': []}


def seed_in(folder, name='Drives'):
    """A seed that wrote its references among a computer's own files, as `io.seeds.seed` gives
    it: one in `sets`, one a `path` to import, and a drive asked for by an object's name."""
    return {'sets': [{'path': 'fs_hz', 'value': 2048.0},
                     {'path': 'reference', 'value': {'kind': 'file', 'path': f'{folder}/one',
                                                     'sha256': 'ab' * 32}}],
            'protective': [],
            'imports': [{'method': 'mimo_twr.reference.import', 'set': 'reference.sha256',
                         'params': {'path': f'{folder}/two/reference'}},
                        {'service': 'analysis', 'method': 'drive.convert', 'set': 'drive',
                         'params': {'objects': [name], 'selections': [
                             {'signal': f'object:{name}:record:1', 'name': '1Z+'}]}}],
            'origin': {'object': name, 'fills': 'the reference'}, 'notes': []}


def reference_folder(folder):
    """A reference set as a seed writes one to be imported, and the hash its file has."""
    import numpy as np

    from hertzforge.core.data import TimeHistory
    from hertzforge.io import drive_convert

    (folder / 'two').mkdir(parents=True)
    held = TimeHistory(np.arange(64) / 100.0, np.zeros((1, 64)), response_dof=['1Z+'],
                       ordinate_dim='acceleration', ordinate_unit='m/s**2')
    made = drive_convert.convert_reference(
        {'Held': held}, [{'signal': 'object:Held:record:1', 'name': '1Z+'}],
        remove_mean=False, fix_ends=False, out=folder / 'two' / 'reference')
    return drive_convert.read_reference(made.folder).sidecar['sha256']


def test_a_folder_of_this_computer_is_no_part_of_a_setup(project, monkeypatch, tmp_path):
    from hertzforge.io import seeds

    made = []
    for folder in (tmp_path / 'a-first', tmp_path / 'a-second'):
        sha256 = reference_folder(folder)
        monkeypatch.setattr(seeds, 'seed', lambda *_a, folder=folder: seed_in(folder, 'Level'))
        made.append(setup_of(project, 'Level', 'random'))
    assert made[0] == made[1] and shared_digest(made[0]) == shared_digest(made[1])
    assert str(tmp_path) not in json.dumps(made[0])
    # where a value goes is a `path` too, and stays; so does the hash of what each folder held
    assert [each['path'] for each in made[0]['sets']] == ['fs_hz', 'reference']
    assert made[0]['sets'][1]['value'] == {'kind': 'file', 'sha256': 'ab' * 32}
    assert made[0]['imports'][0]['params'] == {} and made[0]['imports'][0]['sha256'] == sha256
    assert 'sha256' not in made[0]['imports'][1], 'nothing of it was left out'
    # and the name the project has for the object is not in it either
    assert 'Level' not in json.dumps(made[0]['imports'])
    assert made[0]['imports'][1]['params']['selections'][0]['signal'].endswith(':record:1')


def test_a_reference_with_no_hash_to_know_it_by_gives_no_setup(project, monkeypatch, tmp_path):
    from hertzforge.io import seeds

    monkeypatch.setattr(seeds, 'seed', lambda *_a: seed_in(tmp_path / 'gone', 'Level'))
    with pytest.raises(ValueError, match='not a reference set'):
        setup_of(project, 'Level', 'random')


def test_a_reference_too_large_for_a_setup_gives_one_hash_and_leaves_no_folder(
        monkeypatch, tmp_path):
    import tempfile

    import numpy as np

    from hertzforge.io import setup_convert as sc

    monkeypatch.setattr(sc, 'MOST_INLINE_VALUES', 8)
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    f = np.arange(20.0, 501.0, 5.0)
    project, one = Project(), np.ones(f.size)
    project['Two'] = Specification(f, [one, one, 0 * one], response_dof=['1Z+', '2Z+', '1Z+'],
                                   reference_dof=['1Z+', '2Z+', '2Z+'],
                                   ordinate_dim='acceleration**2/frequency')
    first, second = (setup_of(project, 'Two', 'mimo_random') for _ in range(2))
    (held,) = [each['value'] for each in first['sets'] if isinstance(each['value'], dict)
               and each['value'].get('kind') == 'file']
    assert set(held) == {'kind', 'sha256'} and first == second
    # what `docs/series-files.md` tells a runner: the same seed writes a file of the same hash
    from hertzforge.io import reference_convert
    from hertzforge.io.seeds import checksum, seed

    assert first['origin']['checksum'] == checksum(project['Two'])
    (again,) = [each['value'] for each in seed(project, 'Two', 'mimo_random')['sets']
                if isinstance(each['value'], dict) and each['value'].get('kind') == 'file']
    folder = pathlib.Path(again['path'])
    written = (folder / reference_convert.BINARY_FILE).read_bytes()
    assert hashlib.sha256(written).hexdigest() == again['sha256'] == held['sha256']
    shutil.rmtree(folder)
    project.rename('Two', 'Another Name')
    assert setup_of(project, 'Another Name', 'mimo_random') == first
    assert list(tmp_path.iterdir()) == []


# ---- the earlier forms -----------------------------------------------------------------------


def earlier_policy(policy):
    return {**policy.as_dict(), 'format': 'hertzforge-tailoring-policy/2'}


def earlier_series(series):
    """What the form before wrote for the same tests."""
    held = series.as_dict()
    for name in ts.TERMS:
        held.pop(name)
    for test in held['tests']:
        for name in ('module', 'start_mode', 'setup', 'recipes'):
            test.pop(name)
    for each in held.get('signatures', ()):
        each.pop('terms')
    return {**held, 'format': 'hertzforge-test-series/1'}


def test_a_signature_does_not_carry_over_from_an_earlier_form(project):
    held = earlier_series(signed(project))
    series = TestSeries.from_dict(held)
    assert series.signatures == [] and not series.covered(project, 'Level')
    for phase, by in zip(ts.PHASES, ('A. Person', 'B. Person'), strict=True):
        assert series.signed(phase) is None
        assert series.signed_earlier(phase)['by'] == by
    assert series.terms == dict.fromkeys(ts.TERMS, 'person')
    kept = {key: value for key, value in series.as_dict()['tests'][0].items()
            if key in ts.OLDER_KEYS}
    assert kept == held['tests'][0], 'nothing else about it changes'
    assert TestSeries.from_dict(series.as_dict()) == series
    series.set_module(project, 'Level', 'random')
    series.sign(project, 'before_measuring', 'B. Person')
    assert series.signed_earlier('before_measuring') is None


def test_a_policy_of_an_earlier_form_is_signed_again(project):
    held = earlier_policy(project['Policy'])
    policy = project['Policy'] = TailoringPolicy.from_dict(held)
    assert policy.signed_earlier and policy.as_dict() == held and policy.sha256 == digest(held)
    series = whole(project)
    with pytest.raises(ValueError, match=SIGN_AGAIN):
        series.sign(project, 'before_measuring', 'A. Person')
    again = TailoringPolicy(policy.by, classes=policy.classes)
    assert not again.signed_earlier and again.as_dict()['format'] == 'hertzforge-tailoring-policy/3'
    assert again.sha256 == shared_digest(again.as_dict())


# ---- the golden files ------------------------------------------------------------------------

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'schema' / 'golden'


def test_the_hash_is_over_the_canonical_form_the_article_model_defines():
    """The vector its document gives, with a tuple and an int as this side holds them."""
    held = {'b': (1, 0.1, -0.0, 1e-7, None, True), 'a': {'é': 'line\n"q" \\ /'}}
    assert shared_digest(held) == 'f7464feab0cf8051b8a0a6639a1964529353d6a8504369c96acc129e866ecc77'
    assert shared_digest({'x': 5}) == shared_digest({'x': 5.0})


@pytest.mark.parametrize('named, two_people, by', [
    ('', 'not_required', ['A. Person', 'A. Person']),
    ('_two_people', 'required', ['A. Person', 'B. Person'])])
def test_the_golden_files_have_the_hashes_beside_them(named, two_people, by):
    series = ts.read(GOLDEN / 'test_series' / f'series{named}.json')
    policy = TailoringPolicy.from_dict(json.loads(
        (GOLDEN / 'tailoring_policy' / f'policy{named}.json').read_text(encoding='utf-8')))
    assert series.sha256 == (GOLDEN / 'test_series' / f'series{named}.sha256').read_text().strip()
    assert policy.sha256 == (
        GOLDEN / 'tailoring_policy' / f'policy{named}.sha256').read_text().strip()
    assert series.policy['sha256'] == policy.sha256
    assert series.covered({'Policy': policy}, 'Cruise Level')
    # who signs is stated, and the signatures are as it says
    assert policy.two_people == two_people and [each['by'] for each in series.signatures] == by
    assert ('by the same person' in series.signatures[-1]['text']) == (named == '')
    # each hash as another program works it out, from the file alone
    held = json.loads((GOLDEN / 'test_series' / f'series{named}.json').read_text(encoding='utf-8'))
    (test,) = held['tests']
    assert shared_digest(test['setup'].pop('content')) == test['setup']['sha256']
    assert shared_digest(held) == series.sha256
    first = held['signatures'][0]
    assert first['envelope'] == shared_digest(held['envelope'])
    assert first['tests'][0]['said'] == shared_digest({
        **{key: test[key] for key in (
            'event', 'kind', 'axis', 'control_law', 'levels', 'required_s', 'pass_conditions',
            'module', 'start_mode', 'recipes')}, 'setup': test['setup']['sha256']})


def test_the_script_writes_the_golden_files_as_committed(tmp_path, monkeypatch):
    path = ROOT / 'schema' / 'make_golden_series.py'
    held = importlib.util.spec_from_file_location('make_golden_series', path)
    script = importlib.util.module_from_spec(held)
    held.loader.exec_module(script)
    monkeypatch.setattr(script, 'HERE', tmp_path)
    script.main()
    written = [path.relative_to(tmp_path) for path in tmp_path.rglob('*.*')]
    assert len(written) == 8
    for name in written:
        assert (tmp_path / name).read_bytes() == (GOLDEN / name).read_bytes(), name


def test_the_page_names_every_field_of_both_files():
    page = (ROOT / 'docs' / 'series-files.md').read_text(encoding='utf-8')
    held = json.loads((GOLDEN / 'test_series' / 'series.json').read_text(encoding='utf-8'))
    fields = {*held, *held['tests'][0], *held['tests'][0]['setup'], *held['signatures'][0],
              *held['signatures'][1]['tests'][0], 'earlier_signatures', 'chosen'}
    assert sorted(each for each in fields if f'`{each}`' not in page) == []
