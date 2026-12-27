"""The article model's reader and writer and its check ledger, on the golden
model, on models written here, and on copies of them spoiled one thing at a
time."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from referencing import Registry, Resource
from test_article_model_schema import BAD, VECTORS, _edited

from hertzforge.io import article_model as am

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'schema' / 'golden' / 'article_model'
PARTIAL = GOLDEN.with_name('article_model_partial')
LEDGER = ROOT / 'schema' / 'golden' / 'model_ledger.json'


def _script():
    spec = importlib.util.spec_from_file_location(
        'make_golden_article_model', ROOT / 'schema' / 'make_golden_article_model.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MADE = _script()


def _records(rng, lines, n, frames=40):
    return rng.normal(size=(lines, n, frames)) + 1j * rng.normal(size=(lines, n, frames))


def _header(*, gauges=2, drives=2, diagonal=0, lines=6, seed=1, coherent=False):
    """A one-level model's header with its arrays in place, measured from
    random records on a random structure; the structure is given back too."""
    rng = np.random.default_rng(seed)
    n_g = gauges + diagonal
    h = rng.normal(size=(lines, n_g, drives)) + 1j * rng.normal(size=(lines, n_g, drives))
    d = _records(rng, lines, drives)
    r = h @ d
    if not coherent:
        r = r + 0.3 * _records(rng, lines, n_g)
    x = np.concatenate([r, d], axis=1)
    g = x @ np.conj(np.swapaxes(x, 1, 2)) / x.shape[2]
    rows = [{'channel': 10 + i, 'label': f'Gauge {i}', 'role': 'control' if i == 0 else 'monitor',
             'units': 'g', 'sensitivity': {'mv_per_unit': 10, 'source': 'entered'}}
            for i in range(n_g)]
    rows += [{'channel': 50 + i, 'label': f'Drive {i}', 'role': 'drive', 'units': 'V'}
             for i in range(drives)]
    rms = np.sqrt(np.einsum('lii->i', g[:, :n_g, :n_g]).real).tolist()
    matrices = {'response': am.packed(g[:, :gauges, :gauges]), 'drive': am.packed(g[:, n_g:, n_g:]),
                'cross': g[:, :n_g, n_g:]}
    if diagonal:
        matrices['response_diagonal'] = np.einsum('lii->li', g).real[:, gauges:n_g]
    channels = [row['channel'] for row in rows]
    overall = 20 * np.log10(rms[0])
    header = {
        'identity': {'design': {'name': 'Example'},
                     'setup': {'channels': rows, 'station': {'kind': 'sim', 'devices': []}}},
        'provenance': {'source': 'SIM', 'made_by': 'converted', 'measured': {'unix': 1.5},
                       'software': {'version': '0'},
                       'converted_from': {'format': 'a test', 'sha256': 'sha256:' + '0' * 64}},
        'grid': {'df_hz': 1.0, 'lines': 65, 'band': [4, 4 + lines], 'sample_rate_hz': 128.0,
                 'frame_length': 128},
        'storage': {'form': 'partial' if diagonal else 'full', 'full_gauges': channels[:gauges],
                    'diagonal_gauges': channels[gauges:n_g], 'timing_level': 0},
        'level_reference': {'description': 'One', 'rms': [1.0]},
        'levels': [{'reached': {'statistic': 'band_rms', 'gauges': rms, 'overall_db': overall},
                    'signal': {'kind': 'random_survey'}, 'drive_rms_v': [1.0] * drives,
                    'time_at_level_s': 1.0, 'time_basis': 'measured',
                    'random': {'frames': 40, 'overlap': 0, 'window': 'boxcar',
                               'delay': {'aligned_s': 0, 'applied_s': 0},
                               'matrices': matrices}}],
        'surveys': {'reference_level': 0,
                    'gates': {'current_below': 0.05, 'changed_above': 0.1, 'basis': 'floor'}},
        'validity': {'band': [4, 4 + lines], 'highest': {'overall_db': overall, 'gauges': rms}}}
    return _stated(header), h, g


def _stated(header, controlled=lambda autos: autos[:, :1]):
    """The header with every random level's figures worked out from its arrays,
    and the highest from those: `controlled` gives the controlled quantities'
    autospectra of the gauges'."""
    def diagonal(upper):
        n = int((np.sqrt(8 * upper.shape[1] + 1) - 1) / 2)
        return upper[:, np.equal(*np.triu_indices(n))].real

    def rms(autos):
        return np.sqrt(header['grid']['df_hz'] * autos.sum(axis=0)).tolist()

    for level in header['levels']:
        matrices = level['random']['matrices']
        full = diagonal(matrices['response'])
        autos = np.hstack([full, matrices.get('response_diagonal', full[:, :0])])
        gauges = rms(autos)
        gauges += [None] * (matrices['cross'].shape[1] - len(gauges))
        mean = np.mean(np.square(rms(controlled(autos))))
        level['reached'].update(gauges=gauges, overall_db=float(10 * np.log10(mean)))
        level['drive_rms_v'] = rms(diagonal(matrices['drive']))
    header['validity']['highest'] = am.highest_reached(
        [level['reached'] for level in header['levels']])
    return header


def _taken_apart(model):
    """A model's header as `write` takes one, its arrays in place."""
    def put(value):
        if isinstance(value, dict) and 'dtype' in value:
            return np.array(model.array(value))
        if isinstance(value, dict):
            return {key: put(item) for key, item in value.items()}
        return [put(item) for item in value] if isinstance(value, list) else value
    own = ('format', 'format_minor', 'content_hash', 'binary', 'convention')
    return put({key: value for key, value in model.header.items() if key not in own})


@pytest.fixture
def folder(tmp_path):
    """A copy of the golden model to spoil."""
    return Path(shutil.copytree(GOLDEN, tmp_path / 'model'))


def _rehash(folder, change=None, *, binary=None):
    """Change a model's header (and block file) and hash it again, so what is
    refused is the change and not the hash."""
    header = json.loads((folder / 'model.json').read_text(encoding='utf-8'))
    if binary is not None:
        (folder / 'model.bin').write_bytes(binary)
        header['binary'].update(bytes=len(binary), sha256=am._sha256(binary))
    if change is not None:
        change(header)
    header['content_hash'] = am.content_hash(header)
    (folder / 'model.json').write_text(json.dumps(header), encoding='utf-8')


# --- the golden model ---


def test_the_golden_model_reads_and_its_response_is_the_known_one():
    model = am.read(GOLDEN)
    assert model.content_hash == json.loads((GOLDEN / 'model.json').read_text())['content_hash']
    assert model.ignored == ()
    assert np.allclose(model.frequency, MADE.F)

    first = model.response(0)
    assert np.allclose(first.frf, MADE.truth(0), atol=1e-12)
    assert first.measured.all() and first.complete.all()

    # level 1 measured its strongest direction and carries the other from level 0
    second = model.response()
    v = MADE.DIRECTIONS[:, :1]
    own = v @ v.conj().T
    want = MADE.truth(1) @ own + MADE.truth(0) @ (np.eye(2) - own)
    assert second.level == 1
    assert np.allclose(second.frf, want, atol=1e-12)
    assert second.measured[:, 0].all() and not second.measured[:, 1].any()
    assert (second.source[:, 1] == 0).all() and second.complete.all()
    # and level 1's own weak direction is not in the answer
    own_matrices = model.aligned_cross(1) @ np.linalg.inv(model.matrices(1).drive)
    assert np.abs(own_matrices - want).max() > 0.1


def test_the_golden_matrices_and_coherence():
    model = am.read(GOLDEN)
    held = model.matrices(0)
    assert np.allclose(held.response, np.conj(np.swapaxes(held.response, 1, 2)))
    assert np.allclose(held.noise_autospectra, MADE.NOISE)
    h = MADE.truth(0)
    explained = np.einsum('lgd,lde,lge->lg', h, held.drive, h.conj()).real
    assert np.allclose(model.multiple_coherence(0), explained / held.autospectra, atol=1e-12)


def test_the_levels_helpers():
    model = am.read(GOLDEN)
    assert model.highest_level() == 1
    assert model.nearest_level(-10.0) == am.LevelChoice(0, -13.7457, None)
    assert model.nearest_level(-9.0).level == 1
    assert model.nearest_level(0.0).outside == 'above'
    assert model.nearest_level(-40.0).outside == 'below'
    assert model.usable.all()
    with pytest.raises(ValueError, match='no level 2'):
        model.response(2)


@pytest.mark.parametrize('low, high, middle', [(-12.0, -6.0, -9.0), (-12.3, -6.1, -9.2)])
def test_halfway_between_two_levels_is_the_lower_one(folder, low, high, middle):
    def reach(header):
        for level, db in zip(header['levels'], (low, high)):
            level['reached']['overall_db'] = db
        header['validity']['highest']['overall_db'] = high
    _rehash(folder, reach)
    model = am.read(folder)
    assert model.nearest_level(middle).level == 0
    assert model.nearest_level(middle + 1e-9).level == 1
    # whichever was measured first
    levels = model.header['levels']
    levels[0]['reached'], levels[1]['reached'] = levels[1]['reached'], levels[0]['reached']
    assert model.nearest_level(middle).level == 1


def test_a_tie_goes_to_the_later_level(folder):
    def tie(header):
        header['levels'][0]['reached']['overall_db'] = header['levels'][1]['reached']['overall_db']
    _rehash(folder, tie)
    assert am.read(folder).highest_level() == 1
    assert am.read(folder).nearest_level(-60.0).level == 1


def test_no_response_is_formed_on_a_line_with_an_unknown_direction():
    model = am.read(PARTIAL)
    truth = [MADE.truth3(k) for k in range(3)]
    u, w, n = (np.outer(v, v) for v in MADE.PLAYED.T)
    known = [truth[0], truth[1] @ u + truth[0] @ (w + n)]
    known.append(truth[2] @ w + known[1] @ (u + n))
    for k in range(3):
        formed = model.response(k)
        assert np.array_equal(formed.complete, np.arange(len(formed.complete)) < MADE.KNOWN)
        assert np.allclose(formed.frf[formed.complete], known[k][formed.complete], rtol=1e-6)
        assert np.isnan(formed.frf[~formed.complete]).all()
    # both virtual drives are known everywhere at level 2, so there it is formed on every line
    held = model.header['identity']['setup']['transformations']['response']
    want = (model.array(held['values'])
            @ ((truth[2] @ w + truth[1] @ u) @ MADE.FROM_VIRTUAL)[:, :3])
    assert np.allclose(model.controlled_response(2), want, rtol=1e-6)
    assert np.isnan(model.controlled_response(0)[MADE.KNOWN:]).all()


@pytest.mark.parametrize('case', BAD['cases'], ids=lambda case: case['why'])
def test_every_bad_model_is_refused(tmp_path, case):
    text, raw = _edited(case)
    (tmp_path / 'model.json').write_bytes(text.encode('utf-8'))
    (tmp_path / 'model.bin').write_bytes(raw)
    with pytest.raises(am.ArticleModelError):
        am.read(tmp_path)


@pytest.mark.parametrize('case', BAD['writer_cases'], ids=lambda case: case['why'])
def test_a_model_that_misstates_its_matrices_is_read_and_not_written(tmp_path, case):
    text, raw = _edited(case)
    (tmp_path / 'model.json').write_bytes(text.encode('utf-8'))
    (tmp_path / 'model.bin').write_bytes(raw)
    model = am.read(tmp_path)
    with pytest.raises(am.ArticleModelError, match='the matrices give'):
        am.write(tmp_path / 'again', _taken_apart(model))
    assert not (tmp_path / 'again').exists()


@pytest.mark.parametrize('name', ['article_model', 'article_model_partial', 'article_model_climb'])
def test_a_golden_model_is_one_the_writer_writes(tmp_path, name):
    model = am.read(GOLDEN.with_name(name))
    again = am.write(tmp_path / 'again', _taken_apart(model))
    for level in model.random_levels:
        assert np.array_equal(again.response(level).frf, model.response(level).frf,
                              equal_nan=True)


@pytest.mark.parametrize('name, minor', [
    ('article_model', 0), ('article_model_partial', 0), ('article_model_climb', 1)])
def test_a_model_is_written_as_the_oldest_version_that_holds_it(tmp_path, name, minor):
    model = am.read(GOLDEN.with_name(name))
    assert ('climb' in model.header) == bool(minor)
    am.write(tmp_path / 'again', _taken_apart(model))
    header = json.loads((tmp_path / 'again' / 'model.json').read_text(encoding='utf-8'))
    assert header['format_minor'] == minor


@pytest.mark.parametrize('name', ['article_model', 'article_model_partial', 'article_model_climb'])
def test_an_edit_that_breaks_nothing_is_read(tmp_path, name):
    text, raw = _edited({'base': name, 'set': {'/provenance/software/version': '1'}})
    (tmp_path / 'model.json').write_bytes(text.encode('utf-8'))
    (tmp_path / 'model.bin').write_bytes(raw)
    assert am.read(tmp_path).ignored == ()


# --- the hash ---


@pytest.mark.parametrize('vector', VECTORS['vectors'], ids=lambda v: v['sha256'][:8])
def test_the_canonical_vectors(vector):
    form = am.canonical(json.loads(vector['json']))
    assert form == vector['canonical'].encode('utf-8')
    assert am._sha256(form) == 'sha256:' + vector['sha256']


@pytest.mark.parametrize('case', VECTORS['refused'], ids=lambda v: v['why'])
def test_a_text_with_no_canonical_form_is_refused(case):
    with pytest.raises(am.ArticleModelError):
        am.canonical(am._parse(f'{{"it": {case["json"]}}}'.encode(), 'it'))


@pytest.mark.parametrize('text, message', [
    ('{"a": 1, "a": 1}', '"a" twice'),
    ('\ufeff{}', 'byte order mark'),
    ('{"a": NaN}', 'NaN'),
    ('[]', 'not a JSON object'),
    ('{', 'not JSON'),
])
def test_json_the_format_does_not_take_is_refused(text, message):
    with pytest.raises(am.ArticleModelError, match=message):
        am._parse(text.encode('utf-8'), 'it')


@pytest.mark.parametrize('value', [10 ** 400, float('inf'), float('nan')])
def test_a_number_with_no_canonical_form_is_refused(value):
    with pytest.raises(am.ArticleModelError):
        am.canonical([value])


def _nested(deep: int):
    value = 1
    for _ in range(deep):
        value = [value]
    return value


def test_the_deepest_nesting_is_taken_and_one_more_is_refused(folder, tmp_path):
    # a member of a later minor version may hold anything; the header is one level
    _rehash(folder, lambda header: header.update(format_minor=am.FORMAT_MINOR + 1,
                                                 x=_nested(am.MAX_DEPTH - 1)))
    model = am.read(folder)
    text = json.loads((folder / 'model.json').read_text(encoding='utf-8'))
    text['x'] = _nested(am.MAX_DEPTH)
    (folder / 'model.json').write_text(json.dumps(text), encoding='utf-8')
    with pytest.raises(am.ArticleModelError, match='nested more than 128 deep'):
        am.read(folder)
    with pytest.raises(am.ArticleModelError, match='nested more than 128 deep'):
        am.write(tmp_path / 'again', {**_taken_apart(model), 'x': _nested(2000)})


@pytest.mark.parametrize('deep', [129, 900, 5000, 200_000])
def test_nesting_past_the_limit_is_never_a_recursion_error(deep):
    with pytest.raises(am.ArticleModelError, match='nested more than 128 deep'):
        am.canonical(_nested(deep))
    text = '{"it": ' + '[' * deep + ']' * deep + '}'
    with pytest.raises(am.ArticleModelError, match='nested more than 128 deep'):
        am._parse(text.encode(), 'it')


# --- tampering ---


def test_a_changed_byte_of_the_blocks_is_refused(folder):
    raw = bytearray((folder / 'model.bin').read_bytes())
    raw[5000] ^= 1
    (folder / 'model.bin').write_bytes(raw)
    with pytest.raises(am.ArticleModelError, match='binary.sha256'):
        am.read(folder)


def test_a_changed_header_is_refused(folder):
    text = (folder / 'model.json').read_text(encoding='utf-8')
    (folder / 'model.json').write_text(text.replace('Example Bracket', 'Example Brackets'))
    with pytest.raises(am.ArticleModelError, match='content_hash'):
        am.read(folder)


def test_a_respelled_header_is_the_same_model(folder):
    header = json.loads((folder / 'model.json').read_text(encoding='utf-8'))
    turned = dict(reversed(header.items()))
    (folder / 'model.json').write_text(json.dumps(turned, indent=3))
    assert am.read(folder).content_hash == header['content_hash']


def test_a_folder_with_no_header_is_not_a_model(folder):
    (folder / 'model.json').unlink()
    with pytest.raises(FileNotFoundError, match='not an article model'):
        am.read(folder)


def _set(*path, value):
    def change(header):
        for step in path[:-1]:
            header = header[step]
        header[path[-1]] = value
    return change


CROSS = ('levels', 0, 'random', 'matrices', 'cross')


@pytest.mark.parametrize('change, message', [
    (_set('format', value='hertzforge-article-model/2'), 'reads "hertzforge-article-model/1"'),
    (_set('identity', 'colour', value='red'), 'identity.colour is not a member'),
    (_set('provenance', 'made_by', value='simulated'), 'provenance.made_by'),
    (_set('provenance', 'made_by', value='computed'), 'converted_from'),
    (_set('station_limits', value=[{'channel': 4, 'source': 'entered', 'voltage_rms_v': 1}] * 2),
     'station_limits names one channel twice'),
    (_set('binary', 'bytes', value=13248), 'is 13256 bytes'),
    (_set(*CROSS, 'dtype', value='f8'), 'dtype'),
    (_set(*CROSS, 'shape', value=[20, 2, 3]), r'cross has the shape \[20, 2, 3\]'),
    (_set(*CROSS, 'length', value=1912), 'cross says 1912 bytes'),
    (_set(*CROSS, 'offset', value=13256), 'does not lie in model.bin'),
    (_set('identity', 'setup', 'channels', 1, 'channel', value=1), 'same channel number'),
    (_set('storage', 'full_gauges', value=[1, 2, 4]), 'channel 4, which is not a gauge'),
    (_set('storage', 'form', value='partial'), 'storage.form'),
    (_set('level_reference', 'rms', value=[1.0, 1.0]), 'level_reference.rms has 2 places'),
    (_set('levels', 0, 'drive_rms_v', value=[1.0]), 'drive_rms_v has 1 places'),
    (_set('surveys', 'reference_level', value=2), 'reference_level is 2'),
    (_set('limits', 'drive', 0, 'channel', value=2), 'channel 2, which is not a drive'),
    (_set('validity', 'band', value=[2, 23]), 'not inside grid.band'),
])
def test_a_header_that_does_not_hold_together_is_refused(folder, change, message):
    _rehash(folder, change)
    with pytest.raises(am.ArticleModelError, match=message):
        am.read(folder)


def test_an_amplifiers_gain_may_be_a_gauges(folder):
    _rehash(folder, _set('identity', 'setup', 'declared', 'amplifier_gains', 0, 'channel', value=1))
    assert am.read(folder).ignored == ()


def test_a_later_minor_version_may_hold_arrays_not_known_here(folder):
    raw = (folder / 'model.bin').read_bytes() + bytes(16)
    _rehash(folder, binary=raw)
    with pytest.raises(am.ArticleModelError, match='belong to no array'):
        am.read(folder)
    _rehash(folder, _set('format_minor', value=3))
    assert np.allclose(am.read(folder).response(0).frf, MADE.truth(0))


def _spoiled(folder, pointer, values):
    raw = bytearray((folder / 'model.bin').read_bytes())
    raw[pointer['offset']:pointer['offset'] + pointer['length']] = values.tobytes()
    _rehash(folder, binary=bytes(raw))


def test_a_value_that_is_not_finite_is_refused(folder):
    model = am.read(folder)
    at = model.levels[0]['random']['matrices']['cross']
    values = np.array(model.array(at))
    values[2, 1, 0] = np.nan
    _spoiled(folder, at, values)
    with pytest.raises(am.ArticleModelError, match='cross holds a value that is not finite'):
        am.read(folder)


@pytest.mark.parametrize('source', [2, -2])
def test_a_source_that_is_no_earlier_level_is_refused(folder, source):
    model = am.read(folder)
    at = model.levels[1]['random']['matrices']['direction_source']
    values = np.array(model.array(at))
    values[0, 1] = source
    _spoiled(folder, at, values)
    with pytest.raises(am.ArticleModelError, match='direction_source'):
        am.read(folder)


def test_a_measured_direction_with_no_power_is_refused(folder):
    model = am.read(folder)
    at = model.levels[1]['random']['matrices']['drive']
    values = np.array(model.array(at))
    values[4] = 0.0
    _spoiled(folder, at, values)
    with pytest.raises(am.ArticleModelError, match='no power'):
        am.read(folder)


# --- versions ---


def test_a_later_minor_version_is_read_and_says_what_it_ignored(folder):
    def later(header):
        header['format_minor'] = 3
        header['levels'][0]['humidity'] = 0.4
        header['weather'] = {'rain': True}
        header['nothing'] = None
    _rehash(folder, later)
    model = am.read(folder)
    assert set(model.ignored) == {'weather', 'nothing', 'levels[0].humidity'}
    assert np.allclose(model.response(0).frf, MADE.truth(0))
    # its hash still covers what this reader does not know
    text = (folder / 'model.json').read_text()
    (folder / 'model.json').write_text(text.replace('"rain": true', '"rain": false'))
    with pytest.raises(am.ArticleModelError, match='content_hash'):
        am.read(folder)


@pytest.mark.parametrize('change', [
    lambda header: header['identity'].update(unit=['001']),
    lambda header: header['levels'][1]['resonances'][0].update(mode=2**32),
    lambda header: header['identity']['setup']['channels'][0].update(polarity='either'),
    lambda header: header['identity']['setup']['channels'][0].update(sensor=None),
])
def test_a_later_minor_version_holds_the_known_members_to_the_schema(folder, change):
    def later(header):
        header['format_minor'] = am.FORMAT_MINOR + 1
        change(header)
    _rehash(folder, later)
    with pytest.raises(am.ArticleModelError, match='is not object|at most 4294967295|not one of'):
        am.read(folder)


def test_a_later_minor_version_that_lost_a_member_is_refused_in_words(folder):
    def later(header):
        header['format_minor'] = 3
        del header['storage']
    _rehash(folder, later)
    with pytest.raises(am.ArticleModelError, match='has no "storage"'):
        am.read(folder)


# --- the schema check ---


def test_the_installed_schemas_are_the_repositorys():
    for name in (am._MODEL_SCHEMA, am._LEDGER_SCHEMA):
        assert Path(am._SCHEMAS, name).read_bytes() == (ROOT / 'schema' / name).read_bytes()


def _spots(value, path=()):
    yield path
    for key, item in (value.items() if isinstance(value, dict) else
                      enumerate(value) if isinstance(value, list) else ()):
        yield from _spots(item, (*path, key))


@pytest.mark.parametrize('name, file', [(am._MODEL_SCHEMA, GOLDEN / 'model.json'),
                                        (am._LEDGER_SCHEMA, LEDGER)])
def test_the_schema_check_agrees_with_a_schema_library(name, file):
    """Every member of the golden files removed and replaced in turn: the
    reader's own check takes exactly what the library takes."""
    schemas = {n: json.loads((ROOT / 'schema' / n).read_text(encoding='utf-8'))
               for n in (am._MODEL_SCHEMA, am._LEDGER_SCHEMA)}
    registry = Registry().with_resource(am._MODEL_SCHEMA,
                                        Resource.from_contents(schemas[am._MODEL_SCHEMA]))
    schema = {k: v for k, v in schemas[name].items() if k != '$id'}
    library = jsonschema.Draft202012Validator(schema, registry=registry)
    whole = json.loads(file.read_text(encoding='utf-8'))
    assert not am._broken(whole, schemas[name], name)
    refused = 0
    others = (None, -1, 0, 1.5, '', 'x', [], {}, True)
    for k, path in enumerate(list(_spots(whole))[1:]):
        # each value in turn: all of them at every place takes half a minute
        for new in ('remove', 'add', others[k % 9], others[(k + 4) % 9]):
            value = copy.deepcopy(whole)
            at = value
            for step in path[:-1]:
                at = at[step]
            if new == 'remove':
                del at[path[-1]]
            elif new == 'add':
                if not isinstance(at[path[-1]], dict):
                    continue
                at[path[-1]]['surplus'] = 1
            else:
                at[path[-1]] = new
            broken = am._broken(value, schemas[name], name)
            assert broken == (not library.is_valid(value)), (path, new)
            refused += broken
    assert refused > 200


# --- writing ---


def test_a_written_model_reads_back(tmp_path):
    header, h, g = _header(gauges=2, drives=2, diagonal=1, coherent=True)
    header['levels'][0]['random']['matrices'].update(
        noise=np.zeros((6, 3), dtype=complex), noise_diagonal=np.ones((6, 1)))
    written = am.write(tmp_path / 'made' / 'model', header)
    model = am.read(tmp_path / 'made' / 'model')
    assert model.header == written.header
    assert sorted(p.name for p in (tmp_path / 'made' / 'model').iterdir()) == [
        'model.bin', 'model.json']
    held = model.matrices(0)
    assert np.allclose(held.response, g[:, :2, :2])
    assert np.allclose(held.drive, g[:, 3:, 3:])
    assert np.array_equal(held.cross, g[:, :3, 3:])
    assert np.allclose(held.autospectra, np.einsum('lii->li', g).real[:, :3])
    assert np.allclose(held.noise_autospectra, [0, 0, 1])
    assert np.allclose(model.response().frf, h)
    assert np.allclose(model.multiple_coherence(0), 1.0)


def test_a_model_is_never_written_over(tmp_path):
    header, _, _ = _header()
    am.write(tmp_path, header)
    before = (tmp_path / 'model.json').read_bytes(), (tmp_path / 'model.bin').read_bytes()
    with pytest.raises(am.ArticleModelError, match='never written over'):
        am.write(tmp_path, _header(seed=2)[0])
    assert before == ((tmp_path / 'model.json').read_bytes(), (tmp_path / 'model.bin').read_bytes())


def test_what_a_reader_would_refuse_is_not_written(tmp_path):
    header, _, _ = _header()
    header['levels'][0]['random']['matrices']['cross'] = np.zeros((6, 2, 3), dtype=complex)
    with pytest.raises(am.ArticleModelError, match='cross has the shape'):
        am.write(tmp_path / 'model', header)
    assert not (tmp_path / 'model').exists()


def test_one_array_in_two_places_is_stored_once_and_blocks_have_no_gaps(tmp_path):
    header, _, _ = _header(drives=1, lines=5)
    mask = np.array([[1], [0], [1], [0], [0]], dtype=np.uint8)
    header['limits'] = {'response': [], 'drive': [{'channel': 50, 'statistic': 'peak',
                                                   'value': 1}]}
    header['levels'][0]['limit_mask'] = mask
    header['levels'].append(copy.deepcopy(header['levels'][0]))
    matrices = header['levels'][0]['random']['matrices']
    header['levels'][1]['random']['matrices'] = {**matrices, 'noise': matrices['response']}
    model = am.write(tmp_path, _stated(header))
    held = [level['random']['matrices'] for level in model.levels]
    assert held[0]['response'] == held[1]['response'] == held[1]['noise']
    pointers = {json.dumps(p) for h in held for p in h.values()}
    pointers |= {json.dumps(level['limit_mask']) for level in model.levels}
    end = 8
    for at in sorted(map(json.loads, pointers), key=lambda p: p['offset']):
        assert at['offset'] == end
        end = at['offset'] + -(-at['length'] // 8) * 8
    assert end == model.header['binary']['bytes']
    assert np.array_equal(model.array(model.levels[1]['limit_mask']), mask)


# --- estimates ---


def test_with_one_drive_the_coherence_is_the_ordinary_one(tmp_path):
    header, _, g = _header(gauges=1, drives=1)
    model = am.write(tmp_path, header)
    assert np.allclose(model.response(0).frf[:, 0, 0], g[:, 0, 1] / g[:, 1, 1])
    assert np.allclose(model.ordinary_coherence(0)[:, 0, 0],
                       np.abs(g[:, 0, 1]) ** 2 / (g[:, 0, 0] * g[:, 1, 1]).real)
    assert np.allclose(model.ordinary_coherence(0)[:, :, 0], model.multiple_coherence(0))


def test_with_several_drives_the_ordinary_coherence_is_pairwise(tmp_path):
    header, _, g = _header(diagonal=1)
    model = am.write(tmp_path, header)
    pairwise = model.ordinary_coherence(0)
    power = np.einsum('lii->li', g).real
    for gauge in range(3):
        for drive in range(2):
            assert np.allclose(pairwise[:, gauge, drive], np.abs(g[:, gauge, 3 + drive]) ** 2
                               / (power[:, gauge] * power[:, 3 + drive]))
    # a drive explains no more alone than all of them do together
    assert (pairwise <= model.multiple_coherence(0)[:, :, None] + 1e-12).all()


def test_a_fitted_delay_is_taken_out(tmp_path):
    header, h, _ = _header(coherent=True)
    late = 0.004
    f = np.arange(4, 10) * 1.0
    # the first level keeps the time, so it is the second that comes late
    header['levels'].append(copy.deepcopy(header['levels'][0]))
    random = header['levels'][1]['random']
    random['matrices']['cross'] = (random['matrices']['cross']
                                   * np.exp(-2j * np.pi * f * late)[:, None, None])
    random['delay'].update(fitted_s=late, strength=1.0, applied_s=late)
    model = am.write(tmp_path, header)
    assert np.allclose(model.response(1).frf, h)
    assert not np.allclose(model.matrices(1).cross, model.matrices(0).cross)


def _one_drive_silent(header):
    matrices = header['levels'][0]['random']['matrices']
    matrices['drive'] = am.packed(np.repeat(np.diag([2.0, 0.0])[None], 6, axis=0))
    matrices['cross'] = matrices['cross'] * [1, 0]
    return matrices


def test_a_drive_that_never_played_is_a_direction_not_measured(tmp_path, monkeypatch):
    header, _, _ = _header(coherent=True)
    matrices = _one_drive_silent(header)
    _stated(header)
    with pytest.raises(am.ArticleModelError, match='no record of the directions'):
        am.write(tmp_path / 'refused', header)
    # one written all the same is read, with the lines marked
    with monkeypatch.context() as patch:
        patch.setattr(am, '_check_written', lambda model: None)
        am.write(tmp_path / 'bare', header)
    matrices['directions'] = np.repeat(np.eye(2, dtype=complex)[None], 6, axis=0)
    matrices['direction_source'] = np.tile(np.array([0, -1], dtype=np.int32), (6, 1))
    header['levels'][0]['random']['direction_floor'] = 1e-12
    am.write(tmp_path / 'recorded', header)
    for name in ('bare', 'recorded'):
        formed = am.read(tmp_path / name).response(0)
        assert not formed.complete.any() and np.isnan(formed.frf).all()
        assert (formed.measured == [True, False]).all()


def _two_levels():
    """A level that drove both drives, and one that drove the first alone and
    carries the other."""
    header, _, _ = _header(coherent=True)
    header['levels'].append(copy.deepcopy(header['levels'][0]))
    second = {'levels': header['levels'][1:]}
    matrices = _one_drive_silent(second)
    matrices['directions'] = np.repeat(np.eye(2, dtype=complex)[None], 6, axis=0)
    matrices['direction_source'] = np.tile(np.array([1, 0], dtype=np.int32), (6, 1))
    header['levels'][1]['random']['direction_floor'] = 1e-3
    return _stated(header)


def _source(value):
    def change(random):
        random['matrices']['direction_source'][3, 1] = value
    return change


def _turned(random):
    c, s = np.cos(0.1), np.sin(0.1)
    random['matrices']['directions'][2] = [[c, -s], [s, c]]


def _swapped(random):
    random['matrices']['directions'][2] = [[0, 1], [1, 0]]
    random['matrices']['direction_source'][2] = [0, 1]


@pytest.mark.parametrize('change, message', [
    (_source(-1), 'last earlier level'),
    (_turned, 'not eigenvectors'),
    (_swapped, 'order of power'),
    (lambda random: random.update(direction_floor=1.5), 'direction_floor'),
    (lambda random: random['delay'].update(applied_s=1e-3), 'fits so far'),
    (lambda random: random['delay'].update(fitted_s=1e-3, strength=0.9), 'fits so far'),
])
def test_a_writer_keeps_the_rules_a_reader_does_not_check(tmp_path, change, message):
    header = _two_levels()
    am.write(tmp_path / 'right', header)
    change(header['levels'][1]['random'])
    with pytest.raises(am.ArticleModelError, match=message):
        am.write(tmp_path / 'wrong', header)
    assert not (tmp_path / 'wrong').exists()


def test_the_delay_applied_is_the_strongest_fits(tmp_path):
    header, _, _ = _header()
    header['levels'] += [copy.deepcopy(header['levels'][0]) for _ in range(3)]
    # the second fit is as strong and later, and the third weaker: the first stands
    for level, late, strength in zip(header['levels'][1:], (1e-3, 2e-3, 3e-3), (0.9, 0.9, 0.5)):
        level['random']['delay'].update(fitted_s=late, strength=strength, applied_s=1e-3)
    am.write(tmp_path / 'right', header)
    header['levels'][3]['random']['delay']['applied_s'] = 3e-3
    with pytest.raises(am.ArticleModelError, match='fits so far'):
        am.write(tmp_path / 'wrong', header)


def test_a_fit_of_the_timing_level_is_read_and_not_written(tmp_path, folder):
    def fitted(header):
        header['levels'][0]['random']['delay'].update(fitted_s=0, strength=1)
    _rehash(folder, fitted)
    with pytest.raises(am.ArticleModelError, match='has a fitted_s'):
        am.write(tmp_path / 'again', _taken_apart(am.read(folder)))


def test_a_gauge_with_no_autospectrum_has_no_coherence(tmp_path):
    header, _, _ = _header(gauges=1, diagonal=1, drives=1)
    header['storage']['diagonal_gauges'] = []
    del header['levels'][0]['random']['matrices']['response_diagonal']
    model = am.write(tmp_path, _stated(header))
    coherence = model.multiple_coherence(0)
    assert np.isnan(coherence[:, 1]).all() and np.isfinite(coherence[:, 0]).all()


def test_the_controlled_response_takes_both_transformations(tmp_path):
    header, h, g = _header(coherent=True)
    header['identity']['setup']['channels'][1]['role'] = 'control'
    t_r, t_d = np.array([[[0.5, 0.5j]]]), np.array([[[1.0 + 0j], [-1.0]]])
    header['identity']['setup']['transformations'] = {
        'response': {'rows': ['Z'], 'units': ['g'], 'columns': [11, 10], 'values': t_r},
        'drive': {'rows': [50, 51], 'columns': ['Turn'], 'values': t_d}}
    with pytest.raises(am.ArticleModelError, match='overall_db'):
        am.write(tmp_path / 'untransformed', header)
    taken = t_r @ g[:, 1::-1, 1::-1] @ np.conj(np.swapaxes(t_r, 1, 2))
    model = am.write(tmp_path / 'model', _stated(header, lambda _: taken[:, 0].real))
    assert np.allclose(model.controlled_autospectra(0), taken[:, 0].real)
    assert np.allclose(model.controlled_response(0), t_r @ h[:, [1, 0]] @ t_d)
    # with none, it is the control rows
    assert np.allclose(am.read(GOLDEN).controlled_response(0), MADE.truth(0)[:, :1])


# --- another grid ---


@pytest.mark.parametrize('step', [2, 3])
@pytest.mark.parametrize('level', [0, 1])
def test_a_coarser_grid_averages_the_model_lines(step, level):
    model = am.read(GOLDEN)
    formed, held = model.response(level), model.matrices(level)
    on = model.on_grid(level, 8.0 * step)
    assert np.allclose(on.frequency % (8.0 * step), 0.0)
    v, p = formed.directions, am._powers(formed.directions, held.drive)
    if level:
        p = np.maximum(p, 0.001 * p[:, :1])
    played = np.einsum('ldj,lj,lej->lde', v, p, v.conj())
    for k, f in enumerate(on.frequency):
        away = np.abs(model.frequency - f)
        # at an end of the band, as many lines as there are on both sides
        ends = min(f - model.frequency[0], model.frequency[-1] - f)
        near = away <= min(4.0 * step, ends)
        weight = np.where(np.isclose(away, 4.0 * step), 0.5, 1.0)[near, None, None]
        assert on.covered[k]
        want = ((weight * (formed.frf @ played)[near]).sum(0)
                @ np.linalg.inv((weight * played[near]).sum(0)))
        assert np.allclose(on.frf[k], want, rtol=1e-9)
    assert on.covered.sum() >= 5
    if level == 0:
        # plain H1 of the averaged matrices, where every direction was measured
        k = int(np.flatnonzero(on.covered)[1])
        near = np.abs(model.frequency - on.frequency[k]) <= 4.0 * step
        weight = np.where(np.isclose(np.abs(model.frequency - on.frequency[k]), 4.0 * step),
                          0.5, 1.0)[near, None, None]
        cross, drive = ((weight * x[near]).sum(0) for x in (model.aligned_cross(0), held.drive))
        assert np.allclose(on.frf[k], cross @ np.linalg.inv(drive))
        autos = (weight[:, 0] * held.autospectra[near]).sum(0)
        assert np.allclose(on.coherence[k], np.einsum(
            'gd,de,ge->g', cross, np.linalg.inv(drive), cross.conj()).real / autos)


def test_the_models_own_grid_is_read_as_it_is_and_a_finer_one_is_refused():
    model = am.read(PARTIAL)
    df = model.header['grid']['df_hz']
    on, formed = model.on_grid(2, df * (1 + 1e-12)), model.response(2)
    assert np.array_equal(on.covered, formed.complete & model.usable)
    assert np.array_equal(on.frf[on.covered], formed.frf[on.covered])
    coarse = model.on_grid(2, df * 2)
    assert not coarse.covered.all()
    assert np.isnan(coarse.frf[~coarse.covered]).all()
    assert np.isnan(coarse.coherence[~coarse.covered]).all()
    for wanted in (df / 2, df * 1.5, 0.0, -df, float('nan')):
        with pytest.raises(ValueError, match='not a whole multiple'):
            model.on_grid(2, wanted)


# --- matching rows ---


def test_rows_match_by_place_and_a_row_without_one_matches_nothing():
    rows = am.read(GOLDEN).channels
    moved = copy.deepcopy(rows)[::-1]
    for k, row in enumerate(moved):
        row.update(channel=20 + k, label='x')
    del moved[2]['quantity']         # the tip
    moved[4]['role'] = 'monitor'     # the base, a control in the model
    moved[3]['direction'] = 'X-'     # the arm
    found = am.match_rows(rows, moved)
    # the base and the first shaker share a node and direction, and are not taken for each other
    assert found.pairs == ((1, 24), (4, 21), (5, 20))
    assert found.unplaced == (22,)
    with pytest.raises(ValueError, match='measure the same thing'):
        am.match_rows(rows, [*rows, {**rows[0], 'channel': 9}])


# --- the ledger ---


def _entry():
    entry = copy.deepcopy(json.loads(LEDGER.read_text(encoding='utf-8'))['entries'][0])
    del entry['seq']
    return entry


def test_the_golden_ledger_reads_and_takes_a_new_entry(tmp_path):
    path = tmp_path / 'ledger.json'
    shutil.copy(LEDGER, path)
    before = am.read_ledger(path)
    after = am.append_entry(path, _entry(), am.read(GOLDEN))
    assert after == am.read_ledger(path)
    assert after['entries'][:-1] == before['entries']
    assert after['entries'][-1]['seq'] == len(before['entries']) + 1


def test_a_ledger_starts_with_its_first_entry(tmp_path):
    path = tmp_path / 'ledger.json'
    model = am.read(GOLDEN)
    am.append_entry(path, _entry(), model.content_hash)
    assert am.read_ledger(path)['model'] == model.content_hash
    with pytest.raises(am.ArticleModelError, match='is the ledger of'):
        am.append_entry(path, _entry(), 'sha256:' + '0' * 64)


def test_the_folder_beside_a_ledger_is_marked_as_checked(tmp_path):
    folder = tmp_path / 'bracket'
    shutil.copytree(GOLDEN, folder)
    model = am.read(folder)
    mark = folder / am.CHECKED_FILE
    # A project's own listing is not beside the folder, so the folder does not count it.
    am.append_entry(tmp_path / 'listing.json', _entry(), model)
    assert not mark.exists()
    ledger = tmp_path / 'bracket.ledger.json'
    for entries in (1, 2):
        am.append_entry(ledger, _entry(), model)
        assert json.loads(mark.read_text()) == {
            'format': 'hertzforge-model-checked/1', 'model': model.content_hash,
            'entries': entries}
    # A ledger that lost its entries does not lower the count.
    ledger.unlink()
    am.append_entry(ledger, _entry(), model)
    assert json.loads(mark.read_text())['entries'] == 2
    # One that is damaged, another model's or of another format says that the history is not
    # known, and a new entry does not make it known.
    good = mark.read_text()
    for unknown in ('{', good.replace(model.content_hash, 'sha256:' + '0' * 64),
                    good.replace('checked/1', 'checked/9')):
        mark.write_text(unknown)
        am.append_entry(ledger, _entry(), model)
        assert mark.read_text() == unknown
    # The mark is no part of the model.
    assert am.read(folder).content_hash == model.content_hash


def test_a_stored_entry_is_never_changed_removed_or_moved(tmp_path):
    path = tmp_path / 'ledger.json'
    shutil.copy(LEDGER, path)
    stored = path.read_bytes()

    def changed(new):
        new['entries'][0]['verdict'] = 'drifted'

    def removed(new):
        new['entries'].pop()

    def moved(new):
        new['entries'][0], new['entries'][1] = new['entries'][1], new['entries'][0]
        new['entries'][0]['seq'], new['entries'][1]['seq'] = 1, 2

    for change in (changed, removed, moved):
        new = json.loads(stored)
        change(new)
        with pytest.raises(am.ArticleModelError, match='only added to'):
            am.replace_ledger(path, new)
        assert path.read_bytes() == stored


@pytest.mark.parametrize('change, message', [
    ({'verdict': 'fine'}, 'verdict'),
    ({'verdict': 'drifted'}, 'gives "current"'),
    ({'gates': {'current_below': 0.2, 'changed_above': 0.1, 'basis': 'floor'}},
     'current_below above changed_above'),
    ({'sorting': [{'pattern': 'resonance_gone'}]}, 'appeared or went'),
    ({'extent': {'kind': 'one_gauge'}}, 'extent'),
    ({'surplus': 1}, 'surplus is not a member'),
    ({'seq': 4}, 'not given'),
    ({'drive_rms_v': [1.0]}, 'drive_rms_v has 1 places'),
    ({'action': {'kind': 'accepted_by_person'}}, 'person'),
    ({'kind': 'before_test', 'checked': {'setup_sha256': 'sha256:' + '0' * 64}},
     'not known to be the model'),
    ({'checked': {'unit_serial': '002', 'setup_sha256': 'sha256:' + '0' * 64}},
     'not known to be the model'),
])
def test_an_entry_the_format_does_not_take_is_not_added(tmp_path, change, message):
    path = tmp_path / 'ledger.json'
    with pytest.raises(am.ArticleModelError, match=message):
        am.append_entry(path, {**_entry(), **change}, am.read(GOLDEN))
    assert not path.exists()


@pytest.mark.parametrize('members, verdict', [
    ({'worst_gauge': {'channel': 3, 'center_hz': 100, 'value': 0.02}}, 'current'),
    ({'worst_gauge': {'channel': 3, 'center_hz': 100, 'value': 0.063}}, 'drifted'),
    ({'worst_gauge': {'channel': 3, 'center_hz': 100, 'value': 0.2}}, 'changed'),
    ({'gauges_not_judged': [2]}, 'drifted'),
    ({'gauges_not_judged': [2],
      'worst_gauge': {'channel': 3, 'center_hz': 100, 'value': 0.2}}, 'changed'),
])
def test_one_gauge_is_judged_beside_the_whole(tmp_path, members, verdict):
    entry = _entry()
    entry['reading'] = {**entry['reading'], **members}
    for given in ('current', 'drifted', 'changed'):
        path = tmp_path / f'{given}.json'
        if given == verdict:
            am.append_entry(path, {**entry, 'verdict': given}, am.read(GOLDEN))
        else:
            with pytest.raises(am.ArticleModelError, match=f'gives "{verdict}"'):
                am.append_entry(path, {**entry, 'verdict': given}, am.read(GOLDEN))


def test_the_last_verdict_is_of_the_models_own_setup():
    ledger = am.read_ledger(LEDGER)
    entry = ledger['entries'][0]
    entries = [{**entry, 'verdict': 'drifted'},
               {**entry, 'setup': 'other_unit', 'verdict': 'compared_only'}]
    assert am.last_verdict({'entries': entries}) == 'drifted'
    assert am.last_own({'entries': entries}) == entries[0]
    assert am.last_verdict({'entries': entries[1:]}) is None
    assert am.setup_sha256(am.read(GOLDEN).header['identity']['setup']) == (
        entry['checked']['setup_sha256'])


def test_a_ledger_with_a_gap_or_a_later_minor_version(tmp_path):
    path = tmp_path / 'ledger.json'
    ledger = json.loads(LEDGER.read_text(encoding='utf-8'))
    lost = {**ledger, 'entries': [{k: v for k, v in entry.items() if k != 'verdict'}
                                  for entry in ledger['entries']]}
    path.write_text(json.dumps({**lost, 'format_minor': 2}))
    with pytest.raises(am.ArticleModelError, match='has no "verdict"'):
        am.read_ledger(path)
    path.write_text(json.dumps({**ledger, 'format_minor': 2, 'later': True}))
    assert len(am.read_ledger(path)['entries']) == len(ledger['entries'])
    with pytest.raises(am.ArticleModelError, match='does not write'):
        am.append_entry(path, _entry(), ledger['model'])
    ledger['entries'][1]['seq'] = 5
    path.write_text(json.dumps(ledger))
    with pytest.raises(am.ArticleModelError, match='no gaps'):
        am.read_ledger(path)


BAND = {'center_hz': 40, 'value': 0.12, 'noise': 0.11, 'whole': True}


def test_bands_that_could_not_be_judged_raise_the_minor_versions(tmp_path):
    entry = _entry()
    entry['reading'] = {**entry['reading'], 'bands_not_judged': [BAND]}
    path = tmp_path / 'ledger.json'
    path.write_bytes(LEDGER.read_bytes())
    am.append_entry(path, _entry(), am.read(GOLDEN))
    assert am.read_ledger(path)['format_minor'] == 0
    am.append_entry(path, entry, am.read(GOLDEN))
    ledger = am.read_ledger(path)
    assert ledger['format_minor'] == 1
    assert ledger['entries'][-1]['reading']['bands_not_judged'] == [BAND]
    path.write_text(json.dumps({**ledger, 'format_minor': 0}))
    with pytest.raises(am.ArticleModelError, match='format_minor'):
        am.read_ledger(path)


def test_the_bands_a_check_could_not_judge_are_named():
    from hertzforge.core.article_model_reading import bands_words

    assert bands_words([]) == ''
    assert bands_words([{**BAND, 'modes': [1]}]) == (
        'the 40 Hz band could not be judged: noise alone could make it, and resonance 1 is in it')
    alone = {**BAND, 'center_hz': 31.5, 'whole': False, 'gauges': [4, 2]}
    assert bands_words([BAND, alone]) == (
        'the 40 Hz band, and the 31.5 Hz band of channels 2 and 4 could not be judged: '
        'noise alone could make them')
