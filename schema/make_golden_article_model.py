"""Write the golden article model, `schema/golden/article_model/`, and its check
ledger, `schema/golden/model_ledger.json`:

    python schema/make_golden_article_model.py

The model is the worked example of `docs/article-model.md`: two drives, three
gauges and two levels of an invented structure with one resonance, which falls
from 96 Hz to 94 Hz between the levels. Every matrix is formed from a known
frequency response (`truth`), so a reader's answer can be checked against it.

- Level 0 drives both directions alike.
- Level 1 drives one direction and leaves the other 40 dB down. Its cross
  spectrum is wrong in the weak direction on purpose (`WEAK_ERROR`), so a
  reader that takes the whole of level 1 from level 1's own matrices gets a
  wrong answer; the right one carries that direction from level 0.
- Level 1 lags level 0 by a quarter of a sample, held as its delay.

`tests/test_article_model_schema.py` checks the committed files against this
script and against the format's rules. The readings and the ledger's entries are
invented figures.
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


def canonical(value) -> bytes:
    """A parsed JSON value in the canonical form of `docs/article-model.md`."""
    if value is None or isinstance(value, bool):
        return json.dumps(value).encode()
    if isinstance(value, (int, float)):
        if isinstance(value, int) and abs(value) > 2**53:
            raise ValueError(f'{value} is not exact as a 64-bit float')
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('a number that is not finite has no canonical form')
        return b'#' + struct.pack('>d', number + 0.0).hex().encode()
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).encode('utf-8')
    if isinstance(value, list):
        return b'[' + b','.join(canonical(item) for item in value) + b']'
    return b'{' + b','.join(canonical(key) + b':' + canonical(value[key])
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


def figure(value: float) -> float:
    return float(f'{value:.6g}')


def model() -> tuple[dict, bytes]:
    """The header and the block file."""
    blocks = Blocks()
    herm = np.conj(np.swapaxes(DIRECTIONS, 0, 1))
    noise = np.broadcast_to(np.diag(NOISE).astype(complex), (len(F), 3, 3))
    drives = (POWER[0] * np.eye(2, dtype=complex),
              DIRECTIONS @ np.diag([POWER[1], POWER[1] * WEAK_POWER]) @ herm)
    levels, noise_at = [], None
    reference_rms = 2.0
    for k, drive in enumerate(drives):
        h = truth(k)
        response = h @ drive @ np.conj(np.swapaxes(h, 1, 2)) + noise
        cross = h @ drive
        if k == 1:
            cross = cross + POWER[1] * WEAK_POWER * np.outer(WEAK_ERROR, herm[1])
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

    def gauge(channel, label, node, direction, role, serial):
        return {'channel': channel, 'label': label, 'node': node, 'direction': direction,
                'role': role, 'quantity': 'acceleration', 'units': 'g', 'polarity': 'positive',
                'sensor': {'serial': serial},
                'sensitivity': {'mv_per_unit': 100, 'source': 'entered'}}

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
                    gauge(1, 'Base', 101, 'Z+', 'control', 'A1'),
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
    return {'whole_band_median': median,
            'worst_third_octave': {'center_hz': 100, 'value': worst},
            'resonance_shifts': [{
                'mode': 1, 'f_before_hz': before, 'f_after_hz': after,
                'shift_percent': figure(100 * (after - before) / before),
                'shift_bandwidths': figure((after - before) / (2 * zeta * before))}],
            'significant_line_fraction': 0.05 if after == before else 0.4}


def ledger(model_hash: str) -> dict:
    """The model's ledger: its own two checks, then one before a test that read a
    drift, after which the test ran its own ladder."""
    gates = {'current_below': 0.063, 'changed_above': 0.147, 'basis': 'repeat'}

    def entry(seq, unix, kind, run, test, read, verdict, sorting, action):
        return {'seq': seq, 'time': {'unix': unix}, 'kind': kind, 'source': 'SIM',
                'run': {'run_uid': run, 'test': test}, 'setup': 'same',
                'drive_rms_v': [0.141421, 0.141421], 'reading': read, 'gates': gates,
                'verdict': verdict, 'sorting': sorting, 'action': action}

    own = ('golden-article-model', 'model_finder')
    return {
        'format': 'hertzforge-model-ledger/1', 'format_minor': 0, 'model': model_hash,
        'entries': [
            entry(1, 1798000014, 'opening_repeat', *own, reading(0.012, 0.021, 96.0),
                  'current', [], {'kind': 'recorded'}),
            entry(2, 1798000044, 'closing', *own, reading(0.014, 0.025, 96.0),
                  'current', [], {'kind': 'recorded'}),
            entry(3, 1798086400, 'before_test', 'golden-later-test', 'mimo_random',
                  reading(0.03, 0.09, 95.4), 'drifted',
                  [{'pattern': 'resonance_moved', 'modes': [1],
                    'gauges': [{'channel': 1, 'node': 101, 'direction': 'Z+'},
                               {'channel': 3, 'node': 103, 'direction': 'Y+'}]}],
                  {'kind': 'ladder_run', 'child_model': 'sha256:' + '0' * 64})]}


def main(out: pathlib.Path = GOLDEN) -> None:
    header, raw = model()
    folder = out / 'article_model'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'model.bin').write_bytes(raw)
    (folder / 'model.json').write_text(text(header) + '\n', encoding='utf-8', newline='\n')
    (out / 'model_ledger.json').write_text(text(ledger(header['content_hash'])) + '\n',
                                           encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
