"""The article model and its check ledger against their schemas and their guide.

`schema/golden/article_model/` is the worked example of `docs/article-model.md`,
written by `schema/make_golden_article_model.py` from a known frequency response.
This checks that the schemas accept it and refuse what the format refuses, that the
guide shows the same header, that both hashes follow the guide's rule, that the
guide's formulas, applied to the stored matrices, give the known response back, and
that each listed bad model breaks a rule. `_problems` is those rules for the tests;
the readers have their own."""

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
NAMES = ('article_model', 'article_model_partial', 'article_model_climb')
TEXTS = {name: (GOLDEN / name / 'model.json').read_text(encoding='utf-8') for name in NAMES}
RAWS = {name: (GOLDEN / name / 'model.bin').read_bytes() for name in NAMES}
MODEL, PARTIAL, CLIMB = (json.loads(TEXTS[name]) for name in NAMES)
RAW = RAWS['article_model']
BAD = json.loads((GOLDEN / 'article_model_bad.json').read_text(encoding='utf-8'))
VECTORS = json.loads((GOLDEN / 'canonical_json.json').read_text(encoding='utf-8'))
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


def _read(at: dict, raw: bytes = RAW) -> np.ndarray:
    values = np.frombuffer(raw, '<' + at['dtype'], math.prod(at['shape']), at['offset'])
    return values.reshape(at['shape'])


def _square(packed: np.ndarray) -> np.ndarray:
    n = math.isqrt(2 * packed.shape[1])
    rows, columns = np.triu_indices(n)
    out = np.zeros((len(packed), n, n), dtype=complex)
    out[:, columns, rows] = np.conj(packed)
    out[:, rows, columns] = packed
    return out


def _level(index: int, model: dict = MODEL, raw: bytes = RAW):
    """A level's response and drive matrices, and its cross spectrum with the
    delay taken out."""
    random = model['levels'][index]['random']
    grid = model['grid']
    f = grid['df_hz'] * np.arange(*grid['band'])
    shift = np.exp(2j * np.pi * f * random['delay']['applied_s'])[:, None, None]
    m = random['matrices']
    return (_square(_read(m['response'], raw)), _square(_read(m['drive'], raw)),
            _read(m['cross'], raw) * shift)


def _h1(index: int) -> np.ndarray:
    _response, drive, cross = _level(index)
    return cross @ np.linalg.pinv(drive, hermitian=True)


def _formed(index: int, model: dict = MODEL, raw: bytes = RAW):
    """A level's response by the guide's formula, over the directions it knows,
    and the lines it is complete on."""
    m = model['levels'][index]['random']['matrices']
    _response, drive, cross = _level(index, model, raw)
    if 'directions' not in m:
        return cross @ np.linalg.inv(drive), np.ones(len(cross), dtype=bool)
    vectors, source = _read(m['directions'], raw), _read(m['direction_source'], raw)
    earlier = {int(s): _formed(int(s), model, raw)[0]
               for s in np.unique(source) if 0 <= s < index}
    out = np.zeros_like(cross)
    for line in range(len(out)):
        for j in range(vectors.shape[2]):
            v, s = vectors[line, :, j], int(source[line, j])
            if s == index:
                part = cross[line] @ v / (v.conj() @ drive[line] @ v).real
            elif s >= 0:
                part = earlier[s][line] @ v
            else:
                continue
            out[line] += np.outer(part, v.conj())
    return out, (source >= 0).all(axis=1)


def _whole_numbers(value, schema) -> list[str]:
    """Members the schema calls integer that were written as decimals."""
    if '$ref' in schema:
        schema = {**SCHEMA['$defs'][schema['$ref'].split('/')[-1]], **schema}
    if isinstance(value, dict):
        return [e for k, v in value.items()
                for e in _whole_numbers(v, schema.get('properties', {}).get(k) or {})]
    if isinstance(value, list):
        return [e for v in value for e in _whole_numbers(v, schema.get('items') or {})]
    whole = schema.get('type') == 'integer' and isinstance(value, float)
    return ['an integer written as a decimal'] if whole else []


def _once(pairs: list) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise ValueError('a name twice in one object')
    return dict(pairs)


def _problems(written: str, raw: bytes) -> list[str]:
    """What the guide's section Reading a Model refuses this model for."""
    try:
        m = json.loads(written, object_pairs_hook=_once)
    except ValueError as problem:
        return [str(problem)]
    if found := _errors(m) + _whole_numbers(m, SCHEMA['$defs']['model']):
        return found
    out = []

    def need(holds, problem: str) -> None:
        if not holds:
            out.append(problem)

    grid, storage, levels = m['grid'], m['storage'], m['levels']
    lo, hi = grid['band']
    first, last = m['validity']['band']
    need(m['content_hash'] == MADE.content_hash(m), 'content hash')
    need(m['binary']['sha256'] == 'sha256:' + hashlib.sha256(raw).hexdigest(), 'block hash')
    need(m['binary']['bytes'] == len(raw) and raw[:8] == MADE.MAGIC, 'block file')
    need(math.isclose(grid['df_hz'], grid['sample_rate_hz'] / grid['frame_length'], rel_tol=1e-9),
         'df_hz')
    need(grid['lines'] == grid['frame_length'] // 2 + 1, 'lines')
    need(0 <= lo <= first < last <= hi <= grid['lines'], 'bands')
    known = {x['channel'] for x in m['identity']['setup']['channels'] if x['role'] != 'drive'}
    for name in ('repeat_reading', 'closing_reading'):
        read = m['surveys'].get(name, {})
        named = {read['worst_gauge']['channel']} if 'worst_gauge' in read else set()
        need(named | set(read.get('gauges_not_judged', ())) <= known, f'the gauges of {name}')
    rows = m['identity']['setup']['channels']
    gauges = [r for r in rows if r['role'] != 'drive']
    of = {role: [r['channel'] for r in rows if r['role'] == role] for role in ('control', 'drive')}
    order = [r['channel'] for r in gauges]
    places = [(r['role'] == 'drive', r['node'], r['direction'], r.get('quantity'))
              for r in rows if 'node' in r]
    need(len({r['channel'] for r in rows}) == len(rows), 'channels')
    need(len(set(places)) == len(places), 'places')
    full, diagonal = storage['full_gauges'], storage['diagonal_gauges']
    need(full == [c for c in order if c in full] and diagonal == [c for c in order if c in diagonal]
         and not set(full) & set(diagonal) and set(of['control']) <= set(full), 'stored gauges')
    need((storage['form'] == 'full') == (full == order), 'form')
    limits = m.get('limits', {'response': [], 'drive': []})
    need({at['channel'] for at in limits['response']} <= set(order)
         and {at['channel'] for at in limits['drive']} <= set(of['drive']), 'limits')
    changes = m['identity']['setup'].get('transformations', {})
    g, d, n, b = len(gauges), len(of['drive']), len(full), hi - lo
    q = len(changes['response']['rows']) if 'response' in changes else len(of['control'])
    need(len(m['level_reference']['rms']) == q, 'reference')
    random = [i for i, level in enumerate(levels) if 'random' in level]
    surveys = m['surveys']
    need({storage['timing_level'], surveys['reference_level']} <= set(random), 'random levels')
    need(surveys['gates']['current_below'] <= surveys['gates']['changed_above'], 'gates')
    if 'opening' in surveys:
        need(surveys['opening'][0]['level'] == surveys['reference_level'], 'opening')
    for level in levels:
        need(len(level['reached']['gauges']) == g and len(level['drive_rms_v']) == d, 'lengths')
        modes = [at['mode'] for at in level.get('resonances', [])]
        need(len(set(modes)) == len(modes), 'modes')
    if out:
        return out

    shapes = [(at['spectrum'], (b,)) for at in limits['response'] if 'spectrum' in at]
    for side in ('response', 'drive'):
        if side in changes:
            t = changes[side]
            shapes.append((t['values'], (t['values']['shape'][0], len(t['rows']),
                                         len(t['columns']))))
            need(t['values']['shape'][0] in (1, b), 'transformation')
    for level in levels:
        if 'limit_mask' in level:
            shapes.append((level['limit_mask'],
                           (b, len(limits['response']) + len(limits['drive']))))
        if 'spectrum' in level['signal']:
            shapes.append((level['signal']['spectrum'], (b, q)))
        for window in level.get('sine_windows', []):
            points = window['frequency']['shape'][0]
            shapes += [(window['frequency'], (points,)), (window['response'], (points, g)),
                       (window['drive_voltage'], (points,))]
        if 'pulse' in level:
            pulse = level['pulse']
            points = pulse['response_spectra']['shape'][1]
            need(points <= pulse['record_length'] // 2 + 1, 'pulse lines')
            shapes += [(pulse['peaks'], (pulse['count'], g)),
                       (pulse['response_spectra'], (pulse['count'], points, g)),
                       (pulse['drive_spectra'], (pulse['count'], points, d))]
        if 'random' in level:
            triangle, few = (b, n * (n + 1) // 2), (b, len(diagonal))
            wanted = {'response': triangle, 'response_diagonal': few, 'noise': triangle,
                      'noise_diagonal': few, 'drive': (b, d * (d + 1) // 2), 'cross': (b, g, d),
                      'directions': (b, d, d), 'direction_source': (b, d)}
            shapes += [(at, wanted[name]) for name, at in level['random']['matrices'].items()]
    climb = m.get('climb', {'bursts': [], 'exposure': []})
    need('climb' not in m or m['format_minor'] >= 1, 'a climb at minor version 0')
    for burst in climb['bursts']:
        if 'shaped' in burst:
            shapes.append((burst['shaped'], (b, 4)))
        need(burst.get('level', random[0]) in random, 'the level of a burst')
        need(burst.get('worst', {}).get('channel', order[0]) in order, 'the gauge of a burst')
        over = burst.get('over_limit', {'exponents': [], 'equivalent_s': []})
        need(len(over['exponents']) == len(over['equivalent_s']), 'over_limit: unequal lists')
        need(len(burst.get('verdict', {}).get('error_db', of['control'])) == len(of['control']),
             'the verdict of a burst')
    need(all(row.get('burst', -1) < len(climb['bursts']) for row in climb['exposure']),
         'the exposure of a burst')
    if 'typed_ceiling' in climb:
        shares = [entry['share'] for entry in climb['typed_ceiling']['typed']]
        need(shares and climb['ceiling_share'] <= 1.001 * shares[0], 'the ceiling of the plan')
        need(shares and climb['typed_ceiling'].get('highest_share', 0) <= 1.002 * max(shares),
             'the highest level played')
    if 'closing_state' in climb:
        read, gates = m['surveys'].get('closing_reading'), m['surveys']['gates']
        need(read is not None, 'a closing state with no closing survey')
        if read is not None:
            worst = max(at['value'] for at in (read['worst_third_octave'],
                                               read.get('worst_gauge', {'value': 0})))
            same = (worst < gates['current_below'] and worst <= gates['changed_above']
                    and not (read['resonances_appeared'] or read['resonances_gone']
                             or read.get('gauges_not_judged')))
            need({'unchanged': same, 'not_judged': True}.get(climb['closing_state'], not same),
                 'the closing state')
    need(len(shapes) == len(list(_pointers(m))), 'every array has a shape')
    size = {'f8': 8, 'c16': 16, 'i4': 4, 'u1': 1}
    end = filled = 8
    for at, shape in shapes:
        need(tuple(at['shape']) == shape and at['length'] == size[at['dtype']] * math.prod(shape)
             and at['offset'] + at['length'] <= len(raw), 'an array')
    for offset, length in sorted({(at['offset'], at['length']) for at, _ in shapes}):
        need(offset >= end, 'overlap')
        stop = offset + length
        end = -(-stop // 8) * 8
        need(raw[stop:end] == bytes(end - stop), 'padding')
        filled += end - offset
    need(filled == len(raw), 'gaps')
    if out:
        return out

    spectra = [at['spectrum'] for at in limits['response'] if 'spectrum' in at]
    need(all(np.isfinite(_read(at, raw)).all() for at, _ in shapes if at not in spectra), 'finite')
    for burst in climb['bursts']:
        need('shaped' not in burst or (_read(burst['shaped'], raw) <= 1).all(), 'shaped lines')
    knows = {}
    for i in random:
        r = levels[i]['random']
        arrays = {name: _read(at, raw) for name, at in r['matrices'].items()}
        for name in {'response', 'noise', 'drive'} & set(arrays):
            own = np.einsum('lii->li', _square(arrays[name]))
            need((own.imag == 0).all() and (own.real >= 0).all(), f'{name} diagonal')
        for name in {'response_diagonal', 'noise_diagonal'} & set(arrays):
            need((arrays[name] >= 0).all(), name)
        if 'limit_mask' in levels[i]:
            need((_read(levels[i]['limit_mask'], raw) <= 1).all(), 'mask')
        if 'directions' in arrays:
            v, source = arrays['directions'], arrays['direction_source']
        else:
            values, v = np.linalg.eigh(_square(arrays['drive']))
            source = np.where(values > d * 2.0**-52 * values[:, -1:].clip(0), i, -1)
        turned = np.conj(np.swapaxes(v, 1, 2))
        need(np.abs(turned @ v - np.eye(d)).max() <= 1e-6, 'directions')
        power = np.einsum('lji,ljk,lki->li', v.conj(), _square(arrays['drive']), v).real
        need((power[source == i] > 0).all(), 'power')
        need(set(np.unique(source)) <= {-1, i, *(k for k in random if k < i)}, 'sources')
        for k, known in knows.items():
            miss = np.linalg.norm(known @ v - v, axis=1)
            need((miss[source == k] <= 1e-6).all(), 'a direction known only in part')
        knows[i] = (v * (source >= 0)[:, None, :]) @ turned
    need(levels[storage['timing_level']]['random']['delay']['applied_s'] == 0, 'timing')
    reached = [levels[i]['reached'] for i in random]
    best = [max((x for x in at if x is not None), default=None)
            for at in zip(*(r['gauges'] for r in reached), strict=True)]
    need(m['validity']['highest'] == {'overall_db': max(r['overall_db'] for r in reached),
                                      'gauges': best}, 'highest')
    return out


def test_the_golden_files_are_valid():
    for name in NAMES:
        assert _problems(TEXTS[name], RAWS[name]) == []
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
    # compared as values: the last bit of a product is the platform's
    apart = {'content_hash': '', 'binary': ''}
    for stored, (header, raw), kept in ((MODEL, MADE.model(), RAW),
                                        (PARTIAL, MADE.partial_model(), RAWS[NAMES[1]])):
        assert {**header, **apart} == {**stored, **apart}
        assert len(raw) == len(kept)
        for at in _pointers(stored):
            np.testing.assert_allclose(_read(at, raw), _read(at, kept), rtol=1e-12, atol=1e-18)
    assert MADE.ledger(MODEL) == LEDGER
    assert MADE.canonical_vectors() == VECTORS
    assert MADE.bad_models(MODEL, PARTIAL) == BAD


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


@pytest.mark.parametrize('vector', VECTORS['vectors'], ids=lambda v: v['sha256'][:8])
def test_the_canonical_vectors(vector):
    form = vector['canonical'].encode('utf-8')
    assert MADE.canonical(json.loads(vector['json'])) == form
    assert hashlib.sha256(form).hexdigest() == vector['sha256']


@pytest.mark.parametrize('case', VECTORS['refused'], ids=lambda v: v['why'])
def test_a_text_with_no_canonical_form_is_refused(case):
    with pytest.raises(ValueError):
        MADE.canonical(json.loads(case['json'], object_pairs_hook=_once))


def _edited(case: dict) -> tuple[str, bytes]:
    """A bad model, made as the file of them says."""
    written, raw = TEXTS[case['base']], bytearray(RAWS[case['base']])
    if 'text' in case:
        assert written.count(case['text'][0]) >= 1
        return written.replace(*case['text'], 1), bytes(raw)
    for offset, digits in case.get('bytes', []):
        raw[offset:offset + len(digits) // 2] = bytes.fromhex(digits)
    model = json.loads(written)
    edits = case.get('set', {})
    for path in [*edits, *case.get('remove', [])]:
        at = model
        *way, name = path[1:].split('/')
        for step in way:
            at = at[int(step) if isinstance(at, list) else step]
        name = int(name) if isinstance(at, list) else name
        if path in edits:
            at[name] = copy.deepcopy(edits[path])
        else:
            del at[name]
    if '/binary/sha256' not in edits:
        model['binary']['sha256'] = 'sha256:' + hashlib.sha256(raw).hexdigest()
    if '/content_hash' not in edits:
        model['content_hash'] = MADE.content_hash(model)
    return json.dumps(model), bytes(raw)


@pytest.mark.parametrize('case', BAD['cases'], ids=lambda c: c['why'])
def test_each_bad_model_breaks_a_rule(case):
    assert _problems(*_edited(case)), case['why']


@pytest.mark.parametrize('case', BAD['writer_cases'], ids=lambda c: c['why'])
def test_a_writers_bad_model_reads_and_misstates_its_matrices(case):
    written, raw = _edited(case)
    assert _problems(written, raw) == []
    with pytest.raises(AssertionError):
        _states_its_matrices(json.loads(written), raw)


@pytest.mark.parametrize('name', NAMES)
def test_an_edit_that_breaks_nothing_is_no_problem(name):
    # so that the test above fails for its rule and not for how the edit is made
    assert _problems(*_edited({'base': name, 'set': {'/provenance/software/version': '1'}})) == []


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


@pytest.mark.parametrize('name', NAMES)
def test_the_arrays_fill_the_block_file(name):
    model, raw = json.loads(TEXTS[name]), RAWS[name]
    end = 8
    for offset, length in sorted({(p['offset'], p['length']) for p in _pointers(model)}):
        assert offset == end
        end = offset + -(-length // 8) * 8
        assert raw[offset + length:end] == bytes(end - offset - length)
    assert end == len(raw)


def test_the_formed_response_is_the_known_one():
    first, second = MADE.truth(0), MADE.truth(1)
    np.testing.assert_allclose(_formed(0)[0], first, rtol=1e-9)
    strong = np.outer(MADE.DIRECTIONS[:, 0], MADE.DIRECTIONS[:, 0].conj())
    known = second @ strong + first @ (np.eye(2) - strong)
    formed, complete = _formed(1)
    np.testing.assert_allclose(formed, known, rtol=1e-9)
    assert complete.all()
    # taken from its own matrices alone, level 1 is wrong in the direction it
    # hardly drove, so the test above can see a reader that ignores the record
    assert np.abs(_h1(1) - known).max() > 0.1


def test_a_direction_no_level_measured_is_not_filled_in():
    truth = [MADE.truth3(k) for k in range(3)]
    u, w, n = (np.outer(v, v) for v in MADE.PLAYED.T)
    known = [truth[0], truth[1] @ u + truth[0] @ (w + n)]
    known.append(truth[2] @ w + known[1] @ (u + n))
    for k in range(3):
        formed, complete = _formed(k, PARTIAL, RAWS[NAMES[1]])
        assert complete.tolist() == [line < MADE.KNOWN for line in range(len(formed))]
        np.testing.assert_allclose(formed[complete], known[k][complete], rtol=1e-6, atol=1e-9)
        # where it is not complete the sum is wrong, and by a lot
        assert np.abs(formed - known[k])[~complete].max() > 0.05
    # level 2 knows both virtual drives everywhere, from itself and level 1
    virtual = MADE.FROM_VIRTUAL
    np.testing.assert_allclose(formed @ virtual, (truth[2] @ w + truth[1] @ u) @ virtual,
                               rtol=1e-6, atol=1e-9)


@pytest.mark.parametrize('name, index', [(NAMES[0], 0), (NAMES[0], 1), (NAMES[1], 0),
                                         (NAMES[1], 1), (NAMES[1], 2)])
def test_a_level_is_one_a_structure_could_give(name, index):
    """The joint matrix of drives and responses has no negative eigenvalue, so no
    coherence is above 1 before it is limited."""
    model = json.loads(TEXTS[name])
    response, drive, cross = _level(index, model, RAWS[name])
    cross = cross[:, :response.shape[1]]
    turned = np.conj(np.swapaxes(cross, 1, 2))
    joint = np.block([[drive, turned], [cross, response]])
    values = np.linalg.eigvalsh(joint)
    assert (values[:, 0] >= -1e-12 * values[:, -1]).all()
    explained = np.einsum('lij,ljk,lki->li', cross, np.linalg.pinv(drive, hermitian=True),
                          turned).real
    assert (explained <= np.einsum('lii->li', response).real * (1 + 1e-9)).all()


def test_sine_and_pulse_spectra_give_the_known_response():
    raw = RAWS[NAMES[1]]
    sine, pulse = PARTIAL['levels'][3:]
    window = sine['sine_windows'][0]
    f = _read(window['frequency'], raw)
    turn = np.exp(2j * np.pi * f * sine['delay']['applied_s'])[:, None]
    column = _read(window['response'], raw) * turn / _read(window['drive_voltage'], raw)[:, None]
    np.testing.assert_allclose(column, MADE.truth3(3, f)[:, :, 0], rtol=1e-9)
    f = pulse['pulse']['df_hz'] * np.arange(pulse['pulse']['response_spectra']['shape'][1])
    turn = np.exp(2j * np.pi * f * pulse['delay']['applied_s'])[None, :, None]
    drive = _read(pulse['pulse']['drive_spectra'], raw)
    np.testing.assert_allclose(_read(pulse['pulse']['response_spectra'], raw) * turn,
                               np.einsum('lij,plj->pli', MADE.truth3(4, f), drive), atol=1e-12)


def test_a_coarser_grid_averages_the_stored_matrices():
    """The guide's rule, two lines to one, on the example's two levels."""
    weights = np.array([0.5, 1, 0.5])[:, None, None]
    for index in (0, 1):
        _response, drive, cross = _level(index)
        formed = _formed(index)[0]
        weight = drive
        if index:
            v = MADE.DIRECTIONS
            p = np.einsum('ji,ljk,ki->li', v.conj(), drive, v).real
            p = np.maximum(p, MODEL['levels'][1]['random']['direction_floor'] * p[:, :1])
            weight = np.einsum('ij,lj,kj->lik', v, p, v.conj())
        else:
            np.testing.assert_allclose(formed @ weight, cross, atol=1e-15)
        new = np.stack([(weights * (formed @ weight)[k - 1:k + 2]).sum(0)
                        @ np.linalg.inv((weights * weight[k - 1:k + 2]).sum(0))
                        for k in range(1, len(formed) - 1, 2)])
        # the drive is flat here, so the average of the lines is the answer
        plain = np.stack([(weights * formed[k - 1:k + 2]).sum(0) / 2
                          for k in range(1, len(formed) - 1, 2)])
        np.testing.assert_allclose(new, plain, rtol=1e-6, atol=1e-9)


def test_the_directions_are_the_drives_own():
    m = MODEL['levels'][1]['random']['matrices']
    drive, vectors = _square(_read(m['drive'])), _read(m['directions'])
    power = np.conj(np.swapaxes(vectors, 1, 2)) @ drive @ vectors
    np.testing.assert_allclose(power[:, 0, 1], 0, atol=1e-15)
    floor = MODEL['levels'][1]['random']['direction_floor']
    assert np.all(power[:, 1, 1].real < floor * power[:, 0, 0].real)


def _states_its_matrices(model: dict, raw: bytes) -> None:
    """The example's figures against its matrices, to what a writer is held to."""
    df = model['grid']['df_hz']
    for index, level in enumerate(model['levels']):
        response, drive, _cross = _level(index, model, raw)
        rms = np.sqrt(df * np.einsum('lii->i', response).real)
        np.testing.assert_allclose(level['reached']['gauges'], rms, rtol=1e-5)
        overall = 20 * math.log10(rms[0] / model['level_reference']['rms'][0])
        assert level['reached']['overall_db'] == pytest.approx(overall, abs=1e-4)
        volts = np.sqrt(df * np.einsum('lii->i', drive).real)
        np.testing.assert_allclose(level['drive_rms_v'], volts, rtol=1e-5)


def test_the_header_states_what_the_matrices_hold():
    _states_its_matrices(MODEL, RAW)
    response, drive, cross = _level(0)
    power = np.einsum('lii->li', response).real
    explained = np.einsum('lij,ljk,lik->li', cross, np.linalg.pinv(drive, hermitian=True),
                          cross.conj()).real
    np.testing.assert_allclose(explained / power, 1 - np.array(MADE.NOISE) / power, rtol=1e-9)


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
    level['delay'] = {'aligned_s': 0, 'applied_s': 0}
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
    (lambda m: m.update(format_minor=2), 'format_minor'),
    (lambda m: m.update(content_hash='15342742'), 'content_hash'),
    (lambda m: m['provenance'].pop('source'), 'source'),
    (lambda m: m['provenance'].update(source='simulated'), 'source'),
    (lambda m: m['provenance'].pop('run'), 'run'),
    (lambda m: m['provenance'].update(made_by='converted'), 'converted_from'),
    (lambda m: m['provenance'].update(made_by='computed'), 'converted_from'),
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
    (lambda m: m['surveys']['gates'].update(basis='floor'), 'basis'),
    (lambda m: m['surveys']['opening'][0].pop('level'), 'opening'),
    (lambda m: m['surveys']['repeat_reading'].pop('method'), 'method'),
    (lambda m: m['surveys']['repeat_reading'].pop('resonances_gone'), 'resonances_gone'),
    (lambda m: m['levels'][0]['signal'].update(shaped_to='A spectrum'), 'shaped_to'),
    (lambda m: m['levels'][0].update(delay={'aligned_s': 0, 'applied_s': 0}), 'delay'),
    (lambda m: m['identity']['setup']['channels'][0].pop('quantity'), 'quantity'),
    (lambda m: m['provenance'].update(
        made_by='computed', source='HARDWARE',
        converted_from={'format': 'x', 'sha256': 'sha256:' + '1' * 64}), 'computed source'),
    (lambda m: m['levels'][1]['resonances'][0].update(mode=2**32), 'mode'),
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
    (lambda d: d['entries'][0].pop('checked'), 'checked'),
    (lambda d: d['entries'][0]['checked'].pop('setup_sha256'), 'setup_sha256'),
    (lambda d: d['entries'][3].update(setup='same'), 'compared_only'),
    (lambda d: d['entries'][0].update(action={'kind': 'accepted_by_person'}), 'person'),
    (lambda d: d['entries'][2]['sorting'][0].update(pattern='other'), 'pattern'),
    (lambda d: d['entries'][2]['extent'].pop('last_center_hz'), 'extent'),
    (lambda d: d['entries'][2]['extent'].update(kind='everywhere'), 'extent kind'),
    (lambda d: d['entries'][2].update(worst_band_noise=-1), 'worst_band_noise'),
])
def test_what_a_ledger_may_not_hold_its_schema_refuses(change, field):
    ledger = copy.deepcopy(LEDGER)
    change(ledger)
    assert _errors(ledger, LEDGER_SCHEMA), f'a ledger with a bad {field} was accepted'


@pytest.mark.parametrize('pattern', ['gauge_missing', 'over_prediction', 'limit_reached'])
def test_a_check_that_was_not_judged_needs_no_reading(pattern):
    ledger = copy.deepcopy(LEDGER)
    entry = ledger['entries'][2]
    del entry['reading']
    entry.update(setup='partial', verdict='not_judged_setup', sorting=[{'pattern': pattern}],
                 action={'kind': 'stopped_for_person'})
    assert _errors(ledger, LEDGER_SCHEMA) == []


def test_a_check_on_another_unit_is_not_the_models_verdict():
    own = [e for e in LEDGER['entries'] if e['setup'] == 'same']
    assert LEDGER['entries'][-1]['setup'] == 'other_unit'
    assert own[-1]['verdict'] == 'drifted'
    named = {k: MODEL['identity']['setup'][k] for k in ('channels', 'station')}
    digest = 'sha256:' + hashlib.sha256(MADE.canonical(named)).hexdigest()
    assert all(e['checked'] == {'unit_serial': '001', 'setup_sha256': digest} for e in own)
