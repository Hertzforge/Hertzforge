"""The article model and its check ledger against their schemas and their guide.

`schema/golden/article_model/` is the worked example of `docs/article-model.md`,
written by `schema/make_golden_article_model.py` from a known frequency response.
This checks that the schemas accept it and refuse what the format refuses, that the
guide shows the same header, that both hashes follow the guide's rule, and that the
guide's formulas, applied to the stored matrices, give the known response back."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'schema' / 'golden'
SCHEMA = json.loads((ROOT / 'schema' / 'article-model.schema.json').read_text(encoding='utf-8'))
LEDGER_SCHEMA = json.loads((ROOT / 'schema' / 'model-ledger.schema.json')
                           .read_text(encoding='utf-8'))
MODEL = json.loads((GOLDEN / 'article_model' / 'model.json').read_text(encoding='utf-8'))
RAW = (GOLDEN / 'article_model' / 'model.bin').read_bytes()
LEDGER = json.loads((GOLDEN / 'model_ledger.json').read_text(encoding='utf-8'))
GUIDE = (ROOT / 'docs' / 'article-model.md').read_text(encoding='utf-8')
REGISTRY = Registry().with_resource('article-model.schema.json', Resource.from_contents(SCHEMA))


def _script():
    spec = importlib.util.spec_from_file_location(
        'make_golden_article_model', ROOT / 'schema' / 'make_golden_article_model.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MADE = _script()


def _errors(value: dict, schema: dict = SCHEMA) -> list[str]:
    # the ledger's schema names the model's by its file; without its own $id a
    # relative name is looked up as it is written
    schema = {k: v for k, v in schema.items() if k != '$id'}
    return [e.message for e in
            jsonschema.Draft202012Validator(schema, registry=REGISTRY).iter_errors(value)]


def _pointers(value):
    if isinstance(value, dict):
        if set(value) == {'dtype', 'shape', 'offset', 'length'}:
            yield value
        else:
            for item in value.values():
                yield from _pointers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _pointers(item)


def _read(at: dict) -> np.ndarray:
    values = np.frombuffer(RAW, '<' + at['dtype'], math.prod(at['shape']), at['offset'])
    return values.reshape(at['shape'])


def _square(at: dict, n: int) -> np.ndarray:
    packed = _read(at)
    rows, columns = np.triu_indices(n)
    out = np.zeros((len(packed), n, n), dtype=complex)
    out[:, columns, rows] = np.conj(packed)
    out[:, rows, columns] = packed
    return out


def _level(index: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A level's response and drive matrices, and its cross spectrum with the
    delay taken out."""
    random = MODEL['levels'][index]['random']
    grid = MODEL['grid']
    f = grid['df_hz'] * np.arange(*grid['band'])
    shift = np.exp(2j * np.pi * f * random['delay']['applied_s'])[:, None, None]
    m = random['matrices']
    return _square(m['response'], 3), _square(m['drive'], 2), _read(m['cross']) * shift


def _h1(index: int) -> np.ndarray:
    _response, drive, cross = _level(index)
    return cross @ np.linalg.pinv(drive, hermitian=True)


def _formed(index: int) -> np.ndarray:
    """A level's response by the guide's formula, measured and carried."""
    m = MODEL['levels'][index]['random']['matrices']
    if 'directions' not in m:
        return _h1(index)
    _response, drive, cross = _level(index)
    vectors, source = _read(m['directions']), _read(m['direction_source'])
    out = np.zeros_like(cross)
    for line in range(len(out)):
        for j in range(vectors.shape[2]):
            v, s = vectors[line, :, j], source[line, j]
            if s == index:
                part = cross[line] @ v / (v.conj() @ drive[line] @ v).real
            elif s >= 0:
                part = _formed(int(s))[line] @ v
            else:
                continue
            out[line] += np.outer(part, v.conj())
    return out


def test_the_golden_files_are_valid():
    assert _errors(MODEL) == []
    assert _errors(LEDGER, LEDGER_SCHEMA) == []


def test_the_schemas_are_schemas():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    jsonschema.Draft202012Validator.check_schema(LEDGER_SCHEMA)


def test_the_golden_model_is_the_guides_example():
    # A schema that accepted an empty model would pass the test above.
    roles = [row['role'] for row in MODEL['identity']['setup']['channels']]
    assert (len(roles) - roles.count('drive'), roles.count('drive')) == (3, 2)
    assert len(MODEL['levels']) == 2
    example = GUIDE.split('## Worked Example')[1].split('```json\n')[1].split('\n```')[0]
    assert json.loads(example) == MODEL


def test_the_script_writes_the_golden_files():
    header, raw = MADE.model()
    # compared as values: the last bit of a product is the platform's
    apart = {'content_hash': '', 'binary': ''}
    assert {**header, **apart} == {**MODEL, **apart}
    assert len(raw) == len(RAW)
    for at in _pointers(MODEL):
        values = np.frombuffer(raw, '<' + at['dtype'], math.prod(at['shape']), at['offset'])
        np.testing.assert_allclose(values, _read(at).ravel(), rtol=1e-12, atol=1e-18)
    assert MADE.ledger(MODEL['content_hash']) == LEDGER


def test_the_hashes_follow_the_guides_rule():
    assert MODEL['binary']['sha256'] == 'sha256:' + hashlib.sha256(RAW).hexdigest()
    assert MODEL['content_hash'] == MADE.content_hash(MODEL)
    assert LEDGER['model'] == MODEL['content_hash']


def test_the_guides_hash_example():
    blocks = GUIDE.split('To test an implementation:')[1].split('```')
    value, form = json.loads(blocks[1]), blocks[3].strip()
    assert MADE.canonical(value).decode('utf-8') == form
    digest = blocks[4].split('SHA-256 is `')[1].split('`')[0]
    assert hashlib.sha256(form.encode('utf-8')).hexdigest() == digest


def test_the_hash_ignores_spelling_and_nothing_else():
    def shuffled(value):
        if isinstance(value, dict):
            return {k: shuffled(value[k]) for k in reversed(value)}
        if isinstance(value, list):
            return [shuffled(v) for v in value]
        return float(value) if type(value) is int else value

    assert MADE.content_hash(shuffled(MODEL)) == MODEL['content_hash']
    for change in (lambda m: m['provenance'].update(source='HARDWARE'),
                   lambda m: m['identity']['unit'].update(serial='002'),
                   lambda m: m['levels'].reverse(),
                   lambda m: m.update(a_later_member=1),
                   lambda m: m['binary'].update(sha256='sha256:' + '0' * 64)):
        other = copy.deepcopy(MODEL)
        change(other)
        assert MADE.content_hash(other) != MODEL['content_hash']


@pytest.mark.parametrize('value', [math.nan, math.inf, 2**53 + 1])
def test_a_number_with_no_canonical_form_is_refused(value):
    with pytest.raises(ValueError):
        MADE.canonical([value])


def test_the_arrays_fill_the_block_file():
    assert RAW[:8] == b'HFMDL01\0' and len(RAW) == MODEL['binary']['bytes']
    size = {'f8': 8, 'c16': 16, 'i4': 4, 'u1': 1}
    end = 8
    for offset, length in sorted({(p['offset'], p['length']) for p in _pointers(MODEL)}):
        assert offset == end
        end = offset + -(-length // 8) * 8
        assert RAW[offset + length:end] == bytes(end - offset - length)
    assert end == len(RAW)
    for p in _pointers(MODEL):
        assert p['length'] == size[p['dtype']] * math.prod(p['shape'])


def test_the_formed_response_is_the_known_one():
    first, second = MADE.truth(0), MADE.truth(1)
    np.testing.assert_allclose(_formed(0), first, rtol=1e-9)
    strong = np.outer(MADE.DIRECTIONS[:, 0], MADE.DIRECTIONS[:, 0].conj())
    known = second @ strong + first @ (np.eye(2) - strong)
    np.testing.assert_allclose(_formed(1), known, rtol=1e-9)
    # taken from its own matrices alone, level 1 is wrong in the direction it
    # hardly drove, so the test above can see a reader that ignores the record
    assert np.abs(_h1(1) - known).max() > 0.1


def test_the_directions_are_the_drives_own():
    m = MODEL['levels'][1]['random']['matrices']
    drive, vectors = _square(m['drive'], 2), _read(m['directions'])
    power = np.conj(np.swapaxes(vectors, 1, 2)) @ drive @ vectors
    np.testing.assert_allclose(power[:, 0, 1], 0, atol=1e-15)
    floor = MODEL['levels'][1]['random']['direction_floor']
    assert np.all(power[:, 1, 1].real < floor * power[:, 0, 0].real)


def test_h2_and_hv_as_the_guide_writes_them():
    """On a complex structure with no noise all three estimates are the structure."""
    known = MADE.truth(0)
    response, drive, cross = _level(0)
    response = response - np.diag(MADE.NOISE)
    h2 = response[:, :2, :2] @ np.linalg.inv(np.conj(np.swapaxes(cross[:, :2], 1, 2)))
    np.testing.assert_allclose(h2, known[:, :2], rtol=1e-8)
    for i in range(3):
        a = cross[:, i:i + 1]
        block = np.concatenate([
            np.concatenate([drive, np.conj(np.swapaxes(a, 1, 2))], axis=2),
            np.concatenate([a, response[:, i:i + 1, i:i + 1]], axis=2)], axis=1)
        u = np.linalg.eigh(block)[1][:, :, 0]
        np.testing.assert_allclose(-np.conj(u[:, :2] / u[:, 2:]), known[:, i], rtol=1e-6)


def test_the_header_states_what_the_matrices_hold():
    df = MODEL['grid']['df_hz']
    noise = np.array(MADE.NOISE)
    for index, level in enumerate(MODEL['levels']):
        response, drive, cross = _level(index)
        power = np.einsum('lii->li', response).real
        rms = np.sqrt(df * power.sum(axis=0))
        np.testing.assert_allclose(level['reached']['gauges'], rms, rtol=1e-5)
        overall = 20 * math.log10(rms[0] / MODEL['level_reference']['rms'][0])
        assert level['reached']['overall_db'] == pytest.approx(overall, abs=1e-4)
        volts = np.sqrt(df * np.einsum('lii->li', drive).real.sum(axis=0))
        np.testing.assert_allclose(level['drive_rms_v'], volts, rtol=1e-5)
        explained = np.einsum('lij,ljk,lik->li', cross, np.linalg.pinv(drive, hermitian=True),
                              cross.conj()).real
        if index == 0:
            np.testing.assert_allclose(explained / power, 1 - noise / power, rtol=1e-9)


def _converted() -> dict:
    """The one-level model a saved identification converts to, with a limit
    channel the source held no autospectrum for."""
    model = copy.deepcopy(MODEL)
    for name in ('limits', 'station_limits'):
        del model[name]
    del model['identity']['unit'], model['identity']['setup']['declared']
    del model['identity']['setup']['channels'][2]
    model['provenance'].update(made_by='converted', converted_from={
        'format': 'hertzforge-mimo-identification/1', 'sha256': 'sha256:' + '1' * 64,
        'setup_hash': 'f0a144cd54830fff'})
    model['storage'].update(form='partial', full_gauges=[1])
    del model['levels'][1], model['levels'][0]['limit_mask'], model['levels'][0]['resonances']
    level = model['levels'][0]
    level['time_basis'] = 'from_frames'
    level['reached']['gauges'] = [0.41091, None]
    del level['random']['noise_frames']
    model['surveys'] = {'reference_level': 0, 'gates': {
        'current_below': 0.05, 'changed_above': 0.10, 'basis': 'floor'}}
    model['validity']['highest'] = {'overall_db': level['reached']['overall_db'],
                                    'gauges': [0.41091, None]}
    return model


def test_a_converted_model_is_valid_with_what_it_lacks_left_out():
    assert _errors(_converted()) == []
    blank = _converted()
    blank['identity']['unit'] = {'serial': ''}
    assert _errors(blank)
    blank['identity']['unit'] = None
    assert _errors(blank)


def _sine_level(model: dict) -> dict:
    level = copy.deepcopy(model['levels'][0])
    del level['random'], level['limit_mask'], level['reached']['overall_db']
    level['reached']['statistic'] = 'sine_amplitude'
    level['signal']['kind'] = 'sine_detail'
    points = {'dtype': 'c16', 'offset': 8, 'length': 160}
    level['sine_windows'] = [{
        'mode': 1, 'f_low_hz': 80, 'f_high_hz': 112, 'drive': 4, 'sweep_rate_hz_per_s': 2,
        'frequency': {'dtype': 'f8', 'shape': [10], 'offset': 8, 'length': 80},
        'response': {**points, 'shape': [10, 3], 'length': 480},
        'drive_voltage': {**points, 'shape': [10]}}]
    return level


def _pulse_level(model: dict) -> dict:
    level = _sine_level(model)
    del level['sine_windows'], level['resonances']
    level['reached']['statistic'] = 'pulse_peak'
    level['signal']['kind'] = 'pulse'
    level['pulse'] = {
        'shape': 'Half sine', 'duration_s': 0.011, 'count': 3, 'polarity': 'alternating',
        'sample_rate_hz': 1024, 'record_length': 1024, 'df_hz': 1,
        'peaks': {'dtype': 'f8', 'shape': [3, 3], 'offset': 8, 'length': 72},
        'response_spectra': {'dtype': 'c16', 'shape': [3, 10, 3], 'offset': 8, 'length': 1440},
        'drive_spectra': {'dtype': 'c16', 'shape': [3, 10, 2], 'offset': 8, 'length': 960}}
    return level


def test_sine_and_pulse_levels_and_transformations_are_valid():
    model = copy.deepcopy(MODEL)
    model['levels'] += [_sine_level(MODEL), _pulse_level(MODEL)]
    model['identity']['setup']['transformations'] = {
        'response': {'rows': ['Z'], 'units': ['g'], 'columns': [1],
                     'values': {'dtype': 'c16', 'shape': [1, 1, 1], 'offset': 8, 'length': 16}},
        'drive': {'rows': [4, 5], 'columns': ['Z'],
                  'values': {'dtype': 'c16', 'shape': [1, 2, 1], 'offset': 8, 'length': 32}}}
    assert _errors(model) == []
    model['levels'][2]['random'] = model['levels'][0]['random']
    assert _errors(model), 'a sine level with a random measurement was accepted'


@pytest.mark.parametrize('change, field', [
    (lambda m: m.update(surprise=1), 'surprise'),
    (lambda m: m.update(format='hertzforge-article-model/2'), 'format'),
    (lambda m: m.update(format_minor=1), 'format_minor'),
    (lambda m: m.update(content_hash='15342742'), 'content_hash'),
    (lambda m: m['provenance'].pop('source'), 'source'),
    (lambda m: m['provenance'].update(source='simulated'), 'source'),
    (lambda m: m['provenance'].pop('run'), 'run'),
    (lambda m: m['provenance'].update(made_by='converted'), 'converted_from'),
    (lambda m: m['identity']['setup']['channels'][0].pop('direction'), 'direction'),
    (lambda m: m['identity']['setup']['channels'][0].pop('sensitivity'), 'sensitivity'),
    (lambda m: m['identity']['setup']['channels'][3].update(units='g'), 'drive units'),
    (lambda m: [m['identity']['setup']['channels'].pop() for _ in range(2)], 'drives'),
    (lambda m: m['storage'].update(diagonal_gauges=[3]), 'form'),
    (lambda m: m['levels'].clear(), 'levels'),
    (lambda m: m['levels'][0].pop('random'), 'random'),
    (lambda m: m['levels'][0]['reached'].pop('overall_db'), 'overall_db'),
    (lambda m: m['levels'][0]['random']['matrices'].pop('cross'), 'cross'),
    (lambda m: m['levels'][0]['random']['matrices']['cross'].update(dtype='c8'), 'dtype'),
    (lambda m: m['levels'][0]['random']['matrices']['cross'].update(dtype='f8'), 'dtype'),
    (lambda m: m['levels'][0]['random']['matrices']['cross'].update(offset=2892), 'offset'),
    (lambda m: m['levels'][1]['random']['matrices'].pop('direction_source'), 'direction_source'),
    (lambda m: m['levels'][1]['random'].pop('direction_floor'), 'direction_floor'),
    (lambda m: m['levels'][1]['signal'].pop('spectrum'), 'spectrum'),
    (lambda m: m['levels'][1]['random']['delay'].pop('strength'), 'strength'),
    (lambda m: m['surveys'].pop('repeat_reading'), 'repeat_reading'),
    (lambda m: m['surveys'].pop('gates'), 'gates'),
])
def test_what_the_format_refuses_the_schema_refuses(change, field):
    model = copy.deepcopy(MODEL)
    change(model)
    assert _errors(model), f'a model with a bad {field} was accepted'


@pytest.mark.parametrize('change, field', [
    (lambda d: d.update(surprise=1), 'surprise'),
    (lambda d: d.update(model='15342742'), 'model'),
    (lambda d: d['entries'][0].update(seq=0), 'seq'),
    (lambda d: d['entries'][0].update(kind='during_test'), 'kind'),
    (lambda d: d['entries'][0].update(verdict='pass'), 'verdict'),
    (lambda d: d['entries'][0].pop('reading'), 'reading'),
    (lambda d: d['entries'][0].pop('gates'), 'gates'),
    (lambda d: d['entries'][0]['reading'].pop('worst_third_octave'), 'worst_third_octave'),
    (lambda d: d['entries'][0].update(setup='other_unit'), 'setup'),
    (lambda d: d['entries'][0].update(action={'kind': 'accepted_by_person'}), 'person'),
    (lambda d: d['entries'][2]['sorting'][0].update(pattern='other'), 'pattern'),
])
def test_what_a_ledger_may_not_hold_its_schema_refuses(change, field):
    ledger = copy.deepcopy(LEDGER)
    change(ledger)
    assert _errors(ledger, LEDGER_SCHEMA), f'a ledger with a bad {field} was accepted'


def test_a_check_that_was_not_judged_needs_no_reading():
    ledger = copy.deepcopy(LEDGER)
    entry = ledger['entries'][2]
    del entry['reading']
    entry.update(verdict='not_judged_setup', sorting=[{'pattern': 'gauge_missing'}],
                 action={'kind': 'stopped_for_person'})
    assert _errors(ledger, LEDGER_SCHEMA) == []
