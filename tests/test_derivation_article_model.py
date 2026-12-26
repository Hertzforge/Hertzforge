"""An article model read, written and refused, and what a derivation reads from one."""

from __future__ import annotations

import contextlib
import copy
import json

import numpy as np
import pytest
from test_article_model_schema import BAD, _edited

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core.article_model import ArticleModel
from hertzforge.core.data import SIM
from hertzforge.core.environment import content_hash
from hertzforge.io import article_model as finder
from hertzforge.io.article_model import ArticleModelError

F = np.arange(10.0, 501.0)
ROWS = [{'node': '101', 'direction': 'Z+', 'role': 'control'},
        {'node': '102', 'direction': 'X-', 'role': 'monitor', 'quantity': 'velocity',
         'units': 'in/s'}]
DRIVES = [{'node': '1', 'direction': 'Z+'}, {'node': '2', 'direction': 'Z+'}]


def response():
    peak = 1.0 / (1.0 - (F / 120.0) ** 2 + 2j * 0.03 * F / 120.0)
    return np.stack([np.stack([peak, 0.2 * peak + 1.0], 1),
                     np.stack([0.5j * peak, 1.0 - peak], 1)], 1)


def model(**more):
    return am.simulated(F, response(), ROWS, DRIVES, **{'resonances': [(120.0, 0.03)], **more})


def again(held, change):
    """The model with its header changed and its hash made right, read, so that what is refused is
    the change."""
    header = copy.deepcopy(held.header)
    change(header)
    header['content_hash'] = am.header_hash(header)
    made = ArticleModel(header, held.block)
    made.exposure()
    return made


def test_it_says_what_it_was_made_from():
    m = model(station={'voltage_peak_v': 10.0}, valid=(20.0, 400.0))
    assert m.source == SIM and m.random_levels == [0, 1] and m.highest_level == 1
    np.testing.assert_allclose(m.frequency, F)
    assert m.valid_band == (20.0, 400.0)
    for level in (0, 1):
        np.testing.assert_allclose(m.response(level), response(), rtol=1e-9)
    assert (m.coherence() > 0.999).all() and (m.coherence() <= 1.0).all()
    assert (model(noise=1.0).coherence(0)[-1] < 0.9).any()
    np.testing.assert_allclose(m.autospectra(1, 'noise'), 1e-10)
    (found,) = m.resonances()
    assert (found.frequency, found.damping) == (120.0, 0.03)
    assert [round(db - m.exposure()[0][2]) for _k, _s, db in m.exposure()] == [0, 10]
    assert m.last_check.current and 'Simulated Article' in m.describe()
    assert m.station_limits[0]['voltage_peak_v'] == 10.0
    with pytest.raises(ValueError, match='no random level 7'):
        m.level(7)


def test_its_response_in_si_is_the_predictions_own():
    m = model(valid=(20.0, 400.0))
    frf = m.frf()
    assert (frf.abscissa[0], frf.abscissa[-1]) == (20.0, 400.0) and frf.source == SIM
    assert list(frf.response_dof) == ['101Z+', '101Z+', '102X-', '102X-']
    assert list(frf.reference_dof) == ['1Z+', '2Z+'] * 2
    assert list(frf.ordinate_dim) == ['acceleration/voltage'] * 2 + ['velocity/voltage'] * 2
    there = (F >= 20) & (F <= 400)
    np.testing.assert_allclose(frf.ordinate[1], response()[there, 0, 1] * 9.80665, rtol=1e-9)
    np.testing.assert_allclose(frf.ordinate[2], response()[there, 1, 0] * 0.0254, rtol=1e-9)


def test_the_delay_stated_is_taken_out():
    m = model()
    late = 0.002

    def change(header):
        # the first level is the timing level, which has no delay against itself
        header['levels'][1]['random']['delay']['applied_s'] = late

    np.testing.assert_allclose(again(m, change).response(1),
                               response() * np.exp(2j * np.pi * F * late)[:, None, None],
                               rtol=1e-9)


def apart(held):
    """The model's header with each array in the place that points at it, as `assemble` takes it."""
    def each(value):
        if isinstance(value, dict):
            if 'dtype' in value:
                return held.array(value)
            return {name: each(inner) for name, inner in value.items()}
        return [each(inner) for inner in value] if isinstance(value, list) else value

    return {name: each(value) for name, value in held.header.items()
            if name not in ('format', 'format_minor', 'content_hash', 'binary', 'convention')}


def test_a_direction_nobody_drove_is_not_a_number():
    header = apart(model())
    held = header['levels'][1]['random']['matrices']
    one = np.zeros((F.size, 2, 2), dtype=complex)
    one[:, 0, 0] = 1.0
    held['drive'], held['cross'] = finder.packed(one), response() @ one
    assert np.isnan(am.assemble(header).response(1)).all()
    # carried from the level below, it is that level's own
    held['directions'] = np.broadcast_to(np.eye(2, dtype=complex), (F.size, 2, 2))
    header['levels'][1]['random']['direction_floor'] = 1e-6
    held['direction_source'] = np.tile(np.array([1, 0], dtype=np.int32), (F.size, 1))
    np.testing.assert_allclose(am.assemble(header).response(1), response(), rtol=1e-9)


def test_it_is_written_once_and_read_as_it_was(tmp_path):
    m = model()
    folder = am.write(m, tmp_path / 'bracket')
    ledger = tmp_path / 'ledger.json'
    ledger.write_text(json.dumps(m.ledger))
    assert am.read(folder, ledger) == m
    assert am.read(folder).last_check.verdict is None, 'without its ledger nothing says so'
    with pytest.raises(ArticleModelError, match='already holds'):
        am.write(m, folder)
    with pytest.raises(FileNotFoundError, match='has no model.json'):
        am.read(tmp_path)


def test_what_was_touched_after_is_refused(tmp_path):
    m = model()
    header = tmp_path / 'one' / 'model.json'
    am.write(m, header.parent)
    text = header.read_text()
    for changed, why in ((text.replace('"Simulated Article"', '"Another"'), 'content_hash'),
                         (text.replace('"df_hz": 1.0', '"df_hz": NaN'), 'not a number'),
                         ('{"format": 1, "format": 2}', 'twice'), ('[]', 'not a JSON object'),
                         ('{', 'not JSON'), ('{"format": "other/1"}', 'other/1')):
        header.write_text(changed)
        with pytest.raises(ArticleModelError, match=why):
            am.read(header.parent)
    header.write_text(text)
    block = header.parent / 'model.bin'
    raw = bytearray(block.read_bytes())
    raw[100] ^= 1
    block.write_bytes(bytes(raw))
    with pytest.raises(ArticleModelError, match='model.bin is not what was written'):
        am.read(header.parent)


@pytest.mark.parametrize(('change', 'why'), [
    (lambda h: h.pop('validity'), 'has no "validity"'),
    (lambda h: h.update(convention='other'), 'convention'),
    (lambda h: h['provenance'].update(source='GUESS'), 'source is "GUESS"'),
    (lambda h: h['provenance'].pop('source'), 'has no "source"'),
    (lambda h: h['validity'].update(band=[5, 50]), 'validity.band is'),
    (lambda h: h['identity']['setup']['channels'][0].update(role='watch'), 'role is "watch"'),
    (lambda h: h['identity']['setup']['channels'][0].update(channel=2), 'same channel number'),
    (lambda h: h['identity']['setup']['channels'][0].pop('node'), 'has "direction" and no "node"'),
    (lambda h: h['identity']['setup']['channels'][0].update(role='monitor'),
     'channels lacks an item'),
    (lambda h: h['storage'].update(full_gauges=[2]), 'not a full gauge'),
    (lambda h: h['levels'][1]['random']['matrices'].pop('cross'), 'has no "cross"'),
    (lambda h: h['levels'][1]['random']['matrices']['cross'].update(offset=3), 'at least 8'),
    (lambda h: h['levels'][1]['random']['matrices']['cross'].update(shape=[1, 2]), 'has the shape'),
    (lambda h: h['levels'][1]['resonances'][0].update(damping_ratio=0.0), 'must be above 0'),
    (lambda h: h.update(station_limits=[{'channel': 1, 'source': 'entered',
                                         'voltage_peak_v': 1.0}]), 'not a drive'),
    (lambda h: h.update(station_limits=[{'channel': 3, 'source': 'entered',
                                         'voltage_peak_v': 0.0}]), 'must be above 0'),
    (lambda h: h.update(limits={'drive': [], 'response': [
        {'channel': 3, 'statistic': 'psd', 'value': 1.0}]}), 'not a gauge'),
])
def test_a_header_that_does_not_hold_together_is_refused(change, why):
    with pytest.raises(ArticleModelError, match=why):
        again(model(), change)


@pytest.mark.parametrize('case', BAD['cases'], ids=lambda case: case['why'])
def test_what_model_finder_refuses_a_derivation_refuses_in_its_words(tmp_path, case):
    text, raw = _edited(case)
    (tmp_path / 'model.json').write_bytes(text.encode('utf-8'))
    (tmp_path / 'model.bin').write_bytes(raw)
    with pytest.raises(finder.ArticleModelError) as theirs:
        finder.read(tmp_path)
    with pytest.raises(ArticleModelError) as ours:
        am.read(tmp_path)
    # text that is no JSON object to begin with is refused as every other file here is
    with contextlib.suppress(finder.ArticleModelError):
        finder._parse(text.encode('utf-8'), 'model.json')
        assert str(ours.value) == f'{tmp_path.name}: {theirs.value}'


def test_a_later_minor_version_without_a_part_a_derivation_reads_is_refused():
    def change(header):
        header['format_minor'] = 2
        header['levels'][0].pop('time_at_level_s')

    assert again(model(), lambda header: header.update(format_minor=2, more=1)).exposure()
    with pytest.raises(ArticleModelError, match='has no "time_at_level_s"'):
        again(model(), change)


def test_a_ledger_is_its_models_own_and_only_grows():
    m = model(checked=False)
    assert not m.last_check.current and 'never checked' in m.last_check.describe()
    before = content_hash(m)
    m.set_ledger(am.checked_now(m, 'current'))
    m.set_ledger(am.checked_now(m, 'compared_only', 'remounted'))
    assert m.last_check == (1, 'current'), 'a check on another setup does not say'
    m.set_ledger(am.checked_now(m, 'drifted'))
    assert m.last_check == (3, 'drifted') and content_hash(m) == before
    with pytest.raises(ArticleModelError, match='only added to'):
        m.set_ledger(None)
    with pytest.raises(ArticleModelError, match='is of the model'):
        model(name='Another').set_ledger(m.ledger)
    for change, why in (({'seq': 5}, 'count from 1'), ({'verdict': 'fine'}, 'verdict'),
                        ({'setup': 'other_unit'}, 'setup is "other_unit"')):
        ledger = copy.deepcopy(m.ledger)
        ledger['entries'][0].update(change)
        with pytest.raises(ArticleModelError, match=why):
            model(checked=False).set_ledger(ledger)


def test_a_number_hashes_the_same_however_json_wrote_it():
    assert finder.canonical({'b': 5, 'a': [1.0, None, True]}) == finder.canonical(
        {'a': [1, None, True], 'b': 5.0})
    assert finder.canonical(-0.0) == finder.canonical(0)
    for bad in (float('nan'), 2 ** 53):
        with pytest.raises(finder.ArticleModelError, match='not finite|2\\^53'):
            finder.canonical(bad)


def test_one_is_made_from_the_simulators_own_article():
    from hertzforge import ChannelTable, ShapeSet
    from hertzforge.core.plant import modal_plant

    shapes = ShapeSet(frequency=[50.0, 120.0], damping=[0.02, 0.03],
                      coordinate=['1X+', '2X+', '3X+'],
                      shape_matrix=[[0.31, -0.62, 0.44], [-0.58, 0.12, 0.73]],
                      modal_mass=[1.0, 2.0], mass_unit='kg')
    table = ChannelTable({'channel': [1, 2, 3], 'node': [2, 3, 1], 'direction': ['X+'] * 3,
                          'channel_type': ['acceleration', 'acceleration', ''],
                          'unit': ['g', 'm/s^2', 'V'], 'role': ['response', 'response', 'monitor']})
    table.add_controller_settings()
    table.frame.loc[2, 'drive'] = 'True'
    held = modal_plant(shapes, table, force_per_volt=(100.0,), force_unit='N',
                       maximum_frequency=2000.0).frf(F)
    m = am.simulated(F, held, [{'node': '2', 'direction': 'X+', 'role': 'control'},
                               {'node': '3', 'direction': 'X+', 'units': 'm/s^2'}],
                     [{'node': '1', 'direction': 'X+'}], resonances=[(50.0, 0.02), (120.0, 0.03)],
                     noise=1e-16)
    assert held.shape == (F.size, 2, 1)
    np.testing.assert_allclose(m.response(), held, rtol=1e-6)
    np.testing.assert_allclose(m.frf().ordinate[1], held[:, 1, 0], rtol=1e-6)


def test_it_is_kept_in_a_project_file(tmp_path):
    p = Project('Kept')
    p.add('Bracket', model())
    p.add('Never', model(checked=False))
    p.save(tmp_path / 'kept.hforge')
    held = Project.open(tmp_path / 'kept.hforge')
    for name in p:
        assert held[name] == p[name] and content_hash(held[name]) == content_hash(p[name])
    assert held['Bracket'].last_check.current and not held['Never'].last_check.current
    assert content_hash(p['Bracket']) == content_hash(p['Never']), 'the ledger is not in it'
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0)
    with pytest.raises(ValueError, match='no data to derive from'):
        p.add_source('Life', 'Cruise', 'Bracket', 'field')


@pytest.mark.parametrize('of', [lambda inner: [inner], lambda inner: {'a': inner}])
def test_a_header_nested_deeper_than_the_format_takes_is_refused_as_model_finder_refuses_it(of):
    held = [0]
    for _ in range(finder.MAX_DEPTH - 2):
        held = of(held)
    assert am.header_hash({'held': held}) == finder.content_hash({'held': held})
    for deeper in (1, 2000):
        for _ in range(deeper):
            held = of(held)
        with pytest.raises(ArticleModelError, match='nested more than 128 deep'):
            am.header_hash({'held': held})


@pytest.mark.parametrize('serial', ['001', None])
@pytest.mark.parametrize('verdict, setup', [
    ('current', 'same'), ('drifted', 'same'), ('changed', 'same'),
    ('not_judged_setup', 'remounted'), ('not_judged_burst', 'same'),
    ('compared_only', 'other_unit')])
def test_a_ledger_written_here_is_read_and_added_to_by_model_finder(
        tmp_path, serial, verdict, setup):
    header = copy.deepcopy(model(checked=False).header)
    if serial is None:
        header['identity'].pop('unit', None)
    else:
        header['identity']['unit'] = {'serial': serial}
    m = am.ArticleModel({**header, 'content_hash': am.header_hash(header)}, model().block)
    m.set_ledger(am.checked_now(m, 'current'))
    ledger = am.checked_now(m, verdict, setup)
    path = tmp_path / 'ledger.json'
    path.write_text(json.dumps(ledger), encoding='utf-8')
    assert finder.read_ledger(path) == ledger == am.read_ledger(path)
    m.set_ledger(ledger)
    am.write(m, tmp_path / 'model')
    # its writer holds an entry to more than its reader: the verdict its reading gives, among others
    for entry in ledger['entries']:
        added = finder.append_entry(tmp_path / 'other.json', {
            key: value for key, value in entry.items() if key != 'seq'},
            finder.read(tmp_path / 'model'))
    assert finder.read_ledger(tmp_path / 'other.json')['entries'] == added['entries'] \
        == ledger['entries']


def test_a_ledger_model_finder_refuses_is_refused_here_in_its_words(tmp_path):
    whole = am.checked_now(model(checked=False), 'current')
    for change in ({'verdict': 'fine'}, {'seq': 5}, {'reading': None}, {'more': 1}):
        held = copy.deepcopy(whole)
        held['entries'][0].update(change)
        path = tmp_path / 'ledger.json'
        path.write_text(json.dumps(held), encoding='utf-8')
        with pytest.raises(finder.ArticleModelError) as theirs:
            finder.read_ledger(path)
        with pytest.raises(ArticleModelError) as ours:
            am.read_ledger(path)
        assert str(ours.value) == str(theirs.value)
