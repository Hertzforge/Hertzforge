"""Write the golden files of the article model, all under `schema/golden/`:

    python schema/make_golden_article_model.py

- `article_model/` is the worked example of `docs/article-model.md`: two drives,
  three gauges and two levels of an invented structure with one resonance, which
  falls from 96 Hz to 94 Hz between the levels. Level 0 drives both directions
  alike. Level 1 drives one and leaves the other 40 dB down, where the structure
  answers differently on purpose (`WEAK_ERROR`), so a reader that takes the whole
  of level 1 from level 1's own matrices gets a wrong answer; the right one
  carries that direction from level 0. Level 1 lags level 0 by a quarter of a
  sample.
- `article_model_partial/` holds what the example does not: partial storage, a
  gauge with no autospectrum, both transformations, a limit that varies with
  frequency, a sine and a pulse level, and directions no level measured. Drive 3
  is silent at level 0 above line `KNOWN`, so what the later levels can carry
  from it is only part of what they need.
- `article_model_climb/` is the example with the record of the climb that made it.
- `model_ledger.json` is the example's check ledger.
- `canonical_json.json` holds canonical forms, and texts that have none.
- `article_model_bad.json` lists models every reader refuses, and a few that only a
  writer does.

Every matrix is formed from a known response (`truth`, `truth3`), so a reader's
answer can be checked against it, and every response matrix is one a structure
could give. The delays and their strengths are stated and not fitted; the
readings and the ledger's entries are invented figures.

`tests/test_article_model_schema.py` checks the committed files against this
script and against the format's rules.
"""

from __future__ import annotations

import hashlib
import json
import math
import pathlib
import struct

import numpy as np

GOLDEN = pathlib.Path(__file__).resolve().parent / 'golden'
MAGIC = b'HFMDL01\0'
#: the most objects and lists that may be inside one another, the outermost counted
DEEPEST = 128

RATE, FRAME, LO, HI = 1024.0, 128, 3, 23
DF = RATE / FRAME
F = DF * np.arange(LO, HI)
DELAY = 1.0 / 4096.0
MODES = ((96.0, 0.08), (94.0, 0.085))
#: g per volt at each gauge from each drive, before the resonance's own shape
GAINS = np.array([[1.0, 0.6], [0.5, -0.4], [0.3, 0.8]])
STATIC = np.array([[0.05, 0.02], [0.03, 0.04j], [0.01, -0.03]])
NOISE = (1e-8, 2e-8, 1e-8)
POWER = (1.25e-4, 1.52e-3)
WEAK_POWER = 1e-4
WEAK_ERROR = np.array([0.7, -0.5j, 0.4])
#: the drive directions of level 1, one to a column, the strongest first
DIRECTIONS = np.array([[0.8, -0.6], [0.6j, 0.8j]])


def truth(level: int) -> np.ndarray:
    """The structure's response at a level, lines by gauges by drives."""
    f0, zeta = MODES[level]
    shape = -F**2 / (f0**2 - F**2 + 2j * zeta * f0 * F)
    return GAINS * shape[:, None, None] + STATIC


def canonical(value, inside: int = 0) -> bytes:
    """A parsed JSON value in the canonical form of `docs/article-model.md`; `inside`
    counts the objects and lists around it."""
    if value is None or isinstance(value, bool):
        return json.dumps(value).encode()
    if isinstance(value, (int, float)):
        number = float(value)
        if not abs(number) < 2**53:
            raise ValueError(f'{value} is not finite, or too large to be exact')
        return b'#' + struct.pack('>d', number + 0.0).hex().encode()
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).encode('utf-8')
    inside += 1
    if inside > DEEPEST:
        raise ValueError(f'the values are nested more than {DEEPEST} deep')
    if isinstance(value, list):
        return b'[' + b','.join(canonical(item, inside) for item in value) + b']'
    return b'{' + b','.join(canonical(key) + b':' + canonical(value[key], inside)
                            for key in sorted(value)) + b'}'


def content_hash(header: dict) -> str:
    """The header's content hash, taken over every member but the hash itself."""
    covered = {key: value for key, value in header.items() if key != 'content_hash'}
    return 'sha256:' + hashlib.sha256(canonical(covered)).hexdigest()


def text(value, indent: int = 0) -> str:
    """JSON with a value kept on one line where it fits, so the example in the
    guide can be the file itself."""
    line = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, (dict, list)) or len(line) + indent <= 92:
        return line
    pad = ' ' * (indent + 2)
    if isinstance(value, dict):
        rows = [f'{pad}{json.dumps(k)}: {text(v, indent + 2)}' for k, v in value.items()]
        return '{\n' + ',\n'.join(rows) + '\n' + ' ' * indent + '}'
    rows = [pad + text(v, indent + 2) for v in value]
    return '[\n' + ',\n'.join(rows) + '\n' + ' ' * indent + ']'


class Blocks:
    """The block file as it is put together."""

    def __init__(self) -> None:
        self.data = bytearray(MAGIC)

    def add(self, values: np.ndarray, dtype: str) -> dict:
        raw = np.asarray(values).astype('<' + dtype).tobytes()
        at = {'dtype': dtype, 'shape': list(np.shape(values)), 'offset': len(self.data),
              'length': len(raw)}
        self.data += raw + bytes(-len(raw) % 8)
        return at


def upper(matrix: np.ndarray) -> np.ndarray:
    """The upper triangle of each line, row by row."""
    rows, columns = np.triu_indices(matrix.shape[-1])
    return matrix[:, rows, columns]


def hermitian(matrix: np.ndarray) -> np.ndarray:
    """The matrix with rounding taken out: its diagonal is exactly real."""
    return (matrix + np.conj(np.swapaxes(matrix, -1, -2))) / 2


def figure(value: float) -> float:
    return float(f'{value:.6g}')


def gauge(channel, label, node, direction, role, serial):
    return {'channel': channel, 'label': label, 'node': node, 'direction': direction,
            'role': role, 'quantity': 'acceleration', 'units': 'g', 'polarity': 'positive',
            'sensor': {'serial': serial},
            'sensitivity': {'mv_per_unit': 100, 'source': 'entered'}}


def model() -> tuple[dict, bytes]:
    """The header and the block file."""
    blocks = Blocks()
    herm = np.conj(np.swapaxes(DIRECTIONS, 0, 1))
    noise = np.broadcast_to(np.diag(NOISE).astype(complex), (len(F), 3, 3))
    drives = (POWER[0] * np.eye(2, dtype=complex),
              hermitian(DIRECTIONS @ np.diag([POWER[1], POWER[1] * WEAK_POWER]) @ herm))
    levels, noise_at = [], None
    reference_rms = 2.0
    for k, drive in enumerate(drives):
        h = truth(k) + k * np.outer(WEAK_ERROR, herm[1])
        response = hermitian(h @ drive @ np.conj(np.swapaxes(h, 1, 2)) + noise)
        cross = h @ drive
        if k == 1:
            cross = cross * np.exp(-2j * np.pi * F * DELAY)[:, None, None]
        power = np.real(np.einsum('lii->li', response))
        rms = np.sqrt(DF * power.sum(axis=0))
        matrices = {'response': blocks.add(upper(response), 'c16'),
                    'drive': blocks.add(upper(np.broadcast_to(drive, (len(F), 2, 2))), 'c16'),
                    'cross': blocks.add(cross, 'c16')}
        noise_at = noise_at or blocks.add(upper(noise), 'c16')
        matrices['noise'] = dict(noise_at)
        f0, zeta = MODES[k]
        near = np.abs(F - f0) <= zeta * f0
        level = {
            'reached': {'statistic': 'band_rms', 'gauges': [figure(v) for v in rms],
                        'overall_db': figure(20 * math.log10(rms[0] / reference_rms))},
            'signal': {'kind': 'random_survey'},
            'drive_rms_v': [figure(math.sqrt(DF * len(F) * drive[i, i].real)) for i in (0, 1)],
            'time_at_level_s': 4.125, 'time_basis': 'measured',
            'resonances': [{'mode': 1, 'f_hz': f0, 'damping_ratio': zeta,
                            'peak_response': [figure(v) for v in power[near].max(axis=0)]}],
            'random': {'frames': 64, 'noise_frames': 32, 'overlap': 0.5, 'window': 'hann',
                       'delay': {'aligned_s': 0.03125, 'applied_s': 0},
                       'matrices': matrices}}
        if k == 1:
            asked = -6.0
            flat = reference_rms**2 / (DF * len(F)) * 10 ** (asked / 10)
            level = {'reached': level.pop('reached'), 'asked_db': asked, **level}
            level['signal'] = {'kind': 'random_shaped',
                               'shaped_to': 'Series envelope, 6 dB down',
                               'spectrum': blocks.add(np.full((len(F), 1), flat), 'f8')}
            level['law'] = {'id': 'pinv_closed', 'name': 'pseudo-inverse, closed loop',
                            'version': '1.1.0', 'params': {}}
            level['random']['delay'] = {'aligned_s': 0.03125, 'fitted_s': DELAY,
                                        'strength': 0.998, 'applied_s': DELAY}
            level['random']['direction_floor'] = 0.001
            matrices['directions'] = blocks.add(np.broadcast_to(DIRECTIONS, (len(F), 2, 2)), 'c16')
            matrices['direction_source'] = blocks.add(np.tile([1, 0], (len(F), 1)), 'i4')
        mask = np.zeros((len(F), 3), dtype=int)
        mask[near, 0] = k
        level['limit_mask'] = blocks.add(mask, 'u1')
        levels.append(level)

    raw = bytes(blocks.data)
    header = {
        'format': 'hertzforge-article-model/1', 'format_minor': 0, 'content_hash': '',
        'binary': {'file': 'model.bin', 'bytes': len(raw),
                   'sha256': 'sha256:' + hashlib.sha256(raw).hexdigest()},
        'convention': 'G = E[X X^H] per line',
        'identity': {
            'design': {'name': 'Example Bracket', 'part_number': 'EB-100', 'revision': 'A'},
            'unit': {'serial': '001'},
            'setup': {
                'channels': [
                    gauge(1, 'Base', 201, 'Z+', 'control', 'A1'),
                    gauge(2, 'Arm', 102, 'X+', 'limit', 'A2'),
                    gauge(3, 'Tip', 103, 'Y+', 'monitor', 'A3'),
                    {'channel': 4, 'label': 'Shaker 1', 'node': 201, 'direction': 'Z+',
                     'role': 'drive', 'units': 'V'},
                    {'channel': 5, 'label': 'Shaker 2', 'node': 202, 'direction': 'Z+',
                     'role': 'drive', 'units': 'V'}],
                'station': {'kind': 'sim', 'devices': []},
                'declared': {
                    'fixture': {'name': 'Example Plate'},
                    'mounting': {'fasteners': 'Four M8', 'torque': '20 N m',
                                 'orientation': 'Upright'},
                    'amplifier_gains': [{'channel': 4, 'setting': '20 dB'},
                                        {'channel': 5, 'setting': '20 dB'}]}}},
        'provenance': {
            'source': 'SIM', 'made_by': 'model_finder',
            'measured': {'unix': 1798000000, 'utc_offset_s': 0},
            'run': {'run_uid': 'golden-article-model', 'test': 'model_finder'},
            'software': {'version': '0.0.0'}},
        'grid': {'df_hz': DF, 'lines': FRAME // 2 + 1, 'band': [LO, HI], 'sample_rate_hz': RATE,
                 'frame_length': FRAME},
        'storage': {'form': 'full', 'full_gauges': [1, 2, 3], 'diagonal_gauges': [],
                    'timing_level': 0},
        'level_reference': {'description': 'Highest response the series asks for',
                            'rms': [reference_rms]},
        'levels': levels,
        'limits': {
            'response': [{'channel': 2, 'statistic': 'psd', 'value': 0.012}],
            'drive': [{'channel': c, 'statistic': 'band_rms', 'value': 2} for c in (4, 5)]},
        'station_limits': [{'channel': c, 'source': 'entered', 'voltage_peak_v': 10,
                            'force_random_rms_n': 300, 'velocity_peak_m_per_s': 1.5,
                            'stroke_peak_to_peak_m': 0.025} for c in (4, 5)],
        'surveys': {
            'reference_level': 0,
            'opening': [{'started': {'unix': 1798000000}, 'time_at_level_s': 4.125, 'level': 0},
                        {'started': {'unix': 1798000010}, 'time_at_level_s': 4.125}],
            'repeat_reading': reading(0.012, 0.021, 96.0),
            'gates': {'current_below': 0.063, 'changed_above': 0.147, 'basis': 'repeat'},
            'closing': {'started': {'unix': 1798000040}, 'time_at_level_s': 4.125},
            'closing_reading': reading(0.014, 0.025, 96.0)},
        'validity': {'band': [LO, HI],
                     'highest': {'overall_db': levels[1]['reached']['overall_db'],
                                 'gauges': [max(a, b) for a, b in
                                            zip(levels[0]['reached']['gauges'],
                                                levels[1]['reached']['gauges'], strict=True)]}}}
    header['content_hash'] = content_hash(header)
    return header, raw


def reading(median: float, worst: float, after: float) -> dict:
    """A check's four parts, for the example's one resonance."""
    before, zeta = MODES[0]
    return {'method': 'example/1', 'whole_band_median': median,
            'worst_third_octave': {'center_hz': 100, 'value': worst},
            'resonance_shifts': [{
                'mode': 1, 'f_before_hz': before, 'f_after_hz': after,
                'shift_percent': figure(100 * (after - before) / before),
                'shift_bandwidths': figure((after - before) / (2 * zeta * before))}],
            'resonances_appeared': [], 'resonances_gone': [],
            'significant_line_fraction': 0.05 if after == before else 0.4}


def setup_hash(setup: dict) -> str:
    """What a ledger entry names a setup by."""
    named = {key: setup[key] for key in ('channels', 'station')}
    return 'sha256:' + hashlib.sha256(canonical(named)).hexdigest()


def ledger(header: dict) -> dict:
    """The model's ledger: its own two checks, then one before a test that read a
    drift, after which the test ran its own ladder, then one on another unit, which
    says nothing of the model's own."""
    gates = {'current_below': 0.063, 'changed_above': 0.147, 'basis': 'repeat'}

    def entry(seq, unix, kind, run, test, read, verdict, sorting, action):
        return {'seq': seq, 'time': {'unix': unix}, 'kind': kind, 'source': 'SIM',
                'run': {'run_uid': run, 'test': test},
                'checked': {'unit_serial': '001',
                            'setup_sha256': setup_hash(header['identity']['setup'])},
                'setup': 'same', 'time_at_level_s': 4.125,
                'drive_rms_v': [0.141421, 0.141421], 'reading': read, 'gates': gates,
                'verdict': verdict, 'sorting': sorting, 'action': action}

    own = ('golden-article-model', 'model_finder')
    other = entry(4, 1798172800, 'before_test', 'golden-other-unit', 'mimo_random',
                  {**reading(0.08, 0.19, 96.0), 'resonances_appeared': [{'f_hz': 150}]},
                  'compared_only', [{'pattern': 'resonance_appeared'}], {'kind': 'ladder_run'})
    other['checked']['unit_serial'] = '002'
    other['setup'] = 'other_unit'
    # one entry with the optional members a check can give, the others without
    drifted = reading(0.03, 0.09, 95.4)
    drifted['resonance_shifts'][0].update(peak_change_db=-0.2, damping_before=0.08,
                                          damping_after=0.081, moved=True)
    drifted.update(worst_gauge={'channel': 3, 'center_hz': 100, 'value': 0.12},
                   gauges_not_judged=[2])
    out = {
        'format': 'hertzforge-model-ledger/1', 'format_minor': 0, 'model': header['content_hash'],
        'entries': [
            entry(1, 1798000014, 'opening_repeat', *own, reading(0.012, 0.021, 96.0),
                  'current', [], {'kind': 'recorded'}),
            entry(2, 1798000044, 'closing', *own, reading(0.014, 0.025, 96.0),
                  'current', [], {'kind': 'recorded'}),
            entry(3, 1798086400, 'before_test', 'golden-later-test', 'mimo_random',
                  drifted, 'drifted',
                  [{'pattern': 'resonance_moved', 'modes': [1],
                    'gauges': [{'channel': 1, 'node': 201, 'direction': 'Z+'},
                               {'channel': 3, 'node': 103, 'direction': 'Y+'}]},
                   {'pattern': 'gauge_not_judged', 'gauges': [
                       {'channel': 2, 'node': 102, 'direction': 'X+'}]}],
                  {'kind': 'ladder_run', 'child_model': 'sha256:' + '0' * 64}),
            other]}
    out['entries'][2].update(worst_band_noise=0.011, extent={
        'kind': 'one_band', 'first_center_hz': 100, 'last_center_hz': 100})
    return out


#: the partial model: its lines from `KNOWN` on were never driven by drive 3 alone
KNOWN = 10
MODES3 = (96.0, 95.0, 94.0, 94.0, 94.0)
GAINS3 = np.array([[1.0, 0.6, 0.2], [0.5, -0.4, 0.7], [0.3, 0.8, -0.5],
                   [0.2, 0.1, 0.9], [0.4, -0.7, 0.3], [0.6, 0.2, 0.1]])
STATIC3 = np.array([[0.05, 0.02, 0.01j], [0.03, 0.04j, 0.02], [0.01, -0.03, 0.05],
                    [0.02j, 0.01, 0.03], [0.04, 0.02, -0.01], [0.01, 0.05j, 0.02]])
TO_QUANTITIES = np.array([[1 / 3, 1 / 3, 1 / 3], [0.5, 0, -0.5]])
#: the two virtual drives: drive 1, and drives 2 and 3 together
FROM_VIRTUAL = np.array([[1, 0], [0, 0.5**0.5], [0, 0.5**0.5]])
#: the directions levels 1 and 2 play, one to a column: both inside the virtual
#: drives, and the one neither can reach
PLAYED = np.column_stack([FROM_VIRTUAL @ [0.8, 0.6], FROM_VIRTUAL @ [-0.6, 0.8],
                          [0, 0.5**0.5, -(0.5**0.5)]])


def truth3(level: int, f: np.ndarray = F) -> np.ndarray:
    """The partial model's structure at a level, frequencies by gauges by drives."""
    f0, zeta = MODES3[level], 0.08
    shape = -f**2 / (f0**2 - f**2 + 2j * zeta * f0 * f)
    return GAINS3 * shape[:, None, None] + STATIC3


def partial_model() -> tuple[dict, bytes]:
    """The header and the block file of `article_model_partial/`."""
    blocks = Blocks()
    lines, eye, late = len(F), np.eye(3), np.arange(len(F)) >= KNOWN
    survey = np.tile(1.2e-4 * eye, (lines, 1, 1))
    survey[late, 2, 2] = 0
    level_directions = (eye, PLAYED, PLAYED[:, [1, 0, 2]])
    drives = [survey] + [
        np.tile(hermitian(v @ np.diag([1e-3, 1e-7, 0]) @ v.T), (lines, 1, 1))
        for v in level_directions[1:]]
    sources = (([0, 0, 0], [0, 0, -1]), ([1, 0, 0], [1, -1, -1]), ([2, 1, 1], [2, 1, -1]))
    noise = np.diag([1e-8, 2e-8, 1e-8, 3e-8, 1e-8, 1e-8])
    reference_rms = [2.0, 1.0]
    floor = 0.001
    levels = []
    for k, drive in enumerate(drives):
        h = truth3(k)
        response = hermitian(h @ drive @ np.conj(np.swapaxes(h, 1, 2)) + noise)
        delay = DELAY if k else 0.0
        cross = (h @ drive) * np.exp(-2j * np.pi * F * delay)[:, None, None]
        rms = np.sqrt(DF * np.real(np.einsum('lii->i', response)))
        quantities = TO_QUANTITIES @ response[:, :3, :3] @ TO_QUANTITIES.T
        ratio = DF * np.real(np.einsum('lii->i', quantities)) / np.square(reference_rms)
        source = np.where(late[:, None], sources[k][1], sources[k][0])
        signal = {'kind': 'random_survey', 'seed': '1234', 'peak_factor': 4, 'ramp_s': 0.5}
        if k:
            flat = np.square(reference_rms) / (DF * lines) * 10 ** -0.6
            signal = {'kind': 'random_shaped', 'shaped_to': 'Series envelope, 6 dB down',
                      'spectrum': blocks.add(np.tile(flat, (lines, 1)), 'f8')}
        fitted = [{}, {'fitted_s': DELAY, 'strength': 0.99},
                  {'fitted_s': DELAY * 1.25, 'strength': 0.95}][k]
        level = {
            'reached': {'statistic': 'band_rms',
                        'gauges': [*(figure(v) for v in rms[:5]), None],
                        'overall_db': figure(10 * math.log10(ratio.mean()))},
            'signal': signal,
            'drive_rms_v': [figure(v) for v in np.sqrt(DF * np.einsum('lii->i', drive))],
            'time_at_level_s': 4.125, 'time_basis': 'from_frames',
            'random': {
                'frames': 64, 'overlap': 0.5, 'window': 'hann',
                'delay': {'aligned_s': 0, **fitted, 'applied_s': delay},
                'direction_floor': floor,
                'matrices': {
                    'response': blocks.add(upper(response[:, :4, :4]), 'c16'),
                    'response_diagonal': blocks.add(np.real(response[:, 4:5, 4]), 'f8'),
                    'drive': blocks.add(upper(drive), 'c16'),
                    'cross': blocks.add(cross, 'c16'),
                    'directions': blocks.add(np.tile(level_directions[k], (lines, 1, 1)), 'c16'),
                    'direction_source': blocks.add(source, 'i4')}}}
        if k == 2:
            level['limit_mask'] = blocks.add(np.abs(F[:, None] - 96) < 9, 'u1')
        levels.append(level)

    f = np.linspace(80, 112, 9)
    lag = np.exp(-2j * np.pi * f * DELAY)
    sine = truth3(3, f)[:, :, 0] * (0.1 * lag)[:, None]
    levels.append({
        'reached': {'statistic': 'sine_amplitude',
                    'gauges': [figure(v) for v in np.abs(sine).max(axis=0)]},
        'signal': {'kind': 'sine_detail'},
        'drive_rms_v': [0.0707107, 0, 0], 'time_at_level_s': 16, 'time_basis': 'measured',
        'delay': {'aligned_s': 0, 'fitted_s': DELAY, 'strength': 0.999, 'applied_s': DELAY},
        'sine_windows': [{
            'f_low_hz': 80, 'f_high_hz': 112, 'drive': 7, 'sweep_rate_hz_per_s': 2,
            'frequency': blocks.add(f, 'f8'), 'response': blocks.add(sine, 'c16'),
            'drive_voltage': blocks.add(np.full(len(f), 0.1), 'c16')}]})

    record, count = 256, 2
    df = RATE / record
    f = df * np.arange(33)
    drive = np.zeros((count, len(f), 3), dtype=complex)
    drive[:, :, 1] = np.array([[1], [-1]]) * 0.004 * np.exp(-(f / 60) ** 2)
    spectra = np.einsum('lij,plj->pli', truth3(4, f), drive)
    spectra *= np.exp(-2j * np.pi * f * DELAY)[None, :, None]
    peaks = np.abs(np.fft.irfft(spectra, record, axis=1) * RATE).max(axis=1)
    volts = np.fft.irfft(drive, record, axis=1) * RATE
    levels.append({
        'reached': {'statistic': 'pulse_peak', 'gauges': [figure(v) for v in peaks.max(axis=0)]},
        'signal': {'kind': 'pulse'},
        'drive_rms_v': [figure(v) for v in np.sqrt(np.square(volts).mean(axis=(0, 1)))],
        'time_at_level_s': count * record / RATE, 'time_basis': 'measured',
        'delay': {'aligned_s': 0, 'applied_s': DELAY},
        'pulse': {
            'shape': 'Gaussian', 'duration_s': 0.01, 'count': count, 'polarity': 'alternating',
            'sample_rate_hz': RATE, 'record_length': record, 'df_hz': df,
            'peaks': blocks.add(peaks, 'f8'), 'response_spectra': blocks.add(spectra, 'c16'),
            'drive_spectra': blocks.add(drive, 'c16')}})

    limit = np.where(np.abs(F - 96) < 20, 0.05, np.nan)
    limits = {'response': [{'channel': 4, 'statistic': 'psd', 'spectrum': blocks.add(limit, 'f8')}],
              'drive': []}
    transformations = {
        'response': {'rows': ['Z', 'RY'], 'units': ['g', 'g'], 'columns': [1, 2, 3],
                     'values': blocks.add(TO_QUANTITIES[None], 'c16')},
        'drive': {'rows': [7, 8, 9], 'columns': ['Z', 'RY'],
                  'values': blocks.add(FROM_VIRTUAL[None], 'c16')}}
    roles = ('control', 'control', 'control', 'limit', 'monitor', 'monitor')
    raw = bytes(blocks.data)
    header = {
        'format': 'hertzforge-article-model/1', 'format_minor': 0, 'content_hash': '',
        'binary': {'file': 'model.bin', 'bytes': len(raw),
                   'sha256': 'sha256:' + hashlib.sha256(raw).hexdigest()},
        'convention': 'G = E[X X^H] per line',
        'identity': {
            'design': {'name': 'Example Frame'},
            'setup': {
                'channels': [
                    *(gauge(c, f'Gauge {c}', 100 + c, 'Z+', role, f'B{c}')
                      for c, role in enumerate(roles, 1)),
                    *({'channel': c, 'label': f'Shaker {c - 6}', 'node': 194 + c,
                       'direction': 'Z+', 'role': 'drive', 'units': 'V'} for c in (7, 8, 9))],
                'station': {'kind': 'sim', 'devices': []},
                'transformations': transformations}},
        'provenance': {
            'source': 'SIM', 'made_by': 'stored_from_test',
            'measured': {'unix': 1798000000},
            'run': {'run_uid': 'golden-article-model-partial', 'test': 'mimo_random'},
            'software': {'version': '0.0.0'}},
        'grid': {'df_hz': DF, 'lines': FRAME // 2 + 1, 'band': [LO, HI], 'sample_rate_hz': RATE,
                 'frame_length': FRAME},
        'storage': {'form': 'partial', 'full_gauges': [1, 2, 3, 4], 'diagonal_gauges': [5],
                    'timing_level': 0},
        'level_reference': {'description': 'The test reference', 'rms': reference_rms},
        'levels': levels,
        'limits': limits,
        'surveys': {'reference_level': 0,
                    'gates': {'current_below': 0.05, 'changed_above': 0.1, 'basis': 'floor'}},
        'validity': {
            'band': [LO + 1, HI - 1],
            'highest': {
                'overall_db': max(at['reached']['overall_db'] for at in levels[:3]),
                'gauges': [*(max(at['reached']['gauges'][i] for at in levels[:3])
                             for i in range(5)), None]}}}
    header['content_hash'] = content_hash(header)
    return header, raw


CANONICAL = (
    '{"b": [1, 0.1, -0.0, 1e-7, null, true], "a": {"é": "line\\n\\"q\\" \\\\ /"}}',
    '[9007199254740991, -9007199254740991, 5, 5.0, 5e0]',
    '[5e-324, 2.2250738585072011e-308, 1e-400]',
    '"\\u0000\\u0001\\b\\t\\n\\u000b\\f\\r\\u001f\\u007f\\u00e9\\/"',
    '{"\\ud800\\udc00": 1, "\\uffff": 2, "B": 3, "a": 4, "": 5}',
    '[' * DEEPEST + '1' + ']' * DEEPEST,
)
NO_CANONICAL = (
    ('a whole number of 2^53 or more', '[9007199254740992]'),
    ('a whole number that rounds to 2^53', '[9007199254740993]'),
    ('the same, spelled as a decimal', '[-9007199254740992.0]'),
    ('a number too large to be exact', '[1e300]'),
    ('a number that is not finite as a float64', '[1e400]'),
    ('a word that is not JSON', '[NaN]'),
    ('a name twice in one object', '{"a": 1, "a": 1}'),
    ('a name twice, spelled two ways', '{"a": 1, "\\u0061": 1}'),
    ('half of a surrogate pair', '["\\ud800"]'),
    ('lists nested one deeper than the format takes', '[' * (DEEPEST + 1) + ']' * (DEEPEST + 1)),
)


def climb_model() -> tuple[dict, bytes]:
    """The first model with the record of the climb that reached its levels."""
    header, raw = model()
    blocks = Blocks()
    blocks.data = bytearray(raw)
    shaped = np.zeros((len(F), 4), dtype=np.uint8)
    shaped[4:7, 1] = 1
    shaped[9, 3] = 1
    header['format_minor'] = 1
    header['climb'] = {
        'ceiling_share': 0.75, 'ladder_db': [-6, -3], 'exposure_budget_s': 120,
        'protections': {
            'measured_limit': {'false_cut': 0.01, 'cut_db': 2, 'hold_db': 1,
                               'early_db': 2.5, 'move_shift': 0.02, 'move_db': 3,
                               'quick_db': 3, 'frame_db': 5},
            'widened_dips': {'shift': 0.02, 'slack_db': 3}, 'growth_cap_db': 3},
        'bursts': [
            {'asked_db': -6, 'kind': 'ladder', 'outcome': 'completed', 'stage_db': 0, 'level': 1,
             'worst': {'channel': 2, 'f_hz': 96, 'over_db': -4.5, 'frames': 64},
             'shaped': blocks.add(shaped, 'u1'),
             'verdict': {'step': 'smooth', 'error_db': [2.25]}},
            {'asked_db': -6, 'kind': 'retry', 'outcome': 'held', 'stage_db': -3,
             'over_limit': {'time_s': 0.5, 'exponents': [4, 8], 'equivalent_s': [1.25, 4.5]},
             'verdict': {'step': 'not_judged', 'error_db': [2.5]},
             'worst': {'channel': 2, 'f_hz': 95, 'over_db': -1.5, 'frames': 32}},
            {'asked_db': -3, 'kind': 'ladder', 'outcome': 'refused',
             'reasons': ['Drive 4 is predicted at 2.100 V rms and its ceiling is 2.000 V rms.']}],
        'exposure': [{'part': 'opening_survey', 'time_s': 8.25, 'ceiling_s': 0.0825},
                     {'part': 'burst', 'burst': 0, 'time_s': 4.125, 'ceiling_s': 1.0625},
                     {'part': 'burst', 'burst': 1, 'time_s': 2.25, 'ceiling_s': 0.3125},
                     {'part': 'closing_survey', 'time_s': 4.125, 'ceiling_s': 0.0425}],
        'ended': 'refused', 'closing_state': 'unchanged',
        'typed_ceiling': {
            'design': header['identity']['design']['name'], 'setup_sha256': 'sha256:' + 64 * 'c',
            'typed': [{'share': 0.8, 'by': 'A. Person', 'seat': 'Control Room',
                       'reason': 'The ceiling for this article',
                       'time': {'unix': 1789000000, 'utc_offset_s': -21600}},
                      {'share': 0.6, 'by': 'B. Person', 'seat': 'Control Room',
                       'reason': 'Lowered during the climb', 'time': {'unix': 1789000300}}],
            'highest_share': 0.375},
        'notes': ['The next level was over a drive ceiling.']}
    raw = bytes(blocks.data)
    header['binary'] = {'file': 'model.bin', 'bytes': len(raw),
                        'sha256': 'sha256:' + hashlib.sha256(raw).hexdigest()}
    header['content_hash'] = content_hash(header)
    return header, raw


def canonical_vectors() -> dict:
    vectors = []
    for written in CANONICAL:
        form = canonical(json.loads(written))
        vectors.append({'json': written, 'canonical': form.decode('utf-8'),
                        'sha256': hashlib.sha256(form).hexdigest()})
    return {'vectors': vectors,
            'refused': [{'why': why, 'json': written} for why, written in NO_CANONICAL]}


def bad_models(good: dict, partial: dict) -> dict:
    """Models that break one rule each, as edits to the golden models."""
    level, random = '/levels/1', '/levels/1/random'
    held = good['levels'][1]['random']['matrices']
    kept = partial['levels'][1]['random']['matrices']
    mask = good['levels'][0]['limit_mask']
    channels = good['identity']['setup']['channels']

    def f8(*values):
        return struct.pack(f'<{len(values)}d', *values).hex()

    def i4(value):
        return struct.pack('<i', value).hex()

    cases = [
        ('a name twice', {'text': ['"format_minor": 0', '"format_minor": 0, "format_minor": 0']}),
        ('an integer written as a decimal', {'text': ['"frames": 64', '"frames": 64.0']}),
        ('a byte order mark', {'text': ['{\n  "format"', '\ufeff{\n  "format"']}),
        ('a wrong content hash', {'set': {'/content_hash': 'sha256:' + '0' * 64}}),
        ('a wrong block hash', {'set': {'/binary/sha256': 'sha256:' + '0' * 64}}),
        ('a later major version', {'set': {'/format': 'hertzforge-article-model/2'}}),
        ('an unknown member', {'set': {'/surprise': 1}}),
        ('a list where an object belongs', {'set': {'/identity/unit': ['001']}}),
        ('a computed model from hardware', {'set': {
            '/provenance/made_by': 'computed', '/provenance/source': 'HARDWARE',
            '/provenance/converted_from': {'format': 'hertzforge-plant-file',
                                           'sha256': 'sha256:' + '1' * 64}}}),
        ('a reading that names a drive as a gauge', {'set': {
            '/surveys/repeat_reading/worst_gauge': {
                'channel': good['identity']['setup']['channels'][-1]['channel'],
                'center_hz': 100, 'value': 0.02}}}),
        ('a mode number of 2^32', {'set': {level + '/resonances/0/mode': 2**32}}),
        ('a channel number of 2^32', {'set': {
            '/identity/setup/channels/2/channel': 2**32, '/storage/full_gauges': [1, 2, 2**32]}}),
        ('a line spacing that is not the rate over the frame', {'set': {'/grid/df_hz': 8.001}}),
        ('a line count that is not the frame\'s', {'set': {'/grid/lines': 64}}),
        ('an odd frame', {'set': {'/grid/frame_length': 127}}),
        ('a reversed band', {'set': {'/grid/band': [23, 3]}}),
        ('a band past the last line', {'set': {'/grid/band': [46, 66], '/validity/band': [46, 66]}}),
        ('a validity band outside the stored one', {'set': {'/validity/band': [2, 23]}}),
        ('two rows with one channel', {'set': {'/identity/setup/channels/2/channel': 2}}),
        ('two gauges at one place', {'set': {
            '/identity/setup/channels/2': {**channels[2], 'node': 102, 'direction': 'X+'}}}),
        ('two drives at one place', {'set': {'/identity/setup/channels/4/node': 201}}),
        ('a gauge with a node and no quantity',
         {'remove': ['/identity/setup/channels/2/quantity']}),
        ('a stored gauge that is no row', {'set': {'/storage/full_gauges': [1, 2, 9]}}),
        ('stored gauges out of order', {'set': {'/storage/full_gauges': [2, 1, 3]}}),
        ('a gauge in both lists', {'base': 'article_model_partial',
                                   'set': {'/storage/diagonal_gauges': [4]}}),
        ('a control that is not a full gauge', {'base': 'article_model_partial',
                                                'set': {'/storage/full_gauges': [1, 2, 4, 5],
                                                        '/storage/diagonal_gauges': [6]}}),
        ('a partial form with every gauge full', {'set': {'/storage/form': 'partial'}}),
        ('a limit on a drive among the response limits',
         {'set': {'/limits/response/0/channel': 4}}),
        ('a timing level that is not there', {'set': {'/storage/timing_level': 2}}),
        ('a reference level that is not random', {'base': 'article_model_partial',
                                                  'set': {'/surveys/reference_level': 3}}),
        ('a delay on the timing level', {'set': {'/levels/0/random/delay/applied_s': 0.001}}),
        ('too few values for the gauges', {'set': {level + '/reached/gauges': [1, 1]}}),
        ('too few values for the drives', {'set': {level + '/drive_rms_v': [1]}}),
        ('one mode twice', {'set': {level + '/resonances': good['levels'][1]['resonances'] * 2}}),
        ('gates in the wrong order', {'set': {'/surveys/gates/current_below': 0.2}}),
        ('a highest response no level reached', {'set': {'/validity/highest/overall_db': 0}}),
        ('a mask with no limits', {'remove': ['/limits']}),
        ('a station limit with a name and no figure', {'set': {
            '/station_limits/0': {'channel': 4, 'source': 'entered', 'shaker': 'Shaker 1'}}}),
        ('bytes that belong to no array', {'remove': ['/levels/0/limit_mask']}),
        ('padding that is not zero', {'bytes': [[mask['offset'] + mask['length'], '01']]}),
        ('an array past the end of the file',
         {'set': {random + '/matrices/cross/offset': good['binary']['bytes']}}),
        ('arrays that overlap',
         {'set': {random + '/matrices/cross/offset': held['cross']['offset'] - 8}}),
        ('an array of another shape', {'set': {random + '/matrices/cross/shape': [20, 2, 3]}}),
        ('a wrong magic', {'bytes': [[0, b'HFMDL02'.hex()]]}),
        ('a value that is not finite', {'bytes': [[held['cross']['offset'], f8(math.nan)]]}),
        ('a diagonal that is not real', {'bytes': [[held['response']['offset'] + 8, f8(1e-18)]]}),
        ('a negative autospectrum', {'bytes': [[held['response']['offset'], f8(-1e-4)]]}),
        ('a mask of 2', {'bytes': [[good['levels'][1]['limit_mask']['offset'], '02']]}),
        ('directions that are not unit vectors',
         {'bytes': [[held['directions']['offset'], f8(0.9)]]}),
        ('a direction carried from a later level',
         {'bytes': [[held['direction_source']['offset'] + 4, i4(2)]]}),
        ('a source below -1', {'bytes': [[held['direction_source']['offset'] + 4, i4(-2)]]}),
        ('a direction carried from a level that knows it only in part',
         {'base': 'article_model_partial',
          'bytes': [[kept['direction_source']['offset'] + 12 * KNOWN + 4, i4(0)]]}),
        ('a direction carried from a level with no directions that did not drive it',
         {'bytes': [[good['levels'][0]['random']['matrices']['drive']['offset'] + 32, f8(0)]]}),
        ('a climb in a model of minor version 0',
         {'base': 'article_model_climb', 'set': {'/format_minor': 0}}),
        ('an error of a resonance in a model of minor version 0',
         {'set': {'/levels/1/resonances/0/f_error_hz': 0.2}}),
        ('an error of a resonance under zero',
         {'set': {'/levels/1/resonances/0/f_error_hz': -0.2, '/format_minor': 1}}),
        ('a burst that left a level that is not there',
         {'base': 'article_model_climb', 'set': {'/climb/bursts/0/level': 2}}),
        ('a burst judged at a gauge that is no row',
         {'base': 'article_model_climb', 'set': {'/climb/bursts/0/worst/channel': 4}}),
        ('exposure of a burst that is not there',
         {'base': 'article_model_climb', 'set': {'/climb/exposure/1/burst': 3}}),
        ('a survey counted as a burst',
         {'base': 'article_model_climb', 'set': {'/climb/exposure/0/burst': 0}}),
        ('a negative time over a limit',
         {'base': 'article_model_climb', 'set': {'/climb/bursts/1/over_limit/time_s': -0.5}}),
        ('an exponent of zero for the time over a limit',
         {'base': 'article_model_climb', 'set': {'/climb/bursts/1/over_limit/exponents/0': 0}}),
        ('a time over a limit with no exponents',
         {'base': 'article_model_climb', 'set': {'/climb/bursts/1/over_limit/exponents': [],
                                                 '/climb/bursts/1/over_limit/equivalent_s': []}}),
        ('more exponents than times at the limit',
         {'base': 'article_model_climb',
          'set': {'/climb/bursts/1/over_limit/equivalent_s': [1.25]}}),
        ('a negative time at the limit',
         {'base': 'article_model_climb',
          'set': {'/climb/bursts/1/over_limit/equivalent_s/1': -1}}),
        ('a resonance that may move by more than its frequency',
         {'base': 'article_model_climb',
          'set': {'/climb/protections/measured_limit/move_shift': 1.5}}),
        ('a negative rise for a moved resonance',
         {'base': 'article_model_climb',
          'set': {'/climb/protections/measured_limit/move_db': -3}}),
        ('a negative margin for the first frames',
         {'base': 'article_model_climb',
          'set': {'/climb/protections/measured_limit/early_db': -1}}),
        ('a level played over every ceiling that was typed',
         {'base': 'article_model_climb', 'set': {'/climb/typed_ceiling/highest_share': 0.9}}),
        ('a plan over the ceiling that was typed',
         {'base': 'article_model_climb', 'set': {'/climb/typed_ceiling/typed/0/share': 0.7}}),
        ('a typed ceiling with no name',
         {'base': 'article_model_climb', 'set': {'/climb/typed_ceiling/typed/0/by': ''}}),
        ('a typed ceiling nobody typed',
         {'base': 'article_model_climb', 'set': {'/climb/typed_ceiling/typed': []}}),
        ('a closing state its reading does not give',
         {'base': 'article_model_climb', 'set': {'/climb/closing_state': 'different'}}),
        ('an unchanged article whose closing reading is over the gates',
         {'base': 'article_model_climb',
          'set': {'/surveys/closing_reading/worst_third_octave/value': 0.5}}),
        ('a closing state with no closing survey',
         {'base': 'article_model_climb',
          'remove': ['/surveys/closing', '/surveys/closing_reading']}),
        ('a measured direction with no power',
         {'base': 'article_model_partial',
          'bytes': [[kept['direction_source']['offset'] + 8, i4(1)]]}),
        # a later minor version adds members and changes none that were there
        ('a later minor version with a null for a member left out',
         {'set': {'/format_minor': 99, '/identity/setup/channels/0/sensor': None}}),
        ('a later minor version with a new word in a closed list',
         {'set': {'/format_minor': 99, '/identity/setup/channels/0/polarity': 'either'}}),
        ('a later minor version with a value out of range',
         {'set': {'/format_minor': 99, '/level_reference/rms/0': -1}}),
        ('a later minor version with a new word for a step',
         {'base': 'article_model_climb',
          'set': {'/format_minor': 99, '/climb/bursts/1/verdict/step': 'unsure'}}),
        ('a later minor version with a null for the time over a limit',
         {'base': 'article_model_climb',
          'set': {'/format_minor': 99, '/climb/bursts/1/over_limit': None}}),
        ('a later minor version with a negative time over a limit',
         {'base': 'article_model_climb',
          'set': {'/format_minor': 99, '/climb/bursts/1/over_limit/time_s': -0.5}}),
        ('a later minor version with a list for an object',
         {'set': {'/format_minor': 99, '/identity/unit': ['001']}}),
        ('a later minor version without a member every model has',
         {'set': {'/format_minor': 99}, 'remove': ['/identity/setup/channels/0/label']}),
    ]
    # figures a reader takes the writer's word for
    writer_cases = [
        ('a response the matrices do not give', {'set': {
            '/levels/0/reached/gauges/1': good['levels'][0]['reached']['gauges'][1] * 1.0001}}),
        ('an overall response the matrices do not give', {'set': {
            '/levels/0/reached/overall_db': good['levels'][0]['reached']['overall_db'] + 0.001}}),
        ('a drive voltage the matrices do not give', {'set': {
            '/levels/1/drive_rms_v/0': good['levels'][1]['drive_rms_v'][0] * 1.0001}}),
    ]

    def listed(cases):
        return [{'why': why, 'base': 'article_model', **edit} for why, edit in cases]

    return {
        'how': 'Start from the golden model `base`. Write each [offset, hex] of `bytes` into '
               'model.bin; put each value of `set` at its JSON pointer and take out each pointer '
               'of `remove`. Then set binary.sha256 and content_hash to the right values, except '
               'one that `set` names, so that only the rule is broken. A `text` case instead '
               'replaces the first string by the second, once, in the text of model.json. Every '
               'reader refuses each of `cases`; a reader takes each of `writer_cases`, and a '
               'writer refuses to write it.',
        'cases': listed(cases), 'writer_cases': listed(writer_cases)}


def main(out: pathlib.Path = GOLDEN) -> None:
    def write(path: pathlib.Path, value: dict) -> None:
        path.write_text(text(value) + '\n', encoding='utf-8', newline='\n')

    made = {'article_model': model(), 'article_model_partial': partial_model(),
            'article_model_climb': climb_model()}
    for name, (header, raw) in made.items():
        (out / name).mkdir(parents=True, exist_ok=True)
        (out / name / 'model.bin').write_bytes(raw)
        write(out / name / 'model.json', header)
    good, partial, _climb = (header for header, _raw in made.values())
    write(out / 'model_ledger.json', ledger(good))
    write(out / 'canonical_json.json', canonical_vectors())
    write(out / 'article_model_bad.json', bad_models(good, partial))


if __name__ == '__main__':
    main()
