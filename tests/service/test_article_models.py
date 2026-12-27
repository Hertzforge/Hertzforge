"""`article_model.*` over the socket: the goldens, a model read, drawn, converted
and computed, and the refusals a client sees."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import pathlib
import shutil

import numpy as np
import pytest
from test_article_model_convert import RUN, save_identification

from hertzforge.core import article_model_reading as reading
from hertzforge.io import article_model
from hertzforge.service import article_models, frames
from hertzforge.service.article_models import CURVES, request
from hertzforge.service.protocol import ProtocolError

from .conftest import GOLDEN
from .test_drive_files import _exchange, _golden

GOLDENS = {'request_article_model_read': ('params', 'articleModelReadParams'),
           'response_article_model_read': ('result', 'articleModelSummary'),
           'request_article_model_response': ('params', 'articleModelResponseParams'),
           'request_article_model_convert': ('params', 'articleModelConvertParams'),
           'request_article_model_simulate': ('params', 'articleModelSimulateParams'),
           'request_article_model_ledger': ('params', 'articleModelLedgerParams'),
           'response_article_model_ledger': ('result', 'articleModelLedger'),
           'request_article_model_verdict': ('params', 'articleModelLedgerParams'),
           'response_article_model_verdict': ('result', 'articleModelVerdict'),
           'request_article_model_levels': ('params', 'articleModelLevelsParams'),
           'request_article_model_resonances': ('params', 'articleModelReadParams'),
           'response_article_model_resonances': ('result', 'articleModelResonances'),
           'request_article_model_exposure': ('params', 'articleModelReadParams'),
           'response_article_model_exposure': ('result', 'articleModelExposure'),
           'request_article_model_directions': ('params', 'articleModelReadParams'),
           'response_article_model_directions': ('result', 'articleModelDirections'),
           'request_article_model_timeline': ('params', 'articleModelTimelineParams'),
           'response_article_model_timeline': ('result', 'articleModelTimeline'),
           'response_error_article_model_refused': (None, None)}
LEDGER = str(GOLDEN / 'model_ledger.json')
MODEL = str(GOLDEN / 'article_model')


@pytest.fixture(autouse=True)
def _data_root(tmp_path, monkeypatch):
    """A model's page looks for its copies in the data folder: never the real one here."""
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data_root'))


def _ask(*requests):
    return asyncio.run(_exchange(list(requests)))


@pytest.mark.parametrize('name', GOLDENS)
def test_the_article_model_goldens_validate(name, validate):
    message = frames.decode((GOLDEN / f'{name}.json').read_text(encoding='utf-8'))
    validate(message)
    where, schema = GOLDENS[name]
    if where is not None:
        validate(message[where], schema)


def test_every_article_model_golden_is_checked_here():
    assert {p.stem for p in GOLDEN.glob('*_article_model_*.json')} == set(GOLDENS)


def test_the_golden_model_reads_as_the_golden_says(validate):
    (said,) = _ask(('article_model.read', {'path': MODEL}))
    validate(said['result'], 'articleModelSummary')
    expected = _golden('response_article_model_read')['result']
    expected['path'] = MODEL
    assert said['result'] == expected


def test_a_response_is_drawn_from_the_level_nearest(validate):
    asked = _golden('request_article_model_response')['params']
    (said, whole) = _ask(('article_model.response', {**asked, 'path': MODEL}),
                         ('article_model.response', {'path': MODEL, 'overall_db': 3}))
    result = said['result']
    validate({**result, 'views': []}, 'articleModelResponseResult')
    assert (result['level'], result['outside']) == (1, None)
    assert (result['gauges'], result['drives'], result['source']) == ([1, 3], [4], 'SIM')
    model = article_model.read(MODEL)
    size, phase, coherence = result['views']
    assert size['view'] == 'spectrum' and size['y']['unit'] == 'g/V'
    assert [s['name'] for s in size['series']] == ['Base / Shaker 1', 'Tip / Shaker 1']
    formed = model.response(1)
    assert np.allclose(size['series'][1]['y'], np.abs(formed.frf[:, 2, 0]))
    assert np.allclose(phase['series'][1]['y'], np.degrees(np.angle(formed.frf[:, 2, 0])))
    assert np.allclose(coherence['series'][1]['y'], model.multiple_coherence(1)[:, 2])
    assert np.array_equal(result['direction_source'], formed.source)
    assert np.allclose(result['frequency'], model.frequency) and result['usable'].all()

    assert whole['result']['outside'] == 'above' and whole['result']['level'] == 1
    assert whole['result']['curves'] == 6 and len(whole['result']['views'][0]['series']) == 6


def _simulated(tmp_path, outputs=2):
    said = {'kind': 'modal', 'outputs': [{'dof': f'{k + 1}X+', 'unit': 'g'}
                                         for k in range(outputs)],
            'drives': [{'dof': '90X+', 'unit': 'V'}],
            'modes': [{'f_hz': 50.0, 'q': 8.0, 'drive_shape': [2.0],
                       'output_shape': [0.5] * outputs}],
            'discretization': {'kind': 'fitted', 'band_hz': 200.0},
            'softening': {'modes': [0], 'reference_rms': [1e-4], 'fraction': 0.1}}
    (tmp_path / 'structure.json').write_text(json.dumps(said))
    return {'path': str(tmp_path / 'structure.json'), 'out': str(tmp_path / 'model'),
            'sample_rate_hz': 512.0, 'frame_length': 512, 'band_hz': [10, 100],
            'levels_db': [-20, 0], 'reference_rms': [2.0]}


def test_a_model_is_computed_from_a_plant_file(tmp_path, validate):
    params = _simulated(tmp_path)
    made, again = _ask(('article_model.simulate', params), ('article_model.simulate', params))
    validate(params, 'articleModelSimulateParams')
    validate(made['result'], 'articleModelSummary')
    assert [level['asked_db'] for level in made['result']['levels']] == [-20, 0]
    provenance = made['result']['provenance']
    assert (provenance['source'], provenance['made_by']) == ('SIM', 'computed')
    assert made['result']['content_hash'] == article_model.read(params['out']).content_hash
    assert again['error']['code'] == 'refused' and 'never written over' in again['error']['message']


def test_only_so_many_curves_are_drawn(tmp_path):
    params = _simulated(tmp_path, outputs=CURVES + 3)
    request('article_model.simulate', params)
    said = request('article_model.response', {'path': params['out']})
    assert (said['curves'], said['drawn']) == (CURVES + 3, CURVES)
    assert [len(view['series']) for view in said['views']] == [CURVES] * 3


def test_a_line_not_known_in_every_direction_is_a_gap():
    path = str(GOLDEN / 'article_model_partial')
    said = request('article_model.response', {'path': path, 'level': 2})
    formed = article_model.read(path).response(2)
    assert 0 < formed.complete.sum() < len(formed.complete)
    assert all(len(series['x']) == formed.complete.sum() for series in said['views'][0]['series'])
    assert np.array_equal(said['direction_source'], formed.source)
    read = request('article_model.read', {'path': path})
    counts = read['levels'][2]['directions']
    assert counts['unknown'] == (formed.source < 0).sum() > 0
    assert [level['kind'] for level in read['levels'][3:]] == ['sine_detail', 'pulse']


def test_a_saved_identification_is_converted(tmp_path, validate):
    save_identification(tmp_path / 'saved')
    params = {'path': str(tmp_path / 'saved'), 'folder': str(RUN), 'serial': None,
              'out': str(tmp_path / 'model')}
    (said,) = _ask(('article_model.convert', params))
    validate(params, 'articleModelConvertParams')
    validate(said['result'], 'articleModelSummary')
    assert said['result']['provenance']['made_by'] == 'converted'
    assert 'unit' not in said['result']


def test_a_ledger_and_its_last_own_verdict_read_as_the_goldens_say(validate):
    asked = _golden('request_article_model_ledger')['params']
    said = _ask(('article_model.ledger', {**asked, 'path': LEDGER}),
                ('article_model.verdict', {'path': LEDGER, 'model': None}))
    for answer, name, schema in zip(said, ('ledger', 'verdict'),
                                    ('articleModelLedger', 'articleModelVerdict')):
        validate(answer['result'], schema)
        assert answer['result'] == {
            **_golden(f'response_article_model_{name}')['result'], 'path': LEDGER}


def test_a_model_not_checked_has_no_verdict(tmp_path, validate):
    ledger = article_model.read_ledger(LEDGER)
    path = tmp_path / 'checks.json'
    # only another unit's check, in a ledger of a later minor version
    path.write_text(json.dumps({**ledger, 'format_minor': 2, 'later': True,
                                'entries': [{**ledger['entries'][3], 'seq': 1}]}))
    whole, last = (request(f'article_model.{name}', {'path': str(path)})
                   for name in ('ledger', 'verdict'))
    validate(whole, 'articleModelLedger')
    validate(last, 'articleModelVerdict')
    assert whole['newer'] and whole['own'] is None and len(whole['entries']) == 1
    assert last['verdict'] is None and last['entry'] is None and last['checks'] == 1


@pytest.mark.parametrize('minor, newer', [(0, False), (1, False), (2, True)])
def test_every_answer_on_a_ledger_says_alike_whether_it_is_newer(tmp_path, minor, newer):
    folder = shutil.copytree(MODEL, tmp_path / 'model')
    path = pathlib.Path(article_model.ledger_path(folder))
    path.write_text(json.dumps({**article_model.read_ledger(LEDGER), 'format_minor': minor}))
    asked = {'ledger': path, 'verdict': path, 'timeline': folder}
    assert {name: request(f'article_model.{name}', {'path': str(of)})['newer']
            for name, of in asked.items()} == dict.fromkeys(asked, newer)


def test_a_spoiled_model_is_refused(tmp_path):
    folder = shutil.copytree(MODEL, tmp_path / 'model')
    with open(folder / 'model.bin', 'r+b') as f:
        f.seek(100)
        f.write(b'\x01')
    (said,) = _ask(('article_model.read', {'path': str(folder)}))
    assert said['error']['code'] == 'refused' and 'model.bin' in said['error']['message']


def _project(**changed):
    """A project holding the golden model as `Article Model`."""
    from hertzforge import Project
    from hertzforge.core.article_model import ArticleModel

    project = Project('Bracket')
    held = {'header': json.loads((GOLDEN / 'article_model' / 'model.json').read_text()),
            'block': (GOLDEN / 'article_model' / 'model.bin').read_bytes(),
            'ledger': json.loads((GOLDEN / 'model_ledger.json').read_text()), **changed}
    project.add('Article Model', ArticleModel(**held))
    return project


@pytest.mark.parametrize('name', ['resonances', 'exposure', 'directions', 'timeline'])
def test_what_the_page_reads_is_as_the_goldens_say(name, validate):
    whole = _golden(f'response_article_model_{name}')['result']
    by_path = {'path': MODEL, **({'ledger': LEDGER} if name == 'timeline' else {})}
    (said,) = _ask((f'article_model.{name}', by_path))
    validate(said['result'], _article_schema(name))
    assert said['result'] == whole
    # and the same of the one the project holds, whose ledger is with it
    assert request(f'article_model.{name}', {'object': 'Article Model'}, _project()) == whole


def _article_schema(name):
    return f'articleModel{name.capitalize()}'


def test_the_models_of_the_open_project_are_read_over_the_socket(tmp_path, validate):
    path = _project().save(tmp_path / 'bracket.hforge')
    opened, shown, read, drawn = _ask(
        ('project.open', {'path': str(path)}), ('project.show', {'objects': ['Article Model']}),
        ('article_model.read', {'object': 'Article Model'}),
        ('article_model.levels', _golden('request_article_model_levels')['params']))
    (entry,) = opened['result']['project']['objects']
    assert (entry['kind'], entry['holds']) == (
        'article_model', 'Example Bracket, 3 gauges, 2 drives, 2 levels')
    rows = {row['label']: row['value'] for row in shown['result']['views'][0]['rows']}
    assert rows['Last Check'] == 'Drifted' and rows['Unit'] == '001'
    validate(read['result'], 'articleModelSummary')
    assert read['result']['object'] == 'Article Model' and 'path' not in read['result']
    result = drawn['result']
    validate({**result, 'views': []}, 'articleModelLevels')
    assert (result['gauge'], result['drive'], result['valid_hz']) == (3, 4, [24.0, 176.0])
    model = article_model.read(MODEL)
    size, phase, coherence = result['views']
    assert [s['name'] for s in size['series']] == [row['name'] for row in result['levels']] == [
        'Level 0, -13.7 dB', 'Level 1, -5.7 dB']
    assert [row['carried'] for row in result['levels']] == [0, 20]
    for level in (0, 1):
        frf = model.response(level).frf[:, 2, 0]
        assert np.allclose(size['series'][level]['y'], np.abs(frf))
        assert np.allclose(phase['series'][level]['y'], np.degrees(np.angle(frf)))
        assert np.allclose(coherence['series'][level]['y'],
                           model.multiple_coherence(level)[:, 2])


def test_levels_with_no_matrices_and_a_gauge_with_no_autospectrum_are_told():
    path = str(GOLDEN / 'article_model_partial')
    model = article_model.read(path)
    said = request('article_model.levels', {'path': path})
    assert [row['kind'] for row in said['others']] == ['sine_detail', 'pulse']
    assert {row['level']: row['not_formed'] for row in said['levels']} == {
        i: int((~model.response(i).complete).sum()) for i in model.random_levels}
    assert any(row['not_formed'] for row in said['levels'])
    # quietest first
    reached = [row['reached_db'] for row in said['levels']]
    assert reached == sorted(reached)
    blind = [row['channel'] for k, row in enumerate(model.gauges)
             if not any(np.isfinite(model.multiple_coherence(i)[:, k]).any()
                        for i in model.random_levels)]
    assert blind
    alone = request('article_model.levels', {'path': path, 'gauge': blind[0]})
    assert [view['title'].split(',')[0] for view in alone['views']] == ['Frequency Response',
                                                                      'Phase']


def test_an_altered_model_in_the_project_answers_nothing_but_the_refusal():
    block = bytearray((GOLDEN / 'article_model' / 'model.bin').read_bytes())
    block[100] ^= 1
    project = _project(block=bytes(block))
    for name in ('read', 'levels', 'resonances', 'exposure', 'directions', 'timeline'):
        with pytest.raises(ProtocolError) as said:
            request(f'article_model.{name}', {'object': 'Article Model'}, project)
        assert said.value.code == 'refused' and 'is not what was written' in said.value.message


def test_a_model_in_a_folder_with_no_ledger_has_not_been_checked(tmp_path):
    folder = shutil.copytree(MODEL, tmp_path / 'model')
    assert request('article_model.timeline', {'path': str(folder)})['checks'] == []
    shutil.copy(LEDGER, article_model.ledger_path(folder))
    assert request('article_model.timeline', {'path': str(folder)})['own'] == 3


def test_a_model_says_which_of_its_copies_were_checked(tmp_path, monkeypatch, validate):
    root = tmp_path / 'data'
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(root))
    made = shutil.copytree(MODEL, root / 'climb' / 'model')
    prepared = shutil.copytree(MODEL, root / 'prepared' / 'bracket' / 'model')
    asked = {'path': str(made)}
    assert request('article_model.timeline', asked)['copies'] == []
    # The checks of the series' copy are not this one's, and this one tells of them.
    shutil.copy(LEDGER, article_model.ledger_path(prepared))
    said = request('article_model.timeline', asked)
    validate(said, 'articleModelTimeline')
    assert said['checks'] == []
    assert said['copies'] == [{
        'folder': str(prepared), 'checks': 4, 'when': '2026-12-25 04:26 UTC',
        'verdict_words': 'Compared Only', 'setup': 'other_unit', 'setup_words': 'Another unit'}]
    # What a copy brought along is no check of its own, and it does not tell of itself.
    shutil.copy(LEDGER, article_model.ledger_path(made))
    assert request('article_model.timeline', asked)['copies'] == []
    pathlib.Path(article_model.ledger_path(made)).write_text('no ledger', encoding='utf-8')
    assert request('article_model.timeline', {'path': str(prepared)})['copies'] == []


@pytest.mark.parametrize('params, project, code, message', [
    ({'object': 'Article Model'}, False, 'refused', 'no project is open'),
    ({'object': 'Nothing'}, True, 'not_found', "no object 'Nothing'"),
    ({'object': 'Plate'}, True, 'refused', 'Plate is not an article model'),
    ({'object': 'Article Model', 'path': MODEL}, True, 'bad_request', 'not both'),
    ({'object': 'Article Model', 'ledger': LEDGER}, True, 'bad_request', 'keeps its own'),
])
def test_what_a_client_asking_of_the_project_is_refused(params, project, code, message):
    from hertzforge.core.report import Report

    held = _project() if project else None
    if held is not None:
        held.add('Plate', Report('Plate'))
    with pytest.raises(ProtocolError) as said:
        request('article_model.timeline', params, held)
    assert said.value.code == code and message in said.value.message


@pytest.mark.parametrize('method, params, code, message', [
    ('article_model.levels', {'path': MODEL, 'gauge': 4}, 'refused', 'no gauge on channel 4'),
    ('article_model.read', None, 'bad_request', 'must be an object'),
    ('article_model.read', {}, 'bad_request', 'needs "path"'),
    ('article_model.read', {'path': 3}, 'bad_request', '"path" is text'),
    ('article_model.read', {'path': MODEL, 'sheet': 1}, 'bad_request', "it has no 'sheet'"),
    ('article_model.read', {'path': '/nowhere'}, 'not_found', 'not an article model'),
    ('article_model.response', {'path': MODEL, 'level': 1, 'overall_db': 0}, 'bad_request',
     'not both'),
    ('article_model.response', {'path': MODEL, 'level': True}, 'bad_request', 'a whole number'),
    ('article_model.response', {'path': MODEL, 'level': 7}, 'refused', 'no level 7'),
    ('article_model.response', {'path': MODEL, 'gauges': [4]}, 'refused', 'no gauge on channel 4'),
    ('article_model.response', {'path': MODEL, 'drives': []}, 'bad_request', 'names no channel'),
    ('article_model.simulate', {'path': '/nowhere/a.json', 'out': '/nowhere/b',
                                'sample_rate_hz': 512, 'frame_length': 512, 'band_hz': [1, 2]},
     'not_found', 'a.json'),
    ('article_model.ledger', {'path': '/nowhere/checks.json'}, 'not_found', 'no file at'),
    ('article_model.ledger', {'path': LEDGER, 'model': 'sha256:' + '0' * 64}, 'refused',
     'is the ledger of'),
    ('article_model.verdict', {}, 'bad_request', 'needs "path"'),
    ('article_model.verdict', {'path': str(GOLDEN / 'article_model' / 'model.json')}, 'refused',
     'reads "hertzforge-model-ledger/1"'),
    ('article_model.simulate', {'path': MODEL, 'out': MODEL, 'sample_rate_hz': 512,
                                'frame_length': 512, 'band_hz': [1]}, 'bad_request', 'two ends'),
])
def test_what_a_client_is_refused(method, params, code, message):
    with pytest.raises(ProtocolError) as said:
        request(method, params)
    assert said.value.code == code and message in said.value.message


def climbed(change=lambda header: None):
    """The golden model a climb made, after `change` to its header."""
    model = article_model.read(GOLDEN / 'article_model_climb')
    header = copy.deepcopy(model.header)
    change(header)
    return dataclasses.replace(model, header=header)


def test_a_climb_with_an_abrupt_change_says_so_and_who_let_it_go_on(validate):
    def jumped(header):
        header['climb']['bursts'][0]['verdict']['step'] = 'abrupt'
        header['climb']['bursts'][0]['reasons'] = ['The resonance at 96 Hz is gone.']
        header['climb']['notes'] = ['Continued after a hold: looked at it (by A Person)']

    said = article_models.summary(climbed(jumped))['climb']
    assert said['abrupt'] == [{'asked_db': pytest.approx(-6 + 20 * np.log10(0.75)),
                               'from_ceiling_db': -6.0, 'level': 1,
                               'reasons': ['The resonance at 96 Hz is gone.']}]
    assert 'Do not rely on the model' in said['abrupt_words']
    assert said['notes'] == ['Continued after a hold: looked at it (by A Person)']
    smooth = article_models.summary(climbed())
    validate(smooth, 'articleModelSummary')
    assert smooth['climb']['abrupt'] == [] and smooth['climb']['abrupt_words'] is None
    assert smooth['climb']['ended'] == 'refused'


def test_what_the_end_of_the_run_broke_off_is_left_out_and_said(validate):
    said_so = 'Not finished, left out: the burst 6.0 dB under the ceiling. It was stopped by A after 3.2 s.'

    def stopped(header, notes=('Went on', said_so)):
        climb = header['climb']
        climb['ended'] = 'stopped'
        (held,) = (burst for burst in climb['bursts'] if burst['outcome'] == 'held')
        held['outcome'] = 'stopped'
        climb['notes'] = list(notes)
        header['surveys'].pop('closing_reading', None)
        climb.pop('closing_state', None)

    model = climbed(stopped)
    said = article_models.summary(model)
    validate(said, 'articleModelSummary')
    assert said['climb']['left_out'] == [said_so] and said['climb']['notes'] == ['Went on']
    cut = [row['what'] for row in reading.exposure(model)['rows'] if row.get('left_out')]
    assert cut == ['burst', 'closing']
    # a maker that noted nothing: the burst is named all the same
    (bare,) = article_models.summary(climbed(lambda h: stopped(h, ['Went on'])))['climb']['left_out']
    assert bare.startswith('Not finished, left out: the burst asked for ')
    assert not any('left_out' in row for row in reading.exposure(climbed())['rows'])


def test_a_climbs_exposure_counts_each_closing_survey_and_each_burst_that_was_cut():
    def again(header):
        header['climb']['exposure'].append({'part': 'closing_survey', 'time_s': 4.125,
                                            'ceiling_s': 0.0425})

    said = reading.exposure(climbed(again))
    assert [row['what'] for row in said['rows']] == [
        'level', 'level', 'opening', 'burst', 'closing', 'closing']
    assert said['total_s'] == pytest.approx(5 * 4.125 + 2.25)


def test_a_resonance_not_found_at_a_level_is_named_there():
    def gone(header):
        header['levels'][1]['resonances'] = []

    (track,) = reading.resonance_tracks(climbed(gone))['tracks']
    assert [point['level'] for point in track['points']] == [0] and track['missing'] == [1]
