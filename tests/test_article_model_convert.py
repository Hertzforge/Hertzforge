"""Article models from a saved MIMO Random identification and from a plant
file, against the identification's and the structure's own responses."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core.plant import FrfPlant, ModalPlant, PlantRow, Softening
from hertzforge.io import article_model as am
from hertzforge.io import article_model_convert as conv
from hertzforge.io import run_folder

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'schema' / 'golden' / 'runs' / 'mimo_random'
LINES, LO, HI = 1025, 80, 84


def _whole(values):
    """A run's result, quantities first on the band in the file's convention,
    as the controller holds it: every line of the grid, lines first, in
    `E[X X^H]`."""
    out = np.zeros((LINES, *values.shape[:-1]), dtype=complex)
    out[LO:HI] = np.moveaxis(values, -1, 0).conj()
    return out


def save_identification(folder, run=RUN, *, limits=0, noise=True, **changed):
    """The identification of the golden run as `mimo_random.identification.save`
    writes it: `identification.bin` and `identification.json`, the arrays in
    their order (`crates/hertzforge-mimo-random/src/records.rs`). The last
    `limits` controls are made limit channels, which have no autospectrum."""
    held = run_folder.read(run).results
    values = {key: held[f'identification_{key}'].arrays['values']
              for key in ('frf', 'response', 'cross', 'drive', 'noise')}
    n_r = values['frf'].shape[0]
    n_c = n_r - limits
    # a frequency response is the same in both conventions
    frf = _whole(values['frf']).conj()
    arrays = [('frf', frf, False), ('g_cc', _whole(values['response'])[:, :n_c, :n_c], True),
              ('g_rd', _whole(values['cross']), False), ('g_dd', _whole(values['drive']), True),
              ('noise', _whole(values['noise'])[:, :n_c, :n_c] * noise, True),
              ('coherence', np.zeros((LINES, n_r)), False),
              ('condition', np.full(LINES, np.nan), False)]
    raw, listed = b'', []
    for name, value, is_packed in arrays:
        data = (am.packed(value) if is_packed else value).tobytes()
        listed.append({'name': name, 'kind': 'c64' if np.iscomplexobj(value) else 'f64',
                       'shape': list(value.shape), 'packed': is_packed,
                       'offset_bytes': len(raw), 'len_bytes': len(data)})
        raw += data
    said = held['identification'].description
    sidecar = {'format': conv.IDENTIFICATION_FORMAT,
               'drive_vrms': held['identification'].arrays['drive_vrms'].tolist(),
               **{k: said[k] for k in ('setup_hash', 'level_db', 'frames', 'steps', 'lag_frames')},
               'arrays': listed, **changed}
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'identification.bin').write_bytes(raw)
    (folder / 'identification.json').write_text(json.dumps(sidecar), encoding='utf-8')
    return frf[LO:HI], hashlib.sha256(raw).hexdigest()


def _run(tmp_path, change):
    """A copy of the golden run with its members changed."""
    folder = Path(shutil.copytree(RUN, tmp_path / 'run'))
    members = {name: json.loads((folder / f'{name}.json').read_text(encoding='utf-8'))
               for name in ('run', 'setup', 'table', 'results/identification')}
    change(members)
    for name, value in members.items():
        (folder / f'{name}.json').write_text(json.dumps(value), encoding='utf-8')
    return folder


def test_a_converted_identification_forms_the_same_response(tmp_path):
    frf, digest = save_identification(tmp_path / 'saved')
    model = conv.from_identification(tmp_path / 'saved', RUN, tmp_path / 'model')
    assert am.read(tmp_path / 'model').header == model.header

    formed = model.response()
    assert np.allclose(formed.frf, frf, rtol=1e-9, atol=1e-12)
    assert np.allclose(formed.frf, np.moveaxis(run_folder.read(RUN).results['identification_frf']
                                               .arrays['values'], -1, 0), rtol=1e-9)
    assert formed.measured.all()
    coherence = run_folder.read(RUN).results['identification_coherence'].arrays['values']
    assert np.allclose(model.multiple_coherence(0), np.moveaxis(coherence, -1, 0), atol=1e-9)

    header = model.header
    assert np.allclose(model.frequency, [160, 162, 164, 166])
    assert header['provenance'] == {
        'source': 'SIM', 'made_by': 'converted',
        'measured': {'unix': 1794240000.25, 'utc_offset_s': -25200},
        'run': {'run_uid': 'golden-mimo-random', 'test': 'mimo_random', 'folder': 'mimo_random'},
        'software': header['provenance']['software'],
        'converted_from': {'format': 'hertzforge-mimo-identification/1',
                           'sha256': f'sha256:{digest}', 'setup_hash': 'f0a144cd54830fff'}}
    assert header['identity']['design'] == {'name': 'Bracket'}
    assert 'unit' not in header['identity'] and 'declared' not in header['identity']['setup']
    assert header['storage'] == {'form': 'full', 'full_gauges': [1, 2, 3, 4],
                                 'diagonal_gauges': [], 'timing_level': 0}
    level = header['levels'][0]
    assert not {'asked_db', 'law', 'limit_mask', 'resonances'} & set(level)
    # the log has the drives on from frame 24576 to 135168, the level search included
    assert (level['time_at_level_s'], level['time_basis']) == (27.0, 'measured')
    spectra = np.moveaxis(run_folder.read(RUN).results['identification_drive'].arrays['values'],
                          -1, 0)
    assert np.allclose(np.square(level['drive_rms_v']),
                       np.einsum('lii->i', spectra).real * 2.0)
    assert level['random']['delay'] == {'aligned_s': 323 / 4096, 'applied_s': 0}
    assert 'noise_frames' not in level['random'] and 'noise' in level['random']['matrices']
    # the run states its level as the sum of the mean squares over the reference's, and a
    # model as the mean of the ratios: each from the same figures
    said = run_folder.read(RUN).results['identification'].description['level_db']
    rms, zero = np.array(level['reached']['gauges']), np.array(header['level_reference']['rms'])
    assert 10 * np.log10((rms ** 2).sum() / (zero ** 2).sum()) == pytest.approx(said, abs=1e-9)
    assert level['reached']['overall_db'] == pytest.approx(
        10 * np.log10(np.mean(rms ** 2 / zero ** 2)), abs=1e-12)
    assert header['limits']['response'] == [] and len(header['limits']['drive']) == 8


def test_limit_channels_have_a_response_and_no_autospectrum(tmp_path):
    def change(members):
        channels = members['setup']['resolved']['channels']
        last = channels['controls'].pop()
        channels['limits'] = [{'channel': last['channel'], 'label': last['label'], 'unit': 'g',
                               'ceiling': 0.02, 'abort_margin_db': 3}]
        members['table']['rows'][0].update(node=12, direction='X+', serial_number='A1',
                                           channel_type='acceleration')
    run = _run(tmp_path, change)
    # the reference is of the controls that remain
    path = run / 'results' / 'reference.json'
    reference = run_folder.read(RUN).results['reference'].arrays['values'][:3, :3]
    said = json.loads(path.read_text())
    said['arrays'] = [{**said['arrays'][0], 'shape': [3, 3, 4]}]
    path.write_text(json.dumps(said))
    (run / 'results' / 'reference.bin').write_bytes(np.ascontiguousarray(reference).tobytes())

    frf, _ = save_identification(tmp_path / 'saved', limits=1, noise=False)
    model = conv.from_identification(tmp_path / 'saved', run, tmp_path / 'model', name='Panel',
                                     serial='7')
    assert np.allclose(model.response().frf, frf, rtol=1e-9)
    header = model.header
    assert header['storage']['form'] == 'partial' and header['storage']['full_gauges'] == [1, 2, 3]
    assert [row['role'] for row in model.channels] == ['control'] * 3 + ['limit'] + ['drive'] * 4
    assert header['levels'][0]['reached']['gauges'][3] is None
    assert np.isnan(model.multiple_coherence(0)[:, 3]).all()
    assert 'noise' not in header['levels'][0]['random']['matrices']
    assert header['limits']['response'] == [{'channel': 4, 'statistic': 'psd', 'value': 0.02}]
    assert header['identity']['unit'] == {'serial': '7'}
    row = model.channels[0]
    assert (row['node'], row['direction'], row['quantity']) == (12, 'X+', 'acceleration')
    assert row['sensor'] == {'serial': 'A1'}
    assert row['sensitivity'] == {'mv_per_unit': 100, 'source': 'not_stated'}


def test_a_run_controlled_in_virtual_coordinates_needs_their_units(tmp_path):
    turn = [[0.25, 0.25, 0.25, 0.25], [0.5, -0.5, 0.5, -0.5]]

    def change(members):
        members['setup']['resolved']['space'] = {
            'kind': 'virtual', 'dofs': ['Z', 'RX'], 'drive_transform': None,
            'response_transform': {'rows': 2, 'cols': 4, 'values': [*turn[0], *turn[1]]}}
    run = _run(tmp_path, change)
    path = run / 'results' / 'reference.json'
    said = json.loads(path.read_text())
    said['arrays'] = [{**said['arrays'][0], 'shape': [2, 2, 4]}]
    path.write_text(json.dumps(said))
    values = np.repeat(np.eye(2, dtype=complex)[:, :, None], 4, axis=2)
    (run / 'results' / 'reference.bin').write_bytes(values.tobytes())
    frf, _ = save_identification(tmp_path / 'saved')
    with pytest.raises(ValueError, match='give one each for Z, RX'):
        conv.from_identification(tmp_path / 'saved', run, tmp_path / 'model')
    model = conv.from_identification(tmp_path / 'saved', run, tmp_path / 'model',
                                     quantity_units=['g', 'rad/s^2'])
    assert np.allclose(model.controlled_response(), np.array(turn) @ frf)
    assert model.header['level_reference']['rms'] == pytest.approx([8 ** 0.5] * 2)


def test_an_identification_of_another_setup_or_run_is_refused(tmp_path):
    save_identification(tmp_path / 'other', setup_hash='0000000000000000')
    with pytest.raises(ValueError, match='another setup'):
        conv.from_identification(tmp_path / 'other', RUN, tmp_path / 'model')
    save_identification(tmp_path / 'again', frames=128)
    with pytest.raises(ValueError, match='measured another identification'):
        conv.from_identification(tmp_path / 'again', RUN, tmp_path / 'model')
    save_identification(tmp_path / 'saved')
    loaded = _run(tmp_path, lambda m: m['results/identification'].update(loaded=True))
    with pytest.raises(ValueError, match='did not measure it'):
        conv.from_identification(tmp_path / 'saved', loaded, tmp_path / 'model')
    with pytest.raises(ValueError, match='not a MIMO'):
        conv.from_identification(tmp_path / 'saved', RUN.parent / 'explorer', tmp_path / 'model')
    with pytest.raises(FileNotFoundError, match='no saved identification'):
        conv.from_identification(tmp_path, RUN, tmp_path / 'model')
    assert not (tmp_path / 'model').exists()


def test_a_gauge_with_a_node_and_no_type_is_refused_by_its_number(tmp_path):
    run = _run(tmp_path, lambda m: m['table']['rows'][1].update(
        node=12, direction='X+', channel_type=None))
    save_identification(tmp_path / 'saved')
    with pytest.raises(ValueError, match='channel 2 has a node and no channel type'):
        conv.from_identification(tmp_path / 'saved', run, tmp_path / 'model')


def test_a_log_that_does_not_time_the_drives_gives_a_lower_bound(tmp_path):
    run = _run(tmp_path, lambda m: m['run']['station'].update(experimental=True))
    kept = [line for line in (run / 'log.jsonl').read_text().splitlines(keepends=True)
            if '"to":"gate"' not in line]
    (run / 'log.jsonl').write_text(''.join(kept))
    save_identification(tmp_path / 'saved')
    model = conv.from_identification(tmp_path / 'saved', run, tmp_path / 'model')
    level = model.levels[0]
    assert level['time_at_level_s'] == (1 + 64 * 0.5) * 2048 / 4096
    assert level['time_basis'] == 'from_frames'
    assert model.header['identity']['setup']['station']['experimental'] is True


def test_every_time_in_the_identification_counts():
    def at(frame, before, to):
        return {'frame': frame, 'data': {'from': before, 'to': to}}
    log = [at(0, 'idle', 'sys_id'), at(4096, 'sys_id', 'hold'), {'frame': 5000, 'data': None},
           at(8192, 'hold', 'sys_id'), at(16384, 'sys_id', 'gate')]
    assert conv._time_at_level(5, 0.5, 1024, 4096.0, log) == {'time_at_level_s': 3.0,
                                                              'time_basis': 'measured'}


def test_directions_the_drives_did_not_play_are_recorded():
    drive = np.repeat(np.diag([3.0, 0.0, 1.0]).astype(complex)[None], 4, axis=0)
    drive[2] = np.eye(3)
    floor, held = conv._directions(drive)
    assert floor == {'direction_floor': 3 * 2.0 ** -52}
    assert held['direction_source'].tolist() == [[0, 0, -1], [0, 0, -1], [0, 0, 0], [0, 0, -1]]
    assert np.allclose(np.abs(held['directions'][0]), np.eye(3)[:, [0, 2, 1]])
    assert conv._directions(drive[2:3]) == ({}, {})


# --- a simulated structure ---


def _plant(tmp_path, *, softening=None, **changed):
    """A file of three outputs and two drives on three modes, the last above
    the band driven."""
    plant = ModalPlant(
        name='Example Beam',
        outputs=[PlantRow('1X+', 'acceleration', 'g'), PlantRow('2X+', 'acceleration', 'g'),
                 PlantRow('3Y-', 'force', 'N')],
        drives=[PlantRow('4X+', '', 'V'), PlantRow('5X', '', 'V')],
        frequency=np.array([60.0, 140.0, 900.0]), q=np.array([20.0, 25.0, 30.0]),
        drive_shape=np.array([[1.0, 0.4], [0.5, -0.8], [0.3, 0.3]]),
        output_shape=np.array([[1.0, 0.7, 2.0], [0.6, -0.9, 1.0], [0.2, 0.1, 0.4]]),
        residual=np.array([[0.01, 0.0], [0.0, 0.02], [0.0, 0.0]]),
        band_hz=800.0, softening=softening, **changed)
    path = tmp_path / 'structure.json'
    return plant, path, plant.write(path)


GRID = {'sample_rate': 2048.0, 'frame_length': 2048, 'band_hz': (20.0, 300.0),
        'controls': [1, 2], 'measured_unix': 1.0}


def test_a_linear_structure_gives_one_level_with_its_own_response(tmp_path):
    plant, path, digest = _plant(tmp_path, transport_delay_samples=64, noise_rms=0.01)
    model = conv.from_plant_file(path, tmp_path / 'model', levels=[-6.0], reference_rms=2.0,
                                 **GRID)
    assert am.read(tmp_path / 'model').header == model.header
    f = np.arange(20, 301) * 1.0
    assert np.array_equal(model.frequency, f)
    # `ModalPlant.frf` is another program for the same definition
    assert np.allclose(model.response().frf, plant.frf(f), rtol=1e-10)
    header = model.header
    assert (header['provenance']['source'], header['provenance']['made_by']) == ('SIM', 'computed')
    assert header['provenance']['converted_from'] == {'format': 'hertzforge-plant-file',
                                                      'sha256': f'sha256:{digest}'}
    assert 'run' not in header['provenance']
    level, = model.levels
    assert level['reached']['overall_db'] == pytest.approx(-6.0, abs=1e-9)
    rms = np.array(level['reached']['gauges'][:2])
    assert np.mean(rms ** 2 / 4.0) == pytest.approx(10 ** -0.6)
    assert level['random']['delay']['aligned_s'] == 64 / 2048
    # white noise of 0.01 rms, over 1024 Hz
    held = model.matrices(0)
    assert np.allclose(held.noise_autospectra, 1e-4 / 1024.0)
    # the drive's rms is its flat spectrum's
    assert level['drive_rms_v'][0] ** 2 == pytest.approx(held.drive[0, 0, 0].real * len(f))
    assert [entry['mode'] for entry in level['resonances']] == [1, 2]
    assert [entry['f_hz'] for entry in level['resonances']] == [60.0, 140.0]
    assert level['resonances'][0]['damping_ratio'] == 1 / 40
    near = held.autospectra[(f >= 58.5) & (f <= 61.5)]
    assert level['resonances'][0]['peak_response'] == near.max(axis=0).tolist()
    rows = model.channels
    assert [row['role'] for row in rows] == ['control', 'control', 'monitor', 'drive', 'drive']
    assert (rows[2]['node'], rows[2]['direction'], rows[2]['units']) == (3, 'Y-', 'N')
    assert 'node' not in rows[4]  # `5X` has no sign, which a row's direction needs
    with pytest.raises(ValueError, match='linear'):
        conv.from_plant_file(path, tmp_path / 'other', levels=[-6.0, 0.0], **GRID)


def test_a_softening_structures_resonances_fall_as_the_file_says(tmp_path):
    fraction = 0.1
    soft = Softening(modes=np.array([0]), reference_rms=np.array([2e-5]), fraction=fraction)
    plant, path, _ = _plant(tmp_path, softening=soft, noise_rms=0.0)
    asked = [-60.0, -12.0, 0.0, 40.0]
    model = conv.from_plant_file(path, tmp_path / 'model', levels=asked, **GRID)
    assert [level['asked_db'] for level in model.levels] == asked
    assert np.allclose([model.overall_db(i) for i in range(4)], asked, atol=1e-8)
    moved = [level['resonances'][0]['f_hz'] for level in model.levels]
    # far under its reference it has not moved, and far over it is down the whole fraction
    assert moved[0] == pytest.approx(60.0, abs=1e-3)
    assert moved[3] == pytest.approx(54.0, abs=1e-2)
    assert moved[0] > moved[1] > moved[2] > moved[3]
    assert all(level['resonances'][1]['f_hz'] == 140.0 for level in model.levels)
    f = model.frequency
    s = 2j * np.pi * f
    for i, f_n in enumerate(moved):
        # the frequency is the rule's at the displacement the level's own drive gives
        w = 2 * np.pi * f_n
        x = 1 / (s ** 2 + s * w / 20.0 + w ** 2)
        shape = plant.drive_shape[0]
        drive = model.matrices(i).drive
        r2 = (np.abs(x) ** 2 * np.einsum('i,lij,j->l', shape, drive, shape).real).sum() / 4e-10
        assert f_n == pytest.approx(60.0 * (1 - fraction * r2 / (1 + r2)), rel=1e-9)
        plant.frequency[0] = f_n
        assert np.allclose(model.response(i).frf, plant.frf(f), rtol=1e-9)
    assert model.highest_level() == 3
    assert 'noise' not in model.levels[0]['random']['matrices']


def test_an_frf_structure_gives_its_own_lines(tmp_path):
    rng = np.random.default_rng(3)
    matrix = rng.normal(size=(200, 2, 1)) + 1j * rng.normal(size=(200, 2, 1))
    plant = FrfPlant(name='Measured', outputs=[PlantRow('1X+', 'acceleration', 'g'),
                                               PlantRow('2X+', 'acceleration', 'g')],
                     drives=[PlantRow('9Z+', '', 'V')], matrix=matrix, df_hz=2.0)
    plant.write(tmp_path / 'frf.json')
    model = conv.from_plant_file(tmp_path / 'frf.json', tmp_path / 'model', sample_rate=1024.0,
                                 frame_length=512, band_hz=(10.0, 100.0))
    assert np.allclose(model.response().frf, matrix[5:51], rtol=1e-10)
    assert 'resonances' not in model.levels[0]
    assert [row['role'] for row in model.gauges] == ['control', 'control']


def test_many_monitors_keep_only_their_autospectra(tmp_path):
    n = 30
    rng = np.random.default_rng(4)
    ModalPlant(name='Panel', outputs=[PlantRow(f'{k + 1}Z+', 'acceleration', 'g')
                                      for k in range(n)],
               drives=[PlantRow('90Z+', '', 'V')], frequency=np.array([50.0]),
               q=np.array([10.0]), drive_shape=np.ones((1, 1)),
               output_shape=rng.normal(size=(1, n)), residual=np.zeros((n, 1))
               ).write(tmp_path / 'panel.json')
    model = conv.from_plant_file(tmp_path / 'panel.json', tmp_path / 'model', **GRID)
    storage = model.header['storage']
    assert storage['form'] == 'partial' and storage['full_gauges'] == [1, 2]
    assert storage['diagonal_gauges'] == list(range(3, n + 1))
    held = model.matrices(0)
    assert held.response.shape[1:] == (2, 2) and np.isfinite(held.autospectra).all()
    assert (model.multiple_coherence(0) > 0.0).all()


def test_the_feedthrough_and_the_default_mode_are_the_simulators(tmp_path):
    """What the analysis side's own plants never write: the files' defaults, by
    the formulas of `docs/plant-file.md`."""
    said = {'kind': 'modal', 'outputs': [{'dof': '1X+', 'unit': 'g'}],
            'drives': [{'dof': '2X+', 'unit': 'V'}],
            'modes': [{'f_hz': 50.0, 'q': 8.0, 'drive_shape': [2.0], 'output_shape': [0.5]}]}
    (tmp_path / 'Bar.json').write_text(json.dumps(said))
    model = conv.from_plant_file(tmp_path / 'Bar.json', tmp_path / 'model', sample_rate=512.0,
                                 frame_length=512, band_hz=(10.0, 100.0))
    assert model.header['identity']['design']['name'] == 'Bar'
    at = model.response().frf[40, 0, 0]  # 50 Hz: the peak is Q, and 0.001 is fed through
    assert at == pytest.approx(8.0 + 0.001)
    assert model.matrices(0).noise_autospectra[0, 0] == pytest.approx(1e-8 / 256)


@pytest.mark.parametrize('change, message', [
    ({'colour': 1}, 'has no "colour"'),
    ({'kind': 'jointed'}, 'jointed'),
    ({'drives': []}, 'needs "drives"'),
    ({'residual': [1.0]}, '"residual" has 1 values'),
    ({'noise_rms': -1}, 'below zero'),
    ({'transport_delay_samples': 1.5}, 'whole number'),
    ({'discretization': {'kind': 'biquad'}, 'softening': {
        'modes': [0], 'reference_rms': [1.0], 'fraction': 0.1}}, 'needs the fitted'),
    ({'softening': {'modes': [3], 'reference_rms': [1.0], 'fraction': 0.1}}, '0 to 2'),
    ({'softening': {'modes': [0], 'reference_rms': [0.0], 'fraction': 0.1}}, 'positive'),
])
def test_a_plant_file_the_format_does_not_take_is_refused(tmp_path, change, message):
    _, path, _ = _plant(tmp_path)
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    with pytest.raises(ValueError, match=message):
        conv.from_plant_file(path, tmp_path / 'model', **GRID)
    assert not (tmp_path / 'model').exists()


@pytest.mark.parametrize('change, message', [
    ({'band_hz': (20.0, 2000.0)}, 'holds no lines'),
    ({'band_hz': (0.0, 100.0)}, 'holds no lines'),
    ({'controls': [1, 4]}, '1 to 3'),
    ({'controls': None}, 'in N, g'),
    ({'reference_rms': [1.0]}, 'one above zero, or 2'),
    ({'levels': []}, 'at least one'),
    ({'levels': [-200.0]}, "under the structure's own noise"),
    ({'frames': 0}, 'frames'),
])
def test_an_export_asked_for_wrongly_is_refused(tmp_path, change, message):
    _, path, _ = _plant(tmp_path)
    with pytest.raises(ValueError, match=message):
        conv.from_plant_file(path, tmp_path / 'model', **{**GRID, **change})
