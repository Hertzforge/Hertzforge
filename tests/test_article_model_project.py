"""An article model as an object of a project: brought in from its folder with
its ledger, saved and opened whole, and refused where it is read when it was
altered. And what its page and report read out of it."""

from __future__ import annotations

import copy
import json
import pathlib
import shutil

import h5py
import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import article_model_reading as reading
from hertzforge.core.article_model import ArticleModel
from hertzforge.io import article_model, article_model_files, native
from hertzforge.io.article_model import ArticleModelError

GOLDEN = pathlib.Path(__file__).resolve().parents[1] / 'schema' / 'golden'


def folder_at(tmp_path, ledger=True):
    """A copy of the golden model's folder, with its ledger beside it."""
    folder = tmp_path / 'model'
    shutil.copytree(GOLDEN / 'article_model', folder)
    if ledger:
        shutil.copy(GOLDEN / 'model_ledger.json', article_model.ledger_path(folder))
    return folder


def held(ledger=True):
    """The golden model as a project holds it."""
    folder = GOLDEN / 'article_model'
    return ArticleModel(json.loads((folder / 'model.json').read_text()),
                        (folder / 'model.bin').read_bytes(),
                        json.loads((GOLDEN / 'model_ledger.json').read_text()) if ledger else None)


def test_a_model_is_imported_with_its_ledger_and_saved_whole(tmp_path):
    project = Project('Bracket')
    (name,) = project.import_file(folder_at(tmp_path) / 'model.json')
    assert name == 'Example Bracket Model'
    model = project[name]
    assert model == held() and len(model.ledger['entries']) == 4
    assert project.article_model is model
    path = project.save(tmp_path / 'bracket.hforge')
    with h5py.File(path) as f:
        assert f.attrs[native.STAMP] == native.ARTICLE_MODEL_SCHEMA == 9
    again = native.load(path)[name]
    assert again == model and again.model_hash == model.read().content_hash
    assert again.refusal is None
    assert np.array_equal(again.read().response(1).frf, model.read().response(1).frf)


def in_a_run(tmp_path, *surveys):
    """The golden climb's run folder, with each of `surveys` logged after it."""
    run = tmp_path / 'run'
    if not run.exists():
        shutil.copytree(GOLDEN / 'runs' / 'model_finder' / 'smooth', run)
    with open(run / 'log.jsonl', 'a', encoding='utf-8') as f:
        f.writelines(json.dumps({'at_unix': 1.0, 'frame': None, 'kind': 'survey_again',
                                'text': data.get('message'), 'data': data}) + '\n' for data in surveys)
    return run


def survey(verdict, label, size=None):
    return {'verdict': verdict, 'size': size, 'label': label, 'message': f'{label}, it says.',
            'reading': 2.0, 'started_unix': 1794241500.0, 'since_run_s': 1500.0,
            'time_s': 4.0, 'ceiling_s': 0.25, 'by': 'Shell'}


def test_the_surveys_taken_after_the_run_come_with_the_model_and_are_kept(tmp_path):
    project = Project('Bracket')
    still = survey('different', 'Still Different After 2 min', 'changed')
    back = survey('current', 'Came Back After 25 min')
    run = in_a_run(tmp_path, still)
    (name,) = project.import_file(run / 'model' / 'model.json')
    assert project[name].later_surveys == [still]
    # one more: the model is the same, so the project's own is given it
    in_a_run(tmp_path, back)
    with open(run / 'log.jsonl', 'a', encoding='utf-8') as f:
        f.write('{"kind":"survey_again","data":{"label":"no verdict"}}\n{"kind":"survey_again","da')
    assert project.import_file(run / 'model' / 'model.json') == [name]
    assert project.import_file(run / 'model' / 'model.json') == [name], 'nothing new, no copy'
    assert project[name].later_surveys == [still, back]
    again = native.load(project.save(tmp_path / 'bracket.hforge'))[name]
    assert again.later_surveys == [still, back] and again == project[name]
    said = reading.climb(again.read(), again.later_surveys)
    assert [(row['label'], row['mark'], row['by']) for row in said['again']] == [
        ('Still Different After 2 min', 'fail', 'Shell'), ('Came Back After 25 min', 'pass', 'Shell')]
    assert said['closing']['state'] == 'unchanged', 'the reading it was stored with stays'


@pytest.mark.parametrize('when', [1e20, -1e13, float('nan'), float('inf'), 10 ** 400])
def test_a_later_survey_whose_time_is_no_date_is_left_out(tmp_path, when):
    good = survey('current', 'Came Back After 25 min')
    run = in_a_run(tmp_path, {**good, 'started_unix': when}, good)
    later = article_model_files.later_surveys(str(run / 'model'))
    assert later == [good]
    said = reading.climb(article_model.read(run / 'model'), later)
    assert [row['label'] for row in said['again']] == ['Came Back After 25 min']


def test_a_model_not_found_back_is_not_said_to_be_coming_back():
    # the state is also that of a wait the exposure budget cut short
    message = reading.CLOSING['not_back'][2]
    assert 'coming back' not in message
    assert 'the time or the exposure allowed' in message
    assert 'does not say whether the article will come back' in message


def test_a_model_outside_a_run_has_no_later_surveys(tmp_path):
    folder = folder_at(tmp_path)
    (tmp_path / 'log.jsonl').write_text('{"kind":"survey_again","data":{}}\n')
    assert article_model_files.later_surveys(str(folder)) == []


@pytest.mark.parametrize('state', ['unchanged', 'not_back', 'different', 'not_judged'])
def test_each_closing_state_has_a_word_and_a_mark_of_its_own(state):
    label, mark, message = reading.CLOSING[state]
    assert label and message.endswith('.')
    assert [m for _, m, _ in reading.CLOSING.values()].count(mark) == 1


def test_a_model_with_no_ledger_beside_it_has_not_been_checked(tmp_path):
    project = Project('Bracket')
    (name,) = project.import_file(folder_at(tmp_path, ledger=False) / 'model.json')
    said = reading.timeline(project[name].checks())
    assert said == {'verdict': None, 'verdict_words': None, 'own': None, 'checks': [], 'used': []}


def test_an_altered_folder_or_anothers_ledger_is_not_brought_in(tmp_path):
    folder = folder_at(tmp_path)
    beside = pathlib.Path(article_model.ledger_path(folder))
    ledger = json.loads(beside.read_text())
    beside.write_text(json.dumps({**ledger, 'model': 'sha256:' + '0' * 64}))
    project = Project('Bracket')
    with pytest.raises(ArticleModelError, match='the check ledger is of sha256:000'):
        project.import_file(folder / 'model.json')
    with open(folder / 'model.bin', 'r+b') as f:
        f.seek(100)
        f.write(b'\x01')
    with pytest.raises(ArticleModelError, match='is not what was written'):
        project.import_file(folder / 'model.json')
    assert not len(project)


def test_a_project_with_an_altered_model_opens_and_says_so(tmp_path):
    project = Project('Bracket')
    project.add('Model', held())
    path = project.save(tmp_path / 'bracket.hforge')
    with h5py.File(path, 'r+') as f:
        block = f['objects/0000/block']
        block[100] = block[100] ^ 1
    opened = native.load(path)['Model']
    assert 'is not what was written' in opened.refusal
    assert opened.describe() == 'refused, not what was written'
    for _ in range(2):  # the second time from what was kept
        with pytest.raises(ArticleModelError, match='binary.sha256'):
            opened.read()


def test_only_an_article_models_header_is_taken_for_one(tmp_path):
    from hertzforge.io import article_model_files

    other = tmp_path / 'model.json'
    other.write_text('{"format": "something-else/1"}')
    assert not article_model_files.sniff(str(other))
    assert not article_model_files.sniff(str(GOLDEN / 'model_ledger.json'))
    assert article_model_files.sniff(str(GOLDEN / 'article_model' / 'model.json'))


# --- what a page reads out of it ---


class Fake:
    """A model of the given levels, for what is read from its header alone."""

    def __init__(self, levels, surveys=None):
        self.levels = levels
        self.header = {'surveys': surveys} if surveys else {}


def level(db, resonances=None, seconds=10.0, basis='measured'):
    out = {'reached': {'statistic': 'band_rms', 'gauges': [1.0], 'overall_db': db},
           'signal': {'kind': 'random_shaped'}, 'drive_rms_v': [0.1],
           'time_at_level_s': seconds, 'time_basis': basis}
    if db is None:
        del out['reached']['overall_db']
    if resonances is not None:
        out['resonances'] = [{'mode': m, 'f_hz': f, 'damping_ratio': z, 'peak_response': [1.0]}
                             for m, f, z in resonances]
    return out


def test_tracks_follow_the_response_reached_and_not_the_order_measured():
    model = Fake([level(-12.0, [(2, 200.0, 0.02), (1, 100.0, 0.01)]),
                  level(0.0, [(1, 90.0, 0.03)]),
                  level(-6.0, [(1, 95.0, 0.02), (2, 199.0, 0.02)]),
                  level(None, [(1, 89.0, 0.03)]), level(-3.0, []), level(-9.0)])
    said = reading.resonance_tracks(model)
    assert [row['level'] for row in said['levels']] == [0, 5, 2, 4, 1, 3]
    assert [row['state'] for row in said['levels']] == ['found', 'not_made', 'found',
                                                         'none_found', 'found', 'found']
    first, second = said['tracks']
    assert (first['mode'], second['mode']) == (1, 2)
    assert [p['level'] for p in first['points']] == [0, 2, 1, 3]
    assert first['points'][0]['change'] is None
    assert first['points'][2]['change'] == pytest.approx(
        {'f_hz': -5.0, 'f_percent': -100 * 5 / 95, 'told_percent': None, 'changed': None,
         'damping_ratio': 0.01})
    assert first['whole']['f_hz'] == pytest.approx(-11.0)
    # Errors of 0.3 and 0.4 Hz tell a change of 2 Hz and no smaller one.
    for hz, changed in ((97.9, True), (98.1, False)):
        both = [level(-6.0, [(1, 100.0, 0.01)]), level(0.0, [(1, hz, 0.01)])]
        for of, error in zip(both, (0.3, 0.4), strict=True):
            of['resonances'][0]['f_error_hz'] = error
        said = reading.resonance_tracks(Fake(both))
        assert said['tracks'][0]['whole']['told_percent'] == pytest.approx(2.0)
        assert said['tracks'][0]['whole']['changed'] is changed
        assert ('no change told' in reading.whole_words(said)) is not changed
    assert not reading.resonance_tracks(Fake([level(0.0)]))['made']
    assert reading.resonance_tracks(Fake([level(0.0, [])]))['made']


def test_exposure_counts_a_survey_once_and_says_a_lower_bound():
    surveys = {'reference_level': 0,
               'opening': [{'time_at_level_s': 30.0, 'level': 0}, {'time_at_level_s': 31.0}],
               'closing': {'time_at_level_s': 32.0}}
    said = reading.exposure(Fake([level(-12.0, seconds=30.0), level(0.0)], surveys))
    assert [(row['what'], row['time_at_level_s']) for row in said['rows']] == [
        ('level', 30.0), ('level', 10.0), ('opening', 31.0), ('closing', 32.0)]
    assert said['total_s'] == 103.0 and not said['lower_bound']
    assert reading.exposure(Fake([level(0.0, basis='from_frames')]))['lower_bound']


def test_directions_are_read_line_by_line():
    model = article_model.read(GOLDEN / 'article_model_partial')
    rows = reading.directions(model)
    assert [row['level'] for row in rows] == model.random_levels
    for row in rows:
        source = model.response(row['level']).source
        counted = [strength['measured'] + strength['unknown']
                   + sum(part['lines'] for part in strength['carried'])
                   for strength in row['strengths']]
        assert counted == [len(source)] * source.shape[1]
        # the spans, laid back over the lines, are the record
        back = np.vstack([np.tile(span['sources'], (np.count_nonzero(
            (model.frequency >= span['low_hz']) & (model.frequency <= span['high_hz'])), 1))
            for span in row['spans']])
        assert np.array_equal(back, source)
    assert any(strength['unknown'] for row in rows for strength in row['strengths'])


def test_a_test_that_took_the_model_up_is_listed_and_so_is_one_a_person_let_go_on():
    ledger = copy.deepcopy(held().ledger)
    ledger['entries'][2]['action'] = {'kind': 'model_used'}
    ledger['entries'][3]['action'] = {'kind': 'accepted_by_person', 'person': 'A. Operator',
                                      'note': 'The unit is a twin.'}
    said = reading.timeline(ledger)
    assert [(row['seq'], row['run']['run_uid'], row['person']) for row in said['used']] == [
        (3, 'golden-later-test', None), (4, 'golden-other-unit', 'A. Operator')]
    # another unit's check is the last entry, and not the model's verdict
    assert (said['own'], said['verdict_words']) == (3, 'Drifted')


@pytest.mark.parametrize('extent, words', [
    ({'kind': 'nowhere'}, 'under the lower gate everywhere'),
    ({'kind': 'one_gauge', 'gauge': {'channel': 3, 'node': 103, 'direction': 'Y+'}},
     'one gauge: channel 3 at 103Y+'),
    ({'kind': 'one_drive', 'drive': 4}, 'one drive: channel 4'),
    ({'kind': 'one_band', 'first_center_hz': 100, 'last_center_hz': 160}, '100 to 160 Hz'),
    ({'kind': 'everywhere'}, 'wider than')])
def test_how_far_a_change_reaches_is_said(extent, words):
    entry = {'gates': {}, 'sorting': [{'pattern': 'common_gain', 'gain_change_db': 1.5}],
             'extent': extent}
    gain, reach = reading.found(entry)
    assert gain == 'One gain explains the change: the input, not the article (+1.50 dB).'
    assert words in reach


def test_every_code_the_formats_have_has_words():
    ledger = json.loads((GOLDEN.parent / 'model-ledger.schema.json').read_text())['$defs']
    entry = ledger['entry']['properties']
    for table, codes in ((reading.VERDICTS, entry['verdict']['enum']),
                         (reading.KINDS, entry['kind']['enum']),
                         (reading.SETUPS, entry['setup']['enum']),
                         (reading.ACTIONS, ledger['action']['properties']['kind']['enum']),
                         (reading.PATTERNS, ledger['finding']['properties']['pattern']['enum'])):
        assert set(table) == set(codes)
    model = json.loads((GOLDEN.parent / 'article-model.schema.json').read_text())['$defs']
    assert set(reading.MADE) == set(model['provenance']['properties']['made_by']['enum'])
