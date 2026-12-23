"""An article model read, written and refused, and what a derivation reads from one."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core.article_model import ArticleModel, ArticleModelError
from hertzforge.core.data import SIM
from hertzforge.core.environment import content_hash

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
    """The model with its header changed and its hash made right, so that what is refused is the
    change."""
    header = copy.deepcopy(held.header)
    change(header)
    header['content_hash'] = am.header_hash(header)
    return ArticleModel(header, held.block)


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
    assert m.last_check.current and '20-400 Hz' in m.describe()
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
        for level in header['levels']:
            level['random']['delay']['applied_s'] = late

    np.testing.assert_allclose(again(m, change).response(1),
                               response() * np.exp(2j * np.pi * F * late)[:, None, None],
                               rtol=1e-9)


def test_a_direction_nobody_drove_is_not_a_number():
    m = model()
    header = copy.deepcopy(m.header)
    held = header['levels'][1]['random']['matrices']
    one = np.zeros((F.size, 2, 2), dtype=complex)
    one[:, 0, 0] = 1.0
    drive = am.packed(one)
    cross = response() @ one
    block = m.block

    def put(array):
        nonlocal block
        kind = {'c': 'c16', 'i': 'i4'}[array.dtype.kind]
        raw = array.astype({'c16': '<c16', 'i4': '<i4'}[kind]).tobytes()
        pointer = {'dtype': kind, 'shape': list(array.shape), 'offset': len(block),
                   'length': len(raw)}
        block += raw + bytes(-len(raw) % 8)
        return pointer

    held['drive'], held['cross'] = put(drive), put(cross)

    def made():
        header['binary'].update(bytes=len(block), sha256=am._sha256(block))
        header['content_hash'] = am.header_hash(header)
        return ArticleModel(header, block)

    assert np.isnan(made().response(1)).all()
    # carried from the level below, it is that level's own
    held['directions'] = put(np.broadcast_to(np.eye(2, dtype=complex), (F.size, 2, 2)))
    held['direction_source'] = put(np.tile(np.array([1, 0], dtype=np.int32), (F.size, 1)))
    np.testing.assert_allclose(made().response(1), response(), rtol=1e-9)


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
    for changed, why in ((text.replace('"Simulated Article"', '"Another"'), 'content hash'),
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
    with pytest.raises(ArticleModelError, match='arrays are not what was written'):
        am.read(header.parent)


@pytest.mark.parametrize(('change', 'why'), [
    (lambda h: h.pop('validity'), 'no validity'),
    (lambda h: h.update(convention='other'), 'convention'),
    (lambda h: h['provenance'].update(source='GUESS'), 'simulated or measured'),
    (lambda h: h['provenance'].pop('source'), 'lacks something'),
    (lambda h: h['validity'].update(band=[5, 50]), 'valid band'),
    (lambda h: h['identity']['setup']['channels'][0].update(role='watch'), 'the role'),
    (lambda h: h['identity']['setup']['channels'][0].update(channel=2), 'one channel number'),
    (lambda h: h['identity']['setup']['channels'][0].pop('node'), 'without the other'),
    (lambda h: h['identity']['setup']['channels'][0].update(role='monitor'), 'one control'),
    (lambda h: h['storage'].update(full_gauges=[2]), 'gauges stored'),
    (lambda h: h['levels'][1]['random']['matrices'].pop('cross'), 'lacks a spectral matrix'),
    (lambda h: h['levels'][1]['random']['matrices']['cross'].update(offset=3), 'where the header'),
    (lambda h: h['levels'][1]['random']['matrices']['cross'].update(shape=[1, 2]), 'not c16'),
    (lambda h: h['levels'][1]['resonances'][0].update(damping_ratio=0.0), 'not a resonance'),
    (lambda h: h.update(station_limits=[{'channel': 1}]), 'not a drive'),
    (lambda h: h.update(station_limits=[{'channel': 3, 'voltage_peak_v': 0.0}]), 'above zero'),
    (lambda h: h.update(limits={'response': [{'channel': 3, 'statistic': 'psd', 'value': 1.0}]}),
     'not a gauge'),
])
def test_a_header_that_does_not_hold_together_is_refused(change, why):
    with pytest.raises(ArticleModelError, match=why):
        again(model(), change)


def test_a_ledger_is_its_models_own_and_only_grows():
    m = model(checked=False)
    assert not m.last_check.current and 'never checked' in m.describe()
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
    for change, why in (({'seq': 5}, 'not numbered'), ({'verdict': 'fine'}, 'verdict'),
                        ({'setup': 'other_unit'}, 'on the setup')):
        ledger = copy.deepcopy(m.ledger)
        ledger['entries'][0].update(change)
        with pytest.raises(ArticleModelError, match=why):
            model(checked=False).set_ledger(ledger)


def test_a_number_hashes_the_same_however_json_wrote_it():
    assert am.canonical({'b': 5, 'a': [1.0, None, True]}) == am.canonical(
        {'a': [1, None, True], 'b': 5.0})
    assert am.canonical(-0.0) == am.canonical(0)
    for bad in (float('nan'), 2 ** 53):
        with pytest.raises(ArticleModelError, match='not a number'):
            am.canonical(bad)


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
