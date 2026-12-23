"""`article_model.*` over the socket: the goldens, a model read, drawn, converted
and computed, and the refusals a client sees."""

from __future__ import annotations

import asyncio
import json
import shutil

import numpy as np
import pytest
from test_article_model_convert import RUN, save_identification

from hertzforge.io import article_model
from hertzforge.service import frames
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
           'response_error_article_model_refused': (None, None)}
LEDGER = str(GOLDEN / 'model_ledger.json')
MODEL = str(GOLDEN / 'article_model')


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
    path.write_text(json.dumps({**ledger, 'format_minor': 1, 'later': True,
                                'entries': [{**ledger['entries'][3], 'seq': 1}]}))
    whole, last = (request(f'article_model.{name}', {'path': str(path)})
                   for name in ('ledger', 'verdict'))
    validate(whole, 'articleModelLedger')
    validate(last, 'articleModelVerdict')
    assert whole['newer'] and whole['own'] is None and len(whole['entries']) == 1
    assert last['verdict'] is None and last['entry'] is None and last['checks'] == 1


def test_a_spoiled_model_is_refused(tmp_path):
    folder = shutil.copytree(MODEL, tmp_path / 'model')
    with open(folder / 'model.bin', 'r+b') as f:
        f.seek(100)
        f.write(b'\x01')
    (said,) = _ask(('article_model.read', {'path': str(folder)}))
    assert said['error']['code'] == 'refused' and 'model.bin' in said['error']['message']


@pytest.mark.parametrize('method, params, code, message', [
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
     'not_found', 'no file at /nowhere/a.json'),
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
