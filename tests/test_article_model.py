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

from hertzforge.io import article_model as am

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'schema' / 'golden' / 'article_model'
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
    return header, h, g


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


def test_a_tie_goes_to_the_later_level(folder):
    def tie(header):
        header['levels'][0]['reached']['overall_db'] = header['levels'][1]['reached']['overall_db']
    _rehash(folder, tie)
    assert am.read(folder).highest_level() == 1
    assert am.read(folder).nearest_level(-60.0).level == 1


def test_a_direction_no_level_measured_leaves_its_lines_incomplete(folder):
    model = am.read(folder)
    raw = bytearray((folder / 'model.bin').read_bytes())
    at = model.levels[1]['random']['matrices']['direction_source']
    source = np.array(model.array(at))
    source[3, 1] = -1
    raw[at['offset']:at['offset'] + at['length']] = source.tobytes()
    _rehash(folder, binary=bytes(raw))
    formed = am.read(folder).response(1)
    assert not formed.complete[3] and formed.complete.sum() == len(formed.complete) - 1
    assert np.allclose(formed.frf[3] @ formed.directions[3][:, 1], 0.0, atol=1e-12)


# --- the hash ---


def test_the_guides_hash_example():
    text = '{"b": [1, 0.1, -0.0, 1e-7, null, true], "a": {"é": "line\\n\\"q\\" \\\\ /"}}'
    value = am._parse(text.encode(), 'it')
    assert am._sha256(am.canonical(value)) == (
        'sha256:f7464feab0cf8051b8a0a6639a1964529353d6a8504369c96acc129e866ecc77')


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


@pytest.mark.parametrize('value', [2 ** 53 + 1, float('inf'), float('nan')])
def test_a_number_with_no_canonical_form_is_refused(value):
    with pytest.raises(am.ArticleModelError):
        am.canonical([value])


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
        header['format_minor'] = 1
        header['levels'][0]['humidity'] = 0.4
        header['weather'] = {'rain': True}
    _rehash(folder, later)
    model = am.read(folder)
    assert set(model.ignored) == {'weather', 'levels[0].humidity'}
    assert np.allclose(model.response(0).frf, MADE.truth(0))
    # its hash still covers what this reader does not know
    text = (folder / 'model.json').read_text()
    (folder / 'model.json').write_text(text.replace('"rain": true', '"rain": false'))
    with pytest.raises(am.ArticleModelError, match='content_hash'):
        am.read(folder)


def test_a_later_minor_version_that_lost_a_member_is_refused_in_words(folder):
    def later(header):
        header['format_minor'] = 1
        del header['storage']
    _rehash(folder, later)
    with pytest.raises(am.ArticleModelError, match='lacks something every model has'):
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
    model = am.write(tmp_path, header)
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


def test_the_estimates_agree_on_a_structure_with_no_noise(tmp_path):
    for drives in (1, 2):
        header, h, _ = _header(gauges=drives, drives=drives, coherent=True)
        model = am.write(tmp_path / str(drives), header)
        for frf in (model.response(0).frf, model.h2(0), model.hv(0)):
            assert np.allclose(frf, h)


def test_with_noise_on_the_response_h1_is_under_hv_and_hv_under_h2(tmp_path):
    header, _, g = _header(gauges=1, drives=1)
    model = am.write(tmp_path, header)
    h1, hv, h2 = (np.abs(x[:, 0, 0]) for x in (model.response(0).frf, model.hv(0), model.h2(0)))
    assert (h1 < hv).all() and (hv < h2).all()
    assert np.allclose(model.ordinary_coherence(0)[:, 0], h1 / h2)
    assert np.allclose(h1, np.abs(g[:, 0, 1]) / g[:, 1, 1].real)


def test_h2_and_hv_are_refused_where_a_direction_was_not_measured():
    model = am.read(GOLDEN)
    for form in (model.h2, model.hv):
        with pytest.raises(ValueError, match='did not measure every drive direction on 20 of 20'):
            form(1)
    with pytest.raises(ValueError, match='needs 2 gauges'):
        model.h2(0)
    with pytest.raises(ValueError, match='2 drives'):
        model.ordinary_coherence(0)


def test_a_fitted_delay_is_taken_out(tmp_path):
    header, h, _ = _header(coherent=True)
    late = 0.004
    f = np.arange(4, 10) * 1.0
    random = header['levels'][0]['random']
    random['matrices']['cross'] = (random['matrices']['cross']
                                   * np.exp(-2j * np.pi * f * late)[:, None, None])
    random['delay']['applied_s'] = late
    assert np.allclose(am.write(tmp_path, header).response(0).frf, h)


def test_a_drive_that_never_played_is_a_direction_not_measured(tmp_path):
    header, _, _ = _header(coherent=True)
    matrices = header['levels'][0]['random']['matrices']
    matrices['drive'] = am.packed(np.repeat(np.diag([2.0, 0.0])[None], 6, axis=0))
    matrices['cross'] = matrices['cross'] * [1, 0]
    formed = am.write(tmp_path, header).response(0)
    assert not formed.complete.any()
    assert (formed.measured == [True, False]).all()
    assert np.allclose(formed.frf[:, :, 0], matrices['cross'][:, :, 0] / 2.0)


def test_a_gauge_with_no_autospectrum_has_no_coherence(tmp_path):
    header, _, _ = _header(gauges=1, diagonal=1, drives=1)
    header['storage']['diagonal_gauges'] = []
    del header['levels'][0]['random']['matrices']['response_diagonal']
    model = am.write(tmp_path, header)
    coherence = model.multiple_coherence(0)
    assert np.isnan(coherence[:, 1]).all() and np.isfinite(coherence[:, 0]).all()
    assert np.isnan(model.hv(0)[:, 1]).all() and np.isnan(model.h2(0)[:, 1]).all()


def test_the_controlled_response_takes_both_transformations(tmp_path):
    header, h, _ = _header(coherent=True)
    header['identity']['setup']['channels'][1]['role'] = 'control'
    t_r, t_d = np.array([[[0.5, 0.5j]]]), np.array([[[1.0 + 0j], [-1.0]]])
    header['identity']['setup']['transformations'] = {
        'response': {'rows': ['Z'], 'units': ['g'], 'columns': [11, 10], 'values': t_r},
        'drive': {'rows': [50, 51], 'columns': ['Turn'], 'values': t_d}}
    model = am.write(tmp_path, header)
    assert np.allclose(model.controlled_response(0), t_r @ h[:, [1, 0]] @ t_d)
    # with none, it is the control rows
    assert np.allclose(am.read(GOLDEN).controlled_response(0), MADE.truth(0)[:, :1])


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
    ({'surplus': 1}, 'surplus is not a member'),
    ({'seq': 4}, 'not given'),
    ({'drive_rms_v': [1.0]}, 'drive_rms_v has 1 places'),
    ({'action': {'kind': 'accepted_by_person'}}, 'person'),
])
def test_an_entry_the_format_does_not_take_is_not_added(tmp_path, change, message):
    path = tmp_path / 'ledger.json'
    with pytest.raises(am.ArticleModelError, match=message):
        am.append_entry(path, {**_entry(), **change}, am.read(GOLDEN))
    assert not path.exists()


def test_a_ledger_with_a_gap_or_a_later_minor_version(tmp_path):
    path = tmp_path / 'ledger.json'
    ledger = json.loads(LEDGER.read_text(encoding='utf-8'))
    path.write_text(json.dumps({**ledger, 'format_minor': 1, 'later': True}))
    assert len(am.read_ledger(path)['entries']) == len(ledger['entries'])
    with pytest.raises(am.ArticleModelError, match='does not write'):
        am.append_entry(path, _entry(), ledger['model'])
    ledger['entries'][1]['seq'] = 5
    path.write_text(json.dumps(ledger))
    with pytest.raises(am.ArticleModelError, match='no gaps'):
        am.read_ledger(path)
