"""Write the golden frames every codec in the suite is tested against.

Standard library only, so the files can be regenerated anywhere:

    python3 schema/make_golden.py

Each `*.bin` is one binary frame exactly as it crosses the socket. Each
`*.expected.json` is the same message decoded, with every array written as
{"dtype", "shape", "values"} so a test in any language can compare against it.
"""

from __future__ import annotations

import itertools
import json
import math
import pathlib
import struct

HERE = pathlib.Path(__file__).resolve().parent / 'golden'
CODES = {'f32': 'f', 'f64': 'd', 'i32': 'i', 'u32': 'I', 'u8': 'B'}
SIZES = {'f32': 4, 'f64': 8, 'i32': 4, 'u32': 4, 'u8': 1}


def encode(message: dict, arrays: dict[str, tuple[str, list[int], list]]) -> bytes:
    """Frame `message`, whose array values are {"$array": id} references."""
    payload = bytearray()
    entries = []
    for ident, (dtype, shape, values) in arrays.items():
        while len(payload) % 8:
            payload.append(0)
        data = struct.pack(f'<{len(values)}{CODES[dtype]}', *values)
        entries.append({'id': ident, 'dtype': dtype, 'shape': shape,
                        'offset': len(payload), 'nbytes': len(data)})
        payload += data
    header = json.dumps({**message, 'arrays': entries}, ensure_ascii=False,
                        separators=(',', ':')).encode('utf-8')
    header += b' ' * ((-(8 + len(header))) % 8)
    return b'SDS1' + struct.pack('<I', len(header)) + header + bytes(payload)


def expected(message: dict, arrays: dict) -> dict:
    def walk(node):
        if isinstance(node, dict):
            if set(node) == {'$array'}:
                dtype, shape, values = arrays[node['$array']]
                return {'dtype': dtype, 'shape': shape, 'values': values}
            return {key: walk(value) for key, value in node.items()}
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node
    return walk(message)


#: Bands to the octave a control service's plot offers, and the one it opens on when the
#: law sets none (`sds-control` octave.rs, `OFFERED` and `DEFAULT`).
OCTAVE_OFFERED = (1, 3, 6, 12, 24)
OCTAVE_DEFAULT = 6


def _octave_edges(low: float, high: float, per: int = OCTAVE_DEFAULT) -> list:
    """The base-ten band edges that overlap `low` to `high`, as `hertzforge.core.octave.edges`
    gives them (a test holds the two together), each to 10 significant figures as the
    control service rounds them, so the edges do not depend on the platform's `pow`."""
    step = 0.3 / per
    offset = 0.5 if per % 2 else 0.0
    first = math.floor(math.log10(low) / step - offset + 1e-9)
    last = math.ceil(math.log10(high) / step - offset - 1e-9)
    return [float(f'{10.0 ** (step * (k + offset)):.9e}') for k in range(first, last + 1)]


def _octave_resample(line_edges: list, values: list, bands: list) -> list:
    """`values` on the bands whose edges are `bands`: each band's share of every line's bin
    times the line's value, over the band's whole width; a band with no line that is a number
    under it is not a number (`hertzforge.core.octave.resample`)."""
    out = []
    for lo, hi in itertools.pairwise(bands):
        content, covered = 0.0, False
        for i, v in enumerate(values):
            overlap = min(line_edges[i + 1], hi) - max(line_edges[i], lo)
            if overlap > 0.0 and math.isfinite(v):
                content += v * overlap
                covered = True
        out.append(content / (hi - lo) if covered else math.nan)
    return out


def _octave_band(line_edges: list, values: list, per: int = OCTAVE_DEFAULT):
    """(edges, values) of a density on the bands of `per` from its lowest bin edge above zero
    to its highest, or None when its bins reach no range above zero."""
    above = [e for e in line_edges[:-1] if e > 0.0]
    if not above or not line_edges[-1] > above[0]:
        return None
    bands = _octave_edges(above[0], line_edges[-1], per)
    return bands, _octave_resample(line_edges, values, bands)


def _with_octave(message: dict, arrays: dict) -> tuple[dict, dict]:
    """`message` with every spectrum view's densities on octave bands, as the control service
    sends them: each series drawn as steps (and not thinned to an envelope) gains `octave`,
    its values on the bands of each width a plot offers, after its edges, and the view gains
    `octave` with the width it opens on and each width's band centers and edges, after its
    link (or its series) and before any regions. The arrays are named again in traversal
    order."""
    def values(ref):
        return arrays[ref['$array']][2]

    extra: dict = {}

    def band_view(view):
        grid = None
        series = []
        def new(data):
            ident = f'new{len(extra)}'
            extra[ident] = ('f64', [len(data)], data)
            return {'$array': ident}

        for one in view['series']:
            if one.get('shape') == 'steps' and 'y_min' not in one:
                banded = [_octave_band(values(one['edges']), values(one['y']), per)
                          for per in OCTAVE_OFFERED]
                edges = [b[0] for b in banded] if all(banded) else None
                if edges and (grid is None or edges == grid):
                    grid = edges
                    one = {**one, 'octave': [new(b[1]) for b in banded]}
            series.append(one)
        if grid is None:
            return view
        out = {**view, 'series': series}
        widths = []
        for per, edges in zip(OCTAVE_OFFERED, grid, strict=True):
            centers = [math.sqrt(a * b) for a, b in itertools.pairwise(edges)]
            widths.append({'per_octave': per, 'x': new(centers), 'edges': new(edges)})
        octave = {'default': OCTAVE_DEFAULT, 'widths': widths}
        after = 'link' if 'link' in out else 'series'
        placed = {}
        for k, v in out.items():
            placed[k] = v
            if k == after:
                placed['octave'] = octave
        return placed

    def walk(node):
        if isinstance(node, dict):
            if node.get('view') == 'spectrum' and 'series' in node:
                node = band_view(node)
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    banded = walk(message)
    pool = {**arrays, **extra}
    renamed: dict = {}

    def rename(node):
        if isinstance(node, dict):
            if set(node) == {'$array'}:
                old = node['$array']
                if old not in renamed:
                    renamed[old] = f'a{len(renamed)}'
                return {'$array': renamed[old]}
            return {k: rename(v) for k, v in node.items()}
        if isinstance(node, list):
            return [rename(v) for v in node]
        return node

    out = rename(banded)
    return out, {new: pool[old] for old, new in renamed.items()}


def write(name: str, message: dict, arrays: dict) -> None:
    (HERE / f'{name}.bin').write_bytes(encode(message, arrays))
    (HERE / f'{name}.expected.json').write_text(
        json.dumps(expected(message, arrays), ensure_ascii=False, indent=1) + '\n',
        encoding='utf-8')


# --- hardware and Random control (PROTOCOL.md, "Hardware and Random Control") ---
#
# Whole numbers in a binary header are written as integers: a JSON writer
# in each language must give the same bytes, and only integers are spelled
# the same way by all three.

#: Four lines of a 6.25 Hz grid, every value exact in binary, and their bins.
LIVE_LINES = [100.0, 106.25, 112.5, 118.75]
LIVE_EDGES = [96.875, 103.125, 109.375, 115.625, 121.875]
LIVE_SERIES = [
    ('Control', 'measured', [0.0398, 0.0402, 0.0411, 0.0389]),
    ('Reference', 'reference', [0.04, 0.04, 0.04, 0.04]),
    ('Alarm high', 'tolerance', [0.0798, 0.0798, 0.0798, 0.0798]),
    ('Alarm low', 'tolerance', [0.02005, 0.02005, 0.02005, 0.02005]),
    ('Abort high', 'abort', [0.1592, 0.1592, 0.1592, 0.1592]),
    ('Abort low', 'abort', [0.01005, 0.01005, 0.01005, 0.01005]),
]
LIVE_DRIVE = [0.00021, 0.00025, 0.00031, 0.00028]


def _stepped_series(arrays: dict, name: str, role: str, values: list) -> dict:
    """A series drawn flat across its bins, its arrays named in traversal order."""
    refs = []
    for data in (LIVE_LINES, values, LIVE_EDGES):
        ident = f'a{len(arrays)}'
        arrays[ident] = ('f64', [len(data)], data)
        refs.append({'$array': ident})
    return {'name': name, 'role': role, 'x': refs[0], 'y': refs[1],
            'shape': 'steps', 'edges': refs[2]}


def _random_live_build() -> tuple[dict, dict]:
    arrays: dict = {}
    psd = {'label': 'PSD', 'unit': 'g²/Hz', 'scale': 'log'}
    freq = {'label': 'Frequency', 'unit': 'Hz', 'scale': 'log'}
    control = {'view': 'spectrum', 'title': 'Control', 'x': freq, 'y': psd,
               'series': [_stepped_series(arrays, *s) for s in LIVE_SERIES],
               'link': 'frequency'}
    drive = {'view': 'spectrum', 'title': 'Drive', 'x': freq,
             'y': {'label': 'PSD', 'unit': 'V²/Hz', 'scale': 'log'},
             'series': [_stepped_series(arrays, 'Drive', 'drive', LIVE_DRIVE)],
             'link': 'frequency'}
    reading = {'view': 'reading', 'title': 'Run', 'rows': [
        {'label': 'Control rms', 'value': 6.02, 'unit': 'g', 'status': 'pass'},
        {'label': 'Reference rms', 'value': 6.06, 'unit': 'g', 'status': 'info'},
        {'label': 'Drive rms', 'value': 0.412, 'unit': 'V', 'status': 'info'},
        {'label': 'Level', 'value': 'full level', 'unit': None, 'status': 'info'},
        {'label': 'Lines in alarm', 'value': '2 of 317', 'unit': None, 'status': 'warn'},
        {'label': 'Elapsed', 'value': 63.5, 'unit': 's', 'status': 'info'},
    ]}
    message = {
        'type': 'event', 'topic': 'random.live', 'seq': 318,
        'data': {
            'run_id': 'r-0007', 'source': 'HARDWARE', 'class': 'ni_real',
            'state': 'running', 'phase': 'full_level', 'mode': 'auto',
            'elapsed_s': 63.5, 'level_db': 0, 'commanded_db': 0, 'at_level_s': 12.5,
            'remaining_at_level_s': 287.5, 'level_s': 300, 'loop': 118,
            'control_rms_g': 6.02, 'reference_rms_g': 6.06, 'control_error_db': -0.06,
            'drive_rms_v': 0.412,
            'lines': {'in_band': 317, 'alarm': 2, 'abort': 0},
            'channels': [
                {'index': 1, 'description': 'Control', 'role': 'control', 'rms': 6.02,
                 'unit': 'g', 'overload': False},
                {'index': 2, 'description': 'Fixture corner', 'role': 'monitor', 'rms': 7.35,
                 'unit': 'g', 'overload': False},
            ],
            'alarms': [{'kind': 'envelope', 'lines': 2, 'worst_db': 3.4}],
            'views': [control, drive, reading],
        },
    }
    return message, arrays


def random_live() -> dict:
    return _with_octave(*_random_live_build())[0]


#: Two channels' PSDs on the four lines; channel 2 is limited on the middle two
DATA_CH1 = [0.0398, 0.0402, 0.0411, 0.0389]
DATA_CH2 = [0.051, 0.062, 0.0705, 0.048]
DATA_LIMIT_LINES = [106.25, 112.5]
DATA_LIMIT_EDGES = [103.125, 109.375, 115.625]
DATA_LIMIT = [0.06, 0.06]
#: The identified response to the drive, g/V
DATA_FRF = [13.7, 12.6, 11.5, 11.8]
#: The last loop's samples of channel 1 at 8192 Hz (every value exact in binary)
DATA_TIME_X = [0.0, 0.0001220703125, 0.000244140625, 0.0003662109375]
DATA_TIME_Y = [0.5, -1.25, 2.0, -0.75]


def _series(arrays: dict, name: str, role: str, x: list, y: list, edges=None) -> dict:
    """A series, its arrays named in traversal order; stepped when given edges."""
    refs = []
    for data in (x, y) + ((edges,) if edges is not None else ()):
        ident = f'a{len(arrays)}'
        arrays[ident] = ('f64', [len(data)], data)
        refs.append({'$array': ident})
    series = {'name': name, 'role': role, 'x': refs[0], 'y': refs[1]}
    if edges is not None:
        series.update({'shape': 'steps', 'edges': refs[2]})
    return series


def _random_data_build() -> tuple[dict, dict]:
    """`random.data` for a subscription of a control plot, a response plot over
    channels 1 and 2 (channel 2 limited) and a time plot of channel 1: what the
    service's own builder gives for that run (the Rust golden test builds it so)."""
    arrays: dict = {}
    freq = {'label': 'Frequency', 'unit': 'Hz', 'scale': 'log'}
    psd = {'label': 'PSD', 'unit': 'g²/Hz', 'scale': 'log'}
    control = {'view': 'spectrum', 'title': 'Control', 'x': freq, 'y': psd,
               'series': [_stepped_series(arrays, *s) for s in LIVE_SERIES],
               'link': 'frequency'}
    ch1 = {'view': 'spectrum', 'title': 'Channel 1: Control', 'x': freq, 'y': psd,
           'series': [_series(arrays, 'Channel 1', 'measured', LIVE_LINES, DATA_CH1,
                              LIVE_EDGES)],
           'link': 'frequency'}
    ch2 = {'view': 'spectrum', 'title': 'Channel 2: Fixture corner', 'x': freq, 'y': psd,
           'series': [_series(arrays, 'Channel 2', 'measured', LIVE_LINES, DATA_CH2,
                              LIVE_EDGES),
                      _series(arrays, 'Limit', 'limit', DATA_LIMIT_LINES, DATA_LIMIT,
                              DATA_LIMIT_EDGES)],
           'link': 'frequency'}
    time = {'view': 'spectrum', 'title': 'Channel 1: Control',
            'x': {'label': 'Time', 'unit': 's', 'scale': 'linear'},
            'y': {'label': 'Amplitude', 'unit': 'g', 'scale': 'linear'},
            'series': [_series(arrays, 'Channel 1', 'measured', DATA_TIME_X, DATA_TIME_Y)]}
    frf = {'view': 'spectrum', 'title': 'Drive to control', 'x': freq,
           'y': {'label': 'Magnitude', 'unit': 'g/V', 'scale': 'log'},
           'series': [_series(arrays, 'Control', 'measured', LIVE_LINES, DATA_FRF)],
           'link': 'frequency'}
    message = {
        'type': 'event', 'topic': 'random.data', 'seq': 319,
        'data': {
            'run_id': 'r-0007', 'source': 'HARDWARE', 'class': 'ni_real',
            'state': 'running', 'phase': 'full_level', 'mode': 'auto',
            'elapsed_s': 63.5, 'level_db': 0, 'commanded_db': 0, 'at_level_s': 12.5,
            'remaining_at_level_s': 287.5, 'level_s': 300, 'loop': 118,
            'control_rms_g': 6.02, 'reference_rms_g': 6.06, 'control_error_db': -0.06,
            'drive_rms_v': 0.412,
            'lines': {'in_band': 4, 'alarm': 1, 'abort': 0},
            'channels': [
                {'index': 1, 'description': 'Control', 'role': 'control', 'rms': 6.02,
                 'unit': 'g', 'overload': False},
                {'index': 2, 'description': 'Fixture corner', 'role': 'monitor', 'rms': 7.35,
                 'unit': 'g', 'overload': False},
            ],
            'alarms': [{'kind': 'envelope', 'lines': 1, 'worst_db': 3.4}],
            'plots': [
                {'id': 'ctl', 'quantity': 'control', 'channels': None, 'views': [control]},
                {'id': 'lim', 'quantity': 'response', 'channels': [1, 2], 'views': [ch1, ch2]},
                {'id': 't1', 'quantity': 'time', 'channels': [1], 'views': [time]},
                {'id': 'frf', 'quantity': 'frf', 'channels': None, 'views': [frf]},
            ],
        },
    }
    return message, arrays


def random_data() -> dict:
    return _with_octave(*_random_data_build())[0]


def random_data_arrays() -> dict:
    return _with_octave(*_random_data_build())[1]


def random_live_arrays() -> dict:
    return _with_octave(*_random_live_build())[1]


def _row(index, description, role, physical, units, range_max, accel_abort=None):
    return {'index': index, 'enabled': True, 'description': description, 'role': role,
            'physical': physical, 'interface': 'single_ended', 'iepe_bias_v': None,
            'units': units, 'sensitivity_mv_per_eu': 100 if units == 'g' else 1000,
            'range_max': range_max, 'polarity': 'positive', 'control_group': None,
            'abort': {'accel_g': accel_abort, 'velocity_ips': None, 'displacement_mil': None}}


#: where the restored table in the golden frames came from, and when
RESTORED = {'source': 'project', 'name': 'Bracket table', 'at_unix': 1794240000.25,
            'at': '2026-11-09 16:00:00 UTC'}


RANDOM_CONFIG = {
    'title': 'Qualification Random',
    'profile': {
        'breakpoints': [
            {'freq_hz': 20, 'psd_g2_hz': 0.01},
            {'freq_hz': 80, 'slope_db_oct': 3},
            {'freq_hz': 350, 'psd_g2_hz': 0.04, 'alarm_db': [2, 2]},
            {'freq_hz': 2000, 'slope_db_oct': -3},
        ],
        'alarm_db': [3, 3], 'abort_db': [6, 6],
    },
    'acquisition': {'fs_hz': 8192, 'n_pts': 2048, 'n_avg': 4},
    'schedule': {'mode': 'auto',
                 'levels': [{'db': -12, 'dwell_s': 30}, {'db': -6, 'dwell_s': 30}, {'db': 0}],
                 'full_level_s': 300},
    'control': {'composite': 'weighted_avg', 'control_dof': 120, 'damping': 4,
                'max_lines_out': 10, 'max_loops_out': 5, 'max_sigma': 5,
                'drive_ceiling_vrms': 2.5, 'drive_abort_vrms': None,
                'review_after_sysid': True,
                'pretest': {'averages': 4, 'level_db': -20, 'max_vrms': 0.5, 'start_vrms': 0.01,
                            'shaped': False},
                'level_ramp_s': 3, 'shutdown_ramp_s': 3},
    'limits': [{'channel': 2, 'kind': 'response',
                'rows': [{'freq_hz': 20, 'ceiling': 0.2}, {'freq_hz': 2000, 'ceiling': 0.2}]}],
    'feasibility': None,
}

CONFIGURED_STATE = {
    'run_id': 'r-0007', 'state': 'configured', 'phase': 'idle',
    'title': 'Qualification Random', 'source': 'SIM',
    'station': {'kind': 'sim', 'class': 'sim', 'devices': []},
    'grid': {'fs_hz': 8192, 'n_pts': 2048, 'df_hz': 4, 'lines': 496, 'loop_s': 1,
             'actual': False},
    'clock': None, 'mode': 'auto', 'levels_db': [-12, -6, 0], 'level_db': None,
    'full_level_s': 300, 'elapsed_s': None, 'at_level_s': None,
    'remaining_at_level_s': None, 'alarm': False, 'feasibility': None, 'end': None,
}

#: The identification's review of four channels, as the Rust golden test builds it
REVIEW = {
    'level_db': 0,
    'summary': '4 channels: 1 dead, 1 predicted to alarm, 1 limiting, 1 with nothing wrong',
    'counts': {'dead': 1, 'abort': 0, 'alarm': 1, 'check': 0, 'limiting': 1, 'ok': 0, 'plain': 1},
    'drive': {'rms_v': 0.4123, 'ceiling_v': 2.5, 'mark': 'plain', 'flags': []},
    'controls': [1, 2],
    'rows': [
        {'channel': 1, 'description': 'Control', 'control': True, 'limited': False, 'unit': 'g',
         'snr_db': 31.3, 'rms': 6.021, 'peak': 31.2, 'mark': 'alarm',
         'flags': ['3 of 317 lines predicted outside the alarm band, worst +3.4 dB at 512 Hz']},
        {'channel': 2, 'description': 'Fixture corner', 'control': False, 'limited': True,
         'unit': 'g', 'snr_db': 28, 'rms': 7.35, 'peak': 38.1, 'mark': 'limiting',
         'flags': ['Limit will be active from 480 to 524 Hz: it holds the drive down on 12 lines, by up to 2.1 dB']},
        {'channel': 3, 'description': 'Lid', 'control': False, 'limited': False, 'unit': 'g',
         'snr_db': None, 'rms': None, 'peak': None, 'mark': 'dead',
         'flags': ['No response to the drive. Check the gauge and its cable']},
        {'channel': 4, 'description': 'Base', 'control': False, 'limited': False, 'unit': 'g',
         'snr_db': 30.5, 'rms': 5.9, 'peak': 30.6, 'mark': 'plain', 'flags': []},
    ],
    'basis': 'Predicted from this identification, taking the article to respond in proportion to '
             'the drive.',
}

ABORTED_STATE = {
    'run_id': 'r-0007', 'state': 'finished', 'phase': 'aborted',
    'title': 'Qualification Random', 'source': 'HARDWARE',
    'station': {'kind': 'ni', 'class': 'ni_real',
                'devices': [{'id': 'cDAQ1Mod1', 'serial': '01A2B3C4'},
                            {'id': 'cDAQ1Mod2', 'serial': '01A2B3C5'}]},
    'grid': {'fs_hz': 51200, 'n_pts': 8192, 'df_hz': 6.25, 'lines': 317, 'loop_s': 0.64,
             'actual': True},
    'clock': 'shared', 'mode': 'auto', 'levels_db': [-12, -6, 0], 'level_db': None,
    'full_level_s': 300, 'elapsed_s': 131.2, 'at_level_s': 42.5,
    'remaining_at_level_s': None, 'alarm': False,
    'feasibility': {'verdict': 'not_evaluated',
                    'message': 'No shaker was given, so the profile was not checked against '
                               'shaker ratings.',
                    'checks': None},
    'end': {'outcome': 'aborted',
            'message': 'Envelope abort: 14 lines outside the abort band, worst +7.2 dB, '
                       'at 0.0 dB.',
            'at_s': 131.2, 'level_db': 0,
            'trip': {'kind': 'envelope', 'abort_lines': 14, 'worst_db': 7.2,
                     'at_level_db': 0, 'at_loop': 212}},
    'review': REVIEW,
    'record': {'folder': '/home/operator/Hertzforge_Data/20261101-142233_random_r-0007',
               'streams': 'on', 'problem': None},
}

SUBSCRIBE_PLOTS = [
    {'id': 'ctl', 'quantity': 'control'},
    {'id': 'lim', 'quantity': 'response', 'channels': 'limited'},
    {'id': 't2', 'quantity': 'time', 'channels': [2, 3], 'points': 1024},
]

# The simulator's models a station may name (PROTOCOL.md, "Stations"), each with the
# table size it plays, in the control service's order.
SIM_SHOCK_PLANTS = [
    {'name': n, 'inputs': i, 'drives': d} for n, i, d in [
        ('shock-linear-4x4', 4, 4), ('shock-jointed-4x4-moderate', 4, 4),
        ('shock-jointed-4x4-severe', 4, 4), ('shock-jointed-6x3', 6, 3)]]
SIM_SINE_STRUCTURES = [
    {'name': n, 'inputs': i, 'drives': d} for n, i, d in [
        ('sine-linear-4x4', 4, 4), ('sine-softening-4x4-mild', 4, 4),
        ('sine-softening-4x4-moderate', 4, 4), ('sine-hardening-4x4', 4, 4),
        ('sine-tall-6x3', 6, 3), ('sine-wide-3x6', 3, 6), ('sine-base-article-6x4', 6, 4),
        ('sine-near-singular-4x4', 4, 4), ('sine-weak-4x4', 4, 4),
        ('sine-loopback-4x4', 4, 4)]]

TEXT_GOLDENS = {
    'request_random_subscribe': {
        'type': 'request', 'id': 21, 'method': 'random.subscribe',
        'params': {'rate_hz': 5, 'plots': [
            {'id': 'ctl', 'quantity': 'control'},
            {'id': 'lim', 'quantity': 'response', 'channels': 'limited'},
            {'id': 't2', 'quantity': 'time', 'channels': [2, 3]},
        ]},
    },
    'response_random_subscribe': {
        'type': 'response', 'id': 21,
        'result': {'default': False, 'rate_hz': 5, 'plots': SUBSCRIBE_PLOTS,
                   'quantities': ['control', 'control_error', 'drive', 'response', 'time', 'spectrogram',
                                  'frf', 'coherence', 'readings']},
    },
    'request_random_configure': {
        'type': 'request', 'id': 21, 'method': 'random.configure',
        'params': {'config': RANDOM_CONFIG},
    },
    'response_random_configure': {
        'type': 'response', 'id': 21,
        'result': {
            'state': CONFIGURED_STATE,
            'derived': {'grms_g': 6.06, 'velocity_rms_ips': 2.31, 'displacement_rms_mil': 21.4,
                        'band_hz': [20, 2000],
                        'grid': {'fs_hz': 8192, 'n_pts': 2048, 'df_hz': 4, 'lines': 496,
                                 'loop_s': 1, 'actual': False},
                        'control_channels': [1]},
            'warnings': [],
        },
    },
    'response_station_list': {
        'type': 'response', 'id': 3,
        'result': {
            'stations': [
                {'kind': 'sim', 'title': 'Simulator', 'available': True, 'class': 'sim',
                 'inputs': 8, 'outputs': 1, 'clock': 'shared',
                 'models': {'shock_plant': SIM_SHOCK_PLANTS,
                            'sine_structure': SIM_SINE_STRUCTURES}},
                {'kind': 'ni', 'title': 'NI-DAQmx', 'available': True, 'unavailable': None,
                 'scanned_unix': 1793577600,
                 'devices': [
                     {'id': 'cDAQ1', 'product': 'cDAQ-9178', 'serial': '01C2D3E4',
                      'simulated': False, 'parent': None, 'slot': None,
                      'timing_family': 'cDAQ1', 'inputs': [], 'outputs': [],
                      'capabilities': {'input_ranges_v': None, 'output_ranges_v': None, 'iepe': None,
                                       'sample_rate_hz': {'min': None, 'max': None}}},
                     {'id': 'cDAQ1Mod1', 'product': 'NI 9234', 'serial': '01A2B3C4',
                      'simulated': False, 'parent': 'cDAQ1', 'slot': 1,
                      'timing_family': 'cDAQ1',
                      'inputs': [{'id': f'ai{k}', 'label': f'ai{k}'} for k in range(4)],
                      'outputs': [],
                      'capabilities': {'input_ranges_v': [5.0], 'output_ranges_v': None, 'iepe': True,
                                       'sample_rate_hz': {'min': 1652.0, 'max': 51200.0}}},
                     {'id': 'cDAQ1Mod2', 'product': 'NI 9263', 'serial': '01A2B3C5',
                      'simulated': False, 'parent': 'cDAQ1', 'slot': 2,
                      'timing_family': 'cDAQ1', 'inputs': [],
                      'outputs': [{'id': f'ao{k}', 'label': f'ao{k}'} for k in range(4)],
                      'capabilities': {'input_ranges_v': None, 'output_ranges_v': [10.0], 'iepe': None,
                                       'sample_rate_hz': {'min': 0.02, 'max': 100000.0}}},
                 ]},
                {'kind': 'dt9837', 'title': 'DT9837A', 'experimental': False, 'available': True,
                 'unavailable': None, 'scanned_unix': 1793577600,
                 'devices': [
                     {'id': 'DT9837A-1', 'product': 'DT9837A', 'serial': '1D2E3F4A',
                      'simulated': False, 'parent': None, 'slot': None, 'timing_family': None,
                      'inputs': [{'id': f'DT9837A-1/ai{k}', 'label': f'ai{k}'} for k in range(4)],
                      'outputs': [{'id': 'DT9837A-1/ao0', 'label': 'ao0'}],
                      'capabilities': {'input_ranges_v': [1.0, 10.0], 'output_ranges_v': [10.0], 'iepe': True,
                                       'sample_rate_hz': {'min': 195.3125, 'max': 52734.0}},
                      'experimental': False},
                 ]},
                {'kind': 'lanxi', 'title': 'LAN-XI', 'experimental': True, 'available': True,
                 'unavailable': None, 'scanned_unix': 1793577600,
                 'addresses': ['192.168.1.20', '192.168.1.21'],
                 'devices': [
                     {'id': '192.168.1.20', 'product': '3050-B-040', 'serial': '100123',
                      'simulated': False, 'parent': None, 'slot': None, 'timing_family': None,
                      'inputs': [{'id': f'192.168.1.20/ai{k}', 'label': f'ai{k}'}
                                 for k in range(1, 5)],
                      'outputs': [], 'experimental': True, 'firmware': '2.10.0.344',
                      'sample_rates_hz': [131072, 65536, 32768, 16384], 'in_use': None},
                 ],
                 'unanswered': [
                     {'address': '192.168.1.21',
                      'message': 'no LAN-XI module answers at 192.168.1.21: the connection timed '
                                 'out. Check that the module is on, and that this computer is on '
                                 'its network.'}]},
            ],
            'selected': {'kind': 'ni', 'devices': ['cDAQ1Mod1', 'cDAQ1Mod2'],
                         'class': 'ni_real', 'source': 'HARDWARE', 'inputs': 4, 'outputs': 4,
                         'timing_family': 'cDAQ1',
                         'sample_rates_hz': [2048, 2560, 3200, 51200 / 12, 5120, 6400, 51200 / 6,
                                             10240, 12800, 51200 / 3, 25600, 51200],
                         'capabilities': {'max_input_v': 5.0, 'max_output_v': 10.0, 'iepe': True,
                                          'sample_rate_hz': {'min': 1652.0, 'max': 51200.0}}},
        },
    },
    'response_channels_get': {
        'type': 'response', 'id': 4,
        'result': {
            'revision': 3,
            'channels': [
                _row(1, 'Control', 'control', {'device': 'cDAQ1Mod1', 'channel': 'ai0'}, 'g',
                     50, accel_abort=40),
                _row(2, 'Fixture corner', 'monitor', {'device': 'cDAQ1Mod1', 'channel': 'ai1'},
                     'g', 50),
                _row(3, 'Drive', 'drive', {'device': 'cDAQ1Mod2', 'channel': 'ao0'}, 'V', 1),
            ],
            'report': {'errors': [], 'warnings': [
                {'reason': 'drive_channel_present', 'channel': 3,
                 'message': 'channel 3 is a drive output; a hardware station checks Range x Sensitivity at arming'},
            ]},
        },
    },
    'event_random_state': {
        'type': 'event', 'topic': 'random.state', 'seq': 412, 'data': ABORTED_STATE,
    },
    'event_session_changed': {
        'type': 'event', 'topic': 'session.changed', 'seq': 7,
        'data': {'role': 'observer',
                 'controller': {'name': 'Shell on bench-pc', 'present': False},
                 'orphan_s': 21.5},
    },
    'event_station_arming': {
        'type': 'event', 'topic': 'station.arming', 'seq': 8,
        'data': {'active': True, 'step': 'settling', 'elapsed_s': 12.5},
    },
    'event_random_log': {
        'type': 'event', 'topic': 'random.log', 'seq': 413,
        'data': {'run_id': 'r-0007', 'entries': [
            {'seq': 41, 'at_unix': 1793577731.2, 'kind': 'trip',
             'text': 'Envelope abort: 14 lines outside the abort band, worst +7.2 dB, at 0.0 dB.'},
        ]},
    },
    'response_error_controller_held': {
        'type': 'response', 'id': 2,
        'error': {'code': 'refused', 'reason': 'controller_held',
                  'message': 'Another client controls this service (Shell on bench-pc). Close '
                             'that client, or wait for it to release control.',
                  'detail': {'holder': 'Shell on bench-pc'}},
    },
    'response_error_above_spec_unconfirmed': {
        'type': 'response', 'id': 22,
        'error': {'code': 'refused', 'reason': 'above_spec_unconfirmed',
                  'message': 'This run goes to 8.56 g RMS, 3 dB above the test spec of 6.06 g '
                             'RMS. Confirm it to arm.',
                  'detail': {'above_spec': {
                      'db': 3, 'spec_grms_g': 6.06, 'grms_g': 8.56,
                      'message': 'This run goes to 8.56 g RMS, 3 dB above the test spec of 6.06 '
                                 'g RMS.',
                      'question': 'Did you mean -3 dB?'}}},
    },
    'response_error_table_invalid': {
        'type': 'response', 'id': 9,
        'error': {'code': 'bad_request', 'reason': 'table_invalid',
                  'message': 'The channel table has 2 errors, so it was not written.',
                  'detail': {
                      'errors': [
                          {'reason': 'zero_sensitivity', 'channel': 2,
                           'message': 'channel 2 has zero sensitivity'},
                          {'reason': 'physical_channel_shared', 'channel': 3,
                           'message': 'channel 3 is bound to cDAQ1Mod1/ai0, which channel 1 '
                                      'already uses; channels are never shared'},
                      ],
                      'warnings': []}},
    },
    # a table taken from a project: restored, and refused at arm until it is applied
    'request_channels_set_restored': {
        'type': 'request', 'id': 10, 'method': 'channels.set',
        'params': {'revision': 3, 'source': {'kind': 'project', 'name': 'Bracket table'},
                   'channels': [
                       _row(1, 'Control', 'control', None, 'g', 50, accel_abort=40),
                       _row(2, 'Drive', 'drive', None, 'V', 10)]},
    },
    'response_channels_get_restored': {
        'type': 'response', 'id': 11,
        'result': {
            'revision': 4,
            'channels': [
                _row(1, 'Control', 'control', None, 'g', 50, accel_abort=40),
                _row(2, 'Drive', 'drive', None, 'V', 10),
            ],
            'report': {'errors': [], 'warnings': []},
            'restored': RESTORED,
        },
    },
    'response_error_table_not_applied': {
        'type': 'response', 'id': 12,
        'error': {'code': 'refused', 'reason': 'table_not_applied',
                  'message': 'The channel table (revision 4) was restored from the project '
                             f'table "Bracket table" at {RESTORED["at"]} and has not been '
                             'applied; review it and apply it before arming.',
                  'detail': {'revision': 4, 'restored': RESTORED}},
    },
    'request_channels_apply': {
        'type': 'request', 'id': 13, 'method': 'channels.apply', 'params': {'revision': 4},
    },
    'response_channels_apply': {
        'type': 'response', 'id': 13,
        'result': {'revision': 4, 'applied': RESTORED,
                   'report': {'errors': [], 'warnings': []}},
    },
    # a connection's own project: an import, its progress, and the summary back
    'request_project_import': {
        'type': 'request', 'id': 31, 'method': 'project.import',
        'params': {'path': '/Users/someone/tests/bracket/geometry.unv',
                   'units': {'length_unit': 'mm'}},
    },
    # the requests the analysis service has not yet answered: an operation, and a view queued
    # behind it on the project
    'event_request_working': {
        'type': 'event', 'topic': 'request.working', 'seq': 12, 'data': {'ids': [31, 32]},
    },
    'event_project_progress': {
        'type': 'event', 'topic': 'project.progress', 'seq': 4,
        'data': {'done': 3, 'total': 4, 'path': '/Users/someone/tests/bracket/geometry.unv'},
    },
    'response_project_import': {
        'type': 'response', 'id': 31,
        'result': {'added': ['Geometry'], 'project': {
            'title': 'Bracket Survey', 'file': '/Users/someone/tests/bracket/survey.hforge',
            'modified': True, 'objects': [
                {'name': 'FRF', 'kind': 'frf', 'records': 22, 'source': 'SIM',
                 'units_defined': True, 'groups': ['Group 1']},
                {'name': 'Geometry', 'kind': 'geometry', 'units_defined': True,
                 'groups': []}]}},
    },
    # a long run that was stopped, added to the test on screen in a project of a person's own, its
    # time histories left in its folder
    'request_project_add_run': {
        'type': 'request', 'id': 33, 'method': 'project.add_run',
        'params': {'path': '/Users/someone/tests/runs/r-0003', 'test': '3f2a9c1b7e04'},
    },
    'response_project_add_run': {
        'type': 'response', 'id': 33,
        'result': {
            'test': '3f2a9c1b7e04', 'record': 'Run Record', 'added': ['response_psd', 'Run Record'],
            'left': [{'name': 'inputs', 'channels': 4, 'frames': 92160000, 'rate_hz': 25600.0,
                      'seconds': 3600.0, 'bytes': 2211840000}],
            'was': 'added', 'moved': False, 'made_test': False, 'by': 'told',
            'project': {
                'title': 'Bracket Survey', 'file': '/Users/someone/tests/bracket/survey.hforge',
                'units': None, 'modified': True, 'active_geometry': None, 'links': [],
                'details': {'article': 'Bracket', 'part_number': '123-4', 'serial_number': '',
                            'operator': '', 'notes': '', 'article_said': 'Bracket, part number 123-4'},
                'objects': [
                    {'name': 'Random Setup', 'kind': 'test_setup', 'units_defined': True,
                     'groups': []},
                    {'name': 'Random Channel Table', 'kind': 'channel_table',
                     'units_defined': True, 'groups': []},
                    {'name': 'response_psd', 'kind': 'psd', 'records': 4, 'source': 'SIM',
                     'units_defined': True, 'groups': ['Group 1']},
                    {'name': 'Run Record', 'kind': 'run_record', 'source': 'SIM',
                     'units_defined': True, 'groups': ['Group 1']}],
                'tests': [
                    {'id': '3f2a9c1b7e04', 'name': 'Axis X', 'module': 'random', 'kept': True,
                     'setup': 'Random Setup', 'table': 'Random Channel Table',
                     'mark': '2c26b46b68ffc68f-fcde2b2edba56bf4',
                     'runs': [{
                         'record': 'Run Record', 'run_uid': '5d0c', 'run_id': 'r-0003',
                         'title': 'Level 1', 'module': 'random', 'state': 'stopped',
                         'label': 'Stopped', 'said': 'operator stop: the operator pressed Stop.',
                         'source': 'SIM', 'started_unix': 1794240000.25,
                         'ended_unix': 1794243600.25, 'utc_offset_s': -25200,
                         'objects': ['response_psd', 'Run Record'],
                         'left': [{'name': 'inputs', 'channels': 4, 'frames': 92160000,
                                   'rate_hz': 25600.0, 'seconds': 3600.0, 'bytes': 2211840000}],
                         'left_in': '/Users/someone/tests/runs/r-0003', 'missing': [],
                         'run_folder': '/Users/someone/tests/runs/r-0003'}]},
                    {'id': '9b01de44c7a2', 'name': 'Axis Y', 'module': 'random', 'kept': True,
                     'setup': None, 'table': None, 'mark': 'none-none',
                     'runs': []}],
                'runs': []}},
    },
    # a zoomed plot asking again for the request that drew it, over the span it shows
    'request_op_run_span': {
        'type': 'request', 'id': 32, 'method': 'op.run',
        'params': {'op': 'project.plot', 'params': {'data': 'Time History', 'records': '1'},
                   'span': {'low': 0.34, 'high': 0.55, 'points': 2400}},
    },
    # table files by path: a channel table saved, a breakpoint table opened
    'request_tables_save': {
        'type': 'request', 'id': 41, 'method': 'tables.save',
        'params': {
            'kind': 'channels', 'path': '/Users/someone/tests/bracket/channels.hforge',
            'columns': ['channel', 'enabled', 'comment', 'role', 'control', 'drive', 'physical',
                        'iepe', 'iepe_bias', 'unit', 'sensitivity', 'range_max', 'polarity',
                        'control_group', 'abort_accel_g', 'abort_velocity_ips',
                        'abort_displacement_mil', 'node', 'direction', 'serial_number'],
            'rows': [
                [1, True, 'Table top', 'response', True, False, 'cDAQ1Mod1/ai0', True, 24, 'g',
                 10.2, 50, 'positive', 0, 30, None, None, 101, 'Z+', 'A1023'],
                [2, True, 'Fixture', 'reference', False, False, 'cDAQ1Mod1/ai1', False, None,
                 'lbf', 2.25, 500, 'negative', None, None, None, None, 7, 'X-', ''],
                [3, False, '', '', False, False, '', False, None, 'in/s', 100, 100, 'positive',
                 None, None, 5.5, 200, None, '', ''],
                [4, True, 'Drive', '', False, True, 'cDAQ1Mod2/ao0', False, None, 'V', 1000, 10,
                 'positive', None, None, None, None, None, '', ''],
                [5, True, 'Mil gauge', '', True, False, 'cDAQ1Mod1/ai2', False, None, 'mil', 50,
                 20, 'negative', 1, None, None, 300, None, '', '']]},
    },
    'response_tables_save': {
        'type': 'response', 'id': 41,
        'result': {'path': '/Users/someone/tests/bracket/channels.hforge'},
    },
    'request_tables_load': {
        'type': 'request', 'id': 42, 'method': 'tables.load',
        'params': {'path': '/Users/someone/tests/bracket/profile.csv', 'kind': 'breakpoints',
                   'table_kind': 'random_profile'},
    },
    'response_tables_load': {
        'type': 'response', 'id': 42,
        'result': {
            'kind': 'breakpoints', 'table_kind': 'random_profile',
            'columns': ['freq_hz', 'psd_g2_hz', 'slope_db_oct'],
            'rows': [[20, None, 3], [80, 0.04, None], [350, 0.04, None], [2000, None, -3]],
            'warnings': [("Left out the column 'Note': it is not a column of a random "
                          'profile.')],
            'x_unit': 'Hz', 'y_unit': 'g²/Hz'},
    },
    # a Sine limit channel's bound saved, each row in its own quantity
    'request_tables_save_bound': {
        'type': 'request', 'id': 43, 'method': 'tables.save',
        'params': {
            'kind': 'breakpoints', 'table_kind': 'sine_limit',
            'path': '/Users/someone/tests/bracket/bound.hforge',
            'columns': ['freq_hz', 'quantity', 'bound'],
            'rows': [[5, 'disp_pp_in', 0.5], [20, 'velocity_ips', 2], [100, 'accel_g', 3],
                     [2000, 'accel_g', 3]],
            'x_unit': 'Hz', 'y_unit': ''},
    },
    # a limit channel's gain opened into a table in Hz and g/V, which the file does not say
    'request_tables_load_gain': {
        'type': 'request', 'id': 44, 'method': 'tables.load',
        'params': {'path': '/Users/someone/tests/bracket/gain.csv', 'kind': 'breakpoints',
                   'table_kind': 'drive_gain', 'x_unit': 'Hz', 'y_unit': 'g/V'},
    },
    'response_tables_load_gain': {
        'type': 'response', 'id': 44,
        'result': {
            'kind': 'breakpoints', 'table_kind': 'drive_gain',
            'columns': ['freq_hz', 'gain'],
            'rows': [[50, 0.8], [400, 4], [2000, 1.5]],
            'warnings': [], 'x_unit': 'Hz', 'y_unit': 'g/V'},
    },
}


# --- MIMO Random and the law catalog (PROTOCOL.md, "MIMO Random", "Control Laws") ---

#: Eight lines of a 6.25 Hz grid and a two-channel reference on them: each PSD
#: 0.04, the cross spectrum 0.012 + 0.016j (coherence 0.25, phase 53.13 degrees),
#: packed as the upper triangle of each line, row by row: G00, G01, G11.
MIMO_LINES = [100.0 + 6.25 * k for k in range(8)]
MIMO_RE = [0.04, 0.012, 0.04] * 8
MIMO_IM = [0.0, 0.016, 0.0] * 8

MIMO_SETUP = {
    'title': 'Two-Axis Random',
    'operator': 'A. Operator', 'article': 'Bracket, serial 7', 'notes': 'first article',
    'specification': {'document': 'Test procedure 12', 'clause': '4.2'},
    'record': {'streams': True},
    'channels': {
        'controls': [{'channel': 1, 'alarm_db': [3, 3], 'abort_db': [6, 6]},
                     {'channel': 2, 'alarm_db': [3, 3], 'abort_db': [6, 6]}],
        'drives': [{'channel': 3, 'ceiling_vrms': 2, 'abort_vrms': None},
                   {'channel': 4, 'ceiling_vrms': 2, 'abort_vrms': 3}],
    },
    'space': {'kind': 'physical'},
    'reference': {'kind': 'inline', 'freqs_hz': MIMO_LINES, 'n': 2, 're': MIMO_RE, 'im': MIMO_IM},
    'law': {'id': 'pinv_closed', 'params': {'convergence': 0.5}},
    'estimation': {'fs_hz': 8192, 'n_pts': 4096, 'frames_per_loop': 8, 'window': 'hann',
                   'overlap': 0.5, 'memory_loops': 4},
    'identification': {'level_db': -20, 'frames': 32, 'noise_frames': 16, 'coherence_floor': 0.5,
                       'condition_limit': 1000, 'review': True},
    'control': {'frf': 'hold', 'level_ramp_s': 3, 'shutdown_ramp_s': 3, 'max_loops_out': 5},
    'schedule': {'mode': 'auto', 'levels': [{'db': -6, 'dwell_s': 10}, {'db': 0}],
                 'full_level_s': 60},
    'backend': {'kind': 'sim'},
}

MIMO_LAW_REF = {'id': 'pinv_closed', 'name': 'pseudo-inverse, closed loop', 'version': '1.3.0',
                'sha256': None}

MIMO_SHAPE = {'controls': 2, 'drives': 2, 'space': 'physical', 'dofs': None, 'shape': 'square',
              'labels': ['Control X', 'Control Y'], 'drive_labels': ['Shaker X', 'Shaker Y'],
              'bands': [{'alarm_db': [3, 3], 'abort_db': [6, 6]}] * 2}

MIMO_GRID = {'fs_hz': 8192, 'n_pts': 4096, 'df_hz': 2, 'lines': 8, 'loop_s': 2.25, 'actual': False}


def _mimo_state(**over) -> dict:
    state = {
        'run_id': 'm-0003', 'state': 'configured', 'phase': 'idle', 'title': 'Two-Axis Random',
        'source': 'SIM', 'station': {'kind': 'sim', 'class': 'sim', 'devices': []},
        'grid': MIMO_GRID, 'clock': None, 'shape': MIMO_SHAPE, 'mode': 'auto',
        'levels_db': [-6, 0], 'level_db': None, 'elapsed_s': None, 'at_level_s': None,
        'remaining_at_level_s': None, 'loop': 0, 'alarm': False, 'control_error_db': [],
        'gates': None, 'caps': [], 'drive_rms_v': [], 'law': MIMO_LAW_REF, 'faults': [],
        'override': None, 'overrides': [], 'prediction': None, 'excluded': [], 'end': None,
        'record': None,
    }
    state.update(over)
    return state


def _mimo_validation(errors=(), law_admitted=True) -> dict:
    return {
        'ok': not errors, 'errors': list(errors), 'warnings': [],
        'shape': {'controls': 2, 'drives': 2, 'space': 'physical', 'dofs': None,
                  'shape': 'square'},
        'transforms': {'response': None, 'drive': None},
        'reference': {'source': 'inline', 'lines': 8, 'n': 2, 'band_hz': [100, 143.75],
                      'min_eigenvalue_ratio': 0, 'rank_min': 2, 'rank_max': 2,
                      'repaired_lines': 0},
        'feasibility': [
            {'channel': ch, 'ceiling_vrms': 2, 'verdict': 'not_evaluated', 'predicted_vrms': None,
             'message': 'The drive this test needs is predicted after system identification, '
                        'before the loop engages.'} for ch in (3, 4)],
        'law': {**MIMO_LAW_REF, 'admitted': law_admitted},
    }


MIMO_GATES = {'coherence_min': 0.962, 'coherence_floor': 0.5, 'condition_max': 12.5,
              'condition_limit': 1000, 'passed': True, 'coherence': [0.962, 0.981]}

MIMO_RUNNING = _mimo_state(
    state='running', phase='engaged', level_db=-6, elapsed_s=31.5, at_level_s=4.5,
    remaining_at_level_s=5.5, loop=14, control_error_db=[0.42, -0.31], gates=MIMO_GATES,
    caps=[1, 0.875], drive_rms_v=[0.412, 0.388],
    prediction={'iteration': 1, 'law': MIMO_LAW_REF, 'drive_rms_v': [0.82, 0.77],
                'ceiling_vrms': [2, 2], 'error_db': [0.5, -0.5], 'drives_pass': True,
                'has_achievable': False, 'unreachable_db': [0, 0], 'drive_accel': [1.25, 1.1],
                'accel_control': [0, 1],
                'feasibility': [{'verdict': 'pass', 'message': ''},
                                {'verdict': 'not_evaluated', 'message': 'no shaker record'}],
                'limits': [{'channel': 5, 'description': 'Bracket', 'mark': 'limiting',
                            'words': 'Limit will be active from 310 to 320 Hz: it holds the drive '
                                     'down on 2 lines, by up to 6.0 dB'}]},
    record={'folder': '/data/runs/20261113-140000_mimo_random_m-0003', 'streams': 'on',
            'problem': None})

LAW_PINV_CLOSED = {'id': 'pinv_closed',
     'world': 'mimo',
     'builtin': True,
     'name': 'pseudo-inverse, closed loop',
     'version': '1.3.0',
     'author': 'Hertzforge',
     'summary': 'Starts from the regularized pseudo-inverse drive, then each loop corrects a '
                "lower-triangular factor of the reference from the measured error (Smallwood's "
                'coupling-matrix correction), autospectra first in channel order, each factor '
                'diagonal and each drive PSD held to a per-loop limit, the sources held to the '
                "system's rank. Every drive is positive semi-definite by construction.",
     'sha256': None,
     'check': {'status': 'built_in',
               'date': None,
               'tool_version': None,
               'cases': [],
               'hardware': True,
               'message': 'Built in: cleared for hardware.'},
     'params': [{'key': 'regularization',
                 'label': 'Regularization',
                 'help': 'How the inverse of the system treats weak directions. Truncated drops '
                         'singular values below the amount times the largest; Tikhonov damps every '
                         'one with the amount times the largest as the damping; none inverts every '
                         'singular value above the numerical floor.',
                 'kind': 'choice',
                 'options': ['truncated', 'tikhonov', 'none'],
                 'default': 'truncated'},
                {'key': 'regularization_amount',
                 'label': 'Regularization amount',
                 'help': 'Relative to the largest singular value on each line. For truncation, '
                         "1e-3 keeps the inverse's condition number under 1,000. Ignored with no "
                         'regularization.',
                 'kind': 'number',
                 'unit': '',
                 'min': 0,
                 'max': 1,
                 'step': 0.0001,
                 'default': 0.001},
                {'key': 'convergence',
                 'label': 'Convergence factor',
                 'help': "The fraction of each loop's correction applied. 1 applies it whole; "
                         'smaller values converge more slowly and average estimation noise.',
                 'kind': 'number',
                 'unit': '',
                 'min': 0.1,
                 'max': 1,
                 'step': 0.05,
                 'default': 0.5},
                {'key': 'cap_up_db',
                 'label': 'Largest rise per loop',
                 'help': "The most any drive's PSD, or any factor diagonal's square, may rise in "
                         "one loop. Never looser than the controller's own cap.",
                 'kind': 'number',
                 'unit': 'dB',
                 'min': 0.1,
                 'max': 3.5,
                 'step': 0.1,
                 'default': 3.5},
                {'key': 'cap_down_db',
                 'label': 'Largest fall per loop',
                 'help': "The most any drive's PSD, or any factor diagonal's square, may fall in "
                         "one loop. Never looser than the controller's own cap.",
                 'kind': 'number',
                 'unit': 'dB',
                 'min': 0.1,
                 'max': 6,
                 'step': 0.1,
                 'default': 6},
                {'key': 'rank_tolerance',
                 'label': 'Rank tolerance',
                 'help': 'Singular values of the system above this fraction of the largest count '
                         'toward its rank. The reference factor keeps no more independent sources '
                         'than the rank.',
                 'kind': 'number',
                 'unit': '',
                 'min': 0,
                 'max': 0.1,
                 'step': 1e-06,
                 'default': 1e-06},
                {'key': 'weighting',
                 'label': 'Error weighting',
                 'help': "How the least-squares inverse weighs each control's error when there are "
                         'more controls than drives: equally, or relative to its reference PSD so '
                         'a quiet control counts as much as a loud one. No effect on a square '
                         'system.',
                 'kind': 'choice',
                 'options': ['none', 'reference'],
                 'default': 'none'},
                {'key': 'frf_updates',
                 'label': 'Updates to replace the System ID FRF',
                 'help': "Each loop's measurement is averaged into the FRF the law works from. "
                         "After this many loops the measured FRF has replaced System ID's "
                         'completely, and from then on it is a running average over about this '
                         'many loops. Fewer follow the structure sooner; more average out more '
                         'noise.',
                 'kind': 'integer',
                 'unit': 'loops',
                 'min': 1,
                 'max': 10000,
                 'step': 1,
                 'default': 30,
                 'applies_with': 'frf_update'},
                {'key': 'frf_min_drive_percent',
                 'label': 'Minimum drive (0: off)',
                 'help': 'Every shaker keeps at least this much of the mean drive power on each '
                         'frequency line, so its FRF can be measured.',
                 'kind': 'number',
                 'unit': '%',
                 'min': 0,
                 'max': 50,
                 'step': 0.5,
                 'default': 1,
                 'applies_with': 'frf_update'},
                {'key': 'frf_max_correlation',
                 'label': 'Maximum shaker correlation (1: off)',
                 'help': "At most this much of any shaker's power may be predictable from the "
                         'other shakers, as a multiple coherence, so the shakers can be told '
                         'apart.',
                 'kind': 'number',
                 'unit': '',
                 'min': 0,
                 'max': 1,
                 'step': 0.01,
                 'default': 0.99,
                 'applies_with': 'frf_update'}],
     'diagnostics': [{'key': 'condition',
                      'label': 'Condition number',
                      'unit': '',
                      'help': 'Largest over smallest singular value of the system on each line '
                              '(weighted when the law weights). 0 out of band; 1e300 on a singular '
                              'line.',
                      'layout': 'per_line'},
                     {'key': 'kept',
                      'label': 'Singular values kept',
                      'unit': '',
                      'help': 'How many singular values of the system the inverse used on each '
                              'line.',
                      'layout': 'per_line'},
                     {'key': 'correction_db',
                      'label': 'Largest drive change',
                      'unit': 'dB',
                      'help': "The largest change of any drive's PSD on any line from the law's "
                              'previous drive. 0 at the seed.',
                      'layout': 'scalar'},
                     {'key': 'clamped',
                      'label': 'Clamped factor diagonals',
                      'unit': '',
                      'help': 'Diagonal elements of the reference factor whose correction this '
                              'loop was held to the per-loop limit, over all lines.',
                      'layout': 'scalar'},
                     {'key': 'held_rows',
                      'label': 'Held factor rows',
                      'unit': '',
                      'help': 'Rows of the reference factor held this loop against wind-up, over '
                              'all lines: a source whose response is below -15 dB of what its row '
                              'commands, kept from growing, or a row brought down to 10 dB over '
                              'its target. Rows held loop after loop are directions the FRF '
                              'estimate holds and the structure does not follow.',
                      'layout': 'scalar'},
                     {'key': 'frf_updates',
                      'label': 'FRF updates',
                      'unit': '',
                      'help': 'The loops averaged into the FRF the law works from so far.',
                      'layout': 'scalar'},
                     {'key': 'frf_raised_lines',
                      'label': 'Lines raised for the FRF',
                      'unit': '',
                      'help': 'The lines where the minimum drive or the maximum shaker '
                              'correlation changed the drive on this loop.',
                      'layout': 'scalar'}],
     'shapes': ['square', 'more_controls_than_drives', 'fewer_controls_than_drives'],
     'needs': ['loop_spectra']}

#: A law file imported from the operator's folder, not yet checked.
LAW_IMPORTED = {
    'id': '9f2c4e6a8b0d1f3e5a7c9b1d3f5e7a9c0b2d4f6e8a0c2e4f6a8b0d2f4e6a8c0b',
    'world': 'mimo', 'builtin': False, 'name': 'notch-aware pseudo-inverse', 'version': '0.2.0',
    'author': 'A. Contributor', 'summary': 'A pseudo-inverse law that holds notched lines.',
    'sha256': '9f2c4e6a8b0d1f3e5a7c9b1d3f5e7a9c0b2d4f6e8a0c2e4f6a8b0d2f4e6a8c0b',
    'check': {'status': 'unchecked', 'date': None, 'tool_version': None, 'cases': [],
              'hardware': False,
              'message': 'This control law has not been checked on the simulator; check it '
                         'before it drives hardware.'},
    'params': [{'key': 'gain', 'label': 'Loop gain', 'help': 'The fraction of each correction '
                'applied.', 'kind': 'number', 'unit': '', 'min': 0.1, 'max': 1, 'step': 0.05,
                'default': 0.5}],
    'diagnostics': [{'key': 'held', 'label': 'Held lines', 'unit': '',
                     'help': 'Lines held this loop.', 'layout': 'scalar'}],
    'shapes': ['square', 'more_controls_than_drives'],
    'needs': ['last_drive'],
}

_TRIP_CAP = ('The change cap held drive 4 back on 721 lines for 5 loops in a row: the control '
             'law asked for more change than the core allows.')


def _check_case(name, plant, requirement, outcome, conv, at_full, final, line, settle, *,
                trip=None, capped=0, calls=3, ms=7.4, gate=True):
    """One case of a `laws.check` report, its `detail` in the controller's words."""
    gate_words = '' if gate else '; identification gate overridden for the check'
    detail = (f'{outcome}; {calls} calls, slowest {ms} ms of 2125 ms; 0 drive-lines repaired, '
              f'{capped} capped{gate_words}')
    return {
        'name': name, 'plant': plant, 'passed': True, 'detail': detail,
        'loops_to_converge': conv, 'loops_at_full': at_full, 'final_error_db': final,
        'worst_line_db': line, 'settle_db': settle, 'requirement': requirement, 'trip': trip,
        'misses': 0, 'rejected': 0, 'repaired_lines': 0, 'capped_lines': capped, 'calls': calls,
        'worst_call_ms': ms, 'budget_ms': 2125, 'gate_passed': gate,
    }


def _within(final, line):
    return (f'within +/- 1 dB 1 loop after full level (worst control {final} dB, worst line '
            f'{line} dB)')


#: `laws.check` on the imported law: the report (the open-loop law file's check, its
#: figures rounded; on the ill-conditioned plant the core's own judgement ended the run,
#: which that case allows) and one progress event. The Rust golden test rebuilds both
#: from the same figures through the controller's own serializers.
LAW_CHECK_REPORT = {'passed': True, 'recorded': True, 'tool_version': 'mimo-check 1', 'cases': [
    _check_case('modal 4 x 4', 'modal-4x4', 'converge', _within('0.46', '4.26'), 1, 1, 0.46,
                4.26, None),
    _check_case('modal 12 x 6', 'modal-12x6', 'settle',
                'settled after 20 loops at full level (worst control 1.98 dB, last changes under '
                '0.01 dB)', None, 20, 1.98, 11.06, 0.01, calls=22, ms=32.9),
    _check_case('ill-conditioned 12 x 6', 'modal-12x6-ill', 'survive',
                f'every call answered; the core ended the run by its own judgement ({_TRIP_CAP})',
                None, 2, 6.32, 10.55, None, trip=_TRIP_CAP, capped=7210, calls=5, ms=32.3,
                gate=False),
    _check_case('rigid plate 12 x 6', 'rigid-plate-12x6', 'settle', _within('0.62', '2.79'), 1, 1,
                0.62, 2.79, None, ms=5.7),
    _check_case('measurement noise 4 x 4', 'modal-4x4', 'converge', _within('0.77', '5.29'), 1, 1,
                0.77, 5.29, None),
    _check_case('level ladder 12 x 6', 'modal-12x6', 'settle', _within('0.36', '4.02'), 1, 1,
                0.36, 4.02, None, calls=6, ms=31.7),
]}
LAW_CHECK_EVENT = {'law_id': '9f2c4e6a8b0d1f3e5a7c9b1d3f5e7a9c0b2d4f6e8a0c2e4f6a8b0d2f4e6a8c0b',
                   'index': 2, 'of': 6, 'case': 'ill-conditioned 12 x 6', 'state': 'done',
                   'result': LAW_CHECK_REPORT['cases'][2]}
LAW_CHECKED = {**LAW_IMPORTED, 'check': {
    'status': 'passed', 'date': '2026-11-03T15:42:07Z', 'tool_version': 'mimo-check 1',
    'cases': [{'name': c['name'], 'passed': c['passed'], 'detail': c['detail']}
              for c in LAW_CHECK_REPORT['cases']],
    'hardware': True,
    'message': 'Checked against the simulated test articles and passed: cleared for hardware.',
}}

MODEL_HASH = 'sha256:' + '4b' * 32

MODEL_IDENTITY = {
    'design': {'name': 'Bracket', 'part_number': 'B-1', 'revision': 'A'},
    'unit': {'serial': 'SN 1'},
    'fixture': {'name': 'Plate'},
    'mounting': {'torque': '12 N m'},
    'amplifier_gains': [{'channel': 3, 'setting': '80 %'}],
}


def _decided(value, center_hz, channel=None, by='value'):
    """The number a verdict was decided on, and what it is of."""
    return {'by': by, 'value': value, 'center_hz': center_hz, 'channel': channel}


MODEL_LEDGER_ENTRY = {
    'seq': 2, 'at_unix': 1794578400.5, 'kind': 'before_test', 'verdict': 'current',
    'setup': 'same', 'source': 'SIM', 'unit_serial': 'SN 1',
    'worst_third_octave': {'center_hz': 500, 'value': 0.0157},
    'decided': _decided(0.0162, 500, 1),
}

#: What the ledger beside a model says of it.
MODEL_LEDGER = {
    'path': '/home/operator/hertzforge/models/bracket.ledger.json', 'checks': 3,
    'last': {**MODEL_LEDGER_ENTRY, 'seq': 3, 'at_unix': 1794664800, 'setup': 'other_unit',
             'verdict': 'compared_only', 'unit_serial': 'SN 2',
             'worst_third_octave': {'center_hz': 630, 'value': 0.31},
             'decided': _decided(0.31, 630)},
    'last_own': MODEL_LEDGER_ENTRY, 'open_hold': None, 'open_holds': [], 'problem': None,
    'not_recorded': None,
}

#: An earlier check that held its run and that nobody has acknowledged since.
MODEL_OPEN_HOLD = {
    **MODEL_LEDGER_ENTRY, 'seq': 1, 'at_unix': 1794495600, 'verdict': 'changed',
    'worst_third_octave': {'center_hz': 500, 'value': 0.199},
    'decided': _decided(0.214, 500, 1),
    'why': 'the reading is over the upper gate',
    'run_uid': '0f8c2a4e-5b1d-4c7a-9e36-7d2b8a5c1f04', 'test': 'mimo_random',
    'folder': '/home/operator/hertzforge/models/bracket',
}

MODEL_HOLD_WORDS = ('The response has changed from the model. The run holds until a person '
                    'acknowledges it with a reason, or stops it. Too few lines could be judged at '
                    'channel 2 (Control Y). Here, the reading is over the upper gate.')

#: What a check costs beside the identification it takes the place of.
MODEL_TIMES = {
    'identification_s': 102, 'check_burst_s': 54, 'default_mode': 'step',
    'message': 'This test identifies in about 102 s, and the check burst that takes its place in '
               'Step takes about 54 s. What Step is for is a verdict on the test article before the '
               'test: the run also holds for the check, so it may start no sooner.'}

#: How loud that burst is, beside the test.
MODEL_BURST = {
    'seconds': 54, 'at_level_s': 46, 'drive_v': {'rms': 0.0455, 'peak': 0.241},
    'drives': [{'channel': 5, 'rms': 0.0454, 'peak': 0.238},
               {'channel': 6, 'rms': 0.0455, 'peak': 0.241}],
    'capped_by': 'identification',
    'channels': [
        {'channel': 1, 'label': 'Control X', 'unit': 'g', 'burst': {'rms': 0.282, 'peak': 1.49},
         'test': {'rms': 2.82, 'peak': 14.9}, 'rms_db': -20, 'peak_db': -20},
        {'channel': 2, 'label': 'Control Y', 'unit': 'g', 'burst': {'rms': 0.187, 'peak': 0.99},
         'test': {'rms': 1.87, 'peak': 9.9}, 'rms_db': -20, 'peak_db': -20}],
    'plays': None, 'above_test': False,
    'message': 'The check burst drives the test article with random noise for about 54 s, 46 s of '
               'it at its level. By the model that is 0.282 g rms and a peak of 1.49 g at channel '
               '1 (Control X), the most of any channel against the test: -20.0 dB in rms and '
               '-20.0 dB in peak against the test at full level.'}

#: A model whose check read changed: the run holds for a person.
MODEL_LOADED = {
    'path': '/home/operator/hertzforge/models/bracket', 'content_hash': MODEL_HASH,
    'ledger': '/home/operator/hertzforge/models/bracket.ledger.json',
    'history': MODEL_LEDGER, 'refresh': {'used': None, 'problem': None}, 'not_checked': [],
    'time': MODEL_TIMES, 'burst': MODEL_BURST, 'playing': None,
    'source': 'SIM', 'design': MODEL_IDENTITY['design'], 'unit': MODEL_IDENTITY['unit'],
    'level': {'index': 0, 'of': 1, 'overall_db': -20.1, 'chosen': 'nearest', 'asked_db': -18.5,
              'checked': 0},
    'climb': None,
    'outside': {
        'band_hz': None, 'overall_db': {'asked': 0, 'measured': -20.1},
        'gauges': [{'model_channel': 1, 'asked': 2.6, 'highest': 0.28}],
        'message': 'This test goes past what the model was measured at. The model is held as '
                   'it was measured, and how the test article answers above that is not known '
                   'from it.'},
    'lines': {'known': 671, 'band': 671},
    'gates': {'current_below': 0.05, 'changed_above': 0.1, 'basis': 'floor'},
    'mode': 'start_at_level', 'held': True, 'check_after': True,
    'declared_by': {'by': 'R. Example', 'reason': 'Nothing was moved since the survey'},
    'identity': {
        'setup': 'same',
        'unit': {'part': 'unit', 'name': 'serial', 'outcome': 'same', 'model': 'SN 1',
                 'test': 'SN 1'},
        'differences': [], 'only_in_model': [], 'only_in_test': [], 'not_same_because': []},
    'mode_in_force': 'start_at_level', 'mode_reason': None, 'waiting': 'acknowledge',
    'hold': {'because': ['over_upper_gate'], 'message': MODEL_HOLD_WORDS,
             'recorded': True},
    'bursts': {'played': 1, 'left': 2},
    'checks': [{
        'kind': 'before_test', 'at_unix': 1794750000, 'verdict': 'changed',
        'would_read': None, 'message': MODEL_HOLD_WORDS,
        'alarms': {'over_upper_gate': True, 'common_gain': False, 'one_gauge': False,
                   'resonance': False},
        'gauges': [{'channel': 1, 'label': 'Control X', 'judged': 1, 'changed': True,
                    'worst': {'center_hz': 500, 'value': 0.214}},
                   {'channel': 2, 'label': 'Control Y', 'judged': 0.42, 'changed': False,
                    'worst': {'center_hz': 800, 'value': 0.031}}],
        'setup': 'same',
        'reading': {
            'method': 'response_change/1', 'whole_band_median': 0.028,
            'worst_third_octave': {'center_hz': 500, 'value': 0.199}, 'resonance_shifts': [],
            'resonances_appeared': [], 'resonances_gone': [],
            'significant_line_fraction': 0.857,
            'worst_gauge': {'channel': 1, 'center_hz': 500, 'value': 0.214},
            'gauges_not_judged': [2]},
        'decided': _decided(0.214, 500, 1),
        'gates': {'current_below': 0.05, 'changed_above': 0.1, 'basis': 'floor'},
        'sorting': [{'pattern': 'unsorted'},
                    {'pattern': 'gauge_not_judged', 'gauges': [{'channel': 2}]}],
        'extent': {'kind': 'one_band', 'first_center_hz': 500, 'last_center_hz': 630},
        'worst_band_noise': 0.0054, 'lines': {'compared': 671, 'band': 671}, 'repeat': False,
        'overall_db': -20.05,
        'exposure': {
            'seconds': 54,
            'response_rms': [{'channel': 1, 'label': 'Control X', 'unit': 'g', 'rms': 0.282,
                              'peak': 1.31},
                             {'channel': 2, 'label': 'Control Y', 'unit': 'g', 'rms': 0.187,
                              'peak': 0.87}],
            'drive_rms_v': [0.0454, 0.0455], 'drive_peak_v': [0.229, 0.231]},
        'action': {'kind': 'stopped_for_person', 'note': 'the reading is over the upper gate'},
        'ledger_seq': 4}],
    'check_seconds': 54, 'acknowledged': None, 'start_checks': [],
}

#: Two holds that no person has answered.
MODEL_OPEN_HOLDS = [
    {**MODEL_LEDGER_ENTRY, 'seq': seq, 'at_unix': at, 'verdict': 'changed',
     'worst_third_octave': {'center_hz': 400, 'value': value},
     'decided': _decided(value, 400),
     'why': 'the reading is over the upper gate', 'run_uid': uid, 'test': 'mixed',
     'folder': '/home/operator/hertzforge/models/bracket'}
    for seq, at, value, uid in (
        (4, 1794664800, 0.31, '0f8c2a4e-5b1d-4c7a-9e36-7d2b8a5c1f04'),
        (5, 1794751200, 0.34, '5a1d7c30-94e2-4b8f-a6c1-2e0f9b7d3c18'))]

#: Both of them, as one person's word closes them.
MODEL_CLOSED_HOLDS = [{'seq': h['seq'], 'run_uid': h['run_uid'], 'folder': h['folder']}
                      for h in MODEL_OPEN_HOLDS]

#: A Mixed Mode run whose check is playing, with those two holds open.
MODEL_PLAYING = {
    **MODEL_LOADED, 'check_after': False, 'waiting': None, 'hold': None, 'checks': [],
    'mode': 'step', 'mode_in_force': 'step',
    'history': {**MODEL_LEDGER, 'open_hold': MODEL_OPEN_HOLDS[1], 'open_holds': MODEL_OPEN_HOLDS},
    'playing': {'after': False, 'part': 2, 'parts': 4, 'level_db': -10, 'seconds': 6.5,
                'seconds_left': 47.5,
                'gauges': [{'channel': 1, 'label': 'Control X', 'unit': 'g', 'rms': 0.0281}]},
}

#: A TWR run that a person let go on past them, whose own identification is above the test.
MODEL_ANSWERED = {
    **MODEL_LOADED, 'check_after': False, 'waiting': None, 'hold': None, 'mode': 'step',
    'mode_in_force': 'step',
    'acknowledged': {
        'by': 'R. Example', 'seat': 'Shell (controller)', 'at_unix': 1794751300,
        'reason': 'The added mass is intended', 'closes': MODEL_CLOSED_HOLDS,
        'recorded_in': ['/home/operator/hertzforge/models/bracket.ledger.json',
                        '/home/operator/Hertzforge_Data/model_holds/holds.json']},
    'burst': {**MODEL_BURST, 'capped_by': 'test', 'plays': 99, 'identification': {
        'drive_v': {'rms': 0.0967, 'peak': 0.472}, 'rms_db': 15.9, 'peak_db': 10,
        'above_test': True,
        'message': "The test's own identification plays 0.0967 V rms for about 4 s. By the model "
                   'that is about +15.9 dB in rms and +10.0 dB in peak against the test at full '
                   'level, so it drives the test article harder than the test does.'}},
    'checks': [{
        **MODEL_LOADED['checks'][0],
        'message': 'R. Example went on after this reading: The added mass is intended. '
                   'This closes every open hold of this model: entries 4, 5 of its ledger.',
        'closes': MODEL_CLOSED_HOLDS,
        'action': {'kind': 'accepted_by_person', 'person': 'R. Example',
                   'note': 'The added mass is intended'},
        'ledger_seq': 6}],
}


def _read(value, gauge):
    """A reading of every gauge, with what its verdict was decided on."""
    read = {**MODEL_LOADED['checks'][0]['reading'],
            'whole_band_median': round(value / 2, 4), 'significant_line_fraction': 0.12,
            'worst_third_octave': {'center_hz': 500, 'value': value},
            'worst_gauge': {'channel': 1, 'center_hz': 500, 'value': gauge}}
    del read['gauges_not_judged']
    return {'reading': read, 'decided': _decided(gauge, 500, 1)}


#: What a check that found little or nothing has in place of the one that held.
MODEL_QUIET = {
    'alarms': {'over_upper_gate': False, 'common_gain': False, 'one_gauge': False,
               'resonance': False},
    'gauges': [{'channel': 1, 'label': 'Control X', 'judged': 1, 'changed': False,
                'worst': {'center_hz': 500, 'value': 0.021}},
               {'channel': 2, 'label': 'Control Y', 'judged': 1, 'changed': False,
                'worst': {'center_hz': 800, 'value': 0.018}}],
    'sorting': [], 'extent': {'kind': 'nowhere'}}

#: The same model in a Random run that completed: it took an earlier run's check for its
#: own, and the check after it renewed the model.
MODEL_AFTER = {
    **MODEL_LOADED, 'mode': 'step', 'mode_in_force': 'step',
    'waiting': None, 'hold': None, 'bursts': {'played': 1, 'left': 2},
    'checks': [
        {**MODEL_LOADED['checks'][0], 'verdict': 'current', 'would_read': None,
         'message': 'The response is the model\'s. The run goes on in step.',
         **MODEL_QUIET, **_read(0.018, 0.021),
         'relied_on': {'seq': 4, 'run_uid': '0f8c2a4e-5b1d-4c7a-9e36-7d2b8a5c1f04',
                       'at_unix': 1794750000},
         'exposure': {**MODEL_LOADED['checks'][0]['exposure'], 'seconds': 0},
         'action': {'kind': 'ladder_run', 'note': 'no burst was played: the check of entry 4 '
                                                  'stands for this one'},
         'ledger_seq': 5},
        {**MODEL_LOADED['checks'][0], 'kind': 'after_test', 'at_unix': 1794750900,
         'exposure': {'seconds': 54, 'drive_rms_v': [0.0454], 'drive_peak_v': [0.229],
                      'response_rms': [{'channel': 1, 'label': 'Control X', 'unit': 'g',
                                        'rms': 0.282, 'peak': 1.31}]},
         'verdict': 'drifted', 'would_read': None,
         'message': 'The response has drifted a little from the model.',
         **MODEL_QUIET, **_read(0.048, 0.061),
         'gauges': [{'channel': 1, 'label': 'Control X', 'judged': 1, 'changed': True,
                     'worst': {'center_hz': 500, 'value': 0.061}},
                    {'channel': 2, 'label': 'Control Y', 'judged': 1, 'changed': False,
                     'worst': {'center_hz': 800, 'value': 0.018}}],
         'sorting': [{'pattern': 'unsorted'}],
         'extent': {'kind': 'one_band', 'first_center_hz': 500, 'last_center_hz': 630},
         'against_before': {
             'verdict': 'current', **_read(0.018, 0.021), 'alarms': MODEL_QUIET['alarms']},
         'renewed': {'path': '/home/operator/hertzforge/models/bracket-after-r-0007',
                     'content_hash': MODEL_HASH},
         'action': {'kind': 'burst_refresh', 'child_model': MODEL_HASH}, 'ledger_seq': 6}],
}

#: What a preview says of the same model on a setup nobody vouches for.
MODEL_PREVIEW = {
    'path': '/home/operator/hertzforge/models/bracket', 'content_hash': MODEL_HASH,
    'design': MODEL_IDENTITY['design'], 'unit': MODEL_IDENTITY['unit'],
    'setup': {'station': {'kind': 'sim', 'devices': []}, 'controls': 2, 'limits': 0, 'drives': 2,
              'declared': {'fixture': MODEL_IDENTITY['fixture'],
                           'mounting': MODEL_IDENTITY['mounting'],
                           'amplifier_gains': MODEL_IDENTITY['amplifier_gains']}},
    'made': {'source': 'SIM', 'by': 'stored_from_test', 'at_unix': 1794492000.25,
             'utc_offset_s': -25200,
             'run': {'run_uid': '0f6c2b1e-5d1a-4a7e-9c55-2f1f7a3f9b10', 'test': 'mimo_random',
                     'folder': '20261112-120000_mimo_random_m-0002'},
             'software': '0.1.54'},
    'band_hz': [160, 1500], 'df_hz': 2,
    'levels': [{'overall_db': -20.1, 'seconds': 40.25}],
    'level': {'index': 0, 'of': 1, 'overall_db': -20.1, 'chosen': 'highest', 'asked_db': None,
              'checked': 0},
    'climb': None,
    'ledger': {**MODEL_LEDGER, 'open_hold': MODEL_OPEN_HOLD, 'open_holds': [MODEL_OPEN_HOLD]},
    'comparison': {
        'run_id': 'm-0003',
        'identity': {
            **MODEL_LOADED['identity'], 'setup': 'remounted',
            'not_same_because': [('nobody declared the setup untouched since the model was '
                                  'measured')]},
        'cannot_stand_in_because': [], 'lines': MODEL_LOADED['lines'],
        'outside': MODEL_LOADED['outside']},
    'modes': {
        'compare': {'allowed': True, 'refusal': None},
        'step': {'allowed': True, 'refusal': None},
        'start_at_level': {'allowed': False, 'refusal': {
            'reason': 'start_at_level_refused',
            'message': "Start at level is for the model's own unit and untouched setup: nobody "
                       'declared the setup untouched since the model was measured. Load the '
                       'model with mode step.'}}},
}

MIMO_TEXT_GOLDENS = {
    'request_mimo_random_setup': {
        'type': 'request', 'id': 31, 'method': 'mimo_random.setup',
        'params': {'setup': MIMO_SETUP},
    },
    'response_mimo_random_setup': {
        'type': 'response', 'id': 31,
        'result': {'state': _mimo_state(), 'validation': _mimo_validation()},
    },
    'response_error_setup_invalid': {
        'type': 'response', 'id': 32,
        'error': {'code': 'bad_request', 'reason': 'setup_invalid',
                  'message': 'The MIMO setup has 1 error; correct it and send it again.',
                  'detail': _mimo_validation(errors=[
                      {'reason': 'control_unknown_channel', 'channel': 9,
                       'message': 'Channel 9 is not an enabled control row of the channel '
                                  'table; set its role to control, or remove it from the '
                                  'setup.'}])},
    },
    'event_mimo_random_status': {
        'type': 'event', 'topic': 'mimo_random.status', 'seq': 77, 'data': MIMO_RUNNING,
    },
    'request_mimo_random_override': {
        'type': 'request', 'id': 33, 'method': 'mimo_random.override',
        'params': {'ack': 'Coherence is low below 30 Hz where the fixture is stiff; accepted.'},
    },
    # A prediction over a drive ceiling holds the run until it too is acknowledged.
    'request_mimo_random_override_prediction': {
        'type': 'request', 'id': 39, 'method': 'mimo_random.override',
        'params': {'ack': 'Drive 2 is predicted 0.4 dB over its ceiling; the ceiling holds it '
                          'and the error is accepted for this run.',
                   'reason': 'prediction_exceeded'},
    },
    # Virtual control with a tolerance band per degree of freedom, and every
    # optional setup field the run service takes.
    'request_mimo_random_setup_virtual': {
        'type': 'request', 'id': 40, 'method': 'mimo_random.setup',
        'params': {'setup': {
            **MIMO_SETUP,
            'channels': {
                'controls': [{'channel': 1}, {'channel': 2}],
                'drives': [{'channel': 3, 'ceiling_vrms': 2, 'abort_vrms': None, 'peak_v': 6,
                            'shaker': None, 'moving_mass_lb': 12.5},
                           {'channel': 4, 'ceiling_vrms': 2, 'abort_vrms': 3, 'peak_v': 6,
                            'shaker': None, 'moving_mass_lb': 12.5}],
                'limits': [{'channel': 5, 'ceiling': 0.04, 'abort_margin_db': 3}],
                'virtual_limits': [
                    {'label': 'Lean', 'weights': [1, -1], 'unit': 'g', 'ceiling': 0.02,
                     'abort_margin_db': 3},
                    {'label': 'Bounce', 'weights': [0.5, 0.5], 'weights_im': [0.5, -0.5],
                     'ceiling': [[20, 0.02], [200, 0.005], [2000, 0.005]]}],
                'article_mass_lb': 40,
            },
            'space': {'kind': 'virtual', 'dofs': ['Sum', 'Difference'],
                      'response_transform': {'rows': 2, 'cols': 2, 'values': [0.5, 0.5, 1, -1]},
                      'drive_transform': None,
                      'dof_bands': [{'alarm_db': [2, 2], 'abort_db': [4, 4]},
                                    {'alarm_db': [3, 3], 'abort_db': [6, 6]}]},
            'control': {'frf': 'update', 'level_ramp_s': 3,
                        'shutdown_ramp_s': 3, 'max_loops_out': 5, 'cap_up_db': 2,
                        'cap_down_db': 4, 'law_budget': 0.2, 'law_misses': 2},
        }},
    },
    # A control with low coherence taken out of control at the gate, kept as a monitor.
    'request_mimo_random_exclude': {
        'type': 'request', 'id': 42, 'method': 'mimo_random.exclude',
        'params': {'controls': [1],
                   'ack': 'Control Y sits on a fixture node; kept as a monitor for this run.'},
    },
    # The achievable reference on the Predict page, as a block of the grid.
    'request_mimo_random_subscribe_pred_sdm': {
        'type': 'request', 'id': 41, 'method': 'mimo_random.subscribe',
        'params': {'rate_hz': 2, 'plots': [
            {'id': 'ach', 'quantity': 'pred_sdm', 'block': [0, 1], 'points': 256},
            {'id': 'acc', 'quantity': 'pred_drive_accel', 'diagonal': True},
        ]},
    },
    'response_mimo_random_report': {
        'type': 'response', 'id': 34,
        'result': {'report': {
            'run_id': 'm-0003', 'title': 'Two-Axis Random', 'source': 'SIM', 'grid': MIMO_GRID,
            'shape': MIMO_SHAPE, 'law': MIMO_LAW_REF, 'loops': 52,
            'controls': [
                {'label': 'Control X', 'rms': 0.5821, 'reference_rms': 0.5657, 'error_db': 0.25},
                {'label': 'Control Y', 'rms': 0.5528, 'reference_rms': 0.5657, 'error_db': -0.2},
            ],
            'drives': [
                {'channel': 3, 'label': 'Shaker X', 'rms_v': 0.8231, 'ceiling_vrms': 2,
                 'min_cap': 0.875},
                {'channel': 4, 'label': 'Shaker Y', 'rms_v': 0.7764, 'ceiling_vrms': 2,
                 'min_cap': 1},
            ],
            'gates': MIMO_GATES, 'override': None, 'overrides': [],
            'end': {'outcome': 'completed', 'message': 'The schedule finished.', 'at_s': 102.5,
                    'level_db': 0, 'trip': None},
        }},
    },
    'request_laws_list': {
        'type': 'request', 'id': 35, 'method': 'laws.list', 'params': {'world': 'mimo'},
    },
    'response_laws_list': {
        'type': 'response', 'id': 35,
        'result': {'laws': [LAW_PINV_CLOSED], 'problems': [
            {'file': '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef.wasm',
             'reason': 'its contents have the SHA-256 '
                       'fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210, not '
                       'the one it is named by'}]},
    },
    'request_laws_import': {
        'type': 'request', 'id': 36, 'method': 'laws.import',
        'params': {'path': '/home/operator/laws/notch_pinv.wasm'},
    },
    'response_laws_import': {
        'type': 'response', 'id': 36, 'result': {'law': LAW_IMPORTED},
    },
    'request_laws_check': {
        'type': 'request', 'id': 39, 'method': 'laws.check',
        'params': {'path': '/home/operator/laws/notch_pinv.wasm', 'params': {'gain': 0.5}},
    },
    'response_laws_check': {
        'type': 'response', 'id': 39,
        'result': {'law': LAW_CHECKED, 'report': LAW_CHECK_REPORT},
    },
    'event_laws_check': {
        'type': 'event', 'topic': 'laws.check', 'seq': 412, 'data': LAW_CHECK_EVENT,
    },
    'request_mimo_random_identification_load': {
        'type': 'request', 'id': 38, 'method': 'mimo_random.identification.load',
        'params': {'path': '/home/operator/hertzforge/identification/two_axis'},
    },
    'response_mimo_random_identification_load': {
        'type': 'response', 'id': 38,
        'result': {'identification': {
            'path': '/home/operator/hertzforge/identification/two_axis',
            'setup_hash': '9f3c2a7e5b1d0c84', 'frames': 64, 'level_db': -20.3,
            'drive_vrms': [0.0512, 0.0498]}},
    },
    # A stored model: named by its folder and its hash, and the check that read it.
    'request_mimo_random_model_store': {
        'type': 'request', 'id': 43, 'method': 'mimo_random.model.store',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'identity': MODEL_IDENTITY},
    },
    'response_mimo_random_model_store': {
        'type': 'response', 'id': 43, 'result': {'model': {
            'path': '/home/operator/hertzforge/models/bracket', 'content_hash': MODEL_HASH,
            'ledger': '/home/operator/hertzforge/models/bracket.ledger.json',
            'already_stored_at': [],
            'design': MODEL_IDENTITY['design'], 'unit': MODEL_IDENTITY['unit'],
            'source': 'SIM', 'overall_db': -20.1, 'band_hz': [160, 1500], 'df_hz': 2}},
    },
    'request_mimo_random_model_load': {
        'type': 'request', 'id': 44, 'method': 'mimo_random.model.load',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'content_hash': MODEL_HASH, 'mode': 'start_at_level',
                   'level': {'overall_db': -18.5}, 'identity': MODEL_IDENTITY,
                   'untouched': {'reason': 'Nothing was moved since the survey'},
                   'operator': 'R. Example', 'check_after': True},
    },
    # A model looked at before it is loaded: nobody has said the setup is untouched.
    'request_mimo_random_model_preview': {
        'type': 'request', 'id': 46, 'method': 'mimo_random.model.preview',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'identity': MODEL_IDENTITY},
    },
    'response_mimo_random_model_preview': {
        'type': 'response', 'id': 46, 'result': {'preview': MODEL_PREVIEW},
    },
    'request_mimo_random_model_acknowledge': {
        'type': 'request', 'id': 45, 'method': 'mimo_random.model.acknowledge',
        'params': {'reason': 'The added mass is intended', 'operator': 'R. Example'},
    },
    'event_mimo_random_model': {
        'type': 'event', 'topic': 'mimo_random.model', 'seq': 415,
        'data': {'run_id': 'm-0003', 'model': MODEL_LOADED},
    },
    # A saved identification set loaded onto a setup that a hold is open on: the run waits.
    'event_mimo_random_setup_hold': {
        'type': 'event', 'topic': 'mimo_random.status', 'seq': 418, 'data': _mimo_state(
            state='review', phase='earlier_hold', elapsed_s=0, gates=MIMO_GATES,
            setup_hold={
                'open_hold': MODEL_OPEN_HOLD, 'open_holds': [MODEL_OPEN_HOLD],
                'because': ['earlier_hold'],
                'message': 'A loaded identification set does not measure the article as it is now, '
                           'so the run holds until a person acknowledges it with a reason, or '
                           "stops it. Here, an earlier hold still awaits a person's "
                           'acknowledgment: a check on serial SN 1 of the model in '
                           '/home/operator/hertzforge/models/bracket held its run '
                           '0f8c2a4e-5b1d-4c7a-9e36-7d2b8a5c1f04 because the reading is over the '
                           'upper gate.',
                'waiting': True, 'acknowledged': None}),
    },
    # The same in a Random test, which has no check after the run.
    'request_random_model_store': {
        'type': 'request', 'id': 47, 'method': 'random.model.store',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'identity': MODEL_IDENTITY},
    },
    'request_random_model_load': {
        'type': 'request', 'id': 48, 'method': 'random.model.load',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'content_hash': MODEL_HASH, 'mode': 'step', 'identity': MODEL_IDENTITY},
    },
    'request_random_model_check': {
        'type': 'request', 'id': 56, 'method': 'random.model.check',
        'params': {'recent': True},
    },
    'request_random_model_acknowledge': {
        'type': 'request', 'id': 49, 'method': 'random.model.acknowledge',
        'params': {'operator': 'Robin Person', 'reason': 'The added mass is intended'},
    },
    'event_random_model': {
        'type': 'event', 'topic': 'random.model', 'seq': 416,
        'data': {'run_id': 'r-0007', 'model': MODEL_AFTER},
    },
    # The same in a Mixed Mode test.
    'request_mixed_model_store': {
        'type': 'request', 'id': 50, 'method': 'mixed.model.store',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'identity': MODEL_IDENTITY},
    },
    'request_mixed_model_load': {
        'type': 'request', 'id': 51, 'method': 'mixed.model.load',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'content_hash': MODEL_HASH, 'mode': 'step', 'identity': MODEL_IDENTITY},
    },
    'request_mixed_model_acknowledge': {
        'type': 'request', 'id': 52, 'method': 'mixed.model.acknowledge',
        'params': {'operator': 'Robin Person', 'reason': 'The added mass is intended'},
    },
    'event_mixed_model': {
        'type': 'event', 'topic': 'mixed.model', 'seq': 417,
        'data': {'run_id': 'x-0004', 'model': MODEL_PLAYING},
    },
    # The same in a TWR test.
    'request_twr_model_store': {
        'type': 'request', 'id': 53, 'method': 'twr.model.store',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'identity': MODEL_IDENTITY},
    },
    'request_twr_model_load': {
        'type': 'request', 'id': 54, 'method': 'twr.model.load',
        'params': {'path': '/home/operator/hertzforge/models/bracket',
                   'content_hash': MODEL_HASH, 'mode': 'step', 'identity': MODEL_IDENTITY},
    },
    'request_twr_model_acknowledge': {
        'type': 'request', 'id': 55, 'method': 'twr.model.acknowledge',
        'params': {'operator': 'Robin Person', 'reason': 'The added mass is intended'},
    },
    'event_twr_model': {
        'type': 'event', 'topic': 'twr.model', 'seq': 418,
        'data': {'run_id': 'w-0005', 'model': MODEL_ANSWERED},
    },
    # The error heatmap's two modes: the dB error and the coherence error.
    'request_mimo_random_subscribe_coh_error': {
        'type': 'request', 'id': 37, 'method': 'mimo_random.subscribe',
        'params': {'rate_hz': 5, 'plots': [
            {'id': 'heat', 'quantity': 'error_db', 'rows': 'all', 'points': 512},
            {'id': 'coh_heat', 'quantity': 'coh_error', 'rows': 'all', 'points': 512},
        ]},
    },
}


def _mimo_data_build() -> tuple[dict, dict]:
    """`mimo_random.data` for a subscription of a 2 by 2 block of the spectral matrix
    (packed, three lines), one coherence pair (four lines) and the error heatmap (two
    rows by four columns, f32): what the service's builders give for that run (the
    Rust golden test builds it so)."""
    arrays: dict = {}

    def push(dtype, shape, values):
        ident = f'a{len(arrays)}'
        arrays[ident] = (dtype, shape, values)
        return {'$array': ident}

    freq = {'label': 'Frequency', 'unit': 'Hz', 'scale': 'log'}
    sdm_lines = MIMO_LINES[:3]
    sdm = {'view': 'sdm', 'title': 'Spectral Matrix', 'channels': ['Control X', 'Control Y'],
           'packing': 'upper', 'unit': 'g²/Hz', 'x': freq,
           'x_values': push('f64', [3], sdm_lines)}
    sdm['measured'] = {'re': push('f64', [3, 3], MIMO_DATA_RE), 'im': push('f64', [3, 3], MIMO_DATA_IM)}
    sdm['reference'] = {'re': push('f64', [3, 3], MIMO_DATA_REF_RE),
                        'im': push('f64', [3, 3], MIMO_DATA_IM)}
    coh_lines = MIMO_LINES[:4]
    series = []
    for name, role, y in (('Measured', 'measured', MIMO_DATA_COH), ('Reference', 'reference', [0.25] * 4)):
        series.append({'name': name, 'role': role, 'x': push('f64', [4], coh_lines),
                       'y': push('f64', [4], y)})
    coh = {'view': 'spectrum', 'title': 'Coherence: Control X, Control Y', 'x': freq,
           'y': {'label': 'Coherence', 'unit': None, 'scale': 'linear'}, 'series': series,
           'link': 'frequency'}
    heat = {'view': 'heatmap', 'title': 'Error Heatmap',
            'rows': {'label': 'Control', 'ticks': ['Control X', 'Control Y']},
            'x': freq, 'x_values': push('f64', [4], coh_lines),
            'values': push('f32', [2, 4], MIMO_DATA_HEAT),
            'value': {'label': 'Error', 'unit': 'dB'},
            'row_bands': [{'alarm_db': [3, 3], 'abort_db': [6, 6]}] * 2,
            'lines_beyond': [[0, 0]] * 2}
    labels = ['Control X', 'Control Y']
    message = {
        'type': 'event', 'topic': 'mimo_random.data', 'seq': 120,
        'data': {
            'run_id': 'm-0003', 'source': 'SIM', 'state': 'running', 'phase': 'full_level',
            'loop': 30, 'elapsed_s': 70.5, 'level_db': 0,
            'plots': [
                {'id': 'grid', 'quantity': 'sdm', 'selector': {'block': [0, 1]}, 'labels': labels,
                 'views': [sdm]},
                {'id': 'coh01', 'quantity': 'coh', 'selector': {'pair': [0, 1]}, 'labels': labels,
                 'views': [coh]},
                {'id': 'heat', 'quantity': 'error_db', 'selector': {'rows': 'all'},
                 'labels': labels, 'views': [heat]},
            ],
        },
    }
    return message, arrays


#: The block's packed lines (G00, G01, G11 per line), every value exact in binary.
MIMO_DATA_RE = [0.0390625, 0.01171875, 0.041015625] * 3
MIMO_DATA_IM = [0.0, 0.015625, 0.0] * 3
MIMO_DATA_REF_RE = [0.0390625, 0.01171875, 0.0390625] * 3
MIMO_DATA_COH = [0.25, 0.2421875, 0.25, 0.234375]
MIMO_DATA_HEAT = [0.5, -0.25, 0.125, 0.0, -0.5, 0.25, 0.375, -0.125]


# --- classical shock (PROTOCOL.md, "Classical Shock") ---
#
# The configuration golden is the contract's example with every field given; its
# `derived` is what the control service computes for it (the Rust golden test
# recomputes it). The binary goldens carry short records whose values are exact in
# binary, laid out as the service's view builders lay them out (each series' x then
# y, every array numbered in traversal order).

SHOCK_SHAKER = {
    'name': 'Bench shaker', 'manufacturer': '', 'model': '', 'notes': '',
    'force_random': None, 'force_sine': {'value': 2000, 'basis': 'Peak'},
    'force_shock': {'value': 4000, 'basis': 'Peak'},
    'max_velocity_ips': {'value': 70, 'basis': 'Peak'},
    'max_displacement_in_pp': {'value': 1, 'basis': 'Peak'},
    'max_accel_bare_g': {'value': 100, 'basis': 'Peak'},
    'armature_mass_lb': 45, 'overturning_moment_limit_lbf_in': None, 'custom': [],
}

SHOCK_CONFIG = {
    'title': 'Half-Sine 20 g 11 ms',
    'pulse': {'shape': 'half_sine', 'amplitude_g': 20, 'duration_ms': 11, 'polarity': 'positive',
              'rise_frac': None, 'fall_frac': None,
              'compensation': {'shape': 'rectangular', 'pre_frac': 4, 'post_frac': 4,
                               'symmetric': True}},
    'standard': {'name': 'mil_std_810_516', 'tolerance_abort': 'full_level',
                 'overshoot_abort': None},
    'acquisition': {'fs_hz': 51200,
                    'srs': {'f_lo_hz': 20, 'f_hi_hz': 2000, 'bands_per_octave': 3,
                            'band_tol_db': 3},
                    'pvss': False},
    'schedule': {'mode': 'auto', 'levels_db': [-12, -9, -6, -3, 0], 'pulses': [1, 1, 1, 1, 3],
                 'start_db': -12, 'advance': 'on_pass', 'max_pulses_per_level': 5},
    'spacing': {'cooling_s': 1, 'settling_s': 0.5, 'compute_s': 0.25},
    'identification': {'level_db': -20, 'duration_s': 4, 'nfft': 8192, 'band_hz': [5, 5000],
                       'min_mean_coherence': 0.8, 'review': True},
    'control': {'law': {'id': 'fd_correct', 'params': {'beta': 0.5}},
                'band_hz': [5, 5000], 'coherence_floor': 0.9, 'tikhonov_floor': 0.05,
                'ref_floor_db': 50, 'min_band_energy': 0.9, 'law_budget': 0.25, 'law_misses': 3,
                'max_pulses': 100, 'max_peak_rise_db': 10, 'max_bin_rise_db': 10,
                'first_drive_ratio': 2, 'divergence_pulses': 3},
    # The monitor is on the control row: Classical Shock measures no other row.
    'limits': {'drive_vpk_ceiling': 0.5, 'drive_vpk_abort': 0.8, 'peak_accel_g': None,
               'monitors': [{'channel': 1, 'unit': 'g', 'peak_ceiling': 40,
                             'kind': 'between_pulse'}]},
    'feasibility': {'shaker': SHOCK_SHAKER,
                    'moving_mass_lb': {'armature': 45, 'slip_table': 0, 'drive_adapter': 3,
                                       'fixturing': 10, 'test_article': 12},
                    'residual_velocity_ips': 0.1, 'residual_disp_in': 0.001},
    'train': {'count': 5, 'spacing_s': 6},
    'gunfire': {'rounds_per_min': 30, 'rounds': 3},
    'operator': 'Operator', 'article': 'Bracket', 'notes': '',
    'specification': {'document': 'Example procedure', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '7'},
                 {'key': 'test_article', 'label': 'Test Article', 'value': 'Bracket'},
                 {'key': 'serial_number', 'label': 'SN', 'value': '0042'},
                 {'key': 'operator', 'label': 'Operator', 'value': ''}],
}

SHOCK_DERIVED = {
    'grid': {'fs_hz': 51200, 'record_len': 16384, 'actual': False},
    'reference': {'peak_g': 20, 'velocity_change_ips': 53.9588,
                  'displacement_pk_pk_in': 0.687732, 'main_start': 7372, 'main_len': 563},
    'quiet_window': {'worst_frac': 0.0795, 'limit_frac': 0.15, 'inside': True},
    'spacing_s': 1, 'call_budget_s': 0.25,
    'feasibility': {'verdict': 'pass', 'message': "The pulse is within the shaker's ratings."},
}

SHOCK_LAW_REF = {'id': 'fd_correct', 'name': 'frequency-domain correction', 'version': '0.1.0',
                 'sha256': None, 'misses': 0}
SHOCK_LEVELS = [-12, -9, -6, -3, 0]
SHOCK_STATION = {'kind': 'sim', 'class': 'sim', 'devices': []}


def _shock_state(**over) -> dict:
    s = {
        'run_id': 's-0001', 'state': 'configured', 'phase': 'idle',
        'title': SHOCK_CONFIG['title'], 'source': 'SIM', 'station': SHOCK_STATION,
        'grid': SHOCK_DERIVED['grid'], 'clock': None, 'mode': 'auto', 'levels_db': SHOCK_LEVELS,
        'level_db': None, 'rung': None,
        'pulses': {'fired': 0, 'passed': 0, 'at_level': 0, 'of_level': 0},
        'next_pulse_s': None, 'elapsed_s': None, 'alarm': False, 'identification': None,
        'prediction': None, 'last_pulse': None, 'law': SHOCK_LAW_REF, 'feasibility': None,
        'end': None,
    }
    s.update(over)
    return s


#: The third pulse of the golden run: -6 dB, passed, the law's call used.
SHOCK_ROW = {
    'index': 2, 'origin': 'ladder', 'scheduled_db': -6, 'commanded_db': -6, 'limit_scale': 1,
    'drive_vpk': 0.2, 'peak_g': 9.98, 'peak_ratio': 0.998, 'error_pct': 1.9,
    'velocity_change_ips': 27.02, 'velocity_change_ratio': 1.0014,
    'verdicts': {'envelope': True, 'velocity': True, 'substitution': True}, 'passed': True,
    'srs': {'bands': 21, 'passed_bands': 21}, 'at_s': 9.75,
    'law': {'used': True, 'miss': None, 'capped_bins': 0, 'peak_capped': False, 'call_ms': 1.4},
}

SHOCK_RUNNING = _shock_state(
    run_id='s-0003', state='running', phase='waiting',
    grid={'fs_hz': 51200, 'record_len': 8192, 'actual': True}, clock='shared',
    level_db=-6, rung=2, pulses={'fired': 3, 'passed': 3, 'at_level': 1, 'of_level': 1},
    next_pulse_s=0.6, elapsed_s=12.5,
    identification={'drive_vrms': 0.05, 'drive_vpk': 0.21, 'coherence_mean': 0.998,
                    'min_mean_coherence': 0.8, 'passed': True},
    prediction={'drive_vpk': 0.4, 'drive_vpk_ceiling': 0.5, 'drive_vpk_abort': 0.8,
                'response_peak_g': 20.1, 'velocity_pk_ips': 27.3, 'displacement_pk_pk_in': 0.69},
    last_pulse=SHOCK_ROW,
    feasibility={'verdict': 'pass', 'message': "The pulse is within the shaker's ratings.",
                 'checks': None})

#: The live frame mid-fire: a pulse playing at -6 dB.
SHOCK_LIVE = {
    'run_id': 's-0003', 'source': 'SIM', 'state': 'running', 'phase': 'firing', 'mode': 'auto',
    'level_db': -6, 'rung': 2, 'pulses': {'fired': 3, 'passed': 3, 'at_level': 1, 'of_level': 1},
    'next_pulse_s': None, 'fire': {'done': 2048, 'of': 8192},
}

#: Eight samples at 1 kHz, the main pulse from the third (t = 0), and the band over six.
SHOCK_FS = 1000.0
SHOCK_START = -2
SHOCK_REF = [0.0, -0.5, 0.0, 7.5, 10.0, 7.5, 0.0, -0.5]
SHOCK_BAND_START = 1
SHOCK_BAND_HI = [1.5, 1.5, 9.0, 11.5, 9.0, 1.5]
SHOCK_BAND_LO = [-1.5, -1.5, 6.0, 8.5, 6.0, -1.5]
SHOCK_MEASURED = [0.0, -0.25, 0.25, 7.25, 9.75, 7.75, 0.25, -0.5]
SHOCK_DRIVE = [0.0, -0.0125, 0.0, 0.1875, 0.25, 0.1875, 0.0, -0.0125]
SHOCK_SRS_F = [100.0, 200.0, 400.0]
SHOCK_SRS_REF = [12.5, 15.0, 11.0]
SHOCK_SRS_HI = [17.5, 21.0, 15.5]
SHOCK_SRS_LO = [9.0, 10.5, 7.75]
SHOCK_SRS_MEAS = [12.25, 15.5, 10.5]
SHOCK_ID_F = [100.0, 200.0, 300.0]
SHOCK_ID_GAIN = [0.5, 1.0, 0.75]
SHOCK_ID_PHASE = [-10.0, -20.0, -30.0]
SHOCK_ID_COH = [0.99, 0.5, 0.98]
SHOCK_ID_TRUSTED = [True, False, True]
SHOCK_ID_FLOOR = 0.9


def _times(start: int, n: int) -> list:
    return [(start + i) / SHOCK_FS for i in range(n)]


class _Arr:
    """Arrays numbered as the service numbers them: `a0`, `a1`, ... in push order."""

    def __init__(self):
        self.arrays: dict = {}

    def push(self, values, dtype='f64'):
        ident = f'a{len(self.arrays)}'
        self.arrays[ident] = (dtype, [len(values)], list(values))
        return {'$array': ident}

    def series(self, name, role, x, y):
        return {'name': name, 'role': role, 'x': self.push(x), 'y': self.push(y)}


def _axis(label, unit, scale):
    return {'label': label, 'unit': unit, 'scale': scale}


_TIME = _axis('Time', 's', 'linear')
_FREQ = _axis('Frequency', 'Hz', 'log')


def _spectrum(title, x, y, series, link):
    return {'view': 'spectrum', 'title': title, 'x': x, 'y': y, 'series': series, 'link': link}


def _shock_pulse_view(a: _Arr, measured=True) -> dict:
    n = len(SHOCK_REF)
    series = [a.series('Reference', 'reference', _times(SHOCK_START, n), SHOCK_REF)]
    bt = _times(SHOCK_START + SHOCK_BAND_START, len(SHOCK_BAND_HI))
    series.append(a.series('Tolerance high', 'tolerance', bt, SHOCK_BAND_HI))
    series.append(a.series('Tolerance low', 'tolerance', bt, SHOCK_BAND_LO))
    if measured:
        series.append(a.series('Measured', 'measured', _times(SHOCK_START, n), SHOCK_MEASURED))
    return _spectrum('Pulse', _TIME, _axis('Acceleration', 'g', 'linear'), series, 'time')


def _shock_drive_view(a: _Arr) -> dict:
    return _spectrum('Drive', _TIME, _axis('Drive', 'V', 'linear'),
                     [a.series('Drive', 'drive', _times(SHOCK_START, len(SHOCK_DRIVE)),
                               SHOCK_DRIVE)], 'time')


def _shock_srs_view(a: _Arr) -> dict:
    return _spectrum('SRS', _axis('Natural frequency', 'Hz', 'log'),
                     _axis('Peak acceleration', 'g', 'log'),
                     [a.series('Reference', 'reference', SHOCK_SRS_F, SHOCK_SRS_REF),
                      a.series('Band high', 'tolerance', SHOCK_SRS_F, SHOCK_SRS_HI),
                      a.series('Band low', 'tolerance', SHOCK_SRS_F, SHOCK_SRS_LO),
                      a.series('Measured', 'measured', SHOCK_SRS_F, SHOCK_SRS_MEAS)],
                     'frequency')


def _shock_kinematic_view(a: _Arr, title: str, unit: str, values: list) -> dict:
    return _spectrum(title, _TIME, _axis(title, unit, 'linear'),
                     [a.series('Reference', 'reference', _times(SHOCK_START, len(values)),
                               values)], 'time')


def _shock_identification_views(a: _Arr) -> list:
    gain = _spectrum('Identification Gain', _FREQ, _axis('Gain', 'g/V', 'log'),
                     [a.series('Gain', 'measured', SHOCK_ID_F, SHOCK_ID_GAIN)], 'frequency')
    phase = _spectrum('Identification Phase', _FREQ, _axis('Phase', 'deg', 'linear'),
                      [a.series('Phase', 'measured', SHOCK_ID_F, SHOCK_ID_PHASE)], 'frequency')
    tx = [f for f, t in zip(SHOCK_ID_F, SHOCK_ID_TRUSTED) if t]
    ty = [c for c, t in zip(SHOCK_ID_COH, SHOCK_ID_TRUSTED) if t]
    ends = [SHOCK_ID_F[0], SHOCK_ID_F[-1]]
    coh = _spectrum('Coherence', _FREQ, _axis('Coherence', None, 'linear'),
                    [a.series('Coherence', 'measured', SHOCK_ID_F, SHOCK_ID_COH),
                     a.series('Trusted bins', 'other', tx, ty),
                     a.series('Floor', 'tolerance', ends, [SHOCK_ID_FLOOR] * 2)], 'frequency')
    return [gain, phase, coh]


SHOCK_LAW_READING = {'view': 'reading', 'title': 'Law', 'rows': [
    {'label': 'Corrected bins', 'value': 412.0, 'unit': 'bins', 'status': 'info'},
    {'label': 'Bins at the rise limit', 'value': 3.0, 'unit': 'bins', 'status': 'info'},
    {'label': 'Drive change', 'value': 0.42, 'unit': 'dB', 'status': 'info'},
]}

#: The run's reading as the service writes it for the golden state, between pulses.
SHOCK_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Level', 'value': -6.0, 'unit': 'dB', 'status': 'info'},
    {'label': 'Pulses fired', 'value': 3.0, 'unit': None, 'status': 'info'},
    {'label': 'Pulses passed', 'value': 3.0, 'unit': None, 'status': 'info'},
    {'label': 'Last peak', 'value': 9.98, 'unit': 'g', 'status': 'pass'},
    {'label': 'Last error', 'value': 1.9, 'unit': '%', 'status': 'info'},
    {'label': 'Last drive peak', 'value': 0.2, 'unit': 'V', 'status': 'info'},
    {'label': 'Next pulse', 'value': 0.6, 'unit': 's', 'status': 'info'},
]}

SHOCK_PULSES_TABLE = {
    'view': 'table', 'title': 'Pulses',
    'columns': ['Pulse', 'Origin', 'Level (dB)', 'Peak (g)', 'Error (%)',
                'Velocity change (in/s)', 'Envelope', 'Velocity', 'Substitution', 'Passed'],
    'rows': [['3', 'ladder', '-6', '9.98', '1.9', '27.02', 'pass', 'pass', 'pass', 'pass']],
}

SHOCK_SUBSCRIBE_PLOTS = [
    {'id': 'pulse', 'quantity': 'pulse', 'points': 1024},
    {'id': 'id', 'quantity': 'identification'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'run', 'quantity': 'readings'},
    {'id': 'table', 'quantity': 'pulses'},
]
SHOCK_QUANTITIES = ['pulse', 'velocity', 'displacement', 'srs', 'spectrum', 'identification',
                    'frf', 'coherence', 'time', 'spectrogram', 'law', 'readings', 'pulses']


def _shock_pulse_build() -> tuple[dict, dict]:
    a = _Arr()
    views = [_shock_pulse_view(a), _shock_drive_view(a), _shock_srs_view(a)]
    message = {'type': 'event', 'topic': 'shock.pulse', 'seq': 141,
               'data': {'run_id': 's-0003', 'pulse': SHOCK_ROW, 'views': views}}
    return message, a.arrays


def _shock_data_build() -> tuple[dict, dict]:
    a = _Arr()
    plots = [
        {'id': 'pulse', 'quantity': 'pulse', 'views': [_shock_pulse_view(a), _shock_drive_view(a)]},
        {'id': 'id', 'quantity': 'identification', 'views': _shock_identification_views(a)},
        {'id': 'law', 'quantity': 'law', 'views': [SHOCK_LAW_READING]},
        {'id': 'run', 'quantity': 'readings', 'views': [SHOCK_RUN_READING]},
        {'id': 'table', 'quantity': 'pulses', 'views': [SHOCK_PULSES_TABLE]},
    ]
    data = {k: v for k, v in SHOCK_LIVE.items()}
    data.update({'phase': 'waiting', 'next_pulse_s': 0.6, 'fire': None, 'plots': plots})
    message = {'type': 'event', 'topic': 'shock.data', 'seq': 142, 'data': data}
    return message, a.arrays


#: The preview of the short record: its facts and its three views.
SHOCK_PREVIEW_FACTS = {'peak_g': 10, 'velocity_change_ips': 9.6522,
                       'displacement_pk_pk_in': 0.0123, 'main_start': 2, 'main_len': 3}
SHOCK_PREVIEW_QUIET = {'worst_frac': 0.05, 'limit_frac': 0.15, 'inside': True}
SHOCK_PREVIEW_VEL = [0.0, -0.096522, -0.193044, 1.25, 4.6, 7.9, 9.65, 9.6522]
SHOCK_PREVIEW_DISP = [0.0, 0.0, -0.0001, -0.0002, 0.0026, 0.0089, 0.0123, 0.0122]


def _shock_preview_build() -> tuple[dict, dict]:
    a = _Arr()
    views = [_shock_pulse_view(a, measured=False),
             _shock_kinematic_view(a, 'Velocity', 'in/s', SHOCK_PREVIEW_VEL),
             _shock_kinematic_view(a, 'Displacement', 'in', SHOCK_PREVIEW_DISP)]
    message = {'type': 'response', 'id': 53,
               'result': {'derived': {'reference': SHOCK_PREVIEW_FACTS,
                                      'quiet_window': SHOCK_PREVIEW_QUIET},
                          'views': views}}
    return message, a.arrays


#: The built-in classical law's catalog entry, from its own declaration.
LAW_FD_CORRECT = {
    'id': 'fd_correct', 'world': 'shock_classical', 'builtin': True,
    'name': 'frequency-domain correction', 'version': '0.1.0',
    'author': 'Hertzforge contributors',
    'summary': 'Starts from the inverse of the identified system applied to the reference pulse, '
               'then after each pulse corrects the drive spectrum by a fraction of the inverse '
               'times the error, on the bins the controller trusts. Each bin\'s growth is '
               'limited per pulse.',
    'sha256': None,
    'check': {'status': 'built_in', 'date': None, 'tool_version': None, 'cases': [],
              'hardware': True, 'message': 'Built in: cleared for hardware.'},
    'params': [
        {'key': 'beta', 'label': 'Correction gain',
         'help': "The fraction of each pulse's error corrected before the next pulse. 1 "
                 'corrects the whole error at once; smaller values settle more gently when the '
                 'system estimate is uncertain.',
         'kind': 'number', 'unit': '', 'min': 0.05, 'max': 1, 'step': 0.05, 'default': 0.5},
        {'key': 'max_db_per_pulse', 'label': 'Largest rise per pulse',
         'help': 'The most any one frequency of the drive may grow from one pulse to the next. '
                 'A frequency may always fall.',
         'kind': 'number', 'unit': 'dB', 'min': 1, 'max': 9, 'step': 0.5, 'default': 6},
        {'key': 'initial_backoff_db', 'label': 'First pulse backoff',
         'help': 'How far under the predicted drive the first pulse starts. The correction '
                 'brings the level up over the next pulses.',
         'kind': 'number', 'unit': 'dB', 'min': 0, 'max': 12, 'step': 1, 'default': 0}],
    'diagnostics': [
        {'key': 'corrected_bins', 'label': 'Corrected bins', 'unit': 'bins',
         'help': 'Bins whose drive the law moved on this call.', 'layout': None},
        {'key': 'clamped_bins', 'label': 'Bins at the rise limit', 'unit': 'bins',
         'help': 'Bins whose rise the law held to its largest rise per pulse on this call.',
         'layout': None},
        {'key': 'drive_change_db', 'label': 'Drive change', 'unit': 'dB',
         'help': "The drive's peak against the last drive's, in dB (0 at the seed).",
         'layout': None}],
    'shapes': None, 'needs': None,
}


def _shock_case(name, plant, requirement, *, pulses, first, full, full_passed, calls, ms,
                vpk, end='completed', trip=None, capped=0, passed=True, detail=None):
    if detail is None:
        detail = (f'{end}; {pulses} pulses, the first pass at pulse {first}; '
                  f'{full_passed} of {full} full-level pulses passed; {calls} calls, '
                  f'slowest {ms} ms of 250 ms')
    return {'name': name, 'plant': plant, 'requirement': requirement, 'passed': passed,
            'detail': detail, 'end': end, 'trip': trip, 'pulses': pulses,
            'first_pass_pulse': first, 'full_level_pulses': full,
            'full_level_passed': full_passed, 'misses': 0, 'refused': 0, 'capped_bins': capped,
            'calls': calls, 'worst_call_ms': ms, 'budget_ms': 250, 'max_drive_vpk': vpk}


#: `laws.check` on the built-in law: a check is not recorded for a built-in law.
SHOCK_CHECK_REPORT = {'passed': True, 'recorded': False, 'tool_version': 'shock-classical-check 1',
                      'cases': [
    _shock_case('flat', 'a wire', 'every_pulse', pulses=7, first=1, full=3, full_passed=3,
                calls=8, ms=1.1, vpk=0.4),
    _shock_case('one mode', 'one mode, 400 Hz, Q 10', 'pass_by', pulses=8, first=2, full=3,
                full_passed=3, calls=9, ms=1.2, vpk=0.41),
    _shock_case('station structure', 'two modes, 200 and 550 Hz, Q 2.5', 'pass_by', pulses=8,
                first=2, full=3, full_passed=3, calls=9, ms=1.2, vpk=0.47),
    _shock_case('transport delay', 'one mode, 400 Hz, Q 10, behind 2 ms', 'pass_by', pulses=9,
                first=3, full=3, full_passed=3, calls=10, ms=1.3, vpk=0.42),
    _shock_case('identification error', 'a wire, identified gain +3 dB', 'pass_by', pulses=8,
                first=2, full=3, full_passed=3, calls=9, ms=1.1, vpk=0.4),
    _shock_case('measurement noise', 'one mode, 400 Hz, Q 10, noise 30 dB under', 'pass_by',
                pulses=9, first=3, full=3, full_passed=3, calls=10, ms=1.2, vpk=0.41),
    _shock_case('anti-resonance', 'a 30 dB notch at 300 Hz', 'survive', pulses=7, first=1,
                full=3, full_passed=3, calls=8, ms=1.2, vpk=0.44, capped=12),
]}

SHOCK_TEXT_GOLDENS = {
    'request_shock_configure': {
        'type': 'request', 'id': 51, 'method': 'shock.configure',
        'params': {'config': SHOCK_CONFIG},
    },
    'response_shock_configure': {
        'type': 'response', 'id': 51,
        'result': {'state': _shock_state(), 'derived': SHOCK_DERIVED, 'warnings': []},
    },
    'event_shock_state': {
        'type': 'event', 'topic': 'shock.state', 'seq': 140, 'data': SHOCK_RUNNING,
    },
    'request_shock_subscribe': {
        'type': 'request', 'id': 52, 'method': 'shock.subscribe',
        'params': {'rate_hz': 2, 'plots': SHOCK_SUBSCRIBE_PLOTS},
    },
    'response_shock_subscribe': {
        'type': 'response', 'id': 52,
        'result': {'default': False, 'rate_hz': 2, 'plots': SHOCK_SUBSCRIBE_PLOTS,
                   'quantities': SHOCK_QUANTITIES},
    },
    'request_shock_fire': {
        'type': 'request', 'id': 54, 'method': 'shock.fire', 'params': {},
    },
    'request_shock_level': {
        'type': 'request', 'id': 55, 'method': 'shock.level', 'params': {'rung': 4},
    },
    'response_laws_list_shock_classical': {
        'type': 'response', 'id': 56,
        'result': {'laws': [LAW_FD_CORRECT], 'problems': []},
    },
    'response_laws_check_shock_classical': {
        'type': 'response', 'id': 57,
        'result': {'law': LAW_FD_CORRECT, 'report': SHOCK_CHECK_REPORT},
    },
    'response_error_shock_config_invalid': {
        'type': 'response', 'id': 58,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 2 errors.',
                  'detail': {'errors': [
                      {'reason': 'out_of_range', 'field': 'limits.drive_vpk_abort',
                       'message': 'The drive abort is 0.4; it is above the drive ceiling of 0.5 '
                                  'V and at most 10 V'},
                      {'reason': 'spacing_below_floor', 'field': 'train.spacing_s',
                       'message': '0.5 s between pulses is below the floor of 1 s (the largest '
                                  'of the cooling, settling and compute times).'}],
                      'warnings': [
                      {'reason': 'quiet_window_exceeded', 'field': 'pulse.compensation',
                       'message': "The compensation reaches 24.7% of the peak in the standard's "
                                  'quiet window, whose tolerance is 15%: the reference itself '
                                  'would fail the amplitude check there. Longer or rectangular '
                                  'shoulders sit lower.'}]}},
    },
}


# --- SRS shock (PROTOCOL.md, "SRS Shock") ---
#
# As classical shock's: the configuration golden is the contract's example with
# every field given, and its `derived` is what the control service computes for it
# (the Rust golden test recomputes it). The binary goldens carry short records
# whose values are exact in binary, laid out as the service's view builders lay
# them out.

SRS_CONFIG = {
    'title': 'SRS 100 g, 100 to 2000 Hz',
    'target': {'kind': 'breakpoints', 'points': [[100, 40], [1000, 100], [2500, 100]]},
    'bands': {'f_lo_hz': 100, 'f_hi_hz': 2000, 'bands_per_octave': 3, 'q': 10},
    'synthesis': {'engine': 'wavsyn', 'components': None, 'max_iters': 50, 'tol_db': 1.5,
                  'max_gain_db_per_iter': 3},
    'envelope': {'alarm_db': [3, 3], 'abort_db': [9, 6], 'per_band': None},
    'acquisition': {'fs_hz': 51200, 'ring_out_s': 0.05, 'pvss': True},
    'schedule': {'mode': 'auto', 'levels_db': [-12, -6, 0], 'pulses': [2, 2, 3], 'start_db': -12,
                 'advance': 'on_pass', 'max_pulses_per_level': 5},
    'spacing': {'cooling_s': 1, 'settling_s': 0.5, 'compute_s': 0.25},
    'identification': {'excitation': 'shaped', 'level_db': -20, 'max_vpk': None, 'nfft': 1024,
                       'h_floor_frac': 0.05, 'min_mean_coherence': 0.8, 'review': True},
    'control': {'law': {'id': 'srs_ratio', 'params': {'max_db_per_pulse': 3}},
                'law_budget': 0.25, 'law_misses': 3, 'max_pulses': 100, 'max_gain_rise_db': 6},
    'limits': {'drive_vpk_ceiling': 0.5, 'drive_vpk_abort': 0.8, 'peak_accel_g': None,
               'abort_factor': 2,
               'kinematic': {'accel_g': None, 'velocity_ips': None, 'disp_pp_in': None},
               'monitors': [{'channel': 2, 'unit': 'A', 'peak_ceiling': 40,
                             'kind': 'between_pulse'}]},
    'limit_channels': {'headroom_db': 1,
                       'channels': [{'channel': 3, 'bound': {'kind': 'flat', 'accel_g': 50},
                                     'frf': None}]},
    'feasibility': {'shaker': SHOCK_SHAKER,
                    'moving_mass_lb': {'armature': 45, 'slip_table': 0, 'drive_adapter': 3,
                                       'fixturing': 10, 'test_article': 12},
                    'residual_velocity_ips': 0.1, 'residual_disp_in': 0.001},
    'operator': 'Operator', 'article': 'Bracket', 'notes': '',
    'specification': {'document': 'Example procedure', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '7'},
                 {'key': 'test_article', 'label': 'Test Article', 'value': 'Bracket'},
                 {'key': 'serial_number', 'label': 'SN', 'value': '0042'},
                 {'key': 'operator', 'label': 'Operator', 'value': ''}],
}

SRS_DERIVED = {
    'grid': {'fs_hz': 51200, 'record_len': 10569, 'actual': False},
    'bands_hz': [100, 125.9921, 158.7401, 200, 251.9842, 317.4802, 400, 503.9684, 634.9604, 800,
                 1007.9368, 1269.9208, 1600, 2015.8737],
    'target_g': [40, 43.8521, 48.0752, 52.705, 57.7807, 63.3451, 69.4454, 76.1333, 83.4651,
                 91.5031, 100, 100, 100, 100],
    'synthesis': {'engine': 'wavsyn', 'components': 14, 'iters': 9, 'converged': True,
                  'worst_err_db': -0.893, 'duration_s': 0.15643},
    'reference': {'peak_g': 22.2066, 'velocity_pk_ips': 6.1726, 'displacement_pk_pk_in': 0.020336,
                  'residual_velocity_ips': 0, 'residual_disp_in': 0},
    'spacing_s': 1, 'call_budget_s': 0.25,
    'feasibility': {'verdict': 'pass', 'message': "The pulse is within the shaker's ratings."},
}

SRS_LAW_REF = {'id': 'srs_ratio', 'name': 'SRS ratio', 'version': '0.1.0', 'sha256': None,
               'misses': 0}
SRS_LEVELS = [-12, -6, 0]


def _srs_state(**over) -> dict:
    s = {
        'run_id': 'srs-0001', 'state': 'configured', 'phase': 'idle',
        'title': SRS_CONFIG['title'], 'source': 'SIM', 'station': SHOCK_STATION,
        'grid': SRS_DERIVED['grid'], 'clock': None, 'mode': 'auto', 'levels_db': SRS_LEVELS,
        'level_db': None, 'rung': None,
        'pulses': {'fired': 0, 'passed': 0, 'at_level': 0, 'of_level': 0},
        'next_pulse_s': None, 'elapsed_s': None, 'alarm': False, 'identification': None,
        'prediction': None, 'notch': None, 'last_pulse': None, 'law': SRS_LAW_REF,
        'feasibility': None, 'end': None,
    }
    s.update(over)
    return s


#: The third pulse of the golden run: -6 dB, every band in the alarm band.
SRS_ROW = {
    'index': 2, 'origin': 'ladder', 'scheduled_db': -6, 'commanded_db': -6, 'limit_scale': 1,
    'drive_vpk': 0.205, 'peak_g': 36.3, 'velocity_pk_ips': 7.1, 'displacement_pk_pk_in': 0.016,
    'worst_err_db': -1.2, 'worst_band_hz': 630, 'alarm_bands': 0, 'abort_bands': 0,
    'passed': True, 'limited_components': 2, 'worst_limit_db': -0.7, 'at_s': 7.5,
    'law': {'used': True, 'miss': None, 'call_ms': 0.2},
}

SRS_RUNNING = _srs_state(
    run_id='srs-0004', state='running', phase='waiting',
    grid={'fs_hz': 51200, 'record_len': 14336, 'actual': True}, clock='shared',
    level_db=-6, rung=1, pulses={'fired': 3, 'passed': 2, 'at_level': 1, 'of_level': 2},
    next_pulse_s=0.6, elapsed_s=9.5,
    identification={'excitation': 'shaped', 'drive_vpk': 0.05, 'max_vpk': 0.05,
                    'coherence_mean': 0.97, 'min_mean_coherence': 0.8, 'passed': True},
    prediction={'drive_vpk': 0.41, 'drive_vpk_ceiling': 0.5, 'drive_vpk_abort': 0.8,
                'response_peak_g': 72.1, 'velocity_pk_ips': 14.1, 'displacement_pk_pk_in': 0.031},
    notch={'notched_bands': 2, 'worst_before_db': 3.1, 'worst_after_db': -0.6, 'converged': True},
    last_pulse=SRS_ROW,
    feasibility={'verdict': 'pass', 'message': "The pulse is within the shaker's ratings.",
                 'checks': None})

SRS_LIVE = {
    'run_id': 'srs-0004', 'source': 'SIM', 'state': 'running', 'phase': 'firing',
    'mode': 'auto', 'level_db': -6, 'rung': 1,
    'pulses': {'fired': 3, 'passed': 2, 'at_level': 1, 'of_level': 2},
    'next_pulse_s': None, 'fire': {'done': 4096, 'of': 14336},
}

#: Three bands, eight samples at 1 kHz from the record's first sample.
SRS_FS = 1000.0
SRS_BANDS = [100.0, 200.0, 400.0]
SRS_TARGET = [12.5, 15.0, 11.0]
SRS_ALARM_HI = [17.5, 21.0, 15.5]
SRS_ALARM_LO = [9.0, 10.5, 7.75]
SRS_ABORT_HI = [25.0, 30.0, 22.0]
SRS_ABORT_LO = [6.25, 7.5, 5.5]
SRS_MEASURED = [12.25, 15.5, 10.5]
SRS_ACHIEVED = [12.0, 15.25, 11.5]
SRS_PULSE = [0.0, 0.5, -1.25, 2.5, -3.0, 1.5, -0.5, 0.0]
SRS_DRIVE = [0.0, 0.0125, -0.03125, 0.0625, -0.075, 0.0375, -0.0125, 0.0]
SRS_VELOCITY = [0.0, 0.25, -0.125, 0.5, -0.5, 0.25, 0.0, 0.0]
SRS_DISPLACEMENT = [0.0, 0.0001, 0.0002, 0.0003, 0.0002, 0.0001, 0.0, 0.0]


def _srs_times(n: int) -> list:
    return [i / SRS_FS for i in range(n)]


_SRS_X = _axis('Natural frequency', 'Hz', 'log')
_SRS_Y = _axis('Peak acceleration', 'g', 'log')


def _srs_bands_view(a: _Arr, title: str, other=None) -> dict:
    x = SRS_BANDS
    series = [a.series('Target', 'reference', x, SRS_TARGET),
              a.series('Alarm high', 'tolerance', x, SRS_ALARM_HI),
              a.series('Alarm low', 'tolerance', x, SRS_ALARM_LO),
              a.series('Abort high', 'abort', x, SRS_ABORT_HI),
              a.series('Abort low', 'abort', x, SRS_ABORT_LO)]
    if other:
        name, role, y = other
        series.append(a.series(name, role, x, y))
    return _spectrum(title, _SRS_X, _SRS_Y, series, 'frequency')


def _srs_time_view(a: _Arr, title, label, unit, name, role, values) -> dict:
    return _spectrum(title, _TIME, _axis(label, unit, 'linear'),
                     [a.series(name, role, _srs_times(len(values)), values)], 'time')


def _srs_pulse_views(a: _Arr) -> list:
    return [_srs_bands_view(a, 'SRS', ('Measured', 'measured', SRS_MEASURED)),
            _srs_time_view(a, 'Pulse', 'Acceleration', 'g', 'Measured', 'measured', SRS_PULSE),
            _srs_time_view(a, 'Drive', 'Drive', 'V', 'Drive', 'drive', SRS_DRIVE)]


def _srs_identification_views(a: _Arr) -> list:
    f = [100.0, 200.0, 300.0]
    ends = [f[0], f[-1]]
    gain = _spectrum('Identification Gain', _FREQ, _axis('Gain', 'g/V', 'log'),
                     [a.series('Gain', 'measured', f, [0.5, 1.0, 0.75]),
                      a.series('Floor', 'tolerance', ends, [0.05, 0.05])], 'frequency')
    coh = _spectrum('Coherence', _FREQ, _axis('Coherence', None, 'linear'),
                    [a.series('Coherence', 'measured', f, [0.99, 0.5, 0.98]),
                     a.series('Hold', 'tolerance', ends, [0.8, 0.8])], 'frequency')
    return [gain, coh]


def _srs_component_views(a: _Arr) -> list:
    comps = _spectrum('Components', _FREQ, _axis('Amplitude', 'V', 'log'),
                      [a.series('Drive amplitude', 'drive', SRS_BANDS, [0.125, 0.25, 0.0625])],
                      'frequency')
    gains = _spectrum('Gains', _FREQ, _axis('Gain', None, 'log'),
                      [a.series('Last gains', 'other', SRS_BANDS, [1.0, 1.125, 0.875])],
                      'frequency')
    return [comps, gains]


def _srs_limit_views(a: _Arr) -> list:
    bx = [100.0, 400.0]
    return [_spectrum('Limit Fixture', _SRS_X, _SRS_Y,
                      [a.series('Predicted', 'other', SRS_BANDS, [10.0, 45.0, 20.0]),
                       a.series('Bound', 'limit', bx, [50.0, 50.0]),
                       a.series('Bound less headroom', 'tolerance', bx, [50.0, 50.0])],
                      'frequency')]


def _srs_frf_views(a: _Arr) -> list:
    return [_spectrum('Gain Fixture', _FREQ, _axis('Gain', 'g/V', 'log'),
                      [a.series('Supplied', 'reference', [100.0, 500.0, 1000.0],
                                [1.0, 4.0, 1.0])], 'frequency')]


SRS_LAW_READING = {'view': 'reading', 'title': 'Law', 'rows': [
    {'label': 'Worst band error', 'value': -1.2, 'unit': 'dB', 'status': 'info'},
    {'label': 'Worst band', 'value': 630.0, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Components at the change limit', 'value': 0.0, 'unit': 'components',
     'status': 'info'},
]}

SRS_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Level', 'value': -6.0, 'unit': 'dB', 'status': 'info'},
    {'label': 'Pulses fired', 'value': 3.0, 'unit': None, 'status': 'info'},
    {'label': 'Pulses passed', 'value': 2.0, 'unit': None, 'status': 'info'},
    {'label': 'Worst band', 'value': -1.2, 'unit': 'dB', 'status': 'pass'},
    {'label': 'At', 'value': 630.0, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Last peak', 'value': 36.3, 'unit': 'g', 'status': 'info'},
    {'label': 'Last drive peak', 'value': 0.205, 'unit': 'V', 'status': 'info'},
    {'label': 'Next pulse', 'value': 0.6, 'unit': 's', 'status': 'info'},
]}

SRS_PULSES_TABLE = {
    'view': 'table', 'title': 'Pulses',
    'columns': ['Pulse', 'Level (dB)', 'Peak (g)', 'Worst band (dB)', 'At (Hz)', 'Alarm bands',
                'Abort bands', 'Drive (V)', 'Passed'],
    'rows': [['3', '-6', '36.3', '-1.2', '630', '0', '0', '0.205', 'pass']],
}

SRS_SUBSCRIBE_PLOTS = [
    {'id': 'srs', 'quantity': 'srs'},
    {'id': 'pulse', 'quantity': 'pulse', 'points': 1024},
    {'id': 'vel', 'quantity': 'velocity', 'points': 1024},
    {'id': 'id', 'quantity': 'identification'},
    {'id': 'comp', 'quantity': 'components'},
    {'id': 'lim', 'quantity': 'limit_channels'},
    {'id': 'frf', 'quantity': 'limit_frf'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'run', 'quantity': 'readings'},
    {'id': 'table', 'quantity': 'pulses'},
]
SRS_QUANTITIES = ['srs', 'control_error', 'pulse', 'velocity', 'displacement', 'identification', 'frf',
                  'coherence', 'time', 'spectrogram', 'components', 'limit_channels',
                  'limit_frf', 'law', 'readings', 'pulses']


def _srs_pulse_build() -> tuple[dict, dict]:
    a = _Arr()
    views = _srs_pulse_views(a)
    message = {'type': 'event', 'topic': 'srs.pulse', 'seq': 151,
               'data': {'run_id': 'srs-0004', 'pulse': SRS_ROW, 'views': views}}
    return message, a.arrays


def _srs_data_build() -> tuple[dict, dict]:
    a = _Arr()
    plots = [
        {'id': 'srs', 'quantity': 'srs',
         'views': [_srs_bands_view(a, 'SRS', ('Measured', 'measured', SRS_MEASURED))]},
        {'id': 'pulse', 'quantity': 'pulse',
         'views': [_srs_time_view(a, 'Pulse', 'Acceleration', 'g', 'Measured', 'measured',
                                  SRS_PULSE),
                   _srs_time_view(a, 'Drive', 'Drive', 'V', 'Drive', 'drive', SRS_DRIVE)]},
        {'id': 'vel', 'quantity': 'velocity',
         'views': [_srs_time_view(a, 'Velocity', 'Velocity', 'in/s', 'Measured', 'measured',
                                  SRS_VELOCITY)]},
        {'id': 'id', 'quantity': 'identification', 'views': _srs_identification_views(a)},
        {'id': 'comp', 'quantity': 'components', 'views': _srs_component_views(a)},
        {'id': 'lim', 'quantity': 'limit_channels', 'views': _srs_limit_views(a)},
        {'id': 'frf', 'quantity': 'limit_frf', 'views': _srs_frf_views(a)},
        {'id': 'law', 'quantity': 'law', 'views': [SRS_LAW_READING]},
        {'id': 'run', 'quantity': 'readings', 'views': [SRS_RUN_READING]},
        {'id': 'table', 'quantity': 'pulses', 'views': [SRS_PULSES_TABLE]},
    ]
    data = dict(SRS_LIVE)
    data.update({'phase': 'waiting', 'next_pulse_s': 0.6, 'fire': None, 'plots': plots})
    message = {'type': 'event', 'topic': 'srs.data', 'seq': 152, 'data': data}
    return message, a.arrays


SRS_PREVIEW_DERIVED = {
    'bands_hz': [100, 200, 400], 'target_g': [12.5, 15, 11],
    'synthesis': {'engine': 'wavsyn', 'components': 3, 'iters': 6, 'converged': True,
                  'worst_err_db': 1.2, 'duration_s': 0.008},
    'reference': {'peak_g': 3, 'velocity_pk_ips': 0.5, 'displacement_pk_pk_in': 0.0003,
                  'residual_velocity_ips': 0, 'residual_disp_in': 0},
}


def _srs_preview_build() -> tuple[dict, dict]:
    a = _Arr()
    views = [
        _srs_bands_view(a, 'Target'),
        _spectrum('Synthesis', _SRS_X, _SRS_Y,
                  [a.series('Target', 'reference', SRS_BANDS, SRS_TARGET),
                   a.series('Synthesis', 'other', SRS_BANDS, SRS_ACHIEVED)], 'frequency'),
        _srs_time_view(a, 'Pulse', 'Acceleration', 'g', 'Synthesized', 'reference', SRS_PULSE),
        _srs_time_view(a, 'Velocity', 'Velocity', 'in/s', 'Synthesized', 'reference',
                       SRS_VELOCITY),
        _srs_time_view(a, 'Displacement', 'Displacement', 'in', 'Synthesized', 'reference',
                       SRS_DISPLACEMENT),
    ]
    message = {'type': 'response', 'id': 63,
               'result': {'derived': SRS_PREVIEW_DERIVED, 'views': views}}
    return message, a.arrays


#: The built-in SRS law's catalog entry, from its own declaration.
LAW_SRS_RATIO = {
    'id': 'srs_ratio', 'world': 'shock_srs', 'builtin': True, 'name': 'SRS ratio',
    'version': '0.1.0', 'author': 'Hertzforge contributors',
    'summary': 'Starts each component from the inverse of the identified gain at its frequency, '
               'then after each pulse scales it by the target over the measured response at the '
               'nearest band, limited per pulse. The controller caps every change by what the '
               'limit channels can take.',
    'sha256': None,
    'check': {'status': 'built_in', 'date': None, 'tool_version': None, 'cases': [],
              'hardware': True, 'message': 'Built in: cleared for hardware.'},
    'params': [
        {'key': 'max_db_per_pulse', 'label': 'Largest change per pulse',
         'help': 'The most any one component of the drive may rise or fall from one pulse to the '
                 'next. Smaller values settle more gently when the measured response is noisy.',
         'kind': 'number', 'unit': 'dB', 'min': 0.5, 'max': 5, 'step': 0.5, 'default': 3}],
    'diagnostics': [
        {'key': 'worst_band_error_db', 'label': 'Worst band error', 'unit': 'dB',
         'help': "The last pulse's measured response against the target at the band furthest "
                 'from it, in dB (0 at the seed).', 'layout': None},
        {'key': 'worst_band_hz', 'label': 'Worst band', 'unit': 'Hz',
         'help': 'The frequency of that band (0 at the seed).', 'layout': None},
        {'key': 'clamped_components', 'label': 'Components at the change limit',
         'unit': 'components',
         'help': 'Components whose change the law held to its largest change per pulse on this '
                 'call.', 'layout': None}],
    'shapes': None, 'needs': None,
}


def _srs_case(name, plant, requirement, *, pulses, first, worst, limit_over=None, limited=0,
              calls, ms, vpk):
    detail = (f'completed; {pulses} pulses; every band within the band from full-level pulse '
              f'{first}; {calls} calls, slowest {ms} ms of 250 ms')
    return {'name': name, 'plant': plant, 'requirement': requirement, 'passed': True,
            'detail': detail, 'end': 'completed', 'trip': None, 'pulses': pulses,
            'full_level_pulses': 3, 'first_within_pulse': first, 'final_worst_band_db': worst,
            'worst_limit_over_db': limit_over, 'misses': 0, 'refused': 0,
            'limited_components': limited, 'calls': calls, 'worst_call_ms': ms,
            'budget_ms': 250, 'max_drive_vpk': vpk}


SRS_CHECK_REPORT = {'passed': True, 'recorded': False, 'tool_version': 'shock-srs-check 1',
                    'cases': [
    _srs_case('one mode', 'one mode, 400 Hz, Q 10', 'within_by', pulses=9, first=1, worst=0.6,
              calls=10, ms=0.1, vpk=0.41),
    _srs_case('close modes', 'two modes, 240 and 260 Hz, Q 30', 'within_by', pulses=9, first=2,
              worst=1.1, calls=10, ms=0.1, vpk=0.43),
    _srs_case('measurement noise', 'one mode, 400 Hz, Q 10, noise 30 dB under', 'within_by',
              pulses=9, first=1, worst=0.9, calls=10, ms=0.1, vpk=0.41),
    _srs_case('level ladder', 'a wire', 'each_level_within', pulses=9, first=1,
              worst=0.7, calls=10, ms=0.1, vpk=0.41),
    _srs_case('identification error', 'one mode, 400 Hz, Q 10, identified gain +3 dB',
              'within_by', pulses=9, first=2, worst=0.8, calls=10, ms=0.1, vpk=0.42),
    _srs_case('limit channel', 'a wire, a limit channel resonating at 500 Hz', 'limit_held',
              pulses=9, first=1, worst=1.4, limit_over=0.3, limited=6, calls=10, ms=0.1,
              vpk=0.38),
]}

SRS_TEXT_GOLDENS = {
    'request_srs_configure': {
        'type': 'request', 'id': 61, 'method': 'srs.configure',
        'params': {'config': SRS_CONFIG},
    },
    'response_srs_configure': {
        'type': 'response', 'id': 61,
        'result': {'state': _srs_state(), 'derived': SRS_DERIVED, 'warnings': []},
    },
    'event_srs_state': {
        'type': 'event', 'topic': 'srs.state', 'seq': 150, 'data': SRS_RUNNING,
    },
    'request_srs_subscribe': {
        'type': 'request', 'id': 62, 'method': 'srs.subscribe',
        'params': {'rate_hz': 2, 'plots': SRS_SUBSCRIBE_PLOTS},
    },
    'response_srs_subscribe': {
        'type': 'response', 'id': 62,
        'result': {'default': False, 'rate_hz': 2, 'plots': SRS_SUBSCRIBE_PLOTS,
                   'quantities': SRS_QUANTITIES},
    },
    'request_srs_fire': {
        'type': 'request', 'id': 64, 'method': 'srs.fire', 'params': {},
    },
    'request_srs_level': {
        'type': 'request', 'id': 65, 'method': 'srs.level', 'params': {'delta_db': 1},
    },
    'response_srs_target_import': {
        'type': 'response', 'id': 69,
        'result': {'target': {'kind': 'breakpoints',
                              'points': [[100, 40], [1000, 100], [2500, 100]]},
                   'errors': [], 'warnings': []},
    },
    'response_srs_table_import': {
        'type': 'response', 'id': 70,
        'result': {'components': {'engine': 'wavsyn', 'rows': [
            {'freq_hz': 100, 'amplitude_g': 1.5, 'half_cycles': 5, 'delay_s': 0.04},
            {'freq_hz': 200, 'amplitude_g': 1.25, 'half_cycles': 7, 'delay_s': 0.02},
            {'freq_hz': 400, 'amplitude_g': 1, 'half_cycles': 9, 'delay_s': 0}]},
                   'errors': [], 'warnings': []},
    },
    'response_laws_list_shock_srs': {
        'type': 'response', 'id': 66,
        'result': {'laws': [LAW_SRS_RATIO], 'problems': []},
    },
    'response_laws_check_shock_srs': {
        'type': 'response', 'id': 67,
        'result': {'law': LAW_SRS_RATIO, 'report': SRS_CHECK_REPORT},
    },
    'response_error_srs_config_invalid': {
        'type': 'response', 'id': 68,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 3 errors.',
                  'detail': {'errors': [
                      {'reason': 'alarm_wider_than_abort', 'field': 'envelope.abort_db',
                       'message': 'The abort band is narrower than the alarm band on one side; '
                                  'a band would abort without ever alarming. Widen the abort '
                                  'band or narrow the alarm band.'},
                      {'reason': 'out_of_range', 'field': 'limits.drive_vpk_abort',
                       'message': 'The drive abort is 0.4; it is above the drive ceiling of 0.5 '
                                  'V and at most 10 V'},
                      {'reason': 'limit_unknown_channel',
                       'field': 'limit_channels.channels[0].channel',
                       'message': 'Channel 7 is not a row of the channel table other than the '
                                  'control channel; name the row the bound is for.'}],
                      'warnings': []}},
    },
}

# --- Sine (PROTOCOL.md, "Sine") ---
#
# As the shock modules': the configuration golden is the contract's example with
# every field given, and its `derived` is what the control service computes for it
# (the Rust golden test recomputes it). The binary goldens carry short records
# whose values are exact in binary, laid out as the service's view builders lay
# them out (each series' x then y, every array numbered in traversal order).

SINE_CONFIG = {
    'title': 'Sine 1 g, 20 to 2000 Hz',
    'profile': {'label': '1 g',
                'rows': [{'freq_hz': 20, 'quantity': 'disp_pp_in', 'value': 0.0097},
                         {'freq_hz': 45, 'quantity': 'accel_g', 'value': 1,
                          'alarm_db': [1, 1], 'abort_db': [2, 2]},
                         {'freq_hz': 2000, 'quantity': 'accel_g', 'value': 1}],
                'alarm_db': [1.5, 1.5], 'abort_db': [3, 3]},
    'test': {'kind': 'sweep', 'band_hz': [20, 2000], 'rate': {'law': 'log', 'oct_per_min': 2},
             'start_hz': 20, 'direction': 'up', 'path': 'up_down'},
    'acquisition': {'fs_hz': None, 'tick_ms': 10},
    'schedule': {'mode': 'auto', 'levels_db': [-12, -6, 0], 'start_db': -12,
                 'holds': [{'sweeps': 1}, {'sweeps': 1}, {'sweeps': 2}]},
    'identification': {'level_db': -20, 'gate_coherence': 0.5, 'trust_coherence': 0.5,
                       'trust_h_floor_frac': 0.05, 'review': True},
    'control': {'composite': 'weighted_avg', 'weights': [{'channel': 1, 'weight': 1}],
                'tracking': {'kind': 'proportional', 'pct': 10, 'max_hz': 100},
                'law': {'id': 'servo_blend',
                        'params': {'blend_w': 0.5, 'compression': 'slow', 'kp': 0.3}},
                'law_budget': 0.25, 'law_misses': 3, 'max_step_db': 1, 'max_rise_db_per_s': 240,
                'divergence_s': 1, 'fault_debounce_ticks': 50},
    'limits': {'drive_vpk_ceiling': 0.5, 'drive_vpk_abort': 0.8, 'kinematic_monitor': True,
               'channels': [{'channel': 3, 'shared_name': None,
                             'profile': {'label': 'Fixture bound',
                                         'rows': [{'freq_hz': 20, 'quantity': 'accel_g',
                                                   'value': 3},
                                                  {'freq_hz': 2000, 'quantity': 'accel_g',
                                                   'value': 3}],
                                         'alarm_db': [1.5, 1.5], 'abort_db': [3, 3]}}],
               'notch': {'drive_floor': 0.01, 'smoothing_ticks': 3, 'release_ramp_db_per_s': 20}},
    'cola': {'enabled': False, 'volts_pk': 0.1, 'waveform': 'sine'},
    'feasibility': {'shaker': SHOCK_SHAKER,
                    'moving_mass_lb': {'armature': 45, 'slip_table': 0, 'drive_adapter': 3,
                                       'fixturing': 10, 'test_article': 12}},
    'operator': 'A. Operator', 'article': 'Bracket, serial 7', 'notes': 'first article',
    'specification': {'document': 'Test procedure 12', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '7'},
                 {'key': 'test_article', 'label': 'Test Article', 'value': 'Bracket'},
                 {'key': 'serial_number', 'label': 'SN', 'value': '0042'},
                 {'key': 'operator', 'label': 'Operator', 'value': ''}],
}

SINE_LAW_FACTS = {'id': 'servo_blend', 'name': 'Servo blend', 'version': '0.1.0',
                  'sha256': None, 'live': ['blend_w']}

SINE_FEASIBILITY = {'verdict': 'pass', 'message': "The profile is within the shaker's ratings."}

SINE_DERIVED = {
    'band_hz': [20, 2000],
    'grid': {'fs_hz': 16384, 'tick_frames': 164, 'tick_s': 0.0100098, 'actual': False},
    'profile': {'crossovers': [{'freq_hz': 44.9, 'from': 'disp_pp_in', 'to': 'accel_g'}],
                'peak_accel_g': 1.004, 'peak_velocity_ips': 1.371, 'peak_disp_pp_in': 0.0097},
    'total_sweeps': 4, 'test_s': 797.3, 'identification_s': 30, 'identification_g_rms': 0.0662,
    'call_budget_s': 0.0025024,
    'stop_ramp_db_per_s': 120, 'safe_stop_s': 0.95,
    'tracking': {'verdict': 'ok', 'ratio': 0.00722, 'at_hz': None, 'message': None},
    'law': SINE_LAW_FACTS,
    'feasibility': SINE_FEASIBILITY,
}

SINE_GRID_ACTUAL = {'fs_hz': 16384, 'tick_frames': 164, 'tick_s': 0.0100098, 'actual': True}
SINE_LEVELS = [-12, -6, 0]


def _sine_state(**over) -> dict:
    s = {
        'run_id': 'sine-0001', 'state': 'configured', 'phase': 'idle',
        'title': SINE_CONFIG['title'], 'source': 'SIM', 'station': SHOCK_STATION,
        'grid': SINE_DERIVED['grid'], 'clock': None, 'test': 'sweep', 'mode': 'auto',
        'levels_db': SINE_LEVELS, 'level_db': None, 'rung': None, 'frequency_hz': None,
        'direction': None, 'sweeps': None, 'held': False, 'elapsed_s': None,
        'at_level_s': None, 'remaining_s': None, 'alarm': False, 'notch': False,
        'identification': None,
        'law': {'id': 'servo_blend', 'name': 'Servo blend', 'version': '0.1.0', 'sha256': None,
                'misses': 0, 'capped_ticks': 0, 'live': {'blend_w': 0.5}},
        'feasibility': None, 'end': None,
    }
    s.update(over)
    return s


#: The identification's review of a control and a limited channel, as the Rust golden test builds it
SINE_REVIEW = {
    'level_db': 0,
    'summary': '2 channels: 1 limiting, 1 with nothing wrong',
    'counts': {'dead': 0, 'abort': 0, 'alarm': 0, 'check': 0, 'limiting': 1, 'ok': 1, 'plain': 0},
    'drive': {'rms_v': 0.25, 'ceiling_v': 5, 'mark': 'plain', 'flags': [], 'peak_v': 0.3536},
    'controls': [3, 1],
    'rows': [
        {'channel': 1, 'description': 'Control', 'control': True, 'limited': False, 'unit': 'g',
         'snr_db': 42.3, 'rms': 0.7071, 'peak': 1, 'mark': 'ok', 'flags': []},
        {'channel': 3, 'description': 'Fixture', 'control': False, 'limited': True, 'unit': 'g',
         'snr_db': 38.5, 'rms': 1.061, 'peak': 1.5, 'mark': 'limiting',
         'flags': [('Limit will be active from 310 to 354 Hz: it holds the drive down on 12 lines, '
                   'by up to 2.1 dB')]},
    ],
    'basis': 'Predicted from this identification, taking the article to respond in proportion to '
             'the drive.',
}

SINE_RUNNING = _sine_state(
    run_id='sine-0003', state='running', phase='engaged', grid=SINE_GRID_ACTUAL, clock='shared',
    level_db=-6, rung=1, frequency_hz=970.25, direction='down',
    sweeps={'done': 0, 'of': 1}, elapsed_s=230.5, at_level_s=31.25, remaining_s=566.75,
    identification={'level_db': -20, 'band_coherence': 0.98, 'gate_coherence': 0.5,
                    'lag_frames': 0, 'trusted_frac': 0.97, 'passed': True},
    law={'id': 'servo_blend', 'name': 'Servo blend', 'version': '0.1.0', 'sha256': None,
         'misses': 0, 'capped_ticks': 2, 'live': {'blend_w': 0.5}},
    feasibility={**SINE_FEASIBILITY, 'checks': None},
    record={'folder': '/home/operator/Hertzforge_Data/20261101-142233_sine_sine-0003',
            'streams': 'on', 'problem': None},
    review=SINE_REVIEW)

#: The golden run's live numbers: a down sweep at -6 dB, three enabled inputs.
SINE_CHANNELS = [
    {'index': 1, 'description': 'Control', 'role': 'control', 'amplitude': 0.5,
     'phase_deg': -12.5, 'rms': 0.375, 'unit': 'g', 'overload': False},
    {'index': 2, 'description': 'Response', 'role': 'monitor', 'amplitude': 0.75,
     'phase_deg': -30.25, 'rms': 0.5625, 'unit': 'g', 'overload': False},
    {'index': 3, 'description': 'Fixture', 'role': 'monitor', 'amplitude': 1.25,
     'phase_deg': -95.5, 'rms': 0.875, 'unit': 'g', 'overload': False},
]

SINE_LAW_LIVE = {'values': {'servo_step_db': 0.015625, 'prediction_step_db': 0.0078125,
                            'total_step_db': 0.0234375, 'servo_level_db': -12.5},
                 'misses': 0, 'capped_ticks': 2}

SINE_HEAD = {
    'run_id': 'sine-0003', 'source': 'SIM', 'class': 'sim', 'state': 'running',
    'phase': 'engaged', 'test': 'sweep', 'mode': 'auto', 't_s': 236.75, 'elapsed_s': 230.5,
    'frequency_hz': 970.25, 'direction': 'down', 'sweep_rate_oct_per_min': -2,
    'sweeps': {'done': 0, 'of': 1}, 'held': False, 'level_db': -6, 'commanded_db': -6,
    'target': 0.5, 'measured': 0.5, 'error_db': 0, 'drive_vpk': 0.125, 'cola_vpk': None,
    'notch': False, 'alarm': False, 'channels': SINE_CHANNELS, 'alarms': [],
    'law': SINE_LAW_LIVE,
}

#: Four points of the sweep grid the down sweep has passed, and the run's values on
#: them, every value exact in binary.
SINE_F = [500.0, 750.0, 1000.0, 1250.0]
SINE_VISITED = [1000.0, 1250.0]
SINE_TARGET = [0.5, 0.5, 0.5, 0.5]
SINE_ALARM_HI = [0.625, 0.625, 0.625, 0.625]
SINE_ALARM_LO = [0.375, 0.375, 0.375, 0.375]
SINE_ABORT_HI = [0.75, 0.75, 0.75, 0.75]
SINE_ABORT_LO = [0.25, 0.25, 0.25, 0.25]
SINE_CONTROL = [0.5, 0.515625]
SINE_DRIVE = [0.125, 0.140625]
SINE_RESPONSE_2 = [0.75, 0.875]
SINE_RESPONSE_3 = [1.25, 1.5]
SINE_LIMIT_3 = [1.5, 1.5, 1.5, 1.5]
SINE_PHASE_1 = [-12.5, -14.0]
SINE_PHASE_3 = [-95.5, -101.25]
SINE_THD = [0.5, 0.625]
SINE_TIME_X = [0.0, 0.00006103515625, 0.0001220703125, 0.00018310546875]
SINE_TIME_1 = [0.0, 0.25, 0.5, 0.25]

_SINE_UNIT_Y = _axis('Amplitude', 'g', 'log')


def _sine_control_view(a: _Arr) -> dict:
    return _spectrum('Control', _FREQ, _SINE_UNIT_Y,
                     [a.series('Control', 'measured', SINE_VISITED, SINE_CONTROL),
                      a.series('Profile', 'reference', SINE_F, SINE_TARGET),
                      a.series('Alarm high', 'tolerance', SINE_F, SINE_ALARM_HI),
                      a.series('Alarm low', 'tolerance', SINE_F, SINE_ALARM_LO),
                      a.series('Abort high', 'abort', SINE_F, SINE_ABORT_HI),
                      a.series('Abort low', 'abort', SINE_F, SINE_ABORT_LO)], 'frequency')


def _on_sine_band(view: dict) -> dict:
    """A curve that grows as the sweep goes opens on the whole of the test's band."""
    view['x_home'] = [int(SINE_F[0]), int(SINE_F[-1])]
    return view


def _sine_drive_view(a: _Arr) -> dict:
    return _on_sine_band(_spectrum(
        'Drive', _FREQ, _axis('Drive', 'V', 'log'),
        [a.series('Drive', 'drive', SINE_VISITED, SINE_DRIVE)], 'frequency'))


SINE_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Frequency', 'value': 970.25, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Direction', 'value': 'down', 'unit': None, 'status': 'info'},
    {'label': 'Level', 'value': -6, 'unit': 'dB', 'status': 'info'},
    {'label': 'Target', 'value': 0.5, 'unit': 'g', 'status': 'info'},
    {'label': 'Measured', 'value': 0.5, 'unit': 'g', 'status': 'pass'},
    {'label': 'Error', 'value': 0, 'unit': 'dB', 'status': 'pass'},
    {'label': 'Drive', 'value': 0.125, 'unit': 'V', 'status': 'info'},
    {'label': 'Sweeps', 'value': '0 of 1', 'unit': None, 'status': 'info'},
    {'label': 'Elapsed', 'value': 230.5, 'unit': 's', 'status': 'info'},
    {'label': 'Remaining', 'value': 566.75, 'unit': 's', 'status': 'info'},
]}

SINE_LAW_READING = {'view': 'reading', 'title': 'Law', 'rows': [
    {'label': 'Servo step', 'value': 0.015625, 'unit': 'dB', 'status': 'info'},
    {'label': 'Prediction step', 'value': 0.0078125, 'unit': 'dB', 'status': 'info'},
    {'label': 'Total step', 'value': 0.0234375, 'unit': 'dB', 'status': 'info'},
    {'label': 'Servo level', 'value': -12.5, 'unit': 'dB', 'status': 'info'},
    {'label': 'Unusable calls in a row', 'value': 0, 'unit': None, 'status': 'pass'},
    {'label': 'Ticks a cap bound', 'value': 2, 'unit': None, 'status': 'info'},
]}


def _sine_live_build() -> tuple[dict, dict]:
    a = _Arr()
    views = [_sine_control_view(a), _sine_drive_view(a), SINE_RUN_READING]
    data = dict(SINE_HEAD)
    data['views'] = views
    return {'type': 'event', 'topic': 'sine.live', 'seq': 171, 'data': data}, a.arrays


SINE_SUBSCRIBE_PLOTS = [
    {'id': 'ctl', 'quantity': 'control'},
    {'id': 'drv', 'quantity': 'drive'},
    {'id': 'resp', 'quantity': 'response', 'channels': [1, 3]},
    {'id': 'ph', 'quantity': 'phase', 'channels': [1, 3]},
    {'id': 'thd', 'quantity': 'thd'},
    {'id': 't1', 'quantity': 'time', 'channels': [1], 'points': 1024},
    {'id': 'id', 'quantity': 'identification'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'run', 'quantity': 'readings'},
]
SINE_QUANTITIES = ['control', 'control_error', 'drive', 'response', 'phase', 'thd', 'time',
                   'spectrogram', 'identification', 'law', 'readings']


def _sine_channel_view(a: _Arr, index: int, name: str, y_axis: dict, x: list, y: list,
                       limit=None) -> dict:
    series = [a.series(f'Channel {index}', 'measured', x, y)]
    if limit is not None:
        series.append(a.series('Limit', 'limit', SINE_F, limit))
    return _on_sine_band(
        _spectrum(f'Channel {index}: {name}', _FREQ, y_axis, series, 'frequency'))


def _sine_identification_views(a: _Arr) -> list:
    f = [100.0, 200.0, 300.0]
    ends = [f[0], f[-1]]
    gain = _spectrum('Identification Gain', _FREQ, _axis('Gain', 'g/V', 'log'),
                     [a.series('Gain', 'measured', f, [0.5, 1.0, 0.75]),
                      a.series('Trust floor', 'tolerance', ends, [0.05, 0.05])], 'frequency')
    coh = _spectrum('Coherence', _FREQ, _axis('Coherence', None, 'linear'),
                    [a.series('Coherence', 'measured', f, [0.99, 0.25, 0.98]),
                     a.series('Trusted', 'reference', [100.0, 300.0], [0.99, 0.98]),
                     a.series('Trust coherence', 'tolerance', ends, [0.5, 0.5])], 'frequency')
    return [gain, coh]


def _sine_data_build() -> tuple[dict, dict]:
    a = _Arr()
    phase_y = _axis('Phase', 'deg', 'linear')
    plots = [
        {'id': 'ctl', 'quantity': 'control', 'channels': None, 'views': [_sine_control_view(a)]},
        {'id': 'drv', 'quantity': 'drive', 'channels': None, 'views': [_sine_drive_view(a)]},
        {'id': 'resp', 'quantity': 'response', 'channels': [1, 3], 'views': [
            _sine_channel_view(a, 1, 'Control', _SINE_UNIT_Y, SINE_VISITED, SINE_CONTROL),
            _sine_channel_view(a, 3, 'Fixture', _SINE_UNIT_Y, SINE_VISITED, SINE_RESPONSE_3,
                               SINE_LIMIT_3)]},
        {'id': 'ph', 'quantity': 'phase', 'channels': [1, 3], 'views': [
            _sine_channel_view(a, 1, 'Control', phase_y, SINE_VISITED, SINE_PHASE_1),
            _sine_channel_view(a, 3, 'Fixture', phase_y, SINE_VISITED, SINE_PHASE_3)]},
        {'id': 'thd', 'quantity': 'thd', 'channels': None, 'views': [
            _on_sine_band(_spectrum(
                'Distortion', _FREQ, _axis('THD', '%', 'linear'),
                [a.series('THD', 'measured', SINE_VISITED, SINE_THD)], 'frequency'))]},
        {'id': 't1', 'quantity': 'time', 'channels': [1], 'views': [
            {'view': 'spectrum', 'title': 'Channel 1: Control', 'x': _TIME,
             'y': _axis('Amplitude', 'g', 'linear'),
             'series': [a.series('Channel 1', 'measured', SINE_TIME_X, SINE_TIME_1)]}]},
        {'id': 'id', 'quantity': 'identification', 'channels': None,
         'views': _sine_identification_views(a)},
        {'id': 'law', 'quantity': 'law', 'channels': None, 'views': [SINE_LAW_READING]},
        {'id': 'run', 'quantity': 'readings', 'channels': None, 'views': [SINE_RUN_READING]},
    ]
    data = dict(SINE_HEAD)
    data['plots'] = plots
    return {'type': 'event', 'topic': 'sine.data', 'seq': 172, 'data': data}, a.arrays


#: The validate golden's figures: three points of a flat 1 g profile, exact in binary.
SINE_VAL_F = [50.0, 100.0, 200.0]


def _sine_validate_build() -> tuple[dict, dict]:
    a = _Arr()
    f = SINE_VAL_F
    acc = _axis('Acceleration', 'g', 'log')
    views = [
        _spectrum('Profile', _FREQ, acc,
                  [a.series('Profile', 'reference', f, [1.0, 1.0, 1.0]),
                   a.series('Alarm high', 'tolerance', f, [1.1875, 1.1875, 1.1875]),
                   a.series('Alarm low', 'tolerance', f, [0.84375, 0.84375, 0.84375]),
                   a.series('Abort high', 'abort', f, [1.4140625, 1.4140625, 1.4140625]),
                   a.series('Abort low', 'abort', f, [0.70703125, 0.70703125, 0.70703125])],
                  'frequency'),
        _spectrum('Velocity', _FREQ, _axis('Velocity', 'in/s', 'log'),
                  [a.series('Profile', 'reference', f, [1.25, 0.625, 0.3125])], 'frequency'),
        _spectrum('Displacement', _FREQ, _axis('Displacement', 'in pk-pk', 'log'),
                  [a.series('Profile', 'reference', f, [0.0078125, 0.001953125, 0.00048828125])],
                  'frequency'),
    ]
    result = {'errors': [], 'warnings': [],
              'crossovers': [],
              'kinematics': {'peak_accel_g': 1, 'peak_velocity_ips': 1.25,
                             'peak_disp_pp_in': 0.0078, 'verdict': 'pass',
                             'message': "The profile is within the shaker's ratings."},
              'views': views}
    return {'type': 'response', 'id': 78, 'result': result}, a.arrays


#: The built-in Sine law's catalog entry, from its own declaration.
LAW_SERVO_BLEND = {
    'id': 'servo_blend', 'world': 'sine', 'builtin': True, 'name': 'Servo blend',
    'version': '0.1.0', 'author': 'Hertzforge contributors',
    'summary': "Moves the tone's amplitude each tick by a proportional-integral servo on the "
               "error in dB, blended with the identification's prediction of the drive at the "
               'present frequency. The controller caps every change and holds the drive under '
               'the limit channels and the drive ceiling.',
    'sha256': None,
    'check': {'status': 'built_in', 'date': None, 'tool_version': None, 'cases': [],
              'hardware': True, 'message': 'Built in: cleared for hardware.'},
    'params': [
        {'key': 'blend_w', 'label': 'Prediction weight',
         'help': "How much of each tick's change follows the identification's prediction of the "
                 'drive (1) rather than the servo on the measured error (0). It can be changed '
                 'while the test runs.',
         'kind': 'number', 'unit': '', 'min': 0, 'max': 1, 'step': 0.05, 'default': 0.5},
        {'key': 'compression', 'label': 'Compression',
         'help': 'How fast the servo corrects: slow (integral gain 2, at most 20 dB/s), fast (6, '
                 'at most 60 dB/s), or custom with the two values below.',
         'kind': 'choice', 'options': ['slow', 'fast', 'custom'], 'default': 'slow'},
        {'key': 'ki', 'label': 'Integral gain',
         'help': "The servo's integral gain, with custom compression.",
         'kind': 'number', 'unit': '', 'min': 0.1, 'max': 20, 'step': 0.1, 'default': 2},
        {'key': 'max_rate_db_per_s', 'label': 'Largest servo rate',
         'help': 'The fastest the servo moves the drive, with custom compression.',
         'kind': 'number', 'unit': 'dB/s', 'min': 1, 'max': 240, 'step': 1, 'default': 20},
        {'key': 'kp', 'label': 'Proportional gain',
         'help': "The servo's proportional gain on the error in dB.",
         'kind': 'number', 'unit': '', 'min': 0, 'max': 2, 'step': 0.05, 'default': 0.3}],
    'diagnostics': [
        {'key': 'servo_step_db', 'label': 'Servo step', 'unit': 'dB',
         'help': "The servo's part of the last tick's change.", 'layout': None},
        {'key': 'prediction_step_db', 'label': 'Prediction step', 'unit': 'dB',
         'help': "The prediction's part of the last tick's change.", 'layout': None},
        {'key': 'total_step_db', 'label': 'Total step', 'unit': 'dB',
         'help': "The change the law asked for on the last tick, before the controller's caps.",
         'layout': None},
        {'key': 'servo_level_db', 'label': 'Servo level', 'unit': 'dB',
         'help': "The servo's own drive level after the last tick, in dB relative to one drive "
                 'unit.',
         'layout': None}],
    'shapes': None, 'needs': None, 'live': ['blend_w'],
}


def _sine_case(name, plant, requirement, *, ticks, judged, worst, worst_hz, away=None,
               rungs=None, limit_over=None, overshoot=None, capped=0, ms=0.01, vpk):
    detail = (f'completed; {judged} of {ticks} ticks judged, worst {worst} dB; '
              f'{ticks} calls, slowest {ms} ms of 2.5 ms')
    return {'name': name, 'plant': plant, 'requirement': requirement, 'passed': True,
            'detail': detail, 'end': 'completed', 'trip': None, 'ticks': ticks,
            'judged_ticks': judged, 'worst_error_db': worst, 'worst_error_hz': worst_hz,
            'worst_away_error_db': away, 'rungs': rungs, 'worst_limit_over_db': limit_over,
            'worst_release_overshoot_db': overshoot, 'calls': ticks, 'misses': 0, 'refused': 0,
            'capped_ticks': capped, 'worst_call_ms': ms, 'budget_ms': 2.5, 'max_drive_vpk': vpk}


SINE_CHECK_REPORT = {'passed': True, 'recorded': False, 'tool_version': 'sine-check 3', 'cases': [
    _sine_case('slow sweep', 'one mode, 250 Hz, Q 50', 'through', ticks=18000, judged=17400,
               worst=0.42, worst_hz=251.25, vpk=0.41),
    _sine_case('fast sweep', 'one mode, 250 Hz, Q 50', 'within_away', ticks=3000, judged=2900,
               worst=3.5, worst_hz=249.5, away=0.75, vpk=0.43),
    _sine_case('close modes', 'two modes, 240 and 260 Hz, Q 30', 'within', ticks=9000,
               judged=8700, worst=1.25, worst_hz=260.5, vpk=0.39),
    _sine_case('anti-resonance', 'a 30 dB anti-resonance at 300 Hz', 'survive', ticks=9000,
               judged=8700, worst=2.5, worst_hz=300.25, capped=12, vpk=4.5),
    _sine_case('measurement noise', 'one mode, 250 Hz, Q 50', 'within', ticks=3000,
               judged=2900, worst=0.5, worst_hz=250, vpk=0.02),
    _sine_case('level ladder', 'one mode, 250 Hz, Q 50', 'each_rung_within', ticks=4000,
               judged=3600, worst=0.25, worst_hz=250,
               rungs=[[-20, 0.25], [-12, 0.125], [-6, 0.125], [0, 0.25]], vpk=0.02),
    _sine_case('limit channel', 'one mode, 250 Hz, Q 50', 'limit_held', ticks=9000,
               judged=8700, worst=0.75, worst_hz=300.5, limit_over=0.25, overshoot=0.5,
               capped=4, vpk=0.39),
    _sine_case('transport delay', 'a wire behind 50 ms', 'settles', ticks=600, judged=400,
               worst=0.125, worst_hz=100, rungs=[[-6, 0.125]], vpk=0.53),
]}

SINE_TEXT_GOLDENS = {
    'request_sine_configure': {
        'type': 'request', 'id': 71, 'method': 'sine.configure',
        'params': {'config': SINE_CONFIG},
    },
    'response_sine_configure': {
        'type': 'response', 'id': 71,
        'result': {'state': _sine_state(), 'derived': SINE_DERIVED, 'warnings': []},
    },
    'event_sine_state': {
        'type': 'event', 'topic': 'sine.state', 'seq': 170, 'data': SINE_RUNNING,
    },
    'request_sine_subscribe': {
        'type': 'request', 'id': 72, 'method': 'sine.subscribe',
        'params': {'rate_hz': 2, 'plots': SINE_SUBSCRIBE_PLOTS},
    },
    'response_sine_subscribe': {
        'type': 'response', 'id': 72,
        'result': {'default': False, 'rate_hz': 2, 'plots': SINE_SUBSCRIBE_PLOTS,
                   'quantities': SINE_QUANTITIES},
    },
    'request_sine_level': {
        'type': 'request', 'id': 73, 'method': 'sine.level', 'params': {'delta_db': -1},
    },
    'request_sine_adjust': {
        'type': 'request', 'id': 74, 'method': 'sine.adjust',
        'params': {'key': 'blend_w', 'value': 0.2},
    },
    'response_sine_profile_import': {
        'type': 'response', 'id': 77,
        'result': {'profile': {'label': '',
                               'rows': [{'freq_hz': 20, 'quantity': 'disp_pp_in',
                                         'value': 0.0097},
                                        {'freq_hz': 45, 'quantity': 'accel_g', 'value': 1,
                                         'alarm_db': [1, 1], 'abort_db': [2, 2]},
                                        {'freq_hz': 2000, 'quantity': 'accel_g', 'value': 1}],
                               'alarm_db': [1.5, 1.5], 'abort_db': [3, 3]},
                   'errors': [], 'warnings': []},
    },
    'response_laws_list_sine': {
        'type': 'response', 'id': 75,
        'result': {'laws': [LAW_SERVO_BLEND], 'problems': []},
    },
    'response_laws_check_sine': {
        'type': 'response', 'id': 76,
        'result': {'law': LAW_SERVO_BLEND, 'report': SINE_CHECK_REPORT},
    },
    'response_error_sine_config_invalid': {
        'type': 'response', 'id': 79,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 3 errors.',
                  'detail': {'errors': [
                      {'reason': 'tick_out_of_range', 'field': 'acquisition.tick_ms',
                       'message': 'The control tick is 1 ms; it runs from 2 to 1000 ms for a '
                                  'built-in law.'},
                      {'reason': 'abort_below_ceiling', 'field': 'limits.drive_vpk_abort',
                       'message': 'The drive abort of 0.4 V is under the drive ceiling of 0.5 V; '
                                  'the abort is at least the ceiling.'},
                      {'reason': 'limit_on_control_channel', 'field': 'limits.channels[0].channel',
                       'message': 'Channel 1 is a control row; a limit channel is another enabled '
                                  'input.'}],
                      'warnings': []}},
    },
}


# --- Time waveform replication (PROTOCOL.md, "Time Waveform Replication") ---
#
# As the other modules': the configuration golden is the contract's example with
# every field given, and its `derived` is what the control service computes for it
# (the Rust golden test recomputes it from the record below). The reference is a
# 200 Hz triangle starting at rest, every sample exact in binary, kept under the
# SHA-256 of its record (rate, unit and samples in the service's byte layout).
# The binary goldens carry short records whose values are exact in binary, laid
# out as the service's view builders lay them out (each series' x then y, every
# array numbered in traversal order).

TWR_FS = 12800.0
TWR_MAGIC = b'hertzforge twr reference 1\n'


def _twr_sha256(fs: float, units: str, samples: list) -> str:
    import hashlib
    u = units.encode('utf-8')
    b = (TWR_MAGIC + struct.pack('<d', fs) + struct.pack('<I', len(u)) + u
         + struct.pack('<Q', len(samples)) + struct.pack(f'<{len(samples)}d', *samples))
    return hashlib.sha256(b).hexdigest()


#: The configuration golden's reference: 2048 samples of a 200 Hz triangle.
TWR_R1 = [0.25 * (1 - abs(((i + 16) % 64) - 32) / 16) for i in range(2048)]
TWR_R1_SHA = _twr_sha256(TWR_FS, 'g', TWR_R1)
#: The import golden's reference: 16 samples, pasted.
TWR_TINY = [0.0, 0.25, 0.5, 0.25, 0.0, -0.25, -0.5, -0.25] * 2
TWR_TINY_SHA = _twr_sha256(TWR_FS, 'g', TWR_TINY)

TWR_METADATA = [{'key': 'run_number', 'label': 'Run Number', 'value': '7'},
                {'key': 'test_article', 'label': 'Test Article', 'value': 'Bracket'},
                {'key': 'serial_number', 'label': 'SN', 'value': '0042'},
                {'key': 'operator', 'label': 'Operator', 'value': ''}]

TWR_CONFIG = {
    'title': 'Replication R1',
    'reference': {'sha256': TWR_R1_SHA, 'path': '/Users/me/Eigen_Data/references/r1.csv'},
    'prep': {'auto_resample': True, 'detrend': 'mean', 'highpass_hz': 5, 'scale': 1,
             'taper_frac': 0.02},
    'section': {'start': 0, 'len': 2048},
    'pads': {'pre': 512, 'post': 1024},
    'acquisition': {'fs_hz': 12800},
    'identification': {'excitation': 'random', 'drive_vrms': 0.05, 'duration_s': 4,
                       'nfft': 2048, 'band_hz': [20, 2000], 'min_mean_coherence': 0.8,
                       'review': True},
    'inverse': {'tikhonov_floor': 0.05, 'coherence_floor': 0.9},
    'correction': {'band_hz': [20, 2000], 'ref_floor_db': 50, 'min_band_energy': 0.9},
    'control': {'law': {'id': 'twr_correct', 'params': {'beta': 0.5}},
                'law_budget': 0.25, 'law_misses': 3, 'max_peak_rise_db': 10,
                'max_bin_rise_db': 10, 'first_drive_ratio': 2, 'alignment_frames': 1},
    'schedule': {'mode': 'auto', 'levels_db': [-12, -9, -6, -3, 0], 'gate_pct': 10,
                 'max_iterations': 8, 'on_gate_fail': 'abort'},
    'run': {'schedule': 'duration', 'duration_s': 60},
    'adaptation': {'during_playback': False},
    'limits': {'drive_vpk_ceiling': 0.5, 'drive_clip_vpk': 0.45, 'drive_vrms_limit': None,
               'response_rms_limit': None, 'envelope_alarm_frac': 0.25,
               'envelope_abort_frac': 0.5, 'envelope_debounce_samples': 8,
               'divergence_plays': 3, 'divergence_rise_frac': 0.1},
    'feasibility': {'peak_accel': None, 'peak_velocity_ips': None, 'disp_pkpk_in': 1.0,
                    'kinematics_hp_hz': 5},
    'operator': 'Operator', 'article': 'Bracket', 'notes': '',
    'specification': {'document': 'Example procedure', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': TWR_METADATA,
}

TWR_GRID = {'fs_hz': 12800, 'record_len': 4096, 'df_hz': 3.125, 'record_s': 0.32,
            'section_start': 512, 'section_len': 2048, 'actual': False}
TWR_GRID_ACTUAL = dict(TWR_GRID, actual=True)

def _twr_highpass(samples, corner_hz):
    """What TWR's first-order high-pass does to the waveform, its mean taken out first."""
    mean = math.fsum(samples) / len(samples)
    before = [x - mean for x in samples]
    k = math.tan(math.pi * corner_hz / TWR_FS)
    after = [0.0]
    for x, x_prev in itertools.pairwise(before):
        after.append((x - x_prev) / (1 + k) + (1 - k) / (1 + k) * after[-1])

    def pair(read, digits):
        return [float(f'{read(w):.{digits}g}') for w in (before, after)]

    def peak(w):
        return max(map(abs, w))

    def rms(w):
        return math.sqrt(math.fsum(x * x for x in w) / len(w))

    said = [f'{x:g} g' for x in pair(peak, 4) + pair(rms, 4)]
    return {'corner_hz': corner_hz, 'peak': pair(peak, 6), 'rms': pair(rms, 6),
            'already_hz': None,
            'message': f"TWR's high-pass at {corner_hz} Hz is applied to the waveform before it is "
                       f'played: its peak goes from {said[0]} to {said[1]} and its rms from '
                       f'{said[2]} to {said[3]}. Clearing the drift high-pass, under Reference, '
                       'plays the waveform as it was issued or imported, though TWR still removes '
                       'its mean and tapers its ends.'}


TWR_PREVIEW_DERIVED = {
    'grid': TWR_GRID,
    'section': {'peak': 0.254232, 'rms': 0.14249, 'duration_s': 0.16},
    'kinematics': {'peak_accel': 0.254232, 'peak_velocity_ips': 0.0902058,
                   'disp_pkpk_in': 0.000781673, 'kinematics_hp_hz': 5},
    'coverage': {'band_hz': [20, 2000], 'ref_floor_db': 50, 'fraction': 0.999267,
                 'error_floor_pct': 2.708},
    'feasibility': {'verdict': 'pass',
                    'message': 'The section at full level is within its kinematic ceilings.',
                    'checks': [{'name': 'disp_pkpk_in', 'value': 0.000781673, 'limit': 1,
                                'pass': True}]},
    'highpass': _twr_highpass(TWR_R1, 5),
}

TWR_DERIVED = dict(TWR_PREVIEW_DERIVED)
TWR_DERIVED.update({
    'reference': {'sha256': TWR_R1_SHA, 'name': 'r1', 'fs_hz': 12800, 'units': 'g',
                  'resampled': False},
    'call_budget_s': 1, 'plays_target': 375, 'identification_s': 4,
})

TWR_LEVELS = [-12, -9, -6, -3, 0]
TWR_LAW_REF = {'id': 'twr_correct', 'name': 'frequency-domain correction',
               'version': '0.1.0', 'sha256': None, 'misses': 0}
TWR_FEASIBILITY = {'verdict': 'pass',
                   'message': 'The section at full level is within its kinematic ceilings.'}


def _twr_counts(done=0, at_level=0, of_level=8, playback=0, of_playback=375):
    return {'done': done, 'at_level': at_level, 'of_level': of_level, 'playback': playback,
            'of_playback': of_playback}


def _twr_state(**over) -> dict:
    s = {
        'run_id': 'twr-0001', 'state': 'configured', 'phase': 'idle',
        'title': TWR_CONFIG['title'], 'source': 'SIM', 'station': SHOCK_STATION,
        'grid': TWR_GRID, 'clock': None, 'mode': 'auto', 'levels_db': TWR_LEVELS,
        'level_db': None, 'rung': None, 'plays': _twr_counts(), 'frozen': False, 't_s': None,
        'alarm': False, 'identification': None, 'prediction': None, 'last_play': None,
        'law': TWR_LAW_REF, 'feasibility': None, 'end': None,
    }
    s.update(over)
    return s


def _twr_law_call(used, miss, call_ms, peak, bins, ratio, values):
    return {'used': used, 'miss': miss, 'call_ms': call_ms, 'peak_rise_db': peak,
            'bin_rise_db': bins, 'predicted_peak_ratio': ratio, 'values': values}


def _twr_row(index, kind, level_db, rung, iteration, rms, peak, spectral, gated, clamped,
             drive, response, start, at_s, law):
    return {'index': index, 'kind': kind, 'level_db': level_db, 'rung': rung,
            'iteration': iteration, 'rms_error_pct': rms, 'peak_error_pct': peak,
            'spectral_error_db': spectral, 'gated': gated, 'clipped_samples': 0,
            'clamped_bins': clamped, 'drive_vpk': drive, 'response_peak': response,
            'lag_frames': None, 'drift_frames': None, 'start_frame': start, 'frames': 5120,
            'at_s': at_s, 'law': law}


#: The first three plays of the golden run, at -12 dB: two corrections and a gate.
TWR_ROWS = [
    _twr_row(0, 'iteration', -12, 0, 1, 25, 50, 1.25, False, 3, 0.0625, 0.046875, 52224, 4.08,
             _twr_law_call(True, None, 3.25, 0.5, 1.25, 1,
                           {'corrected_bins': 812, 'clamped_bins': 3, 'drive_change_db': 0.5})),
    _twr_row(1, 'iteration', -12, 0, 2, 12.5, 25, 0.625, False, 0, 0.0625, 0.0546875, 57344,
             4.48,
             _twr_law_call(True, None, 3.5, 0.25, 0.75, 1,
                           {'corrected_bins': 812, 'clamped_bins': 0,
                            'drive_change_db': 0.25})),
    _twr_row(2, 'iteration', -12, 0, 3, 6.25, 12.5, 0.375, True, 0, 0.0625, 0.059,
             62464, 4.88,
             _twr_law_call(False, 'over_budget', 1500, None, None, None, {})),
]

#: The golden run's last play: a playback play at full level, no call behind it.
TWR_LAST_PLAY = _twr_row(9, 'playback', 0, 4, None, 1.75, 4.5, 0.125, True, 0, 0.25,
                         0.2539, 46080, 3.6, None)

TWR_RUNNING = _twr_state(
    run_id='twr-0003', state='running', phase='playing', grid=TWR_GRID_ACTUAL, clock='shared',
    level_db=0, rung=4, plays=_twr_counts(10, 1, 8, 2, 375), t_s=4.25,
    identification={'excitation': 'random', 'drive_vrms': 0.05, 'drive_vpk': 0.2297,
                    'coherence_mean': 0.9999971, 'min_mean_coherence': 0.8,
                    'coverage': 0.999267, 'lag_frames': 41, 'lag_source': 'measured',
                    'passed': True},
    prediction={'drive_vpk': 0.25, 'drive_vpk_ceiling': 0.5, 'level_db': 0},
    last_play=TWR_LAST_PLAY, feasibility={**TWR_FEASIBILITY, 'checks': None})

TWR_HEAD = {
    'run_id': 'twr-0003', 'source': 'SIM', 'state': 'running', 'phase': 'playing',
    'mode': 'auto', 't_s': 4.25, 'level_db': 0, 'rung': 4,
    'plays': _twr_counts(10, 1, 8, 2, 375),
    'play': {'index': 10, 'kind': 'playback', 'iteration': None, 'frames_done': 2560,
             'frames': 5120},
    'last': {'rms_error_pct': 1.75, 'peak_error_pct': 4.5, 'spectral_error_db': 0.125,
             'gated': True},
}

#: Four samples of every record the golden plots show, exact in binary.
TWR_T = [i / TWR_FS for i in range(4)]
TWR_TARGET = [0.0, 0.25, 0.5, 0.25]
TWR_RESPONSE = [0.0, 0.25, 0.53125, 0.25]
TWR_DRIVE = [0.0, 0.125, 0.25, 0.125]
TWR_ERROR = [0.0, 0.0, 0.03125, 0.0]
TWR_SCOPE_T = [4.0 + i / TWR_FS for i in range(4)]
TWR_SCOPE = [0.0, 0.125, 0.25, 0.125]
TWR_F = [100.0, 200.0, 300.0]

_TWR_ACC = _axis('Acceleration', 'g', 'linear')


# --- Mixed Mode (PROTOCOL.md, "Mixed Mode") ---------------------------------------
#
# The configuration is the section's example (0.5 Hz lines), with the classical shock section's shaker record. The
# derived values, the state and the frames are the service's own builders' output
# for it (crates/sds-control/tests/mixed_golden.rs builds each one and holds it to
# these files).

NAN = float('nan')

MIXED_CONFIG = {
    'title': 'Rotor on random, 20 to 2000 Hz',
    'parts': [
        {'id': 'floor', 'name': 'Floor', 'kind': 'floor', 'enabled': True,
         'window': {'on_s': 0, 'off_s': None},
         'breakpoints': [{'freq_hz': 20, 'psd_g2_hz': 0.01}, {'freq_hz': 80, 'slope_db_oct': 3},
                         {'freq_hz': 350, 'psd_g2_hz': 0.04, 'alarm_db': [2, 2]},
                         {'freq_hz': 2000, 'slope_db_oct': -3}],
         'alarm_db': [3, 3], 'abort_db': [6, 6]},
        {'id': 't1', 'name': 'Blade pass', 'kind': 'tone', 'enabled': True,
         'window': {'on_s': 0, 'off_s': None},
         'schedule': {'kind': 'fixed', 'freq_hz': 120, 'end': None},
         'amplitude_g': 2, 'alarm_db': [1.5, 1.5], 'abort_db': [3, 3]},
        {'id': 't2', 'name': 'Rotor', 'kind': 'tone', 'enabled': True,
         'window': {'on_s': 0, 'off_s': None},
         'schedule': {'kind': 'sweep', 'band_hz': [300, 600],
                      'rate': {'law': 'log', 'oct_per_min': 1}, 'start_hz': 300,
                      'direction': 'up', 'end': {'sweeps': 4, 'duration_s': None}},
         'profile': {'label': 'Rotor', 'rows': [{'freq_hz': 300, 'quantity': 'accel_g', 'value': 1},
                                                {'freq_hz': 600, 'quantity': 'accel_g', 'value': 1.5}]},
         'alarm_db': [1.5, 1.5], 'abort_db': [3, 3]},
        {'id': 't3', 'name': 'Rotor 2nd', 'kind': 'tone', 'enabled': True,
         'window': {'on_s': 0, 'off_s': None},
         'schedule': {'kind': 'follow', 'of': 't2', 'ratio': 2},
         'amplitude_g': 0.5, 'alarm_db': [1.5, 1.5], 'abort_db': [3, 3]},
        {'id': 'b1', 'name': 'Gear mesh', 'kind': 'narrowband', 'enabled': True,
         'window': {'on_s': 0, 'off_s': None},
         'schedule': {'kind': 'fixed', 'freq_hz': 250, 'end': None},
         'level_g2_hz': 0.2, 'width_hz': 20, 'alarm_db': None, 'abort_db': None},
        {'id': 'b2', 'name': 'Rotor band', 'kind': 'narrowband', 'enabled': True,
         'window': {'on_s': 10, 'off_s': 250},
         'schedule': {'kind': 'sweep', 'band_hz': [1300, 1800],
                      'rate': {'law': 'linear', 'hz_per_s': 2}, 'start_hz': 1300,
                      'direction': 'up', 'end': None},
         'level_g2_hz': 0.1, 'width_share': 0.05, 'alarm_db': [3, 3], 'abort_db': [6, 6]},
    ],
    'exclusion_hz': 2,
    'acquisition': {'fs_hz': 8192, 'n_pts': 16384, 'n_avg': 4, 'tick_ms': 10},
    'schedule': {'mode': 'auto', 'levels': [{'db': -12, 'dwell_s': 30}, {'db': -6, 'dwell_s': 30},
                                            {'db': 0}],
                 'full_level_s': 300},
    'control': {'composite': 'weighted_avg', 'weights': [{'channel': 1, 'weight': 1}],
                'control_dof': 120, 'damping': 4, 'max_lines_out': 10, 'max_loops_out': 5,
                'max_sigma': 5, 'drive_ceiling_vrms': 1, 'drive_abort_vrms': None,
                'coherence_floor': 0.5, 'review_after_sysid': True,
                'pretest': {'averages': 4, 'level_db': -20, 'max_vrms': 1, 'start_vrms': 0.01,
                            'shaped': False},
                'soft_start_db': 9, 'soft_start_relax_db': 6, 'level_ramp_s': 3,
                'shutdown_ramp_s': 3, 'part_ramp_s': 3, 'floor_settle_s': 30,
                'trust_coherence': 0.5, 'trust_h_floor_frac': 0.05,
                'tracking': {'kind': 'fixed', 'hz': 0.5},
                'law': {'floor': {'id': 'hinv', 'params': {}},
                        'tones': {'id': 'servo_blend',
                                  'params': {'blend_w': 0.5, 'compression': 'slow', 'kp': 0.3}}},
                'law_guards': {'floor': {'law_budget': 0.25, 'law_misses': 3, 'max_change_db': 6},
                               'tones': {'law_budget': 0.25, 'law_misses': 3, 'max_step_db': 1,
                                         'max_rise_db_per_s': 240, 'divergence_s': 1,
                                         'fault_debounce_ticks': 50}}},
    'limits': {'drive_vpk_ceiling': 4, 'drive_vpk_abort': 6, 'kinematic_monitor': True,
               'channels': [{'channel': 3, 'kind': 'response',
                             'rows': [{'freq_hz': 20, 'ceiling': 0.5},
                                      {'freq_hz': 2000, 'ceiling': 0.5}]}]},
    'feasibility': {'shaker': SHOCK_SHAKER,
                    'moving_mass_lb': {'armature': 45, 'slip_table': 0, 'drive_adapter': 3,
                                       'fixturing': 10, 'test_article': 12},
                    'crest_factor': 3},
    'operator': 'A. Operator',
    'article': 'Rotor housing, serial 4',
    'notes': 'first article',
    'specification': {'document': 'Test procedure 12', 'clause': '4.3'},
    'record': {'streams': True},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '7'}],
}

MIXED_SUBSCRIBE_PLOTS = [
    {'id': 'ctl', 'quantity': 'control'},
    {'id': 'res', 'quantity': 'residual'},
    {'id': 'rsp', 'quantity': 'response', 'channels': 'control'},
    {'id': 'gain', 'quantity': 'identification'},
    {'id': 'amp', 'quantity': 'amplitude', 'parts': ['t2']},
    {'id': 'frq', 'quantity': 'frequency', 'parts': 'bands'},
    {'id': 'lvl', 'quantity': 'level'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'run', 'quantity': 'readings'},
]

MIXED_QUANTITIES = ['control', 'control_error', 'residual', 'drive', 'response', 'time',
                    'spectrogram', 'coherence', 'identification', 'amplitude', 'frequency', 'level', 'law', 'readings']

MIXED_TEXT_GOLDENS = {
    'request_mixed_configure': {
        'type': 'request', 'id': 91, 'method': 'mixed.configure',
        'params': {'config': MIXED_CONFIG},
    },
    'request_mixed_subscribe': {
        'type': 'request', 'id': 93, 'method': 'mixed.subscribe',
        'params': {'rate_hz': 2, 'plots': MIXED_SUBSCRIBE_PLOTS},
    },
    'response_mixed_subscribe': {
        'type': 'response', 'id': 93,
        'result': {'default': False, 'rate_hz': 2, 'plots': [
            {'id': 'ctl', 'quantity': 'control'},
            {'id': 'res', 'quantity': 'residual'},
            {'id': 'rsp', 'quantity': 'response', 'channels': 'control'},
            {'id': 'gain', 'quantity': 'identification'},
            {'id': 'amp', 'quantity': 'amplitude', 'parts': ['t2']},
            {'id': 'frq', 'quantity': 'frequency', 'parts': 'bands'},
            {'id': 'lvl', 'quantity': 'level', 'parts': 'all'},
            {'id': 'law', 'quantity': 'law'},
            {'id': 'run', 'quantity': 'readings'},
        ], 'quantities': MIXED_QUANTITIES},
    },
    'request_mixed_level': {
        'type': 'request', 'id': 94, 'method': 'mixed.level', 'params': {'delta_db': -1},
    },
    'request_mixed_part': {
        'type': 'request', 'id': 95, 'method': 'mixed.part', 'params': {'id': 'b2', 'on': False},
    },
    'request_mixed_adjust': {
        'type': 'request', 'id': 97, 'method': 'mixed.adjust',
        'params': {'key': 'blend_w', 'value': 0.6},
    },
}

# Generated from the service's builders (tests/mixed_golden.rs, MIXED_GOLDEN_DUMP);
# held to them by that test.
MIXED_BUILT_TEXT = {'response_mixed_configure': {'type': 'response',
                              'id': 91,
                              'result': {'state': {'run_id': 'mixed-0001',
                                                   'state': 'configured',
                                                   'phase': 'idle',
                                                   'title': 'Rotor on random, 20 to 2000 Hz',
                                                   'source': 'SIM',
                                                   'station': {'kind': 'sim',
                                                               'class': 'sim',
                                                               'devices': []},
                                                   'grid': {'fs_hz': 8192,
                                                            'n_pts': 16384,
                                                            'df_hz': 0.5,
                                                            'lines': 3961,
                                                            'loop_s': 8,
                                                            'tick_frames': 82,
                                                            'tick_s': 0.0100098,
                                                            'actual': False},
                                                   'clock': None,
                                                   'mode': 'auto',
                                                   'levels_db': [-12, -6, 0],
                                                   'level_db': None,
                                                   'full_level_s': 300,
                                                   't_s': None,
                                                   'elapsed_s': None,
                                                   'parts_s': None,
                                                   'at_level_s': None,
                                                   'remaining_at_level_s': None,
                                                   'held': False,
                                                   'alarm': False,
                                                   'limiting': False,
                                                   'parts': [{'id': 'floor',
                                                              'kind': 'floor',
                                                              'name': 'Floor',
                                                              'enabled': True,
                                                              'on': False,
                                                              'scale': 0,
                                                              'freq_hz': None,
                                                              'direction': None,
                                                              'follows': None,
                                                              'sweeps': None,
                                                              'rate_oct_per_min': None,
                                                              'rate_hz_per_s': None,
                                                              'width_hz': None,
                                                              'unit': 'g',
                                                              'target': None,
                                                              'measured': None,
                                                              'error_db': None,
                                                              'judge_s': None,
                                                              'judged_error_db': None,
                                                              'judged_alarm_db': None,
                                                              'judged_abort_db': None,
                                                              'tolerance_widened': None,
                                                              'alarm': False,
                                                              'drive_vpk': None,
                                                              'drive_vrms': None,
                                                              'gain_db': None,
                                                              'settled': False,
                                                              'limiting': False,
                                                              'dof': None,
                                                              'lines': None,
                                                              'law': {'misses': 0, 'capped': 0}},
                                                             {'id': 't1',
                                                              'kind': 'tone',
                                                              'name': 'Blade pass',
                                                              'enabled': True,
                                                              'on': False,
                                                              'scale': 0,
                                                              'freq_hz': None,
                                                              'direction': None,
                                                              'follows': None,
                                                              'sweeps': None,
                                                              'rate_oct_per_min': None,
                                                              'rate_hz_per_s': None,
                                                              'width_hz': None,
                                                              'unit': 'g',
                                                              'target': None,
                                                              'measured': None,
                                                              'error_db': None,
                                                              'judge_s': None,
                                                              'judged_error_db': None,
                                                              'judged_alarm_db': None,
                                                              'judged_abort_db': None,
                                                              'tolerance_widened': False,
                                                              'alarm': False,
                                                              'drive_vpk': None,
                                                              'drive_vrms': None,
                                                              'gain_db': None,
                                                              'settled': False,
                                                              'limiting': False,
                                                              'dof': None,
                                                              'lines': None,
                                                              'law': {'misses': 0, 'capped': 0}},
                                                             {'id': 't2',
                                                              'kind': 'tone',
                                                              'name': 'Rotor',
                                                              'enabled': True,
                                                              'on': False,
                                                              'scale': 0,
                                                              'freq_hz': None,
                                                              'direction': None,
                                                              'follows': None,
                                                              'sweeps': {'done': 0, 'of': 4},
                                                              'rate_oct_per_min': None,
                                                              'rate_hz_per_s': None,
                                                              'width_hz': None,
                                                              'unit': 'g',
                                                              'target': None,
                                                              'measured': None,
                                                              'error_db': None,
                                                              'judge_s': None,
                                                              'judged_error_db': None,
                                                              'judged_alarm_db': None,
                                                              'judged_abort_db': None,
                                                              'tolerance_widened': False,
                                                              'alarm': False,
                                                              'drive_vpk': None,
                                                              'drive_vrms': None,
                                                              'gain_db': None,
                                                              'settled': False,
                                                              'limiting': False,
                                                              'dof': None,
                                                              'lines': None,
                                                              'law': {'misses': 0, 'capped': 0}},
                                                             {'id': 't3',
                                                              'kind': 'tone',
                                                              'name': 'Rotor 2nd',
                                                              'enabled': True,
                                                              'on': False,
                                                              'scale': 0,
                                                              'freq_hz': None,
                                                              'direction': None,
                                                              'follows': {'of': 't2', 'ratio': 2},
                                                              'sweeps': None,
                                                              'rate_oct_per_min': None,
                                                              'rate_hz_per_s': None,
                                                              'width_hz': None,
                                                              'unit': 'g',
                                                              'target': None,
                                                              'measured': None,
                                                              'error_db': None,
                                                              'judge_s': None,
                                                              'judged_error_db': None,
                                                              'judged_alarm_db': None,
                                                              'judged_abort_db': None,
                                                              'tolerance_widened': False,
                                                              'alarm': False,
                                                              'drive_vpk': None,
                                                              'drive_vrms': None,
                                                              'gain_db': None,
                                                              'settled': False,
                                                              'limiting': False,
                                                              'dof': None,
                                                              'lines': None,
                                                              'law': {'misses': 0, 'capped': 0}},
                                                             {'id': 'b1',
                                                              'kind': 'narrowband',
                                                              'name': 'Gear mesh',
                                                              'enabled': True,
                                                              'on': False,
                                                              'scale': 0,
                                                              'freq_hz': None,
                                                              'direction': None,
                                                              'follows': None,
                                                              'sweeps': None,
                                                              'rate_oct_per_min': None,
                                                              'rate_hz_per_s': None,
                                                              'width_hz': None,
                                                              'unit': 'g²/Hz',
                                                              'target': None,
                                                              'measured': None,
                                                              'error_db': None,
                                                              'judge_s': None,
                                                              'judged_error_db': None,
                                                              'judged_alarm_db': None,
                                                              'judged_abort_db': None,
                                                              'tolerance_widened': None,
                                                              'alarm': False,
                                                              'drive_vpk': None,
                                                              'drive_vrms': None,
                                                              'gain_db': None,
                                                              'settled': False,
                                                              'limiting': False,
                                                              'dof': None,
                                                              'lines': None,
                                                              'law': None},
                                                             {'id': 'b2',
                                                              'kind': 'narrowband',
                                                              'name': 'Rotor band',
                                                              'enabled': True,
                                                              'on': False,
                                                              'scale': 0,
                                                              'freq_hz': None,
                                                              'direction': None,
                                                              'follows': None,
                                                              'sweeps': {'done': 0, 'of': None},
                                                              'rate_oct_per_min': None,
                                                              'rate_hz_per_s': None,
                                                              'width_hz': None,
                                                              'unit': 'g²/Hz',
                                                              'target': None,
                                                              'measured': None,
                                                              'error_db': None,
                                                              'judge_s': None,
                                                              'judged_error_db': None,
                                                              'judged_alarm_db': None,
                                                              'judged_abort_db': None,
                                                              'tolerance_widened': None,
                                                              'alarm': False,
                                                              'drive_vpk': None,
                                                              'drive_vrms': None,
                                                              'gain_db': None,
                                                              'settled': False,
                                                              'limiting': False,
                                                              'dof': None,
                                                              'lines': None,
                                                              'law': None}],
                                                   'total': {'rms_g': None,
                                                             'reference_rms_g': 7.28,
                                                             'drive_vpk': None,
                                                             'drive_vrms': None},
                                                   'identification': None,
                                                   'law': {'floor': {'id': 'hinv',
                                                                     'name': 'H-inverse',
                                                                     'version': '0.1.3',
                                                                     'sha256': None,
                                                                     'misses': 0,
                                                                     'capped': 0,
                                                                     'live': {}},
                                                           'tones': {'id': 'servo_blend',
                                                                     'name': 'Servo blend',
                                                                     'version': '0.1.0',
                                                                     'sha256': None,
                                                                     'misses': 0,
                                                                     'capped': 0,
                                                                     'live': {'blend_w': 0.5}}},
                                                   'feasibility': {'verdict': 'pass',
                                                                   'message': 'The test is within '
                                                                              "the shaker's "
                                                                              'ratings.',
                                                                   'checks': None},
                                                   'end': None},
                                         'derived': {'band_hz': [20, 2000],
                                                     'grid': {'fs_hz': 8192,
                                                              'n_pts': 16384,
                                                              'df_hz': 0.5,
                                                              'lines': 3961,
                                                              'loop_s': 8,
                                                              'tick_frames': 82,
                                                              'tick_s': 0.0100098,
                                                              'actual': False},
                                                     'control_channels': [1],
                                                     'parts': [{'id': 'floor',
                                                                'kind': 'floor',
                                                                'name': 'Floor',
                                                                'freq_hz': None,
                                                                'width_hz': None,
                                                                'ms_g2': 36.75,
                                                                'peak_g': None},
                                                               {'id': 't1',
                                                                'kind': 'tone',
                                                                'name': 'Blade pass',
                                                                'freq_hz': [120, 120],
                                                                'width_hz': None,
                                                                'ms_g2': 2,
                                                                'peak_g': 2},
                                                               {'id': 't2',
                                                                'kind': 'tone',
                                                                'name': 'Rotor',
                                                                'freq_hz': [300, 600],
                                                                'width_hz': None,
                                                                'ms_g2': 1.125,
                                                                'peak_g': 1.5},
                                                               {'id': 't3',
                                                                'kind': 'tone',
                                                                'name': 'Rotor 2nd',
                                                                'freq_hz': [600, 1200],
                                                                'width_hz': None,
                                                                'ms_g2': 0.125,
                                                                'peak_g': 0.5},
                                                               {'id': 'b1',
                                                                'kind': 'narrowband',
                                                                'name': 'Gear mesh',
                                                                'freq_hz': [250, 250],
                                                                'width_hz': [20, 20],
                                                                'ms_g2': 4,
                                                                'peak_g': None},
                                                               {'id': 'b2',
                                                                'kind': 'narrowband',
                                                                'name': 'Rotor band',
                                                                'freq_hz': [1300, 1800],
                                                                'width_hz': [65, 90],
                                                                'ms_g2': 9,
                                                                'peak_g': None}],
                                                     'reference': {'floor_ms_g2': 36.75,
                                                                   'tones_ms_g2': 3.25,
                                                                   'bands_ms_g2': 13,
                                                                   'total_ms_g2': 53,
                                                                   'total_rms_g': 7.28,
                                                                   'random_rms_g': 7.053},
                                                     'kinematics': {'peak_accel_g': 25.16,
                                                                    'peak_velocity_ips': 7.664,
                                                                    'peak_disp_pp_in': 0.04887,
                                                                    'verdict': 'pass',
                                                                    'message': 'The test is within '
                                                                               "the shaker's "
                                                                               'ratings.'},
                                                     'exclusion': [{'part': 't1',
                                                                    'lo_hz': 118,
                                                                    'hi_hz': 122,
                                                                    'lines': 9},
                                                                   {'part': 'b1',
                                                                    'lo_hz': 239,
                                                                    'hi_hz': 261,
                                                                    'lines': 45}],
                                                     'closest_tones': {'parts': ['t1', 't2'],
                                                                       'spacing_hz': 180,
                                                                       'min_hz': 1},
                                                     'tracking': [{'part': 't1',
                                                                   'verdict': 'ok',
                                                                   'ratio': 0,
                                                                   'at_hz': None,
                                                                   'message': None},
                                                                  {'part': 't2',
                                                                   'verdict': 'advisory',
                                                                   'ratio': 0.217,
                                                                   'at_hz': 600,
                                                                   'message': 'sweep rate 1 '
                                                                              'oct/min against '
                                                                              'tracking bandwidth '
                                                                              'FixedHz(0.5 Hz): at '
                                                                              '600.0 Hz the '
                                                                              '128-frame (15.6 ms '
                                                                              'at 8192.0 Hz) '
                                                                              'drive-to-response '
                                                                              'lag puts the '
                                                                              'response 0.11 Hz '
                                                                              'off the '
                                                                              'demodulation '
                                                                              'reference, against '
                                                                              'an effective '
                                                                              'tracking corner of '
                                                                              '0.50 Hz. Ratio 0.22 '
                                                                              '(advisory above '
                                                                              '0.2, refused above '
                                                                              '0.5); the amplitude '
                                                                              'readout under-reads '
                                                                              'by -0.4 dB there, '
                                                                              'so the servo would '
                                                                              'overdrive the true '
                                                                              'response by that '
                                                                              'much and only the '
                                                                              'raw-ring watchdog '
                                                                              'could see it. Fix: '
                                                                              'slow the sweep by '
                                                                              '1.1x or widen the tracking width to 0.5 Hz.'},
                                                                  {'part': 't3',
                                                                   'verdict': 'advisory',
                                                                   'ratio': 0.433,
                                                                   'at_hz': 1200,
                                                                   'message': 'sweep rate 1 '
                                                                              'oct/min against '
                                                                              'tracking bandwidth '
                                                                              'FixedHz(0.5 Hz): at '
                                                                              '1200.0 Hz the '
                                                                              '128-frame (15.6 ms '
                                                                              'at 8192.0 Hz) '
                                                                              'drive-to-response '
                                                                              'lag puts the '
                                                                              'response 0.22 Hz '
                                                                              'off the '
                                                                              'demodulation '
                                                                              'reference, against '
                                                                              'an effective '
                                                                              'tracking corner of '
                                                                              '0.50 Hz. Ratio 0.43 '
                                                                              '(advisory above '
                                                                              '0.2, refused above '
                                                                              '0.5); the amplitude '
                                                                              'readout under-reads '
                                                                              'by -1.5 dB there, '
                                                                              'so the servo would '
                                                                              'overdrive the true '
                                                                              'response by that '
                                                                              'much and only the '
                                                                              'raw-ring watchdog '
                                                                              'could see it. Fix: '
                                                                              'slow the sweep by '
                                                                              '2.2x or widen the tracking width to 1.1 Hz.'}],
                                                     'test_s': 360,
                                                     'floor_equalize_s': 70,
                                                     'tone_judging': [{'part': 't1',
                                                                       'judge_s': 3.01,
                                                                       'sigma_db': 0.5,
                                                                       'alarm_db': [1.5, 1.5],
                                                                       'abort_db': [3, 3],
                                                                       'widened': False},
                                                                      {'part': 't2',
                                                                       'judge_s': 8,
                                                                       'sigma_db': 0.61,
                                                                       'alarm_db': [1.84, 1.84],
                                                                       'abort_db': [3, 3],
                                                                       'widened': True},
                                                                      {'part': 't3',
                                                                       'judge_s': 8,
                                                                       'sigma_db': 0.94,
                                                                       'alarm_db': [2.82, 2.82],
                                                                       'abort_db': [3, 3],
                                                                       'widened': True}],
                                                     'identification_s': 32,
                                                     'call_budget_s': {'floor': 2,
                                                                       'tones': 0.0025024},
                                                     'law': {'floor': {'id': 'hinv',
                                                                       'name': 'H-inverse',
                                                                       'version': '0.1.3',
                                                                       'sha256': None,
                                                                       'live': [],
                                                                       'hardware': True},
                                                             'tones': {'id': 'servo_blend',
                                                                       'name': 'Servo blend',
                                                                       'version': '0.1.0',
                                                                       'sha256': None,
                                                                       'live': ['blend_w'],
                                                                       'hardware': True}},
                                                     'feasibility': {'verdict': 'pass',
                                                                     'message': 'The test is '
                                                                                'within the '
                                                                                "shaker's "
                                                                                'ratings.'}},
                                         'warnings': [{'reason': 'tracking_lag',
                                                       'field': 'parts[2].schedule',
                                                       'message': 'sweep rate 1 oct/min against '
                                                                  'tracking bandwidth FixedHz(0.5 '
                                                                  'Hz): at 600.0 Hz the 128-frame '
                                                                  '(15.6 ms at 8192.0 Hz) '
                                                                  'drive-to-response lag puts the '
                                                                  'response 0.11 Hz off the '
                                                                  'demodulation reference, against '
                                                                  'an effective tracking corner of '
                                                                  '0.50 Hz. Ratio 0.22 (advisory '
                                                                  'above 0.2, refused above 0.5); '
                                                                  'the amplitude readout '
                                                                  'under-reads by -0.4 dB there, '
                                                                  'so the servo would overdrive '
                                                                  'the true response by that much '
                                                                  'and only the raw-ring watchdog '
                                                                  'could see it. Fix: slow the '
                                                                  'sweep by 1.1x or widen the tracking width to 0.5 Hz.'},
                                                      {'reason': 'tracking_lag',
                                                       'field': 'parts[3].schedule',
                                                       'message': 'sweep rate 1 oct/min against '
                                                                  'tracking bandwidth FixedHz(0.5 '
                                                                  'Hz): at 1200.0 Hz the 128-frame '
                                                                  '(15.6 ms at 8192.0 Hz) '
                                                                  'drive-to-response lag puts the '
                                                                  'response 0.22 Hz off the '
                                                                  'demodulation reference, against '
                                                                  'an effective tracking corner of '
                                                                  '0.50 Hz. Ratio 0.43 (advisory '
                                                                  'above 0.2, refused above 0.5); '
                                                                  'the amplitude readout '
                                                                  'under-reads by -1.5 dB there, '
                                                                  'so the servo would overdrive '
                                                                  'the true response by that much '
                                                                  'and only the raw-ring watchdog '
                                                                  'could see it. Fix: slow the '
                                                                  'sweep by 2.2x or widen the tracking width to 1.1 Hz.'}]}},
 'event_mixed_state': {'type': 'event',
                       'topic': 'mixed.state',
                       'seq': 190,
                       'data': {'run_id': 'mixed-0002',
                                'state': 'running',
                                'phase': 'full_level',
                                'title': 'Rotor on random, 20 to 2000 Hz',
                                'source': 'SIM',
                                'station': {'kind': 'sim', 'class': 'sim', 'devices': []},
                                'grid': {'fs_hz': 8192,
                                         'n_pts': 16384,
                                         'df_hz': 0.5,
                                         'lines': 3961,
                                         'loop_s': 8,
                                         'tick_frames': 82,
                                         'tick_s': 0.0100098,
                                         'actual': True},
                                'clock': 'shared',
                                'mode': 'auto',
                                'levels_db': [-12, -6, 0],
                                'level_db': 0,
                                'full_level_s': 300,
                                't_s': 131.5,
                                'elapsed_s': 131.5,
                                'parts_s': 96.25,
                                'at_level_s': 36.25,
                                'remaining_at_level_s': 263.75,
                                'held': False,
                                'alarm': True,
                                'limiting': False,
                                'parts': [{'id': 'floor',
                                           'kind': 'floor',
                                           'name': 'Floor',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': None,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 6.062,
                                           'measured': 6.02,
                                           'error_db': -0.06,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': False,
                                           'drive_vpk': None,
                                           'drive_vrms': 0.58,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 120,
                                           'lines': {'in_band': 3961,
                                                     'clean': 3909,
                                                     'alarm': 2,
                                                     'abort': 0,
                                                     'rms_judged': 3909},
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't1',
                                           'kind': 'tone',
                                           'name': 'Blade pass',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 120,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 2,
                                           'measured': 2.03,
                                           'error_db': 0.13,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': False,
                                           'alarm': False,
                                           'drive_vpk': 0.25,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't2',
                                           'kind': 'tone',
                                           'name': 'Rotor',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 412.63,
                                           'direction': 'up',
                                           'follows': None,
                                           'sweeps': {'done': 1, 'of': 4},
                                           'rate_oct_per_min': 1,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 1.19,
                                           'measured': 1.21,
                                           'error_db': 0.15,
                                           'judge_s': 0.5,
                                           'judged_error_db': 0.13,
                                           'judged_alarm_db': [1.5, 1.5],
                                           'judged_abort_db': [3, 3],
                                           'tolerance_widened': False,
                                           'alarm': False,
                                           'drive_vpk': 0.31,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't3',
                                           'kind': 'tone',
                                           'name': 'Rotor 2nd',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 825.25,
                                           'direction': 'up',
                                           'follows': {'of': 't2', 'ratio': 2},
                                           'sweeps': None,
                                           'rate_oct_per_min': 1,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 0.5,
                                           'measured': 0.48,
                                           'error_db': -0.35,
                                           'judge_s': 8,
                                           'judged_error_db': -0.25,
                                           'judged_alarm_db': [1.75, 1.75],
                                           'judged_abort_db': [3.5, 3.5],
                                           'tolerance_widened': True,
                                           'alarm': False,
                                           'drive_vpk': 0.0625,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 1, 'capped': 0}},
                                          {'id': 'b1',
                                           'kind': 'narrowband',
                                           'name': 'Gear mesh',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 250,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': 20,
                                           'unit': 'g²/Hz',
                                           'target': 0.2425,
                                           'measured': 0.2375,
                                           'error_db': -0.09,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': False,
                                           'drive_vpk': None,
                                           'drive_vrms': None,
                                           'gain_db': 0.25,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 184,
                                           'lines': None,
                                           'law': None},
                                          {'id': 'b2',
                                           'kind': 'narrowband',
                                           'name': 'Rotor band',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 1472.5,
                                           'direction': 'up',
                                           'follows': None,
                                           'sweeps': {'done': 0, 'of': None},
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': 2,
                                           'width_hz': 73.625,
                                           'unit': 'g²/Hz',
                                           'target': 0.1046,
                                           'measured': 0.0991,
                                           'error_db': -0.23,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': True,
                                           'drive_vpk': None,
                                           'drive_vrms': None,
                                           'gain_db': 0.4,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 184,
                                           'lines': None,
                                           'law': None}],
                                'total': {'rms_g': 7.21,
                                          'reference_rms_g': 7.28,
                                          'drive_vpk': 2.91,
                                          'drive_vrms': 0.66},
                                'identification': {'level_db': -20,
                                                   'band_coherence': 0.98,
                                                   'gate_coherence': 0.5,
                                                   'lag_frames': 0,
                                                   'trusted_frac': 0.97,
                                                   'passed': True,
                                                   'limits': [
                                                       {'channel': 3, 'description': 'Fixture',
                                                        'mark': 'plain',
                                                        'words': 'Limit will not be active: 4.2 '
                                                                 'dB under it at the nearest, '
                                                                 '440 Hz'}]},
                                'law': {'floor': {'id': 'hinv',
                                                  'name': 'H-inverse',
                                                  'version': '0.1.3',
                                                  'sha256': None,
                                                  'misses': 0,
                                                  'capped': 0,
                                                  'live': {}},
                                        'tones': {'id': 'servo_blend',
                                                  'name': 'Servo blend',
                                                  'version': '0.1.0',
                                                  'sha256': None,
                                                  'misses': 1,
                                                  'capped': 0,
                                                  'live': {'blend_w': 0.5}}},
                                'feasibility': {'verdict': 'pass',
                                                'message': "The test is within the shaker's "
                                                           'ratings.',
                                                'checks': None},
                                'end': None,
                                'record': {'folder': '/home/operator/Hertzforge_Data/'
                                                     '20261101-142233_mixed_mixed-0002',
                                           'streams': 'on', 'problem': None}}},
 'response_error_mixed_config_invalid': {'type': 'response',
                                         'id': 92,
                                         'error': {'code': 'bad_request',
                                                   'reason': 'config_invalid',
                                                   'message': 'The configuration has 1 error.',
                                                   'detail': {'errors': [{'reason': 'parts_too_close',
                                                                          'field': 'parts[2]',
                                                                          'message': 'tones t2 and '
                                                                                     't3 come '
                                                                                     'within 0.300 '
                                                                                     'Hz; they '
                                                                                     'must stay '
                                                                                     '1.000 Hz '
                                                                                     'apart'}],
                                                              'warnings': []}}},
 'response_error_mixed_part_refused': {'type': 'response',
                                       'id': 96,
                                       'error': {'code': 'refused',
                                                 'reason': 'part_refused',
                                                 'message': 'The floor plays for the whole run; it '
                                                            'cannot be switched off.',
                                                 'detail': {'id': 'floor', 'why': 'floor'}}}}

MIXED_BUILT_BINARY = {'event_mixed_live': ({'type': 'event',
                       'topic': 'mixed.live',
                       'seq': 191,
                       'data': {'run_id': 'mixed-0002',
                                'source': 'SIM',
                                'class': 'sim',
                                'state': 'running',
                                'phase': 'full_level',
                                'mode': 'auto',
                                't_s': 131.5,
                                'elapsed_s': 131.5,
                                'parts_s': 96.25,
                                'level_db': 0,
                                'commanded_db': 0,
                                'at_level_s': 36.25,
                                'remaining_at_level_s': 263.75,
                                'level_s': 36.25,
                                'loop': 63,
                                'tick': 13136,
                                'held': False,
                                'alarm': True,
                                'limiting': False,
                                'parts': [{'id': 'floor',
                                           'kind': 'floor',
                                           'name': 'Floor',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': None,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 6.062,
                                           'measured': 6.02,
                                           'error_db': -0.06,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': False,
                                           'drive_vpk': None,
                                           'drive_vrms': 0.58,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 120,
                                           'lines': {'in_band': 3961,
                                                     'clean': 3909,
                                                     'alarm': 2,
                                                     'abort': 0,
                                                     'rms_judged': 3909},
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't1',
                                           'kind': 'tone',
                                           'name': 'Blade pass',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 120,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 2,
                                           'measured': 2.03,
                                           'error_db': 0.13,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': False,
                                           'alarm': False,
                                           'drive_vpk': 0.25,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't2',
                                           'kind': 'tone',
                                           'name': 'Rotor',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 412.63,
                                           'direction': 'up',
                                           'follows': None,
                                           'sweeps': {'done': 1, 'of': 4},
                                           'rate_oct_per_min': 1,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 1.19,
                                           'measured': 1.21,
                                           'error_db': 0.15,
                                           'judge_s': 0.5,
                                           'judged_error_db': 0.13,
                                           'judged_alarm_db': [1.5, 1.5],
                                           'judged_abort_db': [3, 3],
                                           'tolerance_widened': False,
                                           'alarm': False,
                                           'drive_vpk': 0.31,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't3',
                                           'kind': 'tone',
                                           'name': 'Rotor 2nd',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 825.25,
                                           'direction': 'up',
                                           'follows': {'of': 't2', 'ratio': 2},
                                           'sweeps': None,
                                           'rate_oct_per_min': 1,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 0.5,
                                           'measured': 0.48,
                                           'error_db': -0.35,
                                           'judge_s': 8,
                                           'judged_error_db': -0.25,
                                           'judged_alarm_db': [1.75, 1.75],
                                           'judged_abort_db': [3.5, 3.5],
                                           'tolerance_widened': True,
                                           'alarm': False,
                                           'drive_vpk': 0.0625,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 1, 'capped': 0}},
                                          {'id': 'b1',
                                           'kind': 'narrowband',
                                           'name': 'Gear mesh',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 250,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': 20,
                                           'unit': 'g²/Hz',
                                           'target': 0.2425,
                                           'measured': 0.2375,
                                           'error_db': -0.09,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': False,
                                           'drive_vpk': None,
                                           'drive_vrms': None,
                                           'gain_db': 0.25,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 184,
                                           'lines': None,
                                           'law': None},
                                          {'id': 'b2',
                                           'kind': 'narrowband',
                                           'name': 'Rotor band',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 1472.5,
                                           'direction': 'up',
                                           'follows': None,
                                           'sweeps': {'done': 0, 'of': None},
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': 2,
                                           'width_hz': 73.625,
                                           'unit': 'g²/Hz',
                                           'target': 0.1046,
                                           'measured': 0.0991,
                                           'error_db': -0.23,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': True,
                                           'drive_vpk': None,
                                           'drive_vrms': None,
                                           'gain_db': 0.4,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 184,
                                           'lines': None,
                                           'law': None}],
                                'total': {'rms_g': 7.21,
                                          'reference_rms_g': 7.28,
                                          'drive_vpk': 2.91,
                                          'drive_vrms': 0.66},
                                'channels': [{'index': 1,
                                              'description': 'Control',
                                              'role': 'control',
                                              'rms': 7.18,
                                              'unit': 'g',
                                              'overload': False},
                                             {'index': 3,
                                              'description': 'Fixture',
                                              'role': 'monitor',
                                              'rms': 9.5,
                                              'unit': 'g',
                                              'overload': False}],
                                'alarms': [{'kind': 'envelope',
                                            'part': 'floor',
                                            'lines': 2,
                                            'worst_db': 0},
                                           {'kind': 'band',
                                            'part': 'b2',
                                            'side': 'low',
                                            'error_db': -0.23}],
                                'law': {'floor': {'values': {'damping': 4},
                                                  'misses': 0,
                                                  'capped': 0},
                                        'tones': [{'part': 't1',
                                                   'values': {},
                                                   'misses': 0,
                                                   'capped': 0},
                                                  {'part': 't2',
                                                   'values': {'servo_step_db': 0.03125},
                                                   'misses': 0,
                                                   'capped': 0},
                                                  {'part': 't3',
                                                   'values': {},
                                                   'misses': 1,
                                                   'capped': 0}]},
                                'views': [{'view': 'spectrum',
                                           'title': 'Control',
                                           'x': {'label': 'Frequency',
                                                 'unit': 'Hz',
                                                 'scale': 'log'},
                                           'y': {'label': 'PSD', 'unit': 'g²/Hz', 'scale': 'log'},
                                           'series': [{'name': 'Control',
                                                       'role': 'measured',
                                                       'x': {'$array': 'a0'},
                                                       'y': {'$array': 'a1'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a2'}},
                                                      {'name': 'Reference',
                                                       'role': 'reference',
                                                       'x': {'$array': 'a3'},
                                                       'y': {'$array': 'a4'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a5'}},
                                                      {'name': 'Alarm high',
                                                       'role': 'tolerance',
                                                       'x': {'$array': 'a6'},
                                                       'y': {'$array': 'a7'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a8'}},
                                                      {'name': 'Alarm low',
                                                       'role': 'tolerance',
                                                       'x': {'$array': 'a9'},
                                                       'y': {'$array': 'a10'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a11'}},
                                                      {'name': 'Abort high',
                                                       'role': 'abort',
                                                       'x': {'$array': 'a12'},
                                                       'y': {'$array': 'a13'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a14'}},
                                                      {'name': 'Abort low',
                                                       'role': 'abort',
                                                       'x': {'$array': 'a15'},
                                                       'y': {'$array': 'a16'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a17'}}],
                                           'link': 'frequency',
                                           'regions': [{'x0': 103.125,
                                                        'x1': 115.625,
                                                        'kind': 'cut',
                                                        'label': 'Left out'}]},
                                          {'view': 'spectrum',
                                           'title': 'Residual',
                                           'x': {'label': 'Frequency',
                                                 'unit': 'Hz',
                                                 'scale': 'log'},
                                           'y': {'label': 'PSD', 'unit': 'g²/Hz', 'scale': 'log'},
                                           'series': [{'name': 'Residual',
                                                       'role': 'measured',
                                                       'x': {'$array': 'a18'},
                                                       'y': {'$array': 'a19'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a20'}},
                                                      {'name': 'Reference',
                                                       'role': 'reference',
                                                       'x': {'$array': 'a21'},
                                                       'y': {'$array': 'a22'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a23'}},
                                                      {'name': 'Alarm high',
                                                       'role': 'tolerance',
                                                       'x': {'$array': 'a24'},
                                                       'y': {'$array': 'a25'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a26'}},
                                                      {'name': 'Alarm low',
                                                       'role': 'tolerance',
                                                       'x': {'$array': 'a27'},
                                                       'y': {'$array': 'a28'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a29'}},
                                                      {'name': 'Abort high',
                                                       'role': 'abort',
                                                       'x': {'$array': 'a30'},
                                                       'y': {'$array': 'a31'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a32'}},
                                                      {'name': 'Abort low',
                                                       'role': 'abort',
                                                       'x': {'$array': 'a33'},
                                                       'y': {'$array': 'a34'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a35'}}],
                                           'link': 'frequency',
                                           'regions': [{'x0': 103.125,
                                                        'x1': 115.625,
                                                        'kind': 'cut',
                                                        'label': 'Left out'}]},
                                          {'view': 'spectrum',
                                           'title': 'Drive',
                                           'x': {'label': 'Frequency',
                                                 'unit': 'Hz',
                                                 'scale': 'log'},
                                           'y': {'label': 'PSD', 'unit': 'V²/Hz', 'scale': 'log'},
                                           'series': [{'name': 'Drive',
                                                       'role': 'drive',
                                                       'x': {'$array': 'a36'},
                                                       'y': {'$array': 'a37'},
                                                       'shape': 'steps',
                                                       'edges': {'$array': 'a38'}}],
                                           'link': 'frequency'},
                                          {'view': 'reading',
                                           'title': 'Run',
                                           'rows': [{'label': 'Level',
                                                     'value': 0.0,
                                                     'unit': 'dB',
                                                     'status': 'info'},
                                                    {'label': 'Elapsed',
                                                     'value': 131.5,
                                                     'unit': 's',
                                                     'status': 'info'},
                                                    {'label': 'Remaining',
                                                     'value': 263.8,
                                                     'unit': 's',
                                                     'status': 'info'},
                                                    {'label': 'Total rms',
                                                     'value': 7.21,
                                                     'unit': 'g',
                                                     'status': 'info'},
                                                    {'label': 'Reference rms',
                                                     'value': 7.28,
                                                     'unit': 'g',
                                                     'status': 'info'},
                                                    {'label': 'Drive peak',
                                                     'value': 2.91,
                                                     'unit': 'V',
                                                     'status': 'info'},
                                                    {'label': 'Floor: Measured',
                                                     'value': 6.02,
                                                     'unit': 'g',
                                                     'status': 'pass'},
                                                    {'label': 'Floor: Target',
                                                     'value': 6.062,
                                                     'unit': 'g',
                                                     'status': 'info'},
                                                    {'label': 'Floor: Error',
                                                     'value': -0.06,
                                                     'unit': 'dB',
                                                     'status': 'pass'},
                                                    {'label': 'Blade pass: Frequency',
                                                     'value': 120.0,
                                                     'unit': 'Hz',
                                                     'status': 'info'},
                                                    {'label': 'Blade pass: Measured',
                                                     'value': 2.03,
                                                     'unit': 'g',
                                                     'status': 'pass'},
                                                    {'label': 'Blade pass: Target',
                                                     'value': 2.0,
                                                     'unit': 'g',
                                                     'status': 'info'},
                                                    {'label': 'Blade pass: Error',
                                                     'value': 0.13,
                                                     'unit': 'dB',
                                                     'status': 'pass'},
                                                    {'label': 'Rotor: Frequency',
                                                     'value': 412.63,
                                                     'unit': 'Hz',
                                                     'status': 'info'},
                                                    {'label': 'Rotor: Measured',
                                                     'value': 1.21,
                                                     'unit': 'g',
                                                     'status': 'pass'},
                                                    {'label': 'Rotor: Target',
                                                     'value': 1.19,
                                                     'unit': 'g',
                                                     'status': 'info'},
                                                    {'label': 'Rotor: Error',
                                                     'value': 0.15,
                                                     'unit': 'dB',
                                                     'status': 'pass'},
                                                    {'label': 'Rotor 2nd: Frequency',
                                                     'value': 825.25,
                                                     'unit': 'Hz',
                                                     'status': 'info'},
                                                    {'label': 'Rotor 2nd: Measured',
                                                     'value': 0.48,
                                                     'unit': 'g',
                                                     'status': 'pass'},
                                                    {'label': 'Rotor 2nd: Target',
                                                     'value': 0.5,
                                                     'unit': 'g',
                                                     'status': 'info'},
                                                    {'label': 'Rotor 2nd: Error',
                                                     'value': -0.35,
                                                     'unit': 'dB',
                                                     'status': 'pass'},
                                                    {'label': 'Gear mesh: Frequency',
                                                     'value': 250.0,
                                                     'unit': 'Hz',
                                                     'status': 'info'},
                                                    {'label': 'Gear mesh: Measured',
                                                     'value': 0.2375,
                                                     'unit': 'g²/Hz',
                                                     'status': 'pass'},
                                                    {'label': 'Gear mesh: Target',
                                                     'value': 0.2425,
                                                     'unit': 'g²/Hz',
                                                     'status': 'info'},
                                                    {'label': 'Gear mesh: Error',
                                                     'value': -0.09,
                                                     'unit': 'dB',
                                                     'status': 'pass'},
                                                    {'label': 'Rotor band: Frequency',
                                                     'value': 1472.5,
                                                     'unit': 'Hz',
                                                     'status': 'info'},
                                                    {'label': 'Rotor band: Measured',
                                                     'value': 0.0991,
                                                     'unit': 'g²/Hz',
                                                     'status': 'warn'},
                                                    {'label': 'Rotor band: Target',
                                                     'value': 0.1046,
                                                     'unit': 'g²/Hz',
                                                     'status': 'info'},
                                                    {'label': 'Rotor band: Error',
                                                     'value': -0.23,
                                                     'unit': 'dB',
                                                     'status': 'warn'}]}]}},
                      {'a0': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a1': ('f64', [4], [0.0390625, 0.5, 0.046875, 0.0390625]),
                       'a2': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a3': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a4': ('f64', [4], [0.0390625, 0.0390625, 0.0390625, 0.0390625]),
                       'a5': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a6': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a7': ('f64', [4], [0.078125, 0.078125, 0.078125, 0.078125]),
                       'a8': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a9': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a10': ('f64', [4], [0.01953125, 0.01953125, 0.01953125, 0.01953125]),
                       'a11': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a12': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a13': ('f64', [4], [0.15625, 0.15625, 0.15625, 0.15625]),
                       'a14': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a15': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a16': ('f64', [4], [0.009765625, 0.009765625, 0.009765625, 0.009765625]),
                       'a17': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a18': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a19': ('f64', [4], [0.0390625, 0.0625, 0.046875, 0.0390625]),
                       'a20': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a21': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a22': ('f64', [4], [0.0390625, 0.0390625, 0.0390625, 0.0390625]),
                       'a23': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a24': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a25': ('f64', [4], [0.078125, 0.078125, 0.078125, 0.078125]),
                       'a26': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a27': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a28': ('f64', [4], [0.01953125, 0.01953125, 0.01953125, 0.01953125]),
                       'a29': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a30': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a31': ('f64', [4], [0.15625, 0.15625, 0.15625, 0.15625]),
                       'a32': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a33': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a34': ('f64', [4], [0.009765625, 0.009765625, 0.009765625, 0.009765625]),
                       'a35': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a36': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a37': ('f64',
                               [4],
                               [0.000244140625, 0.00048828125, 0.000244140625, 0.000244140625]),
                       'a38': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875])}),
 'event_mixed_data': ({'type': 'event',
                       'topic': 'mixed.data',
                       'seq': 192,
                       'data': {'run_id': 'mixed-0002',
                                'source': 'SIM',
                                'class': 'sim',
                                'state': 'running',
                                'phase': 'full_level',
                                'mode': 'auto',
                                't_s': 131.5,
                                'elapsed_s': 131.5,
                                'parts_s': 96.25,
                                'level_db': 0,
                                'commanded_db': 0,
                                'at_level_s': 36.25,
                                'remaining_at_level_s': 263.75,
                                'level_s': 36.25,
                                'loop': 63,
                                'tick': 13136,
                                'held': False,
                                'alarm': True,
                                'limiting': False,
                                'parts': [{'id': 'floor',
                                           'kind': 'floor',
                                           'name': 'Floor',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': None,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 6.062,
                                           'measured': 6.02,
                                           'error_db': -0.06,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': False,
                                           'drive_vpk': None,
                                           'drive_vrms': 0.58,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 120,
                                           'lines': {'in_band': 3961,
                                                     'clean': 3909,
                                                     'alarm': 2,
                                                     'abort': 0,
                                                     'rms_judged': 3909},
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't1',
                                           'kind': 'tone',
                                           'name': 'Blade pass',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 120,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 2,
                                           'measured': 2.03,
                                           'error_db': 0.13,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': False,
                                           'alarm': False,
                                           'drive_vpk': 0.25,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't2',
                                           'kind': 'tone',
                                           'name': 'Rotor',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 412.63,
                                           'direction': 'up',
                                           'follows': None,
                                           'sweeps': {'done': 1, 'of': 4},
                                           'rate_oct_per_min': 1,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 1.19,
                                           'measured': 1.21,
                                           'error_db': 0.15,
                                           'judge_s': 0.5,
                                           'judged_error_db': 0.13,
                                           'judged_alarm_db': [1.5, 1.5],
                                           'judged_abort_db': [3, 3],
                                           'tolerance_widened': False,
                                           'alarm': False,
                                           'drive_vpk': 0.31,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 0, 'capped': 0}},
                                          {'id': 't3',
                                           'kind': 'tone',
                                           'name': 'Rotor 2nd',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 825.25,
                                           'direction': 'up',
                                           'follows': {'of': 't2', 'ratio': 2},
                                           'sweeps': None,
                                           'rate_oct_per_min': 1,
                                           'rate_hz_per_s': None,
                                           'width_hz': None,
                                           'unit': 'g',
                                           'target': 0.5,
                                           'measured': 0.48,
                                           'error_db': -0.35,
                                           'judge_s': 8,
                                           'judged_error_db': -0.25,
                                           'judged_alarm_db': [1.75, 1.75],
                                           'judged_abort_db': [3.5, 3.5],
                                           'tolerance_widened': True,
                                           'alarm': False,
                                           'drive_vpk': 0.0625,
                                           'drive_vrms': None,
                                           'gain_db': None,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': None,
                                           'lines': None,
                                           'law': {'misses': 1, 'capped': 0}},
                                          {'id': 'b1',
                                           'kind': 'narrowband',
                                           'name': 'Gear mesh',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 250,
                                           'direction': None,
                                           'follows': None,
                                           'sweeps': None,
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': None,
                                           'width_hz': 20,
                                           'unit': 'g²/Hz',
                                           'target': 0.2425,
                                           'measured': 0.2375,
                                           'error_db': -0.09,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': False,
                                           'drive_vpk': None,
                                           'drive_vrms': None,
                                           'gain_db': 0.25,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 184,
                                           'lines': None,
                                           'law': None},
                                          {'id': 'b2',
                                           'kind': 'narrowband',
                                           'name': 'Rotor band',
                                           'enabled': True,
                                           'on': True,
                                           'scale': 1,
                                           'freq_hz': 1472.5,
                                           'direction': 'up',
                                           'follows': None,
                                           'sweeps': {'done': 0, 'of': None},
                                           'rate_oct_per_min': None,
                                           'rate_hz_per_s': 2,
                                           'width_hz': 73.625,
                                           'unit': 'g²/Hz',
                                           'target': 0.1046,
                                           'measured': 0.0991,
                                           'error_db': -0.23,
                                           'judge_s': None,
                                           'judged_error_db': None,
                                           'judged_alarm_db': None,
                                           'judged_abort_db': None,
                                           'tolerance_widened': None,
                                           'alarm': True,
                                           'drive_vpk': None,
                                           'drive_vrms': None,
                                           'gain_db': 0.4,
                                           'settled': True,
                                           'limiting': False,
                                           'dof': 184,
                                           'lines': None,
                                           'law': None}],
                                'total': {'rms_g': 7.21,
                                          'reference_rms_g': 7.28,
                                          'drive_vpk': 2.91,
                                          'drive_vrms': 0.66},
                                'channels': [{'index': 1,
                                              'description': 'Control',
                                              'role': 'control',
                                              'rms': 7.18,
                                              'unit': 'g',
                                              'overload': False},
                                             {'index': 3,
                                              'description': 'Fixture',
                                              'role': 'monitor',
                                              'rms': 9.5,
                                              'unit': 'g',
                                              'overload': False}],
                                'alarms': [{'kind': 'envelope',
                                            'part': 'floor',
                                            'lines': 2,
                                            'worst_db': 0},
                                           {'kind': 'band',
                                            'part': 'b2',
                                            'side': 'low',
                                            'error_db': -0.23}],
                                'law': {'floor': {'values': {'damping': 4},
                                                  'misses': 0,
                                                  'capped': 0},
                                        'tones': [{'part': 't1',
                                                   'values': {},
                                                   'misses': 0,
                                                   'capped': 0},
                                                  {'part': 't2',
                                                   'values': {'servo_step_db': 0.03125},
                                                   'misses': 0,
                                                   'capped': 0},
                                                  {'part': 't3',
                                                   'values': {},
                                                   'misses': 1,
                                                   'capped': 0}]},
                                'plots': [{'id': 'ctl',
                                           'quantity': 'control',
                                           'channels': None,
                                           'parts': None,
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Control',
                                                      'x': {'label': 'Frequency',
                                                            'unit': 'Hz',
                                                            'scale': 'log'},
                                                      'y': {'label': 'PSD',
                                                            'unit': 'g²/Hz',
                                                            'scale': 'log'},
                                                      'series': [{'name': 'Control',
                                                                  'role': 'measured',
                                                                  'x': {'$array': 'a0'},
                                                                  'y': {'$array': 'a1'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a2'}},
                                                                 {'name': 'Reference',
                                                                  'role': 'reference',
                                                                  'x': {'$array': 'a3'},
                                                                  'y': {'$array': 'a4'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a5'}},
                                                                 {'name': 'Alarm high',
                                                                  'role': 'tolerance',
                                                                  'x': {'$array': 'a6'},
                                                                  'y': {'$array': 'a7'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a8'}},
                                                                 {'name': 'Alarm low',
                                                                  'role': 'tolerance',
                                                                  'x': {'$array': 'a9'},
                                                                  'y': {'$array': 'a10'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a11'}},
                                                                 {'name': 'Abort high',
                                                                  'role': 'abort',
                                                                  'x': {'$array': 'a12'},
                                                                  'y': {'$array': 'a13'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a14'}},
                                                                 {'name': 'Abort low',
                                                                  'role': 'abort',
                                                                  'x': {'$array': 'a15'},
                                                                  'y': {'$array': 'a16'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a17'}}],
                                                      'link': 'frequency',
                                                      'regions': [{'x0': 103.125,
                                                                   'x1': 115.625,
                                                                   'kind': 'cut',
                                                                   'label': 'Left out'}]}]},
                                          {'id': 'res',
                                           'quantity': 'residual',
                                           'channels': None,
                                           'parts': None,
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Residual',
                                                      'x': {'label': 'Frequency',
                                                            'unit': 'Hz',
                                                            'scale': 'log'},
                                                      'y': {'label': 'PSD',
                                                            'unit': 'g²/Hz',
                                                            'scale': 'log'},
                                                      'series': [{'name': 'Residual',
                                                                  'role': 'measured',
                                                                  'x': {'$array': 'a18'},
                                                                  'y': {'$array': 'a19'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a20'}},
                                                                 {'name': 'Reference',
                                                                  'role': 'reference',
                                                                  'x': {'$array': 'a21'},
                                                                  'y': {'$array': 'a22'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a23'}},
                                                                 {'name': 'Alarm high',
                                                                  'role': 'tolerance',
                                                                  'x': {'$array': 'a24'},
                                                                  'y': {'$array': 'a25'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a26'}},
                                                                 {'name': 'Alarm low',
                                                                  'role': 'tolerance',
                                                                  'x': {'$array': 'a27'},
                                                                  'y': {'$array': 'a28'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a29'}},
                                                                 {'name': 'Abort high',
                                                                  'role': 'abort',
                                                                  'x': {'$array': 'a30'},
                                                                  'y': {'$array': 'a31'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a32'}},
                                                                 {'name': 'Abort low',
                                                                  'role': 'abort',
                                                                  'x': {'$array': 'a33'},
                                                                  'y': {'$array': 'a34'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a35'}}],
                                                      'link': 'frequency',
                                                      'regions': [{'x0': 103.125,
                                                                   'x1': 115.625,
                                                                   'kind': 'cut',
                                                                   'label': 'Left out'}]}]},
                                          {'id': 'rsp',
                                           'quantity': 'response',
                                           'channels': [1],
                                           'parts': None,
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Channel 1: Control',
                                                      'x': {'label': 'Frequency',
                                                            'unit': 'Hz',
                                                            'scale': 'log'},
                                                      'y': {'label': 'PSD',
                                                            'unit': 'g²/Hz',
                                                            'scale': 'log'},
                                                      'series': [{'name': 'Response',
                                                                  'role': 'measured',
                                                                  'x': {'$array': 'a36'},
                                                                  'y': {'$array': 'a37'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a38'}}],
                                                      'link': 'frequency'}]},
                                          {'id': 'gain',
                                           'quantity': 'identification',
                                           'channels': None,
                                           'parts': None,
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Identification Gain',
                                                      'x': {'label': 'Frequency',
                                                            'unit': 'Hz',
                                                            'scale': 'log'},
                                                      'y': {'label': 'Gain',
                                                            'unit': None,
                                                            'scale': 'log'},
                                                      'series': [{'name': 'Gain',
                                                                  'role': 'measured',
                                                                  'x': {'$array': 'a39'},
                                                                  'y': {'$array': 'a40'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a41'}},
                                                                 {'name': 'Trusted',
                                                                  'role': 'reference',
                                                                  'x': {'$array': 'a42'},
                                                                  'y': {'$array': 'a43'},
                                                                  'shape': 'steps',
                                                                  'edges': {'$array': 'a44'}}],
                                                      'link': 'frequency'}]},
                                          {'id': 'amp',
                                           'quantity': 'amplitude',
                                           'channels': None,
                                           'parts': ['t2'],
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Rotor',
                                                      'x': {'label': 'Time',
                                                            'unit': 's',
                                                            'scale': 'linear'},
                                                      'y': {'label': 'Amplitude',
                                                            'unit': 'g',
                                                            'scale': 'log'},
                                                      'series': [{'name': 'Measured',
                                                                  'role': 'measured',
                                                                  'x': {'$array': 'a45'},
                                                                  'y': {'$array': 'a46'}},
                                                                 {'name': 'Target',
                                                                  'role': 'reference',
                                                                  'x': {'$array': 'a47'},
                                                                  'y': {'$array': 'a48'}},
                                                                 {'name': 'Alarm high',
                                                                  'role': 'tolerance',
                                                                  'x': {'$array': 'a49'},
                                                                  'y': {'$array': 'a50'}},
                                                                 {'name': 'Alarm low',
                                                                  'role': 'tolerance',
                                                                  'x': {'$array': 'a51'},
                                                                  'y': {'$array': 'a52'}},
                                                                 {'name': 'Abort high',
                                                                  'role': 'abort',
                                                                  'x': {'$array': 'a53'},
                                                                  'y': {'$array': 'a54'}},
                                                                 {'name': 'Abort low',
                                                                  'role': 'abort',
                                                                  'x': {'$array': 'a55'},
                                                                  'y': {'$array': 'a56'}}],
                                                      'link': 'time'}]},
                                          {'id': 'frq',
                                           'quantity': 'frequency',
                                           'channels': None,
                                           'parts': ['b1', 'b2'],
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Rotor band',
                                                      'x': {'label': 'Time',
                                                            'unit': 's',
                                                            'scale': 'linear'},
                                                      'y': {'label': 'Frequency',
                                                            'unit': 'Hz',
                                                            'scale': 'linear'},
                                                      'series': [{'name': 'Frequency',
                                                                  'role': 'reference',
                                                                  'x': {'$array': 'a57'},
                                                                  'y': {'$array': 'a58'}}],
                                                      'link': 'time'}]},
                                          {'id': 'lvl',
                                           'quantity': 'level',
                                           'channels': None,
                                           'parts': ['b1', 'b2'],
                                           'views': [{'view': 'spectrum',
                                                      'title': 'Rotor band',
                                                      'x': {'label': 'Time',
                                                            'unit': 's',
                                                            'scale': 'linear'},
                                                      'y': {'label': 'Level',
                                                            'unit': 'g²/Hz',
                                                            'scale': 'log'},
                                                      'series': [{'name': 'Measured',
                                                                  'role': 'measured',
                                                                  'x': {'$array': 'a59'},
                                                                  'y': {'$array': 'a60'}},
                                                                 {'name': 'Reference',
                                                                  'role': 'reference',
                                                                  'x': {'$array': 'a61'},
                                                                  'y': {'$array': 'a62'}}],
                                                      'link': 'time'}]},
                                          {'id': 'law',
                                           'quantity': 'law',
                                           'channels': None,
                                           'parts': None,
                                           'views': [{'view': 'reading',
                                                      'title': 'Floor law',
                                                      'rows': [{'label': 'damping',
                                                                'value': 4.0,
                                                                'unit': None,
                                                                'status': 'info'},
                                                               {'label': 'Unusable calls in a row',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'pass'},
                                                               {'label': 'Caps bound',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'info'}]},
                                                     {'view': 'reading',
                                                      'title': 'Tone law: Blade pass',
                                                      'rows': [{'label': 'Unusable calls in a row',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'pass'},
                                                               {'label': 'Caps bound',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'info'}]},
                                                     {'view': 'reading',
                                                      'title': 'Tone law: Rotor',
                                                      'rows': [{'label': 'servo_step_db',
                                                                'value': 0.03125,
                                                                'unit': None,
                                                                'status': 'info'},
                                                               {'label': 'Unusable calls in a row',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'pass'},
                                                               {'label': 'Caps bound',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'info'}]},
                                                     {'view': 'reading',
                                                      'title': 'Tone law: Rotor 2nd',
                                                      'rows': [{'label': 'Unusable calls in a row',
                                                                'value': 1.0,
                                                                'unit': None,
                                                                'status': 'warn'},
                                                               {'label': 'Caps bound',
                                                                'value': 0.0,
                                                                'unit': None,
                                                                'status': 'info'}]}]},
                                          {'id': 'run',
                                           'quantity': 'readings',
                                           'channels': None,
                                           'parts': None,
                                           'views': [{'view': 'reading',
                                                      'title': 'Run',
                                                      'rows': [{'label': 'Level',
                                                                'value': 0.0,
                                                                'unit': 'dB',
                                                                'status': 'info'},
                                                               {'label': 'Elapsed',
                                                                'value': 131.5,
                                                                'unit': 's',
                                                                'status': 'info'},
                                                               {'label': 'Remaining',
                                                                'value': 263.8,
                                                                'unit': 's',
                                                                'status': 'info'},
                                                               {'label': 'Total rms',
                                                                'value': 7.21,
                                                                'unit': 'g',
                                                                'status': 'info'},
                                                               {'label': 'Reference rms',
                                                                'value': 7.28,
                                                                'unit': 'g',
                                                                'status': 'info'},
                                                               {'label': 'Drive peak',
                                                                'value': 2.91,
                                                                'unit': 'V',
                                                                'status': 'info'},
                                                               {'label': 'Floor: Measured',
                                                                'value': 6.02,
                                                                'unit': 'g',
                                                                'status': 'pass'},
                                                               {'label': 'Floor: Target',
                                                                'value': 6.062,
                                                                'unit': 'g',
                                                                'status': 'info'},
                                                               {'label': 'Floor: Error',
                                                                'value': -0.06,
                                                                'unit': 'dB',
                                                                'status': 'pass'},
                                                               {'label': 'Blade pass: Frequency',
                                                                'value': 120.0,
                                                                'unit': 'Hz',
                                                                'status': 'info'},
                                                               {'label': 'Blade pass: Measured',
                                                                'value': 2.03,
                                                                'unit': 'g',
                                                                'status': 'pass'},
                                                               {'label': 'Blade pass: Target',
                                                                'value': 2.0,
                                                                'unit': 'g',
                                                                'status': 'info'},
                                                               {'label': 'Blade pass: Error',
                                                                'value': 0.13,
                                                                'unit': 'dB',
                                                                'status': 'pass'},
                                                               {'label': 'Rotor: Frequency',
                                                                'value': 412.63,
                                                                'unit': 'Hz',
                                                                'status': 'info'},
                                                               {'label': 'Rotor: Measured',
                                                                'value': 1.21,
                                                                'unit': 'g',
                                                                'status': 'pass'},
                                                               {'label': 'Rotor: Target',
                                                                'value': 1.19,
                                                                'unit': 'g',
                                                                'status': 'info'},
                                                               {'label': 'Rotor: Error',
                                                                'value': 0.15,
                                                                'unit': 'dB',
                                                                'status': 'pass'},
                                                               {'label': 'Rotor 2nd: Frequency',
                                                                'value': 825.25,
                                                                'unit': 'Hz',
                                                                'status': 'info'},
                                                               {'label': 'Rotor 2nd: Measured',
                                                                'value': 0.48,
                                                                'unit': 'g',
                                                                'status': 'pass'},
                                                               {'label': 'Rotor 2nd: Target',
                                                                'value': 0.5,
                                                                'unit': 'g',
                                                                'status': 'info'},
                                                               {'label': 'Rotor 2nd: Error',
                                                                'value': -0.35,
                                                                'unit': 'dB',
                                                                'status': 'pass'},
                                                               {'label': 'Gear mesh: Frequency',
                                                                'value': 250.0,
                                                                'unit': 'Hz',
                                                                'status': 'info'},
                                                               {'label': 'Gear mesh: Measured',
                                                                'value': 0.2375,
                                                                'unit': 'g²/Hz',
                                                                'status': 'pass'},
                                                               {'label': 'Gear mesh: Target',
                                                                'value': 0.2425,
                                                                'unit': 'g²/Hz',
                                                                'status': 'info'},
                                                               {'label': 'Gear mesh: Error',
                                                                'value': -0.09,
                                                                'unit': 'dB',
                                                                'status': 'pass'},
                                                               {'label': 'Rotor band: Frequency',
                                                                'value': 1472.5,
                                                                'unit': 'Hz',
                                                                'status': 'info'},
                                                               {'label': 'Rotor band: Measured',
                                                                'value': 0.0991,
                                                                'unit': 'g²/Hz',
                                                                'status': 'warn'},
                                                               {'label': 'Rotor band: Target',
                                                                'value': 0.1046,
                                                                'unit': 'g²/Hz',
                                                                'status': 'info'},
                                                               {'label': 'Rotor band: Error',
                                                                'value': -0.23,
                                                                'unit': 'dB',
                                                                'status': 'warn'}]}]}]}},
                      {'a0': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a1': ('f64', [4], [0.0390625, 0.5, 0.046875, 0.0390625]),
                       'a2': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a3': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a4': ('f64', [4], [0.0390625, 0.0390625, 0.0390625, 0.0390625]),
                       'a5': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a6': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a7': ('f64', [4], [0.078125, 0.078125, 0.078125, 0.078125]),
                       'a8': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a9': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a10': ('f64', [4], [0.01953125, 0.01953125, 0.01953125, 0.01953125]),
                       'a11': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a12': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a13': ('f64', [4], [0.15625, 0.15625, 0.15625, 0.15625]),
                       'a14': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a15': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a16': ('f64', [4], [0.009765625, 0.009765625, 0.009765625, 0.009765625]),
                       'a17': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a18': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a19': ('f64', [4], [0.0390625, 0.0625, 0.046875, 0.0390625]),
                       'a20': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a21': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a22': ('f64', [4], [0.0390625, 0.0390625, 0.0390625, 0.0390625]),
                       'a23': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a24': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a25': ('f64', [4], [0.078125, 0.078125, 0.078125, 0.078125]),
                       'a26': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a27': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a28': ('f64', [4], [0.01953125, 0.01953125, 0.01953125, 0.01953125]),
                       'a29': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a30': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a31': ('f64', [4], [0.15625, 0.15625, 0.15625, 0.15625]),
                       'a32': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a33': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a34': ('f64', [4], [0.009765625, 0.009765625, 0.009765625, 0.009765625]),
                       'a35': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a36': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a37': ('f64', [4], [0.0390625, 0.5, 0.046875, 0.0390625]),
                       'a38': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a39': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a40': ('f64', [4], [2.0, 4.0, 2.0, 1.0]),
                       'a41': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a42': ('f64', [4], [100.0, 106.25, 112.5, 118.75]),
                       'a43': ('f64', [4], [2.0, 4.0, 2.0, 1.0]),
                       'a44': ('f64', [5], [96.875, 103.125, 109.375, 115.625, 121.875]),
                       'a45': ('f64', [3], [131.0, 131.25, 131.5]),
                       'a46': ('f64', [3], [1.25, 1.21875, 1.21875]),
                       'a47': ('f64', [3], [131.0, 131.25, 131.5]),
                       'a48': ('f64', [3], [1.1875, 1.1875, 1.1875]),
                       'a49': ('f64', [3], [131.0, 131.25, 131.5]),
                       'a50': ('f64',
                               [3],
                               [1.4113463163375854, 1.4113463163375854, 1.4113463163375854]),
                       'a51': ('f64', [3], [131.0, 131.25, 131.5]),
                       'a52': ('f64',
                               [3],
                               [0.9991567134857178, 0.9991567134857178, 0.9991567134857178]),
                       'a53': ('f64', [3], [131.0, 131.25, 131.5]),
                       'a54': ('f64',
                               [3],
                               [1.6773884296417236, 1.6773884296417236, 1.6773884296417236]),
                       'a55': ('f64', [3], [131.0, 131.25, 131.5]),
                       'a56': ('f64',
                               [3],
                               [0.8406856060028076, 0.8406856060028076, 0.8406856060028076]),
                       'a57': ('f64', [3], [127.5, 129.5, 131.5]),
                       'a58': ('f64', [3], [1464.5, 1468.5, 1472.5]),
                       'a59': ('f64', [3], [127.5, 129.5, 131.5]),
                       'a60': ('f64', [3], [0.125, 0.09375, 0.09375]),
                       'a61': ('f64', [3], [127.5, 129.5, 131.5]),
                       'a62': ('f64', [3], [0.125, 0.125, 0.125])})}


def _twr_scope_view(a: _Arr) -> dict:
    return _spectrum('Scope', _TIME, _TWR_ACC,
                     [a.series('Control', 'measured', TWR_SCOPE_T, TWR_SCOPE)], 'time')


def _twr_band(frac, sign):
    return [t + sign * frac * 0.5 for t in TWR_TARGET]


TWR_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Level', 'value': 0, 'unit': 'dB', 'status': 'info'},
    {'label': 'Plays', 'value': 10, 'unit': None, 'status': 'info'},
    {'label': 'Playback', 'value': '2 of 375', 'unit': None, 'status': 'info'},
    {'label': 'Last error', 'value': 1.75, 'unit': '%', 'status': 'pass'},
    {'label': 'Gate', 'value': 10, 'unit': '%', 'status': 'info'},
    {'label': 'Last drive peak', 'value': 0.25, 'unit': 'V', 'status': 'info'},
    {'label': 'Last response peak', 'value': 0.2539, 'unit': 'g', 'status': 'info'},
    {'label': 'Drive in force', 'value': 0.25, 'unit': 'V', 'status': 'info'},
    {'label': 'Station time', 'value': 4.25, 'unit': 's', 'status': 'info'},
]}

TWR_LAW_SPECS = [('corrected_bins', 'Corrected bins', 'bins'),
                 ('clamped_bins', 'Bins at the rise limit', 'bins'),
                 ('drive_change_db', 'Drive change', 'dB')]

TWR_PLAYS_TABLE = {
    'view': 'table', 'title': 'Plays',
    'columns': ['Play', 'Kind', 'Level (dB)', 'Iteration', 'Error (%)', 'Peak error (%)',
                'Spectral error (dB)', 'Gated', 'Drive peak (V)', 'Clipped samples',
                'Clamped bins', 'Lag (frames)'],
    'rows': [['1', 'iteration', '-12', '1', '25', '50', '1.25', 'no', '0.0625', '0', '3', ''],
             ['2', 'iteration', '-12', '2', '12.5', '25', '0.63', 'no', '0.0625', '0', '0', ''],
             ['3', 'iteration', '-12', '3', '6.25', '12.5', '0.38', 'yes', '0.0625', '0', '0',
              '']],
}

TWR_SUBSCRIBE_PLOTS = [
    {'id': 'tgt', 'quantity': 'target'},
    {'id': 'rep', 'quantity': 'response', 'points': 1024},
    {'id': 'err', 'quantity': 'error'},
    {'id': 'drv', 'quantity': 'drive'},
    {'id': 'env', 'quantity': 'envelope'},
    {'id': 'frf', 'quantity': 'frf'},
    {'id': 'coh', 'quantity': 'coherence'},
    {'id': 'trust', 'quantity': 'mask'},
    {'id': 'spec', 'quantity': 'spectra'},
    {'id': 'conv', 'quantity': 'convergence'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'scope', 'quantity': 'scope'},
    {'id': 'run', 'quantity': 'readings'},
    {'id': 'plays', 'quantity': 'plays'},
]
TWR_POINTS_QUANTITIES = {'target', 'response', 'error', 'drive', 'envelope', 'scope'}
TWR_QUANTITIES = ['target', 'response', 'control_error', 'error', 'drive', 'envelope', 'frf',
                  'coherence', 'mask', 'spectra', 'convergence', 'law', 'scope', 'readings', 'plays']


def _twr_subscribed() -> list:
    return [dict(p, points=p.get('points', 1024)) if p['quantity'] in TWR_POINTS_QUANTITIES
            else p for p in TWR_SUBSCRIBE_PLOTS]


def _twr_live_build() -> tuple[dict, dict]:
    a = _Arr()
    data = dict(TWR_HEAD)
    data['views'] = [_twr_scope_view(a)]
    return {'type': 'event', 'topic': 'twr.live', 'seq': 181, 'data': data}, a.arrays


def _twr_data_build() -> tuple[dict, dict]:
    a = _Arr()
    freq = _axis('Frequency', 'Hz', 'log')
    ends = [TWR_F[0], TWR_F[-1]]
    views = {
        'tgt': [_spectrum('Target', _TIME, _TWR_ACC,
                          [a.series('Target', 'reference', TWR_T, TWR_TARGET)], 'time')],
        'rep': [_spectrum('Response', _TIME, _TWR_ACC,
                          [a.series('Response', 'measured', TWR_T, TWR_RESPONSE),
                           a.series('Target', 'reference', TWR_T, TWR_TARGET)], 'time')],
        'err': [_spectrum('Error', _TIME, _axis('Error', 'g', 'linear'),
                          [a.series('Error', 'measured', TWR_T, TWR_ERROR)], 'time')],
        'drv': [_spectrum('Drive', _TIME, _axis('Drive', 'V', 'linear'),
                          [a.series('Drive', 'drive', TWR_T, TWR_DRIVE)], 'time')],
        'env': [_spectrum('Envelope', _TIME, _TWR_ACC,
                          [a.series('Response', 'measured', TWR_T, TWR_RESPONSE),
                           a.series('Alarm high', 'tolerance', TWR_T, _twr_band(0.25, 1)),
                           a.series('Alarm low', 'tolerance', TWR_T, _twr_band(0.25, -1)),
                           a.series('Abort high', 'abort', TWR_T, _twr_band(0.5, 1)),
                           a.series('Abort low', 'abort', TWR_T, _twr_band(0.5, -1))],
                          'time')],
        'frf': [_spectrum('Identification Gain', freq, _axis('Gain', 'g/V', 'log'),
                          [a.series('Gain', 'measured', TWR_F, [1.0, 0.5, 0.25])], 'frequency'),
                _spectrum('Identification Phase', freq, _axis('Phase', 'deg', 'linear'),
                          [a.series('Phase', 'measured', TWR_F, [-10.0, -20.0, -30.0])],
                          'frequency')],
        'coh': [_spectrum('Coherence', freq, _axis('Coherence', None, 'linear'),
                          [a.series('Coherence', 'measured', TWR_F, [0.99, 0.5, 0.98]),
                           a.series('Trust floor', 'tolerance', ends, [0.9, 0.9]),
                           a.series('Hold', 'abort', ends, [0.8, 0.8])], 'frequency')],
        'trust': [_spectrum('Trust', freq, _axis('Trusted', None, 'linear'),
                            [a.series('Trusted', 'measured', TWR_F, [1.0, 0.0, 1.0]),
                             a.series('Reference', 'reference', TWR_F, [0.5, 1.0, 0.75])],
                            'frequency')],
        'spec': [_spectrum('Spectra', freq, _axis('Magnitude', 'g', 'log'),
                           [a.series('Target', 'reference', TWR_F, [0.5, 1.0, 0.75]),
                            a.series('Response', 'measured', TWR_F, [0.5, 1.0, 0.8125]),
                            a.series('Drive', 'drive', TWR_F, [0.25, 0.5, 0.375])],
                           'frequency')],
        'conv': [{'view': 'spectrum', 'title': 'Convergence',
                  'x': _axis('Play', None, 'linear'), 'y': _axis('Error', '%', 'log'),
                  'series': [a.series('Error', 'measured', [0.0, 1.0, 2.0],
                                      [25.0, 12.5, 6.25]),
                             a.series('Gate', 'tolerance', [0.0, 2.0], [10.0, 10.0])]}],
        'law': [{'view': 'spectrum', 'title': 'Law', 'x': _axis('Play', None, 'linear'),
                 'y': _axis('Value', None, 'linear'),
                 'series': [a.series('Corrected bins', 'measured', [0.0, 1.0], [812.0, 812.0]),
                            a.series('Bins at the rise limit', 'measured', [0.0, 1.0],
                                     [3.0, 0.0]),
                            a.series('Drive change', 'measured', [0.0, 1.0], [0.5, 0.25])]},
                {'view': 'reading', 'title': 'Law Values', 'rows': [
                    {'label': 'Corrected bins', 'value': 812, 'unit': 'bins', 'status': 'info'},
                    {'label': 'Bins at the rise limit', 'value': 0, 'unit': 'bins',
                     'status': 'info'},
                    {'label': 'Drive change', 'value': 0.25, 'unit': 'dB', 'status': 'info'},
                    {'label': 'Unusable calls in a row', 'value': 0, 'unit': None,
                     'status': 'pass'}]}],
        'scope': [_twr_scope_view(a)],
        'run': [TWR_RUN_READING],
        'plays': [TWR_PLAYS_TABLE],
    }
    plots = [{'id': p['id'], 'quantity': p['quantity'], 'views': views[p['id']]}
             for p in TWR_SUBSCRIBE_PLOTS]
    data = dict(TWR_HEAD)
    data['plots'] = plots
    return {'type': 'event', 'topic': 'twr.data', 'seq': 182, 'data': data}, a.arrays


def _twr_import_build() -> tuple[dict, dict]:
    a = _Arr()
    t = [i / TWR_FS for i in range(len(TWR_TINY))]
    view = _spectrum('Reference', _TIME, _axis('Reference', 'g', 'linear'),
                     [a.series('Reference', 'reference', t, TWR_TINY)], 'time')
    result = {'reference': {'sha256': TWR_TINY_SHA, 'path': None, 'name': 'pasted',
                            'format': 'text', 'fs_hz': 12800, 'samples': 16,
                            'duration_s': 0.00125, 'units': 'g', 'peak': 0.5,
                            'rms': 0.306186},
              'warnings': [], 'views': [view]}
    return {'type': 'response', 'id': 82, 'result': result}, a.arrays


#: The preview golden's figures: four samples of each record, exact in binary.
TWR_PV_F = [0.0, 3200.0, 6400.0]
TWR_PV_SPECTRUM = [0.0, 1.0, 0.5]
TWR_PV_VELOCITY = [0.0, 0.5, 1.5, 2.0]
TWR_PV_DISPLACEMENT = [0.0, 0.0625, 0.25, 0.5]


def _twr_preview_build() -> tuple[dict, dict]:
    a = _Arr()
    views = [
        _spectrum('Section', _TIME, _axis('Reference', 'g', 'linear'),
                  [a.series('Reference', 'reference', TWR_T, TWR_TARGET)], 'time'),
        _spectrum('Spectrum', _axis('Frequency', 'Hz', 'linear'), _axis('Magnitude', 'g', 'log'),
                  [a.series('Reference', 'reference', TWR_PV_F, TWR_PV_SPECTRUM),
                   a.series('Reference floor', 'tolerance', [20.0, 2000.0],
                            [0.003125, 0.003125])], 'frequency'),
        _spectrum('Velocity', _TIME, _axis('Velocity', 'in/s', 'linear'),
                  [a.series('Velocity', 'reference', TWR_T, TWR_PV_VELOCITY)], 'time'),
        _spectrum('Displacement', _TIME, _axis('Displacement', 'in', 'linear'),
                  [a.series('Displacement', 'reference', TWR_T, TWR_PV_DISPLACEMENT)], 'time'),
    ]
    result = {'derived': TWR_PREVIEW_DERIVED, 'views': views}
    return {'type': 'response', 'id': 83, 'result': result}, a.arrays


#: The built-in TWR law's catalog entry, from its own declaration.
LAW_TWR_CORRECT = {
    'id': 'twr_correct', 'world': 'twr', 'builtin': True,
    'name': 'frequency-domain correction', 'version': '0.1.0',
    'author': 'Hertzforge contributors',
    'summary': 'Starts from the inverse of the identified system applied to the reference record, '
               'then after each correction play corrects the drive spectrum by a fraction of the '
               'inverse times the error, on the bins the controller trusts. Each bin\'s growth is '
               'limited per correction. When the controller clipped a play\'s drive, the '
               'correction starts from the drive as played.',
    'sha256': None,
    'check': {'status': 'built_in', 'date': None, 'tool_version': None, 'cases': [],
              'hardware': True, 'message': 'Built in: cleared for hardware.'},
    'params': [
        {'key': 'beta', 'label': 'Correction gain',
         'help': "The fraction of each play's error corrected before the next play. 1 corrects "
                 'the whole error at once; smaller values settle more gently when the system '
                 'estimate is uncertain.',
         'kind': 'number', 'unit': '', 'min': 0.05, 'max': 1, 'step': 0.05, 'default': 0.5},
        {'key': 'max_db_per_iter', 'label': 'Largest rise per correction',
         'help': 'The most any one frequency of the drive may grow from one correction to the '
                 'next. A frequency may always fall.',
         'kind': 'number', 'unit': 'dB', 'min': 1, 'max': 9, 'step': 0.5, 'default': 6},
        {'key': 'initial_backoff_db', 'label': 'First play backoff',
         'help': 'How far under the predicted drive the first play starts. The correction brings '
                 'the level up over the next plays.',
         'kind': 'number', 'unit': 'dB', 'min': 0, 'max': 12, 'step': 1, 'default': 0}],
    'diagnostics': [
        {'key': 'corrected_bins', 'label': 'Corrected bins', 'unit': 'bins',
         'help': 'Bins whose drive the law moved on this call.', 'layout': None},
        {'key': 'clamped_bins', 'label': 'Bins at the rise limit', 'unit': 'bins',
         'help': 'Bins whose rise the law held to its largest rise per correction on this call.',
         'layout': None},
        {'key': 'drive_change_db', 'label': 'Drive change', 'unit': 'dB',
         'help': "The drive's peak against the last drive's, in dB (0 at the seed).",
         'layout': None}],
    'shapes': None, 'needs': None,
}


def _twr_case(name, plant, requirement, *, plays, rungs, full, lag=41, calls, ms, vpk,
              clamped=0, peak=None, bins=None, end='completed', trip=None, passed=True):
    detail = f'{end}; {plays} plays; {calls} calls, slowest {ms} ms of 1000 ms'
    return {'name': name, 'plant': plant, 'requirement': requirement, 'passed': passed,
            'detail': detail, 'end': end, 'trip': trip, 'plays': plays,
            'rungs': [{'level_db': l, 'plays_to_gate': p} for l, p in rungs],
            'full_level_error_pct': full, 'lag_frames': lag, 'lag_measured': True,
            'calls': calls, 'misses': 0, 'refused': 0, 'clamped_bins': clamped,
            'worst_peak_rise_db': peak, 'worst_bin_rise_db': bins, 'worst_call_ms': ms,
            'budget_ms': 1000, 'max_drive_vpk': vpk}


_TWR_FIRST = [(-12, 1), (-9, 1), (-6, 1), (-3, 1), (0, 1)]
TWR_CHECK_REPORT = {'passed': True, 'recorded': False, 'tool_version': 'twr-check 1', 'cases': [
    _twr_case('flat', 'a wire', 'first_play', plays=6, rungs=_TWR_FIRST, full=1.5, lag=4,
              calls=1, ms=2.5, vpk=1),
    _twr_case('one mode', 'one mode, 400 Hz, Q 10', 'every_rung', plays=9,
              rungs=[(-12, 3), (-9, 1), (-6, 1), (-3, 1), (0, 1)], full=4.5, lag=4, calls=3,
              ms=2.75, vpk=1.25, clamped=12, peak=3.5, bins=6),
    _twr_case('station structure', 'two modes, 200 and 550 Hz, Q 2.5', 'every_rung', plays=8,
              rungs=[(-12, 2), (-9, 1), (-6, 1), (-3, 1), (0, 1)], full=5.25, lag=4, calls=2,
              ms=2.5, vpk=2.5, peak=1.5, bins=4),
    _twr_case('transport delay', 'one mode, 400 Hz, Q 10, behind 2 ms', 'every_rung', plays=9,
              rungs=[(-12, 3), (-9, 1), (-6, 1), (-3, 1), (0, 1)], full=6.5, lag=30, calls=3,
              ms=2.75, vpk=1.25, peak=3.5, bins=6),
    _twr_case('deep queue',
              'a wire behind 41 samples, the output 512 frames ahead in 256-frame blocks',
              'first_play', plays=6, rungs=_TWR_FIRST, full=1.75, calls=1, ms=2.5, vpk=1),
    _twr_case('identification error', 'a wire', 'first_rung_by', plays=9,
              rungs=[(-12, 4), (-9, 1), (-6, 1), (-3, 1), (0, 1)], full=3.25, lag=4, calls=4,
              ms=2.5, vpk=1, peak=2.5, bins=2.5),
    _twr_case('measurement noise', 'one mode, 400 Hz, Q 10', 'full_level', plays=10,
              rungs=[(-12, 3), (-9, 2), (-6, 1), (-3, 1), (0, 1)], full=7.5, lag=4, calls=4,
              ms=2.75, vpk=1.25, peak=3.5, bins=6),
    _twr_case('anti-resonance', 'a 30 dB notch at 300 Hz', 'survive', plays=6,
              rungs=_TWR_FIRST, full=8.25, lag=4, calls=1, ms=2.5, vpk=1.5),
]}

TWR_TEXT_GOLDENS = {
    'request_twr_configure': {
        'type': 'request', 'id': 81, 'method': 'twr.configure',
        'params': {'config': TWR_CONFIG},
    },
    'response_twr_configure': {
        'type': 'response', 'id': 81,
        'result': {'state': _twr_state(), 'derived': TWR_DERIVED, 'warnings': []},
    },
    'event_twr_state': {
        'type': 'event', 'topic': 'twr.state', 'seq': 180, 'data': TWR_RUNNING,
    },
    'request_twr_subscribe': {
        'type': 'request', 'id': 84, 'method': 'twr.subscribe',
        'params': {'rate_hz': 2, 'plots': TWR_SUBSCRIBE_PLOTS},
    },
    'response_twr_subscribe': {
        'type': 'response', 'id': 84,
        'result': {'default': False, 'rate_hz': 2, 'plots': _twr_subscribed(),
                   'quantities': TWR_QUANTITIES},
    },
    'response_twr_plays': {
        'type': 'response', 'id': 85, 'result': {'plays': TWR_ROWS, 'next': 3},
    },
    'response_laws_list_twr': {
        'type': 'response', 'id': 86,
        'result': {'laws': [LAW_TWR_CORRECT], 'problems': []},
    },
    'response_laws_check_twr': {
        'type': 'response', 'id': 87,
        'result': {'law': LAW_TWR_CORRECT, 'report': TWR_CHECK_REPORT},
    },
    'response_error_twr_config_invalid': {
        'type': 'response', 'id': 89,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 3 errors.',
                  'detail': {'errors': [
                      {'reason': 'band_outside_identification', 'field': 'correction.band_hz',
                       'message': "The correction band (10 to 3000 Hz) leaves the "
                                  "identification's (20 to 2000 Hz); the inverse is not known "
                                  "outside the band identified."},
                      {'reason': 'out_of_range', 'field': 'limits.drive_vpk_ceiling',
                       'message': 'The drive ceiling is 12; it is above 0 and at most 10 V.'},
                      {'reason': 'alarm_wider_than_abort', 'field': 'limits.envelope_alarm_frac',
                       'message': 'The alarm band (0.6) is wider than the abort band (0.5); the '
                                  'alarm comes first.'}],
                      'warnings': []}},
    },
}


# --- Explorer (PROTOCOL.md, "Explorer") ---
#
# As the other modules': the configuration golden is the contract's example with every
# field given, and its `derived` is what the control service computes for it on the NI
# station at 12 800 Hz (the Rust golden test recomputes it). The run goldens are one
# moment of one run: the tone held at 250 Hz and 0.2 V pk, 41.38 s in. The binary goldens
# carry short records whose values are exact in binary, laid out as the service's view
# builders lay them out (each series' x then y, every array numbered in traversal order).

EXPLORER_FS = 12800.0

EXPLORER_METADATA = [{'key': 'run_number', 'label': 'Run Number', 'value': '3'},
                     {'key': 'test_article', 'label': 'Test Article', 'value': 'Fixture A'},
                     {'key': 'serial_number', 'label': 'SN', 'value': ''},
                     {'key': 'operator', 'label': 'Operator', 'value': ''}]

EXPLORER_CONFIG = {
    'title': 'Survey, fixture A',
    'acquisition': {'fs_hz': 12800},
    'band_hz': [20, 2000], 'start_hz': 250, 'max_drive_vpk': 0.5,
    'slew': {'freq_oct_per_s': 1, 'drive_db_per_s': 6},
    'display': {'nfft': 4096},
    'capture': {'run_name': 'explorer'},
    'metadata': EXPLORER_METADATA,
    'operator': 'A. Operator',
    'article': 'Bracket, SN 0042',
    'notes': '',
    'specification': {'document': 'Test procedure', 'clause': '4.2'},
    'record': {'streams': True},
}

EXPLORER_STATION = {'kind': 'ni', 'class': 'ni_real',
                    'devices': [{'id': 'cDAQ2Mod1', 'serial': '01A2B3C4'},
                                {'id': 'cDAQ2Mod2', 'serial': '01A2B3C5'}]}

EXPLORER_DERIVED = {
    'grid': {'fs_hz': 12800, 'block_frames': 256, 'lookahead_frames': 512, 'actual': False},
    'band_hz': [20, 2000], 'pipeline_frames': 1063, 'pipeline_s': 0.08305,
    'rise_s': 6.667, 'stop_s': 6.667, 'stop_wait_s': 30, 'sweep_max_oct_per_min': 60,
    'display': {'df_hz': 3.125, 'window_s': 0.32},
    'survey': {'tolerance_hz': 1.5625, 'first_point_s': [0.383, 0.125]},
}

EXPLORER_GRID = {'requested_fs_hz': 12800, 'fs_hz': 12800, 'block_frames': 256,
                 'lookahead_frames': 512, 'actual': False}
EXPLORER_GRID_ACTUAL = dict(EXPLORER_GRID, actual=True)
EXPLORER_SLEW = {'freq_oct_per_s': 1, 'drive_db_per_s': 6}


def _explorer_health(ticks, worst_tick_ms, pass_last, pass_worst, gap):
    return {'engine_ticks': ticks, 'worst_tick_ms': worst_tick_ms, 'budget_ms': 20,
            'health_faults': 0, 'ring_overruns': 0, 'blocks_dropped': 0, 'driver_warnings': 2,
            'pass_ms': {'last': pass_last, 'worst': pass_worst}, 'batch_gap_ms': gap}


def _explorer_state(**over) -> dict:
    s = {
        'run_id': 'explorer-0001', 'state': 'configured', 'phase': 'idle',
        'title': EXPLORER_CONFIG['title'], 'source': 'HARDWARE', 'station': EXPLORER_STATION,
        'grid': EXPLORER_GRID, 'clock': None, 'band_hz': [20, 2000], 'max_drive_vpk': 0.5,
        'slew': EXPLORER_SLEW, 'pipeline_frames': 1063, 't_s': None, 'frequency_hz': None,
        'target_hz': None, 'drive_vpk': None, 'target_vpk': None, 'sweep': None,
        'health': None, 'stall': None, 'stop': None, 'end': None, 'record': None,
    }
    s.update(over)
    return s


#: The run's record, from start on (`explorer.state.record`).
EXPLORER_RECORD = {'folder': '/home/operator/Hertzforge_Data/explorer', 'streams': 'on',
                   'problem': None}

EXPLORER_STARTED = _explorer_state(
    state='running', phase='quiet', grid=EXPLORER_GRID_ACTUAL, clock='shared', t_s=0.04,
    frequency_hz=250, target_hz=250, drive_vpk=0, target_vpk=0,
    health=_explorer_health(2, 0.38, 1.2, 1.2, None), record=EXPLORER_RECORD)

EXPLORER_RUNNING = _explorer_state(
    run_id='explorer-0002', state='running', phase='steady', grid=EXPLORER_GRID_ACTUAL,
    clock='shared', t_s=41.38, frequency_hz=250, target_hz=250, drive_vpk=0.2, target_vpk=0.2,
    health=_explorer_health(2069, 0.41, 1.9, 3.4, 4.1), record=EXPLORER_RECORD)

EXPLORER_HEAD = {
    'run_id': 'explorer-0002', 'source': 'HARDWARE', 'class': 'ni_real', 'state': 'running',
    'phase': 'steady', 't_s': 41.38, 'frequency_hz': 250, 'target_hz': 250,
    'measured_hz': 250.02, 'drive_vpk': 0.2, 'target_vpk': 0.2, 'max_drive_vpk': 0.5,
    'sweep': None,
    'channels': [{'index': 1, 'description': 'Control', 'role': 'control', 'rms': 0.1413,
                  'unit': 'g'},
                 {'index': 3, 'description': 'Fixture', 'role': 'monitor', 'rms': 0.0706,
                  'unit': 'g'}],
    'control': {'index': 1, 'velocity_ips': 0.04916, 'displacement_mil': 0.0313,
                'settling': False,
                # the last tone read, 25 Hz: its displacement is written without an exponent,
                # which Python and Rust spell differently
                'tone': {'hz': 25, 'level': 0.1999, 'velocity_ips': 0.4913,
                         'displacement_in': 0.006256}},
    'pipeline_frames': 1063, 'peak': {'hz': 250, 'level': 0.1999}, 'blocks_dropped': 0,
    'pass_ms': {'last': 1.9, 'worst': 3.4},
}

#: The survey line's points, and one display window of two channels, exact in binary.
EXPLORER_SURVEY_HZ = [200.0, 250.0, 300.0, 400.0]
EXPLORER_SURVEY_LEVEL = [0.125, 0.1999, 0.15625, 0.09375]
EXPLORER_BINS = [0.0, 3.125, 6.25, 9.375]
EXPLORER_SPECTRUM_1 = [0.0009765625, 0.001953125, 0.00048828125, 0.000244140625]
EXPLORER_SPECTRUM_3 = [0.00048828125, 0.0009765625, 0.000244140625, 0.0001220703125]
EXPLORER_FIRST_FRAME = 529408
EXPLORER_TIME = [0.0, 0.125, 0.1875, 0.125]

EXPLORER_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Frequency', 'value': 250, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Target', 'value': 250, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Measured', 'value': 250.02, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Drive', 'value': 0.2, 'unit': 'V', 'status': 'info'},
    {'label': 'Target drive', 'value': 0.2, 'unit': 'V', 'status': 'info'},
    {'label': 'Ceiling', 'value': 0.5, 'unit': 'V', 'status': 'info'},
    {'label': 'Sweep', 'value': 'none', 'unit': None, 'status': 'info'},
    {'label': 'Control rms', 'value': 0.1413, 'unit': 'g', 'status': 'info'},
    {'label': 'Velocity', 'value': 0.4913, 'unit': 'in/s', 'status': 'info'},
    {'label': 'Displacement', 'value': 0.006256, 'unit': 'in pk-pk', 'status': 'info'},
    {'label': 'Peak', 'value': 250, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Pipeline', 'value': 1063, 'unit': 'frames', 'status': 'info'},
]}


def _explorer_survey_view(a: _Arr) -> dict:
    view = _spectrum('Survey', _FREQ, _axis('Level', 'g', 'log'),
                     [a.series('Survey', 'measured', EXPLORER_SURVEY_HZ, EXPLORER_SURVEY_LEVEL)],
                     'frequency')
    # It opens on the band, so the part not yet surveyed shows as such.
    view['x_home'] = [20, 2000]
    return view


def _explorer_live_build() -> tuple[dict, dict]:
    a = _Arr()
    data = dict(EXPLORER_HEAD)
    data['views'] = [_explorer_survey_view(a), EXPLORER_RUN_READING]
    return {'type': 'event', 'topic': 'explorer.live', 'seq': 191, 'data': data}, a.arrays


EXPLORER_SUBSCRIBE_PLOTS = [
    {'id': 'srv', 'quantity': 'survey'},
    {'id': 'spec', 'quantity': 'spectrum'},
    {'id': 't', 'quantity': 'time'},
    {'id': 'run', 'quantity': 'readings'},
]
EXPLORER_SUBSCRIBED = [
    {'id': 'srv', 'quantity': 'survey', 'points': None, 'motion': 'acceleration'},
    {'id': 'spec', 'quantity': 'spectrum', 'channels': 'all'},
    {'id': 't', 'quantity': 'time', 'points': 1024},
    {'id': 'run', 'quantity': 'readings'},
]
EXPLORER_QUANTITIES = ['survey', 'spectrum', 'spectrogram', 'time', 'readings']


def _explorer_channel_view(a: _Arr, index: int, name: str, mags: list) -> dict:
    return _spectrum(f'Channel {index}: {name}', _axis('Frequency', 'Hz', 'linear'),
                     _axis('Amplitude', 'g', 'linear'),
                     [a.series(f'Channel {index}', 'measured', EXPLORER_BINS, mags)],
                     'frequency')


def _explorer_data_build() -> tuple[dict, dict]:
    a = _Arr()
    t = [(EXPLORER_FIRST_FRAME + i) / EXPLORER_FS for i in range(len(EXPLORER_TIME))]
    plots = [
        {'id': 'srv', 'quantity': 'survey', 'channels': None, 'first_frame': None,
         'views': [_explorer_survey_view(a)]},
        {'id': 'spec', 'quantity': 'spectrum', 'channels': [1, 3], 'first_frame': None,
         'views': [_explorer_channel_view(a, 1, 'Control', EXPLORER_SPECTRUM_1),
                   _explorer_channel_view(a, 3, 'Fixture', EXPLORER_SPECTRUM_3)]},
        {'id': 't', 'quantity': 'time', 'channels': None, 'first_frame': EXPLORER_FIRST_FRAME,
         'views': [{'view': 'spectrum', 'title': 'Time', 'x': _TIME,
                    'y': _axis('Amplitude', 'g', 'linear'),
                    'series': [a.series('Channel 1', 'measured', t, EXPLORER_TIME)]}]},
        {'id': 'run', 'quantity': 'readings', 'channels': None, 'first_frame': None,
         'views': [EXPLORER_RUN_READING]},
    ]
    data = dict(EXPLORER_HEAD)
    data['plots'] = plots
    return {'type': 'event', 'topic': 'explorer.data', 'seq': 192, 'data': data}, a.arrays


EXPLORER_TEXT_GOLDENS = {
    'request_explorer_configure': {
        'type': 'request', 'id': 91, 'method': 'explorer.configure',
        'params': {'config': EXPLORER_CONFIG},
    },
    'response_explorer_configure': {
        'type': 'response', 'id': 91,
        'result': {'state': _explorer_state(), 'derived': EXPLORER_DERIVED, 'warnings': []},
    },
    'request_explorer_start': {
        'type': 'request', 'id': 92, 'method': 'explorer.start', 'params': {},
    },
    'response_explorer_start': {
        'type': 'response', 'id': 92, 'result': EXPLORER_STARTED,
    },
    'request_explorer_steer': {
        'type': 'request', 'id': 93, 'method': 'explorer.steer',
        'params': {'hz': 1000, 'vpk': 0.9},
    },
    'response_explorer_steer': {
        'type': 'response', 'id': 93,
        'result': {'hz': 1000, 'vpk': 0.5, 'clamped': {'hz': False, 'vpk': True},
                   'frame': 530432, 'input_frame': 529408},
    },
    'request_explorer_sweep': {
        'type': 'request', 'id': 94, 'method': 'explorer.sweep',
        'params': {'direction': 'up', 'rate_oct_per_min': 600},
    },
    'response_explorer_sweep': {
        'type': 'response', 'id': 94,
        'result': {'direction': 'up', 'rate_oct_per_min': 60, 'clamped': True,
                   'frame': 531456, 'input_frame': 530432},
    },
    'event_explorer_state': {
        'type': 'event', 'topic': 'explorer.state', 'seq': 190, 'data': EXPLORER_RUNNING,
    },
    'request_explorer_subscribe': {
        'type': 'request', 'id': 95, 'method': 'explorer.subscribe',
        'params': {'rate_hz': 5, 'plots': EXPLORER_SUBSCRIBE_PLOTS},
    },
    'response_explorer_subscribe': {
        'type': 'response', 'id': 95,
        'result': {'default': False, 'rate_hz': 5, 'plots': EXPLORER_SUBSCRIBED,
                   'quantities': EXPLORER_QUANTITIES},
    },
    'response_explorer_survey': {
        'type': 'response', 'id': 96,
        'result': {'revision': 57, 'channel': 1, 'unit': 'g',
                   'points': [[f, v] for f, v in zip(EXPLORER_SURVEY_HZ, EXPLORER_SURVEY_LEVEL)],
                   'peak': {'hz': 250, 'level': 0.1999}},
    },
    'response_error_explorer_config_invalid': {
        'type': 'response', 'id': 99,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 3 errors.',
                  'detail': {'errors': [
                      {'reason': 'band_above_grid', 'field': 'band_hz',
                       'message': "The band's high edge is 6000 Hz, over 0.45 times the "
                                  "requested rate (5760 Hz); raise the rate or lower the band."},
                      {'reason': 'ceiling_over_range', 'field': 'max_drive_vpk',
                       'message': "The drive ceiling is 1.5 V, over the drive row's range of "
                                  "1 V; lower the ceiling or raise the row's range."},
                      {'reason': 'safe_stop_budget', 'field': 'slew.drive_db_per_s',
                       'message': 'At 1 dB/s the stop takes 40 s, longer than the 30 s the '
                                  'service waits for a stop; raise the drive slew above '
                                  '1.333 dB/s.'}],
                      'warnings': []}},
    },
}


# --- Recorder (PROTOCOL.md, "Recorder") ---
#
# As the other modules': the configuration golden is the contract's example with every
# field given, and its `derived` is what the control service computes for it on the NI
# station at 12 800 Hz with four recorded rows (the Rust golden test recomputes it). The
# run goldens are one moment of one level-triggered run, 11.36 s in, recording rec_0002.
# The binary goldens carry short records whose values are exact in binary, laid out as
# the service's view builders lay them out (each series' x then y, then y_min where it
# has one, every array numbered in traversal order). The golden run folder is a short
# simulator run with one manual recording of one second of two rows.

RECORDER_FS = 12800.0

RECORDER_CONFIG = {
    'title': 'Fixture A, run 4',
    'acquisition': {'fs_hz': 12800},
    'trigger': {'mode': 'level', 'row': 1, 'level': 0.25, 'slope': 'rising',
                'hysteresis': None, 'pre_s': 0.5, 'record_s': 1.0, 'count': 5,
                'holdoff_s': 0},
    'analysis': {'block': 2048, 'window': 'hann', 'overlap_pct': None, 'averaging': 'linear',
                 'averages': 8, 'decimation': 1, 'frf': {'reference': 2, 'response': 4}},
    'capture': {'run_name': 'recorder', 'keep_free_gb': 1},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '4'}],
}

RECORDER_STATION = {'kind': 'ni', 'class': 'ni_real',
                    'devices': [{'id': 'cDAQ2Mod1', 'serial': '01A2B3C4'}]}

RECORDER_FREE = 107374182400
RECORDER_FLOOR = 1073741824

RECORDER_DERIVED = {
    'grid': {'fs_hz': 12800, 'block_frames': 256, 'batch_frames': 512,
             'group_delay_frames': 38.44, 'actual': False},
    'outputs': 'none', 'rows': [1, 2, 3, 4],
    'analysis': {'fs_hz': 12800, 'df_hz': 6.25, 'lines': 800, 'span_hz': 5000,
                 'block_s': 0.16, 'overlap_pct': 50, 'averages_s': 0.72},
    'trigger': {'pre_frames': 6400, 'record_frames': 12800, 'holdoff_frames': 0},
    'disk': {'bytes_per_s': 204800, 'floor_bytes': RECORDER_FLOOR, 'free_bytes': RECORDER_FREE,
             'seconds_above_floor': 519045},
}

RECORDER_GRID = {'requested_fs_hz': 12800, 'fs_hz': 12800, 'block_frames': 256,
                 'batch_frames': 512, 'group_delay_frames': 38.44, 'actual': False}
RECORDER_GRID_ACTUAL = dict(RECORDER_GRID, actual=True)


def _recorder_trigger(armed, held, fires, last, saved, left):
    return {'armed': armed, 'pre_frames': 6400, 'held_frames': held, 'fires': fires,
            'last_station_frame': last, 'saved': saved, 'left': left, 'holdoff_left_s': 0}


def _recorder_disk(free, seconds):
    return {'free_bytes': free, 'floor_bytes': RECORDER_FLOOR, 'seconds_above_floor': seconds,
            'fault': None}


def _recorder_health(batches, last, worst, gap):
    return {'batches': batches, 'blocks_dropped': 0, 'driver_warnings': 0, 'station_errors': 0,
            'pass_ms': {'last': last, 'worst': worst}, 'batch_gap_ms': gap}


RECORDER_RECORDING = {
    'name': 'rec_0002', 'trigger': 'level', 'first_station_frame': 128022,
    'trigger_station_frame': 134422, 'pre_frames': 6400, 'pre_frames_asked': 6400,
    'frames_fed': 17386, 'frames_on_disk': 16384, 'target_frames': 19200, 'seconds': 0.858,
    'length_s': 1, 'backlog_s': 0.078,
}


def _recorder_state(**over) -> dict:
    s = {
        'run_id': 'recorder-0001', 'state': 'configured', 'phase': 'idle',
        'title': RECORDER_CONFIG['title'], 'source': 'HARDWARE', 'station': RECORDER_STATION,
        'grid': RECORDER_GRID, 'clock': None, 'outputs': 'none', 'rows': [1, 2, 3, 4],
        'mode': 'level', 't_s': None, 'station_frames': None,
        'trigger': _recorder_trigger(False, 0, 0, None, 0, 5), 'recording': None,
        'recordings': 0, 'marks': 0, 'disk': _recorder_disk(RECORDER_FREE, 519045),
        'health': None, 'stop': None, 'end': None, 'record': None,
    }
    s.update(over)
    return s


#: the run's record, as the state names it from start on
RECORDER_RECORD = {'folder': '/home/operator/Hertzforge_Data/recorder', 'problem': None}

RECORDER_STARTED = _recorder_state(
    state='running', phase='monitoring', grid=RECORDER_GRID_ACTUAL, clock='shared', t_s=0.04,
    station_frames=512, health=_recorder_health(1, 1.2, 1.2, None), record=RECORDER_RECORD)

RECORDER_RUNNING = _recorder_state(
    run_id='recorder-0002', state='running', phase='recording', grid=RECORDER_GRID_ACTUAL,
    clock='shared', t_s=11.36, station_frames=145408,
    trigger=_recorder_trigger(False, 0, 2, 134422, 1, 3), recording=RECORDER_RECORDING,
    recordings=1, disk=_recorder_disk(107373363200, 519041),
    health=_recorder_health(284, 1.2, 2.8, 3.9), record=RECORDER_RECORD)

RECORDER_ROWS = [
    {'index': 1, 'description': 'Table', 'role': 'control', 'unit': 'g', 'rms': 0.0221,
     'peak': 0.5, 'overload': False, 'marks': 0},
    {'index': 2, 'description': 'Fixture', 'role': 'monitor', 'unit': 'g', 'rms': 0.1414,
     'peak': 0.2, 'overload': False, 'marks': 0},
    {'index': 3, 'description': 'Bracket', 'role': 'monitor', 'unit': 'g', 'rms': 0.0707,
     'peak': 0.1, 'overload': False, 'marks': 0},
    {'index': 4, 'description': 'Cover', 'role': 'monitor', 'unit': 'g', 'rms': 0.1061,
     'peak': 0.15, 'overload': False, 'marks': 0},
]

RECORDER_HEAD = {
    'run_id': 'recorder-0002', 'source': 'HARDWARE', 'class': 'ni_real', 'state': 'running',
    'phase': 'recording', 't_s': 11.36, 'station_frames': 145408,
    'grid': {'requested_fs_hz': 12800, 'fs_hz': 12800, 'group_delay_frames': 38.44},
    'rows': RECORDER_ROWS,
    'trigger': RECORDER_RUNNING['trigger'], 'recording': RECORDER_RECORDING,
    'recordings': 1, 'marks': 0, 'disk': RECORDER_RUNNING['disk'],
    'health': RECORDER_RUNNING['health'],
}

RECORDER_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Rate', 'value': 12800, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Asked', 'value': 12800, 'unit': 'Hz', 'status': 'info'},
    {'label': 'Group delay', 'value': 38.44, 'unit': 'frames', 'status': 'info'},
    {'label': 'Recording', 'value': 'rec_0002', 'unit': None, 'status': 'info'},
    {'label': 'Recorded', 'value': 0.858, 'unit': 's', 'status': 'info'},
    {'label': 'Backlog', 'value': 0.078, 'unit': 's', 'status': 'info'},
    {'label': 'Saved', 'value': 1, 'unit': None, 'status': 'info'},
    {'label': 'Fires', 'value': 2, 'unit': None, 'status': 'info'},
    {'label': 'Marks', 'value': 0, 'unit': None, 'status': 'info'},
    {'label': 'Free above floor', 'value': 519041, 'unit': 's', 'status': 'info'},
]}


def _recorder_live_build() -> tuple[dict, dict]:
    data = dict(RECORDER_HEAD)
    data['views'] = [RECORDER_RUN_READING]
    return {'type': 'event', 'topic': 'recorder.live', 'seq': 211, 'data': data}, {}


RECORDER_SUBSCRIBE_PLOTS = [
    {'id': 't', 'quantity': 'time', 'channels': [1, 2], 'points': 64, 'seconds': 0.04},
    {'id': 's', 'quantity': 'spectrum', 'channels': [1]},
    {'id': 'f', 'quantity': 'frf'},
    {'id': 'r', 'quantity': 'readings'},
]
RECORDER_SUBSCRIBED = [
    {'id': 't', 'quantity': 'time', 'channels': [1, 2], 'points': 64, 'seconds': 0.04},
    {'id': 's', 'quantity': 'spectrum', 'channels': [1]},
    {'id': 'f', 'quantity': 'frf'},
    {'id': 'r', 'quantity': 'readings'},
]
RECORDER_QUANTITIES = ['time', 'spectrum', 'frf', 'readings']

#: The time plot: the last 512 frames of rows 1 and 2 at 64 points, 8 frames a point.
RECORDER_TIME_FIRST = 145408 - 512
RECORDER_TIME_STEP = 8
RECORDER_TIME_HI = {1: [0.125 + (i % 4) / 64 for i in range(64)],
                    2: [0.1875 - (i % 8) / 64 for i in range(64)]}
RECORDER_TIME_LO = {k: [-v for v in vals] for k, vals in RECORDER_TIME_HI.items()}
RECORDER_BINS = [0.0, 6.25, 12.5, 18.75]
RECORDER_PSD_1 = [0.0009765625, 0.001953125, 0.00048828125, 0.000244140625]
#: the bins the PSD's lines stand for, df wide, the first centered on 0 Hz
RECORDER_PSD_EDGES = [-3.125, 3.125, 9.375, 15.625, 21.875]
RECORDER_FRF_MAG = [0.5, 0.5, 0.5, 0.5]
RECORDER_FRF_PHASE = [0.0, -0.17578125, -0.3515625, -0.52734375]
RECORDER_FRF_COH = [0.0, 0.9990234375, 0.998046875, 0.9970703125]


def _recorder_time_view(a: _Arr) -> dict:
    x = [(RECORDER_TIME_FIRST + RECORDER_TIME_STEP * i) / RECORDER_FS for i in range(64)]
    series = []
    for index in (1, 2):
        s = a.series(f'Channel {index}', 'measured', x, RECORDER_TIME_HI[index])
        s['y_min'] = a.push(RECORDER_TIME_LO[index])
        series.append(s)
    return {'view': 'spectrum', 'title': 'Time', 'x': _TIME,
            'y': _axis('Amplitude', 'g', 'linear'), 'series': series}


def _recorder_frf_views(a: _Arr) -> list:
    x = _axis('Frequency', 'Hz', 'linear')
    return [
        _spectrum('FRF', x, _axis('Magnitude', 'g/g', 'log'),
                  [a.series('H1', 'measured', RECORDER_BINS, RECORDER_FRF_MAG)], 'frequency'),
        _spectrum('Phase', x, _axis('Phase', 'deg', 'linear'),
                  [a.series('H1', 'measured', RECORDER_BINS, RECORDER_FRF_PHASE)], 'frequency'),
        _spectrum('Coherence', x, _axis('Coherence', None, 'linear'),
                  [a.series('Coherence', 'measured', RECORDER_BINS, RECORDER_FRF_COH)],
                  'frequency'),
    ]


def _recorder_data_build() -> tuple[dict, dict]:
    a = _Arr()
    plots = [
        {'id': 't', 'quantity': 'time', 'channels': [1, 2], 'first_frame': RECORDER_TIME_FIRST,
         'views': [_recorder_time_view(a)]},
        {'id': 's', 'quantity': 'spectrum', 'channels': [1], 'first_frame': None,
         'views': [_spectrum('Channel 1: Table', _axis('Frequency', 'Hz', 'linear'),
                             _axis('PSD', 'g²/Hz', 'log'),
                             [{**a.series('Channel 1', 'measured', RECORDER_BINS,
                                          RECORDER_PSD_1),
                               'shape': 'steps', 'edges': a.push(RECORDER_PSD_EDGES)}],
                             'frequency')]},
        {'id': 'f', 'quantity': 'frf', 'channels': None, 'first_frame': None,
         'views': _recorder_frf_views(a)},
        {'id': 'r', 'quantity': 'readings', 'channels': None, 'first_frame': None,
         'views': [RECORDER_RUN_READING]},
    ]
    data = dict(RECORDER_HEAD)
    data['plots'] = plots
    return {'type': 'event', 'topic': 'recorder.data', 'seq': 212, 'data': data}, a.arrays


def _recorder_listed(name, first, trigger_frame, frames, complete):
    return {'name': name, 'folder': f'streams/{name}', 'trigger': 'level',
            'requested_fs_hz': 12800, 'fs_hz': 12800, 'group_delay_frames': 38.44,
            'rows': [1, 2, 3, 4], 'first_station_frame': first,
            'trigger_station_frame': trigger_frame, 'pre_frames': 6400,
            'pre_frames_asked': 6400, 'frames': frames, 'seconds': frames / RECORDER_FS,
            'bytes': frames * 16, 'gap_free': True, 'gaps': [], 'marks': 0,
            'complete': complete, 'fault': None}


RECORDER_TEXT_GOLDENS = {
    'request_recorder_configure': {
        'type': 'request', 'id': 101, 'method': 'recorder.configure',
        'params': {'config': RECORDER_CONFIG},
    },
    'response_recorder_configure': {
        'type': 'response', 'id': 101,
        'result': {'state': _recorder_state(), 'derived': RECORDER_DERIVED, 'warnings': [
            {'reason': 'drive_channel_present', 'channel': 5,
             'message': 'Row 5 is a drive row; a Recorder run does not open or record it.'}]},
    },
    'request_recorder_start': {
        'type': 'request', 'id': 102, 'method': 'recorder.start', 'params': {},
    },
    'response_recorder_start': {
        'type': 'response', 'id': 102, 'result': RECORDER_STARTED,
    },
    'request_recorder_arm': {
        'type': 'request', 'id': 103, 'method': 'recorder.arm', 'params': {},
    },
    'response_recorder_arm': {
        'type': 'response', 'id': 103, 'result': {'pre_frames': 6400, 'held_frames': 0},
    },
    'request_recorder_record': {
        'type': 'request', 'id': 104, 'method': 'recorder.record', 'params': {},
    },
    'response_recorder_record': {
        'type': 'response', 'id': 104,
        'result': {'name': 'rec_0003', 'station_frame': 204800, 'pre_frames': 12800},
    },
    'request_recorder_cut': {
        'type': 'request', 'id': 105, 'method': 'recorder.cut', 'params': {},
    },
    'response_recorder_cut': {
        'type': 'response', 'id': 105,
        'result': {'name': 'rec_0003', 'last_station_frame': 256511},
    },
    'event_recorder_state': {
        'type': 'event', 'topic': 'recorder.state', 'seq': 210, 'data': RECORDER_RUNNING,
    },
    'request_recorder_subscribe': {
        'type': 'request', 'id': 106, 'method': 'recorder.subscribe',
        'params': {'rate_hz': 5, 'plots': RECORDER_SUBSCRIBE_PLOTS},
    },
    'response_recorder_subscribe': {
        'type': 'response', 'id': 106,
        'result': {'default': False, 'rate_hz': 5, 'plots': RECORDER_SUBSCRIBED,
                   'quantities': RECORDER_QUANTITIES},
    },
    'response_recorder_recordings': {
        'type': 'response', 'id': 107,
        'result': {'recordings': [
            _recorder_listed('rec_0001', 102422, 108822, 19200, True),
            _recorder_listed('rec_0002', 128022, 134422, 16384, False),
        ], 'next': 2},
    },
    'response_recorder_marks': {
        'type': 'response', 'id': 108,
        'result': {'marks': [
            {'kind': 'overload', 'row': 1, 'value': 0.4502, 'level': 0.45,
             'station_frame': 6460, 'recording': None},
            {'kind': 'limit', 'row': 1, 'axis': 'accel', 'value': 0.4012, 'limit': 0.4,
             'station_frame': 32044, 'recording': 'rec_0001'},
        ], 'next': 2},
    },
    'response_error_recorder_config_invalid': {
        'type': 'response', 'id': 109,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 3 errors.',
                  'detail': {'errors': [
                      {'reason': 'row_not_recorded', 'field': 'trigger.row',
                       'message': 'Row 5 is not an enabled input row of the channel table; '
                                  'only those are recorded.'},
                      {'reason': 'out_of_range', 'field': 'trigger.pre_s',
                       'message': 'The pre-window is 12; it runs from 0 to 10 s.'},
                      {'reason': 'not_power_of_two', 'field': 'analysis.block',
                       'message': 'The analysis block is 3000; it is a power of two from 256 '
                                  'to 65536.'}],
                      'warnings': [
                      {'reason': 'drive_channel_present', 'channel': 5,
                       'message': 'Row 5 is a drive row; a Recorder run does not open or '
                                  'record it.'}]}},
    },
    'response_error_recorder_record_unwritable': {
        'type': 'response', 'id': 110,
        'error': {'code': 'refused', 'reason': 'record_unwritable',
                  'message': "The run's record could not be written, so the run did not start: "
                             '/home/operator/Hertzforge_Data/recorder (Permission denied (os '
                             'error 13)). Choose a data folder that can be written.',
                  'detail': {'path': '/home/operator/Hertzforge_Data/recorder',
                             'reason': 'Permission denied (os error 13)'}},
    },
}

# --- MIMO Shock (PROTOCOL.md, "MIMO Shock") ---
#
# The configuration goldens are the contract's examples with every field given; the
# configure response's `derived` is what the control service computes for the
# classical one (the Rust golden test recomputes it). The binary goldens carry short
# records whose values are exact in binary, laid out as the service's view builders
# lay them out. File names say `mimo_shock`, never the single-output families' own
# words alone, so their name filters pass them by.

def _mshock_pulse(amplitude, polarity):
    return {'shape': 'half_sine', 'amplitude_g': amplitude, 'duration_ms': 11,
            'polarity': polarity, 'rise_frac': None, 'fall_frac': None,
            'compensation': {'shape': 'rectangular', 'pre_frac': 4, 'post_frac': 4,
                             'symmetric': True}}


MSHOCK_CONTROLS = [1, 2, 3, 4]
MSHOCK_DRIVES = [5, 6, 7, 8]

MSHOCK_CHANNELS = {
    'controls': [{'channel': c} for c in MSHOCK_CONTROLS],
    'drives': [{'channel': d, 'ceiling_vpk': 4, 'abort_vpk': 6} for d in MSHOCK_DRIVES],
    'limits': [],
}

MSHOCK_COMMON = {
    'timing': {'mode': 'free', 'window_s': 0.002, 'delays_s': None},
    'acquisition': {'fs_hz': 12800, 'record_len': 8192, 'band_hz': [2, 2500], 'lead_s': 0.05},
    'schedule': {'mode': 'auto', 'levels_db': [-12, -9, -6, -3, -1.5, 0],
                 'max_pulses_per_level': 3, 'full_level_pulses': 3},
    'spacing': {'cooling_s': 1, 'settling_s': 0.5, 'compute_s': 0.25},
    'identification': {'drive_vrms': 0.05, 'frames': 64, 'coherence_floor': 0.5, 'review': True},
}

MSHOCK_CONTROL = {
    'law_budget': 0.25, 'law_misses': 3, 'max_pulses': 100, 'max_growth_db': 6,
    'max_band_growth_db': 10, 'divergence_pulses': 3, 'divergence_drive_ratio': 1.3,
    'first_drive_ratio': 2, 'abort_db': None, 'scaled_aborts': True, 'max_velocity_ips': None,
    'max_displacement_in': None,
}

MSHOCK_CONFIG = {
    'title': 'Four-Drive Half-Sine',
    'channels': MSHOCK_CHANNELS,
    'target': {'kind': 'waveform', 'standard': 'mil_std_810_516',
               'pulses': [_mshock_pulse(20, 'positive'), _mshock_pulse(18, 'negative'),
                          _mshock_pulse(20, 'positive'), _mshock_pulse(18, 'negative')]},
    **MSHOCK_COMMON,
    'verdict': 'all',
    'control': {'law': {'id': 'inverse', 'params': {}}, **MSHOCK_CONTROL},
    'operator': 'Operator', 'article': 'Bracket', 'notes': '',
    'specification': {'document': 'Example procedure', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '3'}],
}


def _mshock_spectrum_control(flat_g, polarity):
    return {'target': {'kind': 'breakpoints',
                       'points': [[50, flat_g / 6], [300, flat_g], [2500, flat_g]]},
            'synthesis': {'engine': 'wavsyn', 'components': None, 'max_iters': 50,
                          'tol_db': 1.5, 'max_gain_db_per_iter': 3},
            'polarity': polarity}


MSHOCK_CONFIG_SPECTRUM = {
    'title': 'Four-Drive Spectrum',
    'channels': MSHOCK_CHANNELS,
    'target': {'kind': 'srs',
               'bands': {'f_lo_hz': 50, 'f_hi_hz': 2000, 'bands_per_octave': 3, 'q': 10},
               'tolerance_db': [-3, 3],
               'controls': [_mshock_spectrum_control(24, 'positive'),
                            _mshock_spectrum_control(24, 'negative'),
                            _mshock_spectrum_control(24, 'positive'),
                            _mshock_spectrum_control(24, 'negative')]},
    **MSHOCK_COMMON,
    'acquisition': {'fs_hz': 12800, 'record_len': 16384, 'band_hz': [5, 2500], 'lead_s': 0.05},
    'verdict': 'global',
    'control': {'law': {'id': 'shape', 'params': {'max_step_db': 6}}, **MSHOCK_CONTROL},
    'operator': '', 'article': '', 'notes': '', 'specification': None,
    'record': {'streams': False},
    'metadata': [],
}

MSHOCK_DERIVED = {
    'grid': {'fs_hz': 12800, 'record_len': 8192, 'lines': 4097, 'actual': False},
    'controls': [{'channel': 1, 'peak': 20}, {'channel': 2, 'peak': 18},
                 {'channel': 3, 'peak': 20}, {'channel': 4, 'peak': 18}],
    'spacing_s': 1, 'call_budget_s': 0.25,
}

MSHOCK_LEVELS = [-12, -9, -6, -3, -1.5, 0]
MSHOCK_STATION = {'kind': 'sim', 'class': 'sim', 'devices': [], 'plant': 'shock-linear-4x4'}
MSHOCK_LAW = {'id': 'inverse', 'name': 'inverse', 'version': '0.1.0', 'sha256': None,
              'params': {'lambda_rel': 0.001, 'gain': 1, 'watchdog': True, 'refresh': False,
                         'refresh_mu': 0.5, 'align': False, 'align_max_ms': 2,
                         'model': 'frozen', 'modes': 0, 'track_from_identification': False,
                         'predicted_step': False},
              'misses': 0}


def _mshock_state(**over) -> dict:
    s = {
        'run_id': 'ms-0001', 'state': 'configured', 'phase': 'idle',
        'title': MSHOCK_CONFIG['title'], 'source': 'SIM', 'station': MSHOCK_STATION,
        'grid': MSHOCK_DERIVED['grid'], 'clock': None, 'target': 'waveform', 'timing': 'free',
        'verdict': 'all', 'scaled_aborts': True, 'notice': None, 'mode': 'auto',
        'levels_db': MSHOCK_LEVELS, 'level_db': None,
        'rung': None, 'pulses': {'fired': 0, 'passed': 0, 'at_level': 0, 'of_level': 0},
        'next_pulse_s': None, 'elapsed_s': None, 'identification': None, 'review': None,
        'last_pulse': None, 'law': MSHOCK_LAW, 'end': None,
    }
    s.update(over)
    return s


MSHOCK_IDENT = {
    'realizations': 64, 'drive_vrms': [0.05, 0.05, 0.05, 0.05],
    'drive_vpk': [0.18, 0.18, 0.18, 0.18], 'coherence_mean': [0.998, 0.997, 0.998, 0.996],
    'coverage': [0.999, 0.999, 0.998, 0.999], 'trusted_lines': 1596, 'band_lines': 1596,
    'condition_max': 3.1, 'coherence_floor': 0.5, 'passed': True,
}

MSHOCK_REVIEW = {
    'controls': [{'channel': c, 'reachable': 0.9998, 'floor_db': -31.2, 'reachable_ok': True,
                  'predicted_peak_ratio': 1.01} for c in MSHOCK_CONTROLS],
    'hold': None, 'acknowledged': None,
}

#: The 6 x 3 plant at review: two controls cannot reach their targets.
MSHOCK_REVIEW_HELD = {
    'controls': [
        {'channel': 1, 'reachable': 0.97, 'floor_db': 4.2, 'reachable_ok': False,
         'predicted_peak_ratio': None},
        {'channel': 2, 'reachable': 0.99, 'floor_db': 1.8, 'reachable_ok': True,
         'predicted_peak_ratio': None},
        {'channel': 3, 'reachable': 0.91, 'floor_db': 12.6, 'reachable_ok': False,
         'predicted_peak_ratio': None},
    ],
    'hold': {'reason': 'unreachable_target',
             'message': 'Controls 1 and 3 cannot reach their targets: their best reachable '
                        'responses are 4.2 and 12.6 dB from them, outside the tolerance. '
                        'Proceed with an acknowledgement, or judge the run by the global '
                        'verdict.'},
    'acknowledged': None,
}


#: The default classical abort line, dB (twice the MIL-STD-810 amplitude
#: tolerance), and the level of the golden rows built with it.
MSHOCK_LINE_DB = 2.28
MSHOCK_ROW_LEVEL = -6


def _mshock_control_row(channel, passed, reasons, error_db, over, delay, peak, ratio,
                        srs=None, duration=None):
    return {'channel': channel, 'passed': passed, 'reasons': reasons, 'error_db': error_db,
            'over_test_db': over, 'delay_s': delay, 'peak': peak, 'peak_ratio': ratio,
            'scaled_margin_db': round(20 * math.log10(ratio) - MSHOCK_LINE_DB, 2),
            'absolute_margin_db': round(20 * math.log10(ratio) - MSHOCK_LINE_DB + MSHOCK_ROW_LEVEL, 2),
            'timing_ok': 'timing' not in reasons, 'polarity_ok': 'polarity' not in reasons,
            'duration_ratio': duration, 'duration_ok': 'duration' not in reasons,
            'energy_db': 0.21, 'rms_duration_ratio': 1.01, 'velocity_ips': 12.1,
            'displacement_pk_pk_in': 0.18, 'predicted_peak_ratio': 0.99, 'srs': srs}


#: A waveform run's fifth pulse: -6 dB, control 2 out of tolerance.
MSHOCK_ROW = {
    'index': 4, 'scheduled_db': -6, 'level_db': -6, 'passed': False, 'at_s': 11.25,
    'drives': [{'channel': d, 'vpk': 0.29, 'limit_scale': 1} for d in MSHOCK_DRIVES],
    'controls': [
        _mshock_control_row(1, True, [], -21.4, -0.1, 0.0003, 10.0, 0.998),
        _mshock_control_row(2, False, ['tolerance'], -12.5, 1.3, 0.0004, 10.3, 1.16),
        _mshock_control_row(3, True, [], -22.0, -0.05, 0.0002, 10.0, 0.999),
        _mshock_control_row(4, True, [], -20.9, 0.08, 0.0003, 9.1, 1.01),
    ],
    'over_test_db': 1.3, 'global_srs_error_db': None, 'arrival_spread_s': 0.0002,
    'warnings': [], 'step_note': None,
    'law': {'used': True, 'miss': None, 'call_ms': 3.1, 'delays_s': None,
            'values': [{'key': 'drive_rms_full_level', 'value': 0.5},
                       {'key': 'waveform_error', 'value': 0.125}]},
}

MSHOCK_RUNNING = _mshock_state(
    run_id='ms-0002', state='running', phase='waiting',
    grid={'fs_hz': 12800, 'record_len': 8192, 'lines': 4097, 'actual': True}, clock='shared',
    level_db=-6, rung=2, pulses={'fired': 5, 'passed': 3, 'at_level': 2, 'of_level': 3},
    next_pulse_s=0.6, elapsed_s=14.2, identification=MSHOCK_IDENT, review=MSHOCK_REVIEW,
    last_pulse=MSHOCK_ROW,
    record={'folder': '/data/runs/20261114-140000_mimo_shock_ms-0002', 'streams': 'on',
            'problem': None})

MSHOCK_REVIEW_STATE = _mshock_state(
    run_id='ms-0003', state='review', phase='awaiting_review', title='Six Controls, Three Drives',
    station={**MSHOCK_STATION, 'plant': 'shock-jointed-6x3'},
    grid={'fs_hz': 12800, 'record_len': 16384, 'lines': 8193, 'actual': True}, clock='shared',
    target='srs', elapsed_s=3.5,
    identification={**MSHOCK_IDENT, 'drive_vrms': [0.05, 0.05, 0.05],
                    'drive_vpk': [0.18, 0.18, 0.18], 'coherence_mean': [0.998, 0.997, 0.998],
                    'coverage': [0.999, 0.999, 0.998], 'trusted_lines': 3192,
                    'band_lines': 3192, 'condition_max': 7.5},
    review=MSHOCK_REVIEW_HELD,
    law={'id': 'shape', 'name': 'shape', 'version': '0.1.0', 'sha256': None,
         'params': {'lambda_rel': 0.001, 'max_step_db': 6, 'delay_relax': 0.5,
                    'delay_bound_ms': 2, 'anchor': 'target', 'refresh': False, 'refresh_mu': 1,
                    'seed_timing': 'zero'}, 'misses': 0})

#: The live frame between pulses.
MSHOCK_LIVE = {
    'run_id': 'ms-0002', 'source': 'SIM', 'state': 'running', 'phase': 'waiting', 'mode': 'auto',
    'level_db': -6, 'rung': 2, 'pulses': {'fired': 5, 'passed': 3, 'at_level': 2, 'of_level': 3},
    'next_pulse_s': 0.6,
}

#: Eight samples at 1 kHz from the record's start.
MSHOCK_FS = 1000.0
MSHOCK_TARGET = [0.0, -0.5, 0.0, 7.5, 10.0, 7.5, 0.0, -0.5]
MSHOCK_TOL_HI = [1.5, 1.0, 1.5, 9.0, 11.5, 9.0, 1.5, 1.0]
MSHOCK_TOL_LO = [-1.5, -2.0, -1.5, 6.0, 8.5, 6.0, -1.5, -2.0]
MSHOCK_MEASURED = [0.0, -0.25, 0.25, 7.25, 9.75, 7.75, 0.25, -0.5]
MSHOCK_DRIVE = [0.0, -0.0125, 0.0, 0.1875, 0.25, 0.1875, 0.0, -0.0125]
MSHOCK_SRS_F = [100.0, 200.0, 400.0]
MSHOCK_SRS_TARGET = [12.5, 15.0, 11.0]
MSHOCK_SRS_HI = [17.5, 21.0, 15.5]
MSHOCK_SRS_LO = [9.0, 10.5, 7.75]
MSHOCK_SRS_MEAS = [12.25, 15.5, 10.5]


def _mshock_times(n: int) -> list:
    return [i / MSHOCK_FS for i in range(n)]


def _with_channel(view: dict, channel: int) -> dict:
    return {**view, 'channel': channel}


def _mshock_pulse_view(a: _Arr, channel: int, band=True) -> dict:
    t = _mshock_times(len(MSHOCK_TARGET))
    series = [a.series('Target', 'reference', t, MSHOCK_TARGET)]
    if band:
        series.append(a.series('Tolerance high', 'tolerance', t, MSHOCK_TOL_HI))
        series.append(a.series('Tolerance low', 'tolerance', t, MSHOCK_TOL_LO))
    series.append(a.series('Measured', 'measured', t, MSHOCK_MEASURED))
    return _with_channel(_spectrum(f'Control, channel {channel}', _TIME,
                                   _axis('Acceleration', 'g', 'linear'), series, 'time'), channel)


def _mshock_srs_view(a: _Arr, channel: int) -> dict:
    f = MSHOCK_SRS_F
    return _with_channel(_spectrum(
        f'SRS {channel}', _axis('Natural frequency', 'Hz', 'log'),
        _axis('Peak acceleration', 'g', 'log'),
        [a.series('Target', 'reference', f, MSHOCK_SRS_TARGET),
         a.series('Tolerance high', 'tolerance', f, MSHOCK_SRS_HI),
         a.series('Tolerance low', 'tolerance', f, MSHOCK_SRS_LO),
         a.series('Measured', 'measured', f, MSHOCK_SRS_MEAS)], 'frequency'), channel)


def _mshock_drives_view(a: _Arr, drives) -> dict:
    t = _mshock_times(len(MSHOCK_DRIVE))
    return _spectrum('Drives', _TIME, _axis('Drive', 'V', 'linear'),
                     [a.series(f'Drive {d}', 'drive', t, MSHOCK_DRIVE) for d in drives], 'time')


MSHOCK_VERDICTS_TABLE = {
    'view': 'table', 'title': 'Verdicts',
    'columns': ['Control', 'Passed', 'Failed on', 'Error against the target, rms (dB)',
                'Over-test (dB)', 'Delay (ms)', 'Peak ratio'],
    'rows': [['1', 'pass', '', '-21.4', '-0.1', '0.3', '0.998'],
             ['2', 'fail', 'tolerance', '-12.5', '1.3', '0.4', '1.16'],
             ['3', 'pass', '', '-22', '-0.05', '0.2', '0.999'],
             ['4', 'pass', '', '-20.9', '0.08', '0.3', '1.01']],
}

MSHOCK_LADDER_TABLE = {
    'view': 'table', 'title': 'Ladder',
    'columns': ['Level (dB)', 'Fired', 'Passed', 'Now'],
    'rows': [['-12', '1', '1', ''], ['-9', '2', '1', ''], ['-6', '2', '1', 'in force'],
             ['-3', '0', '0', ''], ['-1.5', '0', '0', ''], ['0', '0', '0', '']],
}

MSHOCK_LAW_READING = {'view': 'reading', 'title': 'Law', 'rows': [
    {'label': 'Drive rms at full level', 'value': 0.5, 'unit': 'V', 'status': 'info'},
    {'label': 'Waveform error', 'value': 0.125, 'unit': None, 'status': 'info'},
]}

MSHOCK_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    {'label': 'Level', 'value': -6.0, 'unit': 'dB', 'status': 'info'},
    {'label': 'Pulses fired', 'value': 5.0, 'unit': None, 'status': 'info'},
    {'label': 'Pulses passed', 'value': 3.0, 'unit': None, 'status': 'info'},
    {'label': 'Last over-test', 'value': 1.3, 'unit': 'dB', 'status': 'fail'},
    {'label': 'Next pulse', 'value': 0.6, 'unit': 's', 'status': 'info'},
]}

MSHOCK_SUBSCRIBE_PLOTS = [
    {'id': 'p1', 'quantity': 'pulse', 'points': 1024, 'channel': 1},
    {'id': 'drives', 'quantity': 'drives', 'points': 1024},
    {'id': 'verdicts', 'quantity': 'verdicts'},
    {'id': 'ladder', 'quantity': 'ladder'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'run', 'quantity': 'readings'},
]
MSHOCK_QUANTITIES = ['pulse', 'srs', 'control_error', 'drives', 'verdicts', 'ladder',
                     'identification', 'review', 'law', 'readings', 'pulses']


def _mshock_pulse_build() -> tuple[dict, dict]:
    a = _Arr()
    views = [_mshock_pulse_view(a, c) for c in MSHOCK_CONTROLS]
    views.append(_mshock_drives_view(a, MSHOCK_DRIVES))
    message = {'type': 'event', 'topic': 'mimo_shock.pulse', 'seq': 211,
               'data': {'run_id': 'ms-0002', 'pulse': MSHOCK_ROW, 'views': views}}
    return message, a.arrays


#: An SRS target's pulse views: Pulse (no band) then SRS per control, then Drives.
def _mshock_pulse_spectrum_build() -> tuple[dict, dict]:
    a = _Arr()
    views = []
    for c in [1, 2]:
        views.append(_mshock_pulse_view(a, c, band=False))
        views.append(_mshock_srs_view(a, c))
    views.append(_mshock_drives_view(a, [5, 6]))
    row = {**MSHOCK_ROW, 'index': 0, 'scheduled_db': -12, 'level_db': -12, 'passed': True,
           'drives': MSHOCK_ROW['drives'][:2],
           'controls': [
               _mshock_control_row(1, True, [], 1.1, 0.4, 0.0003, 3.1, 1.02,
                                   {'worst_err_db': 1.1, 'worst_band_hz': 400, 'bands': 3,
                                    'passed_bands': 3}, 1.04),
               _mshock_control_row(2, False, ['polarity'], 0.9, -0.9, 0.0004, 3.0, 0.99,
                                   {'worst_err_db': -0.9, 'worst_band_hz': 200, 'bands': 3,
                                    'passed_bands': 3}, 0.97)],
           'over_test_db': 0.4, 'global_srs_error_db': 0.75, 'arrival_spread_s': 0.0001,
           'warnings': ['control 2\'s rms duration is 1.15 times its target\'s'],
           'law': {'used': True, 'miss': None, 'call_ms': 2.5, 'delays_s': [0.0003, 0.0004],
                   'values': [{'key': 'weight', 'value': 0.5}]}}
    message = {'type': 'event', 'topic': 'mimo_shock.pulse', 'seq': 212,
               'data': {'run_id': 'ms-0004', 'pulse': row, 'views': views}}
    return message, a.arrays


def _mshock_data_build() -> tuple[dict, dict]:
    a = _Arr()
    plots = [
        {'id': 'p1', 'quantity': 'pulse', 'views': [_mshock_pulse_view(a, 1)]},
        {'id': 'drives', 'quantity': 'drives', 'views': [_mshock_drives_view(a, MSHOCK_DRIVES)]},
        {'id': 'verdicts', 'quantity': 'verdicts', 'views': [MSHOCK_VERDICTS_TABLE]},
        {'id': 'ladder', 'quantity': 'ladder', 'views': [MSHOCK_LADDER_TABLE]},
        {'id': 'law', 'quantity': 'law', 'views': [MSHOCK_LAW_READING]},
        {'id': 'run', 'quantity': 'readings', 'views': [MSHOCK_RUN_READING]},
    ]
    data = {**MSHOCK_LIVE, 'plots': plots}
    message = {'type': 'event', 'topic': 'mimo_shock.data', 'seq': 213, 'data': data}
    return message, a.arrays


MSHOCK_TEXT_GOLDENS = {
    'request_mimo_shock_configure': {
        'type': 'request', 'id': 71, 'method': 'mimo_shock.configure',
        'params': {'config': MSHOCK_CONFIG},
    },
    'request_mimo_shock_configure_spectrum': {
        'type': 'request', 'id': 72, 'method': 'mimo_shock.configure',
        'params': {'config': MSHOCK_CONFIG_SPECTRUM, 'dry_run': True},
    },
    'response_mimo_shock_configure': {
        'type': 'response', 'id': 71,
        'result': {'state': _mshock_state(), 'derived': MSHOCK_DERIVED, 'warnings': []},
    },
    'event_mimo_shock_state': {
        'type': 'event', 'topic': 'mimo_shock.state', 'seq': 210, 'data': MSHOCK_RUNNING,
    },
    'event_mimo_shock_state_unscaled': {
        'type': 'event', 'topic': 'mimo_shock.state', 'seq': 230,
        'data': {**MSHOCK_RUNNING, 'run_id': 'ms-0005', 'scaled_aborts': False,
                 'notice': 'Level-scaled aborts are off: a pulse over its level\'s abort line '
                           'is flagged and judged failing, and only the full-level (absolute) '
                           'lines end the run.'},
    },
    'event_mimo_shock_state_review': {
        'type': 'event', 'topic': 'mimo_shock.state', 'seq': 220, 'data': MSHOCK_REVIEW_STATE,
    },
    'request_mimo_shock_proceed': {
        'type': 'request', 'id': 73, 'method': 'mimo_shock.proceed',
        'params': {'acknowledge': 'Controls 1 and 3 are known to be short; run it.'},
    },
    'response_error_mimo_shock_unreachable': {
        'type': 'response', 'id': 74,
        'error': {'code': 'refused', 'reason': 'unreachable_target',
                  'message': MSHOCK_REVIEW_HELD['hold']['message'],
                  'detail': {'controls': MSHOCK_REVIEW_HELD['controls']}},
    },
    'request_mimo_shock_subscribe': {
        'type': 'request', 'id': 75, 'method': 'mimo_shock.subscribe',
        'params': {'rate_hz': 2, 'plots': MSHOCK_SUBSCRIBE_PLOTS},
    },
    'response_mimo_shock_subscribe': {
        'type': 'response', 'id': 75,
        'result': {'default': False, 'rate_hz': 2, 'plots': MSHOCK_SUBSCRIBE_PLOTS,
                   'quantities': MSHOCK_QUANTITIES},
    },
    'request_mimo_shock_fire': {
        'type': 'request', 'id': 76, 'method': 'mimo_shock.fire', 'params': {},
    },
    'response_error_mimo_shock_config_invalid': {
        'type': 'response', 'id': 77,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 2 errors.',
                  'detail': {'errors': [
                      {'reason': 'targets_length_mismatch', 'field': 'target.pulses',
                       'message': '3 targets for 4 controls; give one target per control.'},
                      {'reason': 'verdict_needs_srs', 'field': 'verdict',
                       'message': 'The global verdict judges an SRS target; this target is a '
                                  'waveform.'}],
                      'warnings': []}},
    },
}



# --- MIMO Sine (PROTOCOL.md, "MIMO Sine") ---
#
# The configuration golden is the contract's example with every field given, on
# the simulator's base and article (controls 1 to 4, the article's responses 5
# and 6 as limit channels, drives 7 to 10); the configure response's `derived`
# and state are what the control service computes for it (the Rust golden test
# recomputes them). The binary goldens carry a running run's figures on three
# points of the sweep grid, the third not reached yet, every value exact in
# binary, laid out as the service's view builders lay them out. File names say
# `mimo_sine`, and the law list's `sine_mimo`.

MSINE_CONTROLS = [1, 2, 3, 4]
MSINE_LIMITS = [5, 6]
MSINE_DRIVES = [7, 8, 9, 10]


def _msine_profile(g, alarm, abort, label='1 g'):
    return {'label': label,
            'rows': [{'freq_hz': 10, 'quantity': 'accel_g', 'value': g},
                     {'freq_hz': 500, 'quantity': 'accel_g', 'value': g}],
            'alarm_db': [alarm, alarm], 'abort_db': [abort, abort]}


MSINE_CONFIG = {
    'title': 'Four-Shaker Sweep, 1 g, 20 to 400 Hz',
    'channels': {
        'controls': [{'channel': c, 'profile': _msine_profile(1, 1.5, 6),
                      'phase': [{'freq_hz': 10, 'phase_deg': 0}]} for c in MSINE_CONTROLS],
        'drives': [{'channel': d, 'ceiling_vpk': 2, 'abort_vpk': 3} for d in MSINE_DRIVES],
    },
    'phase_specified': True,
    'test': {'kind': 'sweep', 'band_hz': [20, 400], 'rate': {'law': 'log', 'oct_per_min': 2},
             'start_hz': 20, 'direction': 'up', 'end': {'sweeps': 4, 'duration_s': None}},
    'acquisition': {'fs_hz': None, 'tick_ms': 10},
    'schedule': {'mode': 'auto', 'levels_db': [-12, -6, 0], 'start_db': -12,
                 'per_level': {'sweeps': 1}, 'full_level': {'sweeps': 2}},
    'identification': {'level_db': -20, 'resolution_hz': 0.25, 'frames': None,
                       'trust_coherence': 0.5, 'gate_coherence': 0.5, 'review': True},
    'control': {'tracking': {'kind': 'proportional', 'pct': 10, 'max_hz': 100},
                'law': {'id': 'matrix', 'params': {'carry': 0.67}},
                'law_budget': 0.25, 'law_misses': 3, 'max_step_db': 1,
                'max_rise_db_per_s': 240, 'rotation_cap_deg': None, 'divergence_s': 1,
                'abort_ticks': 3},
    'requests': {'honour': False, 'max_hold_s': 2, 'min_slow_factor': 0.1},
    'limits': {'kinematic_monitor': True,
               'channels': [{'channel': c, 'profile': _msine_profile(3, 1.5, 3, 'Article bound')}
                            for c in MSINE_LIMITS],
               'notch': {'smoothing_ticks': 3, 'release_ramp_db_per_s': 10,
                         'release_hysteresis_db': 1, 'near_bound_db': 3}},
    'feasibility': None,
    'operator': 'A. Operator', 'article': 'Bracket, serial 7', 'notes': '',
    'specification': {'document': 'Test procedure 12', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': [],
}

MSINE_IDENTIFICATION = {
    'level_db': -20, 'measured_level_db': -17.5, 'realizations': 24, 'line_spacing_hz': 0.25,
    'duration_s': 200, 'drive_vrms': [0.0625, 0.0625, 0.0625, 0.0625],
    'coherence_mean': [0.9921, 0.9844, 0.9922, 0.9766], 'limit_coherence_mean': [0.9609, 0.9531],
    'trusted_frac': 0.9688, 'condition_max': 12.5, 'lag_frames': 266, 'gate_coherence': 0.5,
    'passed': True,
}

MSINE_REVIEW = {
    'resonances': [{'freq_hz': 40.5, 'bandwidth_hz': 0.81, 'time_constants': 1.25,
                    'flagged': True},
                   {'freq_hz': 230, 'bandwidth_hz': 9.2, 'time_constants': 8.5,
                    'flagged': False}],
    'limits': [{'channel': 5, 'description': 'Bracket', 'mark': 'limiting',
                'words': 'Limit will be active from 230 to 240 Hz: it holds the drive down on 2 '
                         'lines, by up to 3.5 dB'}],
    'acknowledged': None,
}

MSINE_RECORD = {'folder': '/home/operator/Hertzforge_Data/20261117-140000_mimo_sine_msine-0002',
                'streams': 'on', 'problem': None}



_MSINE_GRID = {'fs_hz': 16384, 'tick_frames': 164, 'tick_s': 0.0100098, 'actual': False}
_MSINE_FEAS = {'verdict': 'not_evaluated',
               'message': 'No shaker was given, so the references were not checked against '
                          'shaker ratings and the kinematic monitor is off.'}
_MSINE_LAW_PARAMS = {'carry': 0.67, 'gain_rule': 'loop_speed', 'fixed_gain': 0.5,
                     'delay_estimate': 'largest', 'regularization': 0.001, 'model': 'modal',
                     'smoothing_lines': 8, 'free_phase': 'in_phase',
                     'carry_outside_model': False}
_MSINE_SHAPES = ['square', 'more_controls_than_drives', 'fewer_controls_than_drives']

MSINE_DERIVED = {
    'band_hz': [20, 400], 'shape': 'square', 'controls': 4, 'drives': 4, 'limits': 2,
    'grid': _MSINE_GRID,
    'profiles': [{'crossovers': [], 'peak_accel_g': 1, 'peak_velocity_ips': 3.072,
                  'peak_disp_pp_in': 0.0489, 'channel': c} for c in MSINE_CONTROLS],
    'test_s': 518.6, 'identification_s': 200, 'call_budget_s': 0.0025024,
    'stop_ramp_db_per_s': 120, 'safe_stop_s': 1.05,
    'tracking': {'verdict': 'ok', 'ratio': 0.00361, 'at_hz': None, 'message': None},
    'law': {'id': 'matrix', 'name': 'matrix', 'version': '0.1.0', 'sha256': None,
            'shapes': _MSINE_SHAPES, 'test_types': ['sweep', 'dwell', 'stepped'],
            'amplitude_only': True},
    'feasibility': _MSINE_FEAS,
}


def _msine_state(**over):
    """A MIMO Sine state object, configured unless `over` says otherwise."""
    state = {
        'run_id': 'msine-0002', 'state': 'configured', 'phase': 'idle',
        'title': MSINE_CONFIG['title'], 'source': 'SIM',
        'station': {'kind': 'sim', 'class': 'sim', 'devices': [],
                    'structure': 'sine-base-article-6x4'},
        'grid': _MSINE_GRID, 'clock': None, 'test': 'sweep', 'shape': 'square',
        'phase_specified': True, 'mode': 'auto', 'levels_db': [-12, -6, 0], 'level_db': None,
        'rung': None, 'frequency_hz': None, 'direction': None, 'sweeps': {'done': 0, 'of': 4},
        'steps': None, 'held': False, 'request_held': False, 'elapsed_s': None,
        'at_level_s': None, 'remaining_s': None, 'alarm': False, 'notch': False,
        'notch_scale': 1, 'identification': None, 'identification_s': None, 'review': None,
        'law': {'id': 'matrix', 'name': 'matrix', 'version': '0.1.0', 'sha256': None,
                'params': _MSINE_LAW_PARAMS, 'misses': 0, 'capped_ticks': 0,
                'over_ceiling': 0, 'rotation_max_deg': 0,
                'requests': {'asked': 0, 'granted': 0}},
        'feasibility': _MSINE_FEAS, 'end': None, 'record': None,
    }
    state.update(over)
    return state


_MSINE_ACTUAL = {**_MSINE_GRID, 'actual': True}

MSINE_RUNNING = _msine_state(
    state='running', phase='engaged', grid=_MSINE_ACTUAL, clock='shared', level_db=-6,
    rung=1, frequency_hz=97.25, direction='up', sweeps={'done': 1, 'of': 4}, elapsed_s=81.25,
    at_level_s=12, remaining_s=437.4, notch=True, notch_scale=0.75,
    identification=MSINE_IDENTIFICATION, identification_s=42.3, review=MSINE_REVIEW,
    law={'id': 'matrix', 'name': 'matrix', 'version': '0.1.0', 'sha256': None,
         'params': _MSINE_LAW_PARAMS, 'misses': 0, 'capped_ticks': 3, 'over_ceiling': 1,
         'rotation_max_deg': 4.25, 'requests': {'asked': 0, 'granted': 0}},
    record=MSINE_RECORD)

MSINE_REVIEW_STATE = _msine_state(
    state='review', phase='awaiting_review', grid=_MSINE_ACTUAL, clock='shared',
    identification=MSINE_IDENTIFICATION, identification_s=42.3, review=MSINE_REVIEW, record=MSINE_RECORD)

MSINE_SUBSCRIBE_PLOTS = [
    {'id': 'ctl', 'quantity': 'control', 'channels': [1, 2]},
    {'id': 'ph', 'quantity': 'phase', 'channels': [1]},
    {'id': 'err', 'quantity': 'control_error', 'channels': 'all'},
    {'id': 'lim', 'quantity': 'limit', 'channels': 'all'},
    {'id': 'drv', 'quantity': 'drive'},
    {'id': 'dph', 'quantity': 'drive_phase'},
    {'id': 'run', 'quantity': 'readings'},
    {'id': 't', 'quantity': 'time', 'channels': [1, 5], 'points': 2048},
    {'id': 'id', 'quantity': 'identification'},
    {'id': 'law', 'quantity': 'law'},
]
MSINE_QUANTITIES = ['control', 'control_error', 'phase', 'limit', 'drive', 'drive_phase', 'readings',
                    'time', 'identification', 'law']

# The running run's figures: three points of the sweep grid, the third not
# reached; per control its amplitude, phase, reference, reference phase, error
# and notch depth; per limit channel its amplitude and bound; per drive its
# amplitude and phase; the two readings.
_MSINE_F = [100.0, 200.0, 400.0]
_MSINE_REACHED = _MSINE_F[:2]


def _msine_ctl_points(k):
    a = 0.5 + 0.0625 * k
    return {'amp': [a, a * 2], 'phase': [-12.5, -15.0], 'ref': [0.5, 0.5],
            'ref_phase': [-10.0, -10.0], 'err': [0.25, -0.5], 'notch': [0.0, 0.0]}


_MSINE_LIMIT_POINTS = [{'amp': [1.25, 2.5], 'bound': [3.0, 3.0]},
                       {'amp': [1.5, 2.75], 'bound': [3.0, 3.0]}]
_MSINE_DRIVE_POINTS = [{'amp': [0.25 + 0.125 * k, 0.5], 'phase': [33.0, 30.0]}
                       for k in range(4)]
_MSINE_READINGS = {'opp': [1.0625, 1.125], 'share': [0.3125, 0.375]}
_MSINE_LOG_X = _axis('Frequency', 'Hz', 'log')


# Each control's alarm (1.5 dB) and abort (6 dB) bands: name, role and dB from its reference.
_MSINE_BANDS = [('Alarm high', 'tolerance', 1.5), ('Alarm low', 'tolerance', -1.5),
                ('Abort high', 'abort', 6.0), ('Abort low', 'abort', -6.0)]


def _past_abort(x, series):
    """The `over` and `under` regions the control service sends with a plot whose one
    measured curve has lines past its abort lines: each run of neighboring lines on one side,
    from the midpoint before its first line to the midpoint after its last (an end line to its
    own frequency)."""
    measured = [v for _, r, v in series if r == 'measured']
    high = [v for n, r, v in series if r == 'abort' and n == 'Abort high']
    low = [v for n, r, v in series if r == 'abort' and n == 'Abort low']
    if len(measured) != 1:
        return []
    y, n = measured[0], len(x)
    side = [1 if high and y[i] > high[0][i] else -1 if low and y[i] < low[0][i] else 0
            for i in range(n)]
    out, i = [], 0
    while i < n:
        if not side[i]:
            i += 1
            continue
        start = i
        while i + 1 < n and side[i + 1] == side[i]:
            i += 1
        x0 = 0.5 * (x[start - 1] + x[start]) if start > 0 else x[start]
        x1 = 0.5 * (x[i] + x[i + 1]) if i + 1 < n else x[i]
        if x1 > x0:
            out.append({'x0': x0, 'x1': x1, 'kind': 'over' if side[i] > 0 else 'under'})
        i += 1
    return out


def _msine_spec(a, title, y, series):
    view = _spectrum(title, _MSINE_LOG_X, y,
                     [a.series(n, r, _MSINE_REACHED, v) for n, r, v in series], 'frequency')
    regions = _past_abort(list(_MSINE_REACHED), series)
    return {**view, 'regions': regions} if regions else view


def _msine_pass_views(a, want=None):
    """The views of a pass's figures in the service's order, only those `want` takes."""
    out = []
    ok = (lambda t: True) if want is None else want
    for k, c in enumerate(MSINE_CONTROLS):
        p = _msine_ctl_points(k)
        if ok(f'Control {c}'):
            out.append(_msine_spec(a, f'Control {c}', _axis('Amplitude', 'g', 'log'),
                                   [('Measured', 'measured', p['amp']),
                                    ('Reference', 'reference', p['ref']),
                                    *[(n, r, [x * 10 ** (db / 20) for x in p['ref']])
                                      for n, r, db in _MSINE_BANDS]]))
        if ok(f'Phase {c}'):
            out.append(_msine_spec(a, f'Phase {c}', _axis('Phase', 'deg', 'linear'),
                                   [('Measured', 'measured', p['phase']),
                                    ('Reference', 'reference', p['ref_phase'])]))
        if ok(f'Error {c}'):
            out.append(_msine_spec(a, f'Error {c}', _axis('Error', 'dB', 'linear'),
                                   [('Error', 'measured', p['err']),
                                    ('Notch depth', 'limit', p['notch']),
                                    *[(n, r, [db] * len(p['err'])) for n, r, db in _MSINE_BANDS]]))
    for c, p in zip(MSINE_LIMITS, _MSINE_LIMIT_POINTS):
        if ok(f'Limit {c}'):
            out.append(_msine_spec(a, f'Limit {c}', _axis('Amplitude', 'g', 'log'),
                                   [('Measured', 'measured', p['amp']),
                                    ('Bound', 'limit', p['bound'])]))
    if ok('Drives'):
        out.append(_msine_spec(a, 'Drives', _axis('Drive', 'V', 'log'),
                               [(f'Drive {d}', 'drive', p['amp'])
                                for d, p in zip(MSINE_DRIVES, _MSINE_DRIVE_POINTS)]))
    if ok('Drive phase'):
        out.append(_msine_spec(a, 'Drive phase', _axis('Phase', 'deg', 'linear'),
                               [(f'Drive {d}', 'drive', p['phase'])
                                for d, p in zip(MSINE_DRIVES, _MSINE_DRIVE_POINTS)]))
    if ok('Readings'):
        out.append(_msine_spec(a, 'Readings', _axis('Reading', None, 'linear'),
                               [('Opposition', 'other', _MSINE_READINGS['opp']),
                                ('Largest share', 'other', _MSINE_READINGS['share'])]))
    return out


def _msine_row(label, value, unit, status='info'):
    return {'label': label, 'value': value, 'unit': unit, 'status': status}


MSINE_RUN_READING = {'view': 'reading', 'title': 'Run', 'rows': [
    _msine_row('Frequency', 97.25, 'Hz'), {'label': 'Direction', 'value': 'up', 'unit': None,
                                           'status': 'info'},
    _msine_row('Level', -6.0, 'dB'), _msine_row('Notch', 0.75, None, 'warn'),
    _msine_row('Drive', 0.625, 'V'), _msine_row('Opposition', 1.063, None),
    _msine_row('Largest share', 0.313, None),
    {'label': 'Sweeps', 'value': '1 of 4', 'unit': None, 'status': 'info'},
    _msine_row('Elapsed', 81.3, 's'), _msine_row('Remaining', 437.4, 's')]}

_MSINE_VALUE_KEYS = ['gain', 'group_delay_s', 'condition', 'carried_share', 'rotation_deg',
                     'unseen_share', 'modes_kept', 'candidates_left_out']
_MSINE_VALUE_LABELS = [('Gain', ''), ('Structure delay', 's'), ('Condition', ''),
                       ('Carried share', ''), ('Rotation', 'deg'), ('Unseen share', ''),
                       ('Modes in the model', ''), ('Resonances left out', '')]
_MSINE_VALUES = [0.125, 0, 0, 0, None, None, None, None]

MSINE_LIVE_HEAD = {
    'run_id': 'msine-0002', 'source': 'SIM', 'class': 'sim', 'state': 'running',
    'phase': 'engaged', 'test': 'sweep', 'mode': 'auto', 't_s': 81.25, 'elapsed_s': 81.25,
    'frequency_hz': 97.25, 'direction': 'up', 'sweep_rate_oct_per_min': 2,
    'sweeps': {'done': 1, 'of': 4}, 'steps': None, 'held': False, 'request_held': False,
    'level_db': -6, 'commanded_db': -6, 'notch': True, 'notch_scale': 0.75, 'alarm': False,
    'controls': [{'channel': c, 'description': f'Channel {c}', 'unit': 'g',
                  'amplitude': 0.5 + 0.0625 * k, 'phase_deg': -12.5, 'reference': 0.5,
                  'reference_phase_deg': -10, 'error_db': 0.25, 'phase_error_deg': -2.5,
                  'notch_depth_db': 0, 'overload': False}
                 for k, c in enumerate(MSINE_CONTROLS)],
    'limits': [{'channel': 5, 'description': 'Channel 5', 'unit': 'g', 'amplitude': 1.25,
                'phase_deg': 171, 'bound': 3, 'margin_db': -7.5},
               {'channel': 6, 'description': 'Channel 6', 'unit': 'g', 'amplitude': 1.5,
                'phase_deg': 170, 'bound': 3, 'margin_db': -6}],
    'drives': [{'channel': d, 'vpk': 0.25 + 0.125 * k, 'phase_deg': 33, 'ceiling_vpk': 2}
               for k, d in enumerate(MSINE_DRIVES)],
    'readings': {'opposition_ratio': 1.0625, 'largest_share': 0.3125, 'rotation_deg': 0.75},
    'request': None,
    'law': {'values': dict(zip(_MSINE_VALUE_KEYS, _MSINE_VALUES)), 'misses': 0,
            'capped_ticks': 3, 'faulted': False},
}


def _msine_live_build() -> tuple[dict, dict]:
    a = _Arr()
    controls = []
    for k, c in enumerate(MSINE_CONTROLS):
        p = _msine_ctl_points(k)
        controls.append(a.series(f'Control {c}', 'measured', _MSINE_REACHED, p['amp']))
        controls.append(a.series(f'Reference {c}', 'reference', _MSINE_REACHED, p['ref']))
    views = [
        _spectrum('Controls', _MSINE_LOG_X, _axis('Amplitude', 'g', 'log'), controls,
                  'frequency'),
        _spectrum('Drives', _MSINE_LOG_X, _axis('Drive', 'V', 'log'),
                  [a.series(f'Drive {d}', 'drive', _MSINE_REACHED, p['amp'])
                   for d, p in zip(MSINE_DRIVES, _MSINE_DRIVE_POINTS)], 'frequency'),
        MSINE_RUN_READING,
    ]
    data = {**MSINE_LIVE_HEAD, 'views': views}
    return {'type': 'event', 'topic': 'mimo_sine.live', 'seq': 309, 'data': data}, a.arrays


def _msine_sweep_build() -> tuple[dict, dict]:
    a = _Arr()
    data = {'run_id': 'msine-0002', 'pass': 1, 'level_db': -6, 'direction': 'up',
            'views': _msine_pass_views(a)}
    return {'type': 'event', 'topic': 'mimo_sine.sweep', 'seq': 310, 'data': data}, a.arrays


def _msine_error_view(a):
    series = []
    for k, c in enumerate(MSINE_CONTROLS):
        series.append(a.series(f'Control {c}', 'measured', _MSINE_REACHED,
                               _msine_ctl_points(k)['err']))
    series.append(a.series('Target', 'reference', _MSINE_REACHED, [0.0] * len(_MSINE_REACHED)))
    # Every control shares its bands: drawn once.
    series += [a.series(n, r, _MSINE_REACHED, [db] * len(_MSINE_REACHED))
               for n, r, db in _MSINE_BANDS]
    return _spectrum('Control Error', _MSINE_LOG_X, _axis('Error', 'dB', 'linear'), series, 'frequency')


def _msine_ident_views(a):
    """The identification plot of control 1: its gain and phase from every drive, every
    row's coherence, on the identification's grid (empty in the golden: the figures are
    the identification's, drawn once it is there)."""
    return []


MSINE_LAW_READING = {'view': 'reading', 'title': 'Law', 'rows': [
    *[_msine_row(label, v, unit if unit else None)
      for (label, unit), v in zip(_MSINE_VALUE_LABELS, _MSINE_VALUES)],
    _msine_row('Unusable calls in a row', 0.0, None),
    _msine_row('Ticks a cap bound', 3.0, None),
    _msine_row('Largest rotation', 4.25, 'deg'),
    {'label': 'Requests', 'value': '0 made, 0 granted', 'unit': None, 'status': 'info'}]}


def _msine_data_build() -> tuple[dict, dict]:
    a = _Arr()
    plots = [
        {'id': 'ctl', 'quantity': 'control', 'channels': [1, 2],
         'views': _msine_pass_views(a, lambda t: t in ('Control 1', 'Control 2'))},
        {'id': 'ph', 'quantity': 'phase', 'channels': [1],
         'views': _msine_pass_views(a, lambda t: t == 'Phase 1')},
        {'id': 'err', 'quantity': 'control_error', 'channels': MSINE_CONTROLS,
         'views': [_msine_error_view(a)]},
        {'id': 'lim', 'quantity': 'limit', 'channels': MSINE_LIMITS,
         'views': _msine_pass_views(a, lambda t: t.startswith('Limit '))},
        {'id': 'drv', 'quantity': 'drive', 'channels': None,
         'views': _msine_pass_views(a, lambda t: t == 'Drives')},
        {'id': 'dph', 'quantity': 'drive_phase', 'channels': None,
         'views': _msine_pass_views(a, lambda t: t == 'Drive phase')},
        {'id': 'run', 'quantity': 'readings', 'channels': None,
         'views': [*_msine_pass_views(a, lambda t: t == 'Readings'), MSINE_RUN_READING]},
        {'id': 't', 'quantity': 'time', 'channels': [], 'views': []},
        {'id': 'id', 'quantity': 'identification', 'channels': 1, 'views': _msine_ident_views(a)},
        {'id': 'law', 'quantity': 'law', 'channels': None, 'views': [MSINE_LAW_READING]},
    ]
    data = {**MSINE_LIVE_HEAD, 'plots': plots}
    return {'type': 'event', 'topic': 'mimo_sine.data', 'seq': 311, 'data': data}, a.arrays


MSINE_TEXT_GOLDENS = {
    'request_mimo_sine_configure': {
        'type': 'request', 'id': 81, 'method': 'mimo_sine.configure',
        'params': {'config': MSINE_CONFIG},
    },
    'response_mimo_sine_configure': {
        'type': 'response', 'id': 81,
        'result': {'state': _msine_state(), 'derived': MSINE_DERIVED, 'warnings': []},
    },
    'request_mimo_sine_start': {'type': 'request', 'id': 82, 'method': 'mimo_sine.start',
                                'params': {}},
    'request_mimo_sine_proceed': {
        'type': 'request', 'id': 83, 'method': 'mimo_sine.proceed',
        'params': {'acknowledge': 'The 40 Hz resonance is flagged; the sweep stays at 2 oct/min.'},
    },
    'response_mimo_sine_state': {'type': 'response', 'id': 84, 'result': MSINE_RUNNING},
    'event_mimo_sine_state': {'type': 'event', 'topic': 'mimo_sine.state', 'seq': 305,
                              'data': MSINE_REVIEW_STATE},
    'request_mimo_sine_level': {'type': 'request', 'id': 85, 'method': 'mimo_sine.level',
                                'params': {'delta_db': -3}},
    'request_mimo_sine_goto': {'type': 'request', 'id': 86, 'method': 'mimo_sine.goto',
                               'params': {'hz': 120}},
    'request_mimo_sine_jog': {'type': 'request', 'id': 87, 'method': 'mimo_sine.jog',
                              'params': {'delta_hz': 5}},
    'request_mimo_sine_subscribe': {
        'type': 'request', 'id': 88, 'method': 'mimo_sine.subscribe',
        'params': {'rate_hz': 2, 'plots': MSINE_SUBSCRIBE_PLOTS},
    },
    'response_mimo_sine_subscribe': {
        'type': 'response', 'id': 88,
        'result': {'default': False, 'rate_hz': 2,
                   'plots': [{**p, 'channels': 'all'}
                             if p['quantity'] == 'identification' else p
                             for p in MSINE_SUBSCRIBE_PLOTS],
                   'quantities': MSINE_QUANTITIES},
    },
    'response_error_mimo_sine_config_invalid': {
        'type': 'response', 'id': 89,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 3 errors.',
                  'detail': {'errors': [
                      {'reason': 'abort_below_ceiling', 'field': 'channels.drives[1].abort_vpk',
                       'message': "Drive 8's abort of 1 V is not above its ceiling of 2 V and "
                                  'at most 10 V.'},
                      {'reason': 'law_test_type_not_accepted', 'field': 'control.law.id',
                       'message': 'secant does not accept a sweep; it accepts dwell.'},
                      {'reason': 'law_param_invalid', 'field': 'control.law.params.carry',
                       'message': "secant's Carry along frequency is one of factor, plain."}],
                      'warnings': []}},
    },
    'response_error_mimo_sine_reverse': {
        'type': 'response', 'id': 90,
        'error': {'code': 'refused', 'reason': 'reverse_not_available',
                  'message': "A MIMO Sine sweep turns only at the band's edges; go to a "
                             'frequency, or stop and start a sweep in the other direction.'},
    },
    'response_error_mimo_sine_not_a_sweep': {
        'type': 'response', 'id': 91,
        'error': {'code': 'refused', 'reason': 'not_a_sweep',
                  'message': 'A go to applies to a sweep; this test is a dwell.',
                  'detail': {'test': 'dwell'}},
    },
    'event_mimo_sine_log': {
        'type': 'event', 'topic': 'mimo_sine.log', 'seq': 306,
        'data': {'run_id': 'msine-0002', 'entries': [
            {'seq': 14, 'at_unix': 1794240081.25, 'kind': 'notch',
             'text': 'the limit channels hold the reference down to 0.75 of it at 97.25 Hz'},
            {'seq': 15, 'at_unix': 1794240081.5, 'kind': 'request',
             'text': 'the law asks to slow the sweep at 98.1 Hz; not honoured'}]},
    },
    'event_mimo_sine_report': {
        'type': 'event', 'topic': 'mimo_sine.report', 'seq': 320,
        'data': {'report': {
            'run_id': 'msine-0002', 'title': MSINE_CONFIG['title'], 'source': 'SIM',
            'grid': _MSINE_ACTUAL, 'test': 'sweep', 'shape': 'square', 'phase_specified': True,
            'law': {'id': 'matrix', 'name': 'matrix', 'version': '0.1.0', 'sha256': None,
                    'params': _MSINE_LAW_PARAMS},
            'levels_db': [-12, -6, 0],
            'controls': [{'channel': c, 'worst_error_db': 1.25, 'worst_error_hz': 40.5,
                          'worst_phase_error_deg': 6.5, 'alarm_s': 0.5,
                          'notch_depth_max_db': 2.5} for c in MSINE_CONTROLS],
            'limits': [{'channel': c, 'worst_margin_db': -0.5, 'worst_margin_hz': 230,
                        'notched_s': 3.25} for c in MSINE_LIMITS],
            'drives': [{'channel': d, 'vpk_max': 1.5, 'vpk_max_hz': 40.5, 'ceiling_vpk': 2,
                        'over_ceiling_ticks': 0} for d in MSINE_DRIVES],
            'readings': {'opposition_ratio_max': 1.25, 'largest_share_max': 0.5},
            'requests': {'asked': 0, 'granted': 0, 'held_s': 0},
            'identification': MSINE_IDENTIFICATION,
            'end': {'outcome': 'completed',
                    'message': 'Test complete: the schedule ran its 518.6 s of test time and '
                               'every drive ramped down with the controlled stop.',
                    'at_s': 518.6, 'level_db': 0, 'at_hz': 400, 'ramp_s': 1, 'trip': None}}},
    },
}



# Playback's drive files, by path on the analysis service: what a file holds,
# the chosen signals written as a native drive folder (the golden folder
# schema/golden/drive/basic/, which this conversion reproduces byte for byte),
# its ends fixed into a new folder, and a refusal by name
_DRIVE_CSV = '/Users/someone/tests/bracket/drive.csv'
_DRIVE_FOLDER = '/Users/someone/Hertzforge_Data/drives/drive'
_DRIVE_SHA256 = '2a29d5610d601b53e3cb03dc8b9c1f98236011e715d80c26e727b619fa8c0540'
_DRIVE_SIDECAR = {
    'format': 'hertzforge-drive', 'version': 1, 'rate_hz': 1000.0, 'samples': 401,
    'channels': [{'name': 'Drive 1', 'unit': 'V', 'source': 'column:2'},
                 {'name': 'Drive 2', 'unit': 'V', 'source': 'column:3'}],
    'sha256': _DRIVE_SHA256,
    'source': {'path': _DRIVE_CSV,
               'sha256': '08877c766433531155806dc91f8f69e27cb49110d6a8f0950b0b331601011594',
               'format': 'delimited',
               'selections': [{'signal': 'column:2', 'name': 'Drive 1'},
                              {'signal': 'column:3', 'name': 'Drive 2'}]},
    'fixes': [], 'tool': 'hertzforge 0.0.0', 'created_utc': '2026-11-15T00:00:00Z'}
_DRIVE_FIXED_CHANNELS = [
    {'name': 'Drive 1', 'a': -1.21109e-05, 'b': 5.18104e-18, 'rms_before': 0.216236,
     'rms_after': 0.216236,
     'before': {'start': 0.0, 'end': 0.0, 'peak': 0.5, 'velocity_end': 2.09664e-10,
                'velocity_peak': 0.00395868, 'displacement_end': 4.19328e-11,
                'displacement_peak': 3.31033e-05},
     'after': {'start': 0.0, 'end': 0.0, 'peak': 0.500012, 'velocity_end': -5.75779e-19,
               'velocity_peak': 0.00395884, 'displacement_end': -2.43797e-19,
               'displacement_peak': 3.3292e-05}},
    {'name': 'Drive 2', 'a': 6.42086e-07, 'b': -6.40497e-18, 'rms_before': 0.108118,
     'rms_after': 0.108118,
     'before': {'start': 0.0, 'end': 0.0, 'peak': 0.25, 'velocity_end': -2.54349e-11,
                'velocity_peak': 0.000788997, 'displacement_end': -5.08699e-12,
                'displacement_peak': 2.51054e-06},
     'after': {'start': 0.0, 'end': 0.0, 'peak': 0.249999, 'velocity_end': 2.55435e-19,
               'velocity_peak': 0.000788993, 'displacement_end': 6.23621e-20,
               'displacement_peak': 2.5015e-06}}]
DRIVE_TEXT_GOLDENS = {
    'request_drive_inspect': {
        'type': 'request', 'id': 61, 'method': 'drive.inspect', 'params': {'path': _DRIVE_CSV},
    },
    'response_drive_inspect': {
        'type': 'response', 'id': 61,
        'result': {
            'source': {'path': _DRIVE_CSV, 'format': 'delimited'},
            'signals': [
                {'key': 'column:2', 'name': 'Drive 1', 'samples': 401, 'rate_hz': 1000.0,
                 'unit': 'V', 'where': 'column 2', 'problem': None},
                {'key': 'column:3', 'name': 'Drive 2', 'samples': 401, 'rate_hz': 1000.0,
                 'unit': 'V', 'where': 'column 3', 'problem': None}],
            'rate_hz': 1000.0, 'notes': []},
    },
    'request_drive_convert': {
        'type': 'request', 'id': 62, 'method': 'drive.convert',
        'params': {'path': _DRIVE_CSV, 'selections': ['column:2', 'column:3']},
    },
    'response_drive_convert': {
        'type': 'response', 'id': 62,
        'result': {'folder': _DRIVE_FOLDER, 'drive': _DRIVE_SIDECAR, 'notes': []},
    },
    'request_drive_fix_ends': {
        'type': 'request', 'id': 63, 'method': 'drive.fix_ends',
        'params': {'folder': _DRIVE_FOLDER},
    },
    'response_drive_fix_ends': {
        'type': 'response', 'id': 63,
        'result': {
            'folder': _DRIVE_FOLDER + '-fixed',
            'drive': {**_DRIVE_SIDECAR, 'sha256': (
                'b5cea183468e5b7fa1b59683ef00f773a0f45847f7ef2350aa3aa5c0df84d210'),
                'fixes': [{
                    'kind': 'fix_ends', 'from': {'folder': _DRIVE_FOLDER, 'sha256': _DRIVE_SHA256},
                    'taper_s': 0.01, 'taper_samples': 10,
                    'correction': ('c(t) = a sin(pi t / T) + b sin(2 pi t / T), '
                                   'T = (samples - 1) / rate_hz'),
                    'channels': [{k: c[k] for k in ('name', 'a', 'b', 'rms_before',
                                                    'rms_after')}
                                 for c in _DRIVE_FIXED_CHANNELS]}]},
            'from': {'folder': _DRIVE_FOLDER, 'sha256': _DRIVE_SHA256},
            'taper_s': 0.01, 'taper_samples': 10, 'channels': _DRIVE_FIXED_CHANNELS},
    },
    'request_drive_convert_unequal': {
        'type': 'request', 'id': 64, 'method': 'drive.convert',
        'params': {'path': '/Users/someone/tests/bracket/drives.npz',
                   'selections': ['array:a', {'signal': 'array:b', 'name': 'Shaker 2'}],
                   'rate_hz': 1000.0},
    },
    'response_error_drive_refused': {
        'type': 'response', 'id': 64,
        'error': {'code': 'refused',
                  'message': ('the drives differ in length (a has 401, Shaker 2 has 397 '
                              'samples); every drive plays the same number of samples')},
    },
}



# ---- Article models ---------------------------------------------------------------

_MODEL_FOLDER = '/Users/someone/tests/bracket/model'


def _article_model_summary() -> dict:
    """What `article_model.read` answers for the golden model
    (`make_golden_article_model.py` writes it, and is run first)."""
    model = json.loads((HERE / 'article_model' / 'model.json').read_text(encoding='utf-8'))
    lines, drives = model['grid']['band'][1] - model['grid']['band'][0], 2
    # level 0 measured both directions of every line; level 1 one, and carries the other
    directions = [{'measured': lines * drives, 'carried': 0, 'unknown': 0},
                  {'measured': lines, 'carried': lines, 'unknown': 0}]
    return {
        'path': _MODEL_FOLDER, 'content_hash': model['content_hash'], 'verified': True,
        'ignored': [], 'design': model['identity']['design'], 'unit': model['identity']['unit'],
        'channels': model['identity']['setup']['channels'],
        'station': model['identity']['setup']['station'],
        'declared': model['identity']['setup']['declared'],
        'made_words': 'By Model Finder, on the simulator',
        'measured_words': '2026-12-23 04:26 UTC',
        **{key: model[key] for key in ('provenance', 'grid', 'storage', 'level_reference')},
        'levels': [{'level': i, 'kind': level['signal']['kind'],
                    **{key: level[key] for key in ('reached', 'asked_db', 'drive_rms_v',
                                                   'time_at_level_s', 'time_basis', 'resonances')
                       if key in level},
                    'directions': directions[i]} for i, level in enumerate(model['levels'])],
        'highest_level': 1, 'validity': model['validity']}


_MODEL_LEDGER = '/Users/someone/tests/bracket/checks.json'


def _model_ledger() -> dict:
    """The golden check ledger, written as the golden model is."""
    return json.loads((HERE / 'model_ledger.json').read_text(encoding='utf-8'))


_MODEL_HEAD = {'content_hash': _model_ledger()['model'], 'source': 'SIM'}


def _article_model_resonances() -> dict:
    """The golden model's one resonance, 96 Hz at the first level and 94 Hz at the second."""
    levels = json.loads((HERE / 'article_model' / 'model.json').read_text(
        encoding='utf-8'))['levels']
    reached = [level['reached']['overall_db'] for level in levels]
    change = {'f_hz': -2.0, 'f_percent': 100.0 * (94.0 / 96.0 - 1.0),
              'told_percent': None, 'changed': None, 'damping_ratio': 0.085 - 0.08}
    return {**_MODEL_HEAD, 'made': True,
            'levels': [{'level': i, 'reached_db': db, 'state': 'found'}
                       for i, db in enumerate(reached)],
            'tracks': [{'mode': 1, 'points': [
                {'level': 0, 'reached_db': reached[0], 'f_hz': 96.0, 'damping_ratio': 0.08,
                 'change': None},
                {'level': 1, 'reached_db': reached[1], 'f_hz': 94.0, 'damping_ratio': 0.085,
                 'change': change}], 'missing': [], 'whole': change}]}


def _article_model_exposure() -> dict:
    """The golden model's two levels, its second opening survey and its closing one, which no
    level holds: 4.125 s each."""
    model = json.loads((HERE / 'article_model' / 'model.json').read_text(encoding='utf-8'))
    rows = [{'what': 'level', 'level': i, 'time_at_level_s': 4.125, 'lower_bound': False,
             'kind': level['signal']['kind'], 'asked_db': level.get('asked_db'),
             'reached_db': level['reached']['overall_db'], 'statistic': 'band_rms',
             'gauges': level['reached']['gauges'], 'drive_rms_v': level['drive_rms_v']}
            for i, level in enumerate(model['levels'])]
    rows += [{'what': what, 'level': 0, 'time_at_level_s': 4.125, 'lower_bound': False}
             for what in ('opening', 'closing')]
    return {**_MODEL_HEAD, 'rows': rows, 'total_s': 16.5, 'lower_bound': False,
            'level_reference': model['level_reference']}


def _article_model_directions() -> dict:
    """The golden model's 20 lines, 24 to 176 Hz: level 0 drives both directions, level 1 one."""
    model = json.loads((HERE / 'article_model' / 'model.json').read_text(encoding='utf-8'))
    measured = {'measured': 20, 'carried': [], 'unknown': 0}
    carried = {'measured': 0, 'carried': [{'level': 0, 'lines': 20}], 'unknown': 0}
    return {**_MODEL_HEAD, 'levels': [
        {'level': i, 'reached_db': level['reached']['overall_db'], 'lines': 20,
         'strengths': [measured, (measured, carried)[i]],
         'spans': [{'low_hz': 24.0, 'high_hz': 176.0, 'sources': [i, 0]}]}
        for i, level in enumerate(model['levels'])]}


def _article_model_timeline() -> dict:
    """The golden ledger's four checks in words."""
    said = [
        ('2026-12-23 04:26 UTC', 'Opening Survey, Repeated', 'Same unit and setup', 'Current',
         'Recorded', ['The worst third-octave band differs by 2.1%, at 100 Hz.',
                      'The gates are 6.3% and 14.7%.']),
        ('2026-12-23 04:27 UTC', 'Closing Survey', 'Same unit and setup', 'Current',
         'Recorded', ['The worst third-octave band differs by 2.5%, at 100 Hz.',
                      'The gates are 6.3% and 14.7%.']),
        ('2026-12-24 04:26 UTC', 'Before a Test', 'Same unit and setup', 'Drifted',
         'The test ran its own level ladder', [
             'The worst third-octave band differs by 9.0%, at 100 Hz.',
             'The worst gauge by itself, channel 3, differs by 12.0%, at 100 Hz.',
             'The gates are 6.3% and 14.7%.',
             'Resonance 1 went from 96 to 95.4 Hz (-0.62%).',
             ('A resonance moved: the article or its fixture (channel 1 at 201Z+, channel 3 at '
              '103Y+; resonance 1).'),
             'A gauge could be judged on too few lines (channel 2 at 102X+).',
             'The change is in one third-octave band, at 100 Hz.']),
        ('2026-12-25 04:26 UTC', 'Before a Test', 'Another unit', 'Compared Only',
         'The test ran its own level ladder', [
             'The worst third-octave band differs by 19.0%, at 100 Hz.',
             'The gates are 6.3% and 14.7%.', 'A resonance appeared at 150 Hz.',
             'A resonance appeared: the article or its fixture.'])]
    checks = []
    for entry, (when, kind, setup, verdict, action, found) in zip(
            _model_ledger()['entries'], said, strict=True):
        reading = entry['reading']
        checks.append({
            'seq': entry['seq'], 'time': entry['time'], 'when': when, 'kind': entry['kind'],
            'kind_words': kind, 'source': 'SIM', 'run': entry['run'], 'setup': entry['setup'],
            'setup_words': setup, 'unit_serial': entry['checked']['unit_serial'],
            'declared_by': None, 'verdict': entry['verdict'], 'verdict_words': verdict,
            'found': found, 'action': entry['action']['kind'], 'action_words': action,
            'child_model': entry['action'].get('child_model'), 'person': None, 'note': None,
            'reading': {'worst_third_octave': reading['worst_third_octave'],
                        'worst_gauge': reading.get('worst_gauge'),
                        'whole_band_median': reading['whole_band_median'],
                        'current_below': 0.063, 'changed_above': 0.147}})
    return {**_MODEL_HEAD, 'newer': False, 'verdict': 'drifted', 'verdict_words': 'Drifted',
            'own': 3, 'checks': checks, 'used': [], 'copies': []}


ARTICLE_MODEL_TEXT_GOLDENS = {
    'request_article_model_read': {
        'type': 'request', 'id': 65, 'method': 'article_model.read',
        'params': {'path': _MODEL_FOLDER},
    },
    'response_article_model_read': {
        'type': 'response', 'id': 65, 'result': _article_model_summary(),
    },
    'request_article_model_response': {
        'type': 'request', 'id': 66, 'method': 'article_model.response',
        'params': {'path': _MODEL_FOLDER, 'overall_db': -6.0, 'gauges': [1, 3], 'drives': [4]},
    },
    'request_article_model_convert': {
        'type': 'request', 'id': 67, 'method': 'article_model.convert',
        'params': {'path': '/Users/someone/tests/bracket/identification',
                   'folder': '/Users/someone/tests/bracket/run', 'out': _MODEL_FOLDER,
                   'serial': '001'},
    },
    'request_article_model_simulate': {
        'type': 'request', 'id': 68, 'method': 'article_model.simulate',
        'params': {'path': '/Users/someone/tests/bracket/structure.json', 'out': _MODEL_FOLDER,
                   'sample_rate_hz': 4096.0, 'frame_length': 4096, 'band_hz': [20.0, 1000.0],
                   'levels_db': [-12.0, -6.0, 0.0], 'reference_rms': [2.0], 'controls': [1]},
    },
    'request_article_model_ledger': {
        'type': 'request', 'id': 69, 'method': 'article_model.ledger',
        'params': {'path': _MODEL_LEDGER, 'model': _model_ledger()['model']},
    },
    'response_article_model_ledger': {
        'type': 'response', 'id': 69,
        'result': {'path': _MODEL_LEDGER, 'model': _model_ledger()['model'], 'newer': False,
                   'verdict': 'drifted', 'own': 3, 'entries': _model_ledger()['entries']},
    },
    'request_article_model_verdict': {
        'type': 'request', 'id': 70, 'method': 'article_model.verdict',
        'params': {'path': _MODEL_LEDGER},
    },
    # the last entry is about another unit, so the one before it is the model's own
    'response_article_model_verdict': {
        'type': 'response', 'id': 70,
        'result': {'path': _MODEL_LEDGER, 'model': _model_ledger()['model'], 'newer': False,
                   'verdict': 'drifted', 'entry': _model_ledger()['entries'][2], 'checks': 4},
    },
    'request_article_model_levels': {
        'type': 'request', 'id': 71, 'method': 'article_model.levels',
        'params': {'object': 'Article Model', 'gauge': 3, 'drive': 4},
    },
    'request_article_model_resonances': {
        'type': 'request', 'id': 72, 'method': 'article_model.resonances',
        'params': {'object': 'Article Model'},
    },
    'response_article_model_resonances': {
        'type': 'response', 'id': 72, 'result': _article_model_resonances(),
    },
    'request_article_model_exposure': {
        'type': 'request', 'id': 73, 'method': 'article_model.exposure',
        'params': {'object': 'Article Model'},
    },
    'response_article_model_exposure': {
        'type': 'response', 'id': 73, 'result': _article_model_exposure(),
    },
    'request_article_model_directions': {
        'type': 'request', 'id': 74, 'method': 'article_model.directions',
        'params': {'object': 'Article Model'},
    },
    'response_article_model_directions': {
        'type': 'response', 'id': 74, 'result': _article_model_directions(),
    },
    'request_article_model_timeline': {
        'type': 'request', 'id': 75, 'method': 'article_model.timeline',
        'params': {'path': _MODEL_FOLDER, 'ledger': _MODEL_LEDGER},
    },
    'response_article_model_timeline': {
        'type': 'response', 'id': 75, 'result': _article_model_timeline(),
    },
    'response_error_article_model_refused': {
        'type': 'response', 'id': 67,
        'error': {'code': 'refused',
                  'message': (f'{_MODEL_FOLDER} already holds an article model, and a model is '
                              'never written over')},
    },
}


# ---- Playback ---------------------------------------------------------------------

PLAYBACK_SHA = 'f666797717864a172ae04b75aba761c0a6745264592de24a0241f9bd22819f02'
PLAYBACK_CONFIG = {
    'title': 'Golden Playback',
    'drive': {'folder': '/home/operator/Hertzforge_Data/drives/burst', 'sha256': PLAYBACK_SHA},
    'map': [2], 'level_db': -6, 'ceiling_v': 1, 'pre_roll_s': 0.125, 'post_roll_s': 0.125,
    'capture': {'run_name': 'playback'},
    'operator': 'A. Operator', 'article': 'Bracket, SN 0042', 'notes': '',
    'specification': {'document': 'Test procedure', 'clause': '4.2'},
    'record': {'streams': True},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '3'}],
}

#: `playback.state` while the file plays: halfway through the golden burst.
PLAYBACK_RUNNING = {
    'run_id': 'playback-0002', 'state': 'running', 'phase': 'playing',
    'title': 'Golden Playback', 'source': 'SIM', 'class': 'sim', 'fs_hz': 2048,
    'drive': {'samples': 1024, 'duration_s': 0.5, 'sha256': PLAYBACK_SHA, 'map': [2]},
    'level_db': -6, 'ceiling_v': 1,
    'rolls': {'pre_frames': 256, 'post_frames': 256},
    'progress': {'played': 512, 'samples': 1024, 'played_s': 0.25, 'fraction': 0.5,
                 'elapsed_s': 0.375, 'buffered_s': 0.25},
    'inputs': [{'index': 1, 'role': 'input', 'unit': 'g', 'description': 'Control'}],
    'drives': [{'index': 2, 'role': 'drive', 'unit': 'V', 'description': 'Drive'}],
    'overloads': [{'channel': 1, 'overload': False}],
    'health': {'engine_ticks': 6, 'worst_tick_ms': 0.25, 'budget_ms': 62.5, 'health_faults': 0,
               'ring_overruns': 0},
    'record': {'folder': '/home/operator/Hertzforge_Data/playback', 'streams': 'on',
               'problem': None},
    'end': None,
}

PLAYBACK_LIVE_INPUT = [0.0, 0.25, -0.5, 0.125, 0.0625, -0.25]
PLAYBACK_LIVE_DRIVE = [0.0, 0.125, -0.25, 0.0625, 0.03125, -0.125]


def _playback_live_build() -> tuple[dict, dict]:
    data = {
        'run_id': 'playback-0002', 'state': 'running', 'phase': 'playing',
        'progress': PLAYBACK_RUNNING['progress'],
        'time': {'rate_hz': 2048, 't0_s': 0.125, 'channels': [
            {'index': 1, 'role': 'input', 'unit': 'g', 'values': {'$array': 'c0'}},
            {'index': 2, 'role': 'drive', 'unit': 'V', 'values': {'$array': 'c1'}},
        ]},
    }
    arrays = {'c0': ('f32', [len(PLAYBACK_LIVE_INPUT)], PLAYBACK_LIVE_INPUT),
              'c1': ('f32', [len(PLAYBACK_LIVE_DRIVE)], PLAYBACK_LIVE_DRIVE)}
    return {'type': 'event', 'topic': 'playback.live', 'seq': 301, 'data': data}, arrays


PLAYBACK_TEXT_GOLDENS = {
    'request_playback_configure': {
        'type': 'request', 'id': 131, 'method': 'playback.configure',
        'params': {'config': PLAYBACK_CONFIG},
    },
    'request_playback_start': {
        'type': 'request', 'id': 132, 'method': 'playback.start', 'params': {},
    },
    'request_playback_log': {
        'type': 'request', 'id': 133, 'method': 'playback.log', 'params': {'since': 4},
    },
    'event_playback_state': {
        'type': 'event', 'topic': 'playback.state', 'seq': 300, 'data': PLAYBACK_RUNNING,
    },
    'response_error_playback_config_invalid': {
        'type': 'response', 'id': 134,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': 'The configuration has 1 error: Drive file channel 0 (drive) peaks '
                             'at 2.000000 V, 1.002374 V at -6 dB, over the drive ceiling of '
                             '1 V.',
                  'detail': {'errors': [
                      {'reason': 'peak_over_ceiling', 'field': 'level_db',
                       'message': 'Drive file channel 0 (drive) peaks at 2.000000 V, 1.002374 V '
                                  'at -6 dB, over the drive ceiling of 1 V.'}],
                      'warnings': []}},
    },
}


# ---- Modal Test -------------------------------------------------------------------

#: The golden impact run's configuration (schema/golden/runs/modal_test/impact_roving/).
MODAL_IMPACT_CONFIG = {
    'title': 'Golden Roving Hammer', 'operator': 'A. Operator', 'article': 'Beam, SN 0007',
    'specification': {'document': 'Test procedure', 'clause': '5.1'},
    'metadata': [{'key': 'run_number', 'label': 'Run Number', 'value': '1'}],
    'mode': 'impact', 'fs_hz': 1024, 'block': 512, 'band': {'hi_hz': 200}, 'averages': 2,
    'roving': {'channels': [1], 'points': {'start': 1, 'count': 3}},
    'impact': {'holdoff_blocks': 0, 'exponential_window': {'on': True, 'end_pct': 10}},
}

_MODAL_RESPONSES = [{'index': 2, 'node': 4, 'direction': 'Z+', 'unit': 'g'},
                    {'index': 3, 'node': 7, 'direction': 'Z+', 'unit': 'g'}]


def _modal_decay(ratio: float) -> dict:
    """A hit's decay check: response row 3, under the 2 percent warning."""
    return {'row': 3, 'ratio': ratio, 'warning': False}


def _modal_tile(n: int, seq: int, start_frame: int, peak: float, decay: float) -> dict:
    return {'n': n, 'seq': seq, 'status': 'accepted', 'reason': None, 'overload': False,
            'double_hit': False, 'start_frame': start_frame, 'decay': _modal_decay(decay),
            'peak': peak, 'tip_warning': False, 'force_window_cut': False}


def _modal_point_count(index: int) -> dict:
    return {'index': index, 'accepted': 2, 'rejected': 0, 'taken': 2, 'measured': True}


#: `modal_test.state` at the golden impact run's end: three points measured, two hits
#: each, the last point selected.
MODAL_FINISHED = {
    'run_id': 'modal-test-0001', 'state': 'finished', 'mode': 'impact', 'source': 'SIM',
    'station_class': 'sim', 'title': 'Golden Roving Hammer', 'drive_phase': 'idle',
    'point': 2,
    'point_dofs': {'references': [{'index': 1, 'node': 3, 'direction': 'Z+', 'unit': 'lbf'}],
                   'responses': _MODAL_RESPONSES},
    'counts': {'unit': 'hits',
               'point': {'index': 2, 'accepted': 2, 'rejected': 0, 'asked': 2,
                         'decay': _modal_decay(0.0004045332899574412)},
               'points': [_modal_point_count(k) for k in range(3)],
               'totals': {'accepted': 6, 'taken': 6, 'points_measured': 3,
                          'points_planned': 3}},
    'hits': [_modal_tile(1, 5, 6631, 18.478137969970703, 0.0004045332899574412),
             _modal_tile(2, 6, 8167, 18.477951049804688, 0.0003918717610187733)],
    'latest': {**_modal_tile(2, 6, 8167, 18.477951049804688, 0.0003918717610187733),
               'point': 2,
               'report': {'peak': 18.477951049804688, 'peak_frame': 27, 'overloaded': [],
                          'double_hit': None, 'tip_drop_db': 6.021501954408373,
                          'tip_warning': False, 'no_response': [False, False],
                          'force_window_cut': None,
                          'decay': _modal_decay(0.0003918717610187733),
                          'rejected': None, 'reasons': [],
                          'warnings': []}},
    'record': {'folder': '/home/operator/Hertzforge_Data/golden_roving_hammer',
               'streams': True, 'problem': None},
    'end': {'outcome': 'ended',
            'message': 'the test was ended (by A. Operator at Shell (controller))',
            'emergency_stop': False, 'at_s': 16.0},
}

#: The live frame's time channels (the hammer and two responses), lines, FRF magnitude
#: and phase per pair, and coherence per response: every value exact in binary.
MODAL_LIVE_TIME = [[0.0, 18.5, 2.25, 0.0], [0.0, 0.5, -1.25, 0.75],
                   [0.0, -0.25, 0.625, -0.375]]
MODAL_LIVE_FREQS = [0.0, 2.0, 4.0, 6.0]
MODAL_LIVE_MAG = [[0.03125, 0.0625, 0.125, 0.25], [0.015625, 0.03125, 0.0625, 0.125]]
MODAL_LIVE_PHASE = [[0.0, -90.0, -180.0, 90.0], [180.0, 90.0, 0.0, -90.0]]
MODAL_LIVE_COHERENCE = [[0.5, 0.75, 0.875, 1.0], [0.25, 0.5, 0.75, 1.0]]
#: Each time channel's table index, part and unit.
MODAL_LIVE_NAMES = [(1, 'reference', 'lbf'), (2, 'response', 'g'), (3, 'response', 'g')]
#: The latest hit's force autospectrum on the same lines.
MODAL_LIVE_FORCE_AUTO = [4.0, 2.0, 1.0, 0.5]


def _modal_live_build() -> tuple[dict, dict]:
    arrays: dict = {}

    def put(ident: str, values: list) -> dict:
        arrays[ident] = ('f32', [len(values)], values)
        return {'$array': ident}

    def named(prefix: str, k: int, values: list) -> dict:
        index, role, unit = MODAL_LIVE_NAMES[k]
        return {'index': index, 'role': role, 'unit': unit, 'values': put(f'{prefix}{k}', values)}

    channels = [named('t', k, v) for k, v in enumerate(MODAL_LIVE_TIME)]
    freqs = put('f', MODAL_LIVE_FREQS)
    pairs = [{'response': i, 'reference': 0, 'magnitude': put(f'm{i}_0', MODAL_LIVE_MAG[i]),
              'phase_deg': put(f'p{i}_0', MODAL_LIVE_PHASE[i])} for i in range(2)]
    coherence = [{'response': i, 'values': put(f'c{i}', c)}
                 for i, c in enumerate(MODAL_LIVE_COHERENCE)]
    hit_channels = [named('h', k, v) for k, v in enumerate(MODAL_LIVE_TIME)]
    hit = {'point': 1, 'n': 2, 'seq': 4, 'start_frame': 1536, 'start_s': 1.5,
           'samples': 4, 'decimation': 1, 'step_s': 1 / 1024,
           'channels': hit_channels,
           'windows': {'force': {'pre_frames': 1, 'width_frames': 2, 'fall_frames': 1},
                       'exponential': {'tau_s': 0.125, 'end': 0.0625}},
           'force_spectrum': {'frequency_hz': put('hf', MODAL_LIVE_FREQS),
                              'unit': 'lbf^2/Hz',
                              'values': put('hs', MODAL_LIVE_FORCE_AUTO),
                              'tip_drop_db': 9.5}}
    data = {'run_id': 'modal-test-0001', 'state': 'armed', 'point': 1,
            'time': {'rate_hz': 1024, 'channels': channels},
            'frf': {'frequency_hz': freqs, 'averages': 2, 'pairs': pairs,
                    'coherence': coherence},
            'hit': hit}
    return {'type': 'event', 'topic': 'modal_test.live', 'seq': 412, 'data': data}, arrays


#: Refused with a force window of 99 percent of the 512-sample block.
_MODAL_PAST_BLOCK = ("The force window runs past the block: the trigger at sample 26, 507 "
                     "samples at one and a fall of 51 end at 584, after the block's 512 "
                     "samples.")

MODAL_TEXT_GOLDENS = {
    'request_modal_test_configure': {
        'type': 'request', 'id': 210, 'method': 'modal_test.configure',
        'params': {'config': MODAL_IMPACT_CONFIG},
    },
    'request_modal_test_start': {
        'type': 'request', 'id': 211, 'method': 'modal_test.start', 'params': {},
    },
    'request_modal_test_arm': {
        'type': 'request', 'id': 212, 'method': 'modal_test.arm', 'params': {},
    },
    'request_modal_test_select': {
        'type': 'request', 'id': 213, 'method': 'modal_test.select', 'params': {'point': 1},
    },
    'request_modal_test_sim_hit': {
        'type': 'request', 'id': 215, 'method': 'modal_test.sim_hit',
        'params': {'kind': 'double'},
    },
    'event_modal_test_state': {
        'type': 'event', 'topic': 'modal_test.state', 'seq': 411, 'data': MODAL_FINISHED,
    },
    'response_error_modal_test_config_invalid': {
        'type': 'response', 'id': 214,
        'error': {'code': 'bad_request', 'reason': 'config_invalid',
                  'message': f'The configuration has 1 error: {_MODAL_PAST_BLOCK}',
                  'detail': {'errors': [
                      {'reason': 'out_of_range', 'field': 'config.impact.force_window',
                       'message': _MODAL_PAST_BLOCK}],
                      'warnings': [], 'check': None}},
    },
}


# ---- Model Finder -----------------------------------------------------------------

_MF_FREQS = [30.0, 60.0, 100.0, 150.0, 250.0, 350.0, 450.0, 600.0]


def _mf_reference(psd: float) -> dict:
    """Two controls at one flat PSD, uncorrelated: the packed upper triangle per line."""
    return {'kind': 'inline', 'freqs_hz': _MF_FREQS, 'n': 2,
            're': [psd, 0.0, psd] * len(_MF_FREQS), 'im': [0.0] * (3 * len(_MF_FREQS))}


MODEL_FINDER_CONFIG = {
    'title': 'Bracket Model', 'operator': 'A. Operator', 'article': 'Bracket, SN 0007',
    'channels': {'controls': [{'channel': 1}, {'channel': 2}],
                 'drives': [{'channel': 4, 'ceiling_vrms': 2.0}, {'channel': 5, 'ceiling_vrms': 2.0}],
                 'limits': [{'channel': 3, 'ceiling': 0.02}]},
    'estimation': {'fs_hz': 2048, 'n_pts': 2048},
    'series': [{'name': 'Acceptance', 'reference': _mf_reference(0.0005)},
               {'name': 'Qualification', 'reference': _mf_reference(0.002)}],
    'levels': {'ceiling_percent': 75, 'ladder_db': [-6, -3, 0], 'exposure_budget_s': 120},
    'identity': {'design': {'name': 'Bracket', 'part_number': 'B-1', 'revision': 'B'}, 'unit': {'serial': '0007'}},
}

_MF_CEILING_DB = -2.5
_MF_FULL_RMS = 1.0625
_MF_START = 1700000000.0


def _mf_rms(value: float) -> list[dict]:
    return [{'channel': c, 'rms': value} for c in (1, 2)]


def _mf_row(part: str, level_db: float | None, response_db: float, percent: float,
            start_s: float, time_s: float, full_s: float, ceiling_s: float) -> dict:
    return {'part': part, 'level_db': level_db, 'response_db': response_db,
            'response_percent': percent, 'control_rms': _mf_rms(_MF_FULL_RMS * percent / 100),
            'start_s': start_s, 'time_s': time_s, 'full_level_s': full_s, 'ceiling_s': ceiling_s,
            'predicted': None}


_MF_ROWS = [
    _mf_row('opening_survey_1', None, -22.5, 7.5, 0.0, 22.0, 0.125, 0.25),
    _mf_row('opening_survey_2', None, -22.5, 7.5, 22.0, 22.0, 0.125, 0.25),
    _mf_row('level', -6.0, -8.5, 37.5, 44.0, 37.0, 3.25, 5.75),
    _mf_row('level', -3.0, -5.5, 53.125, 81.0, 37.0, 6.5, 11.5),
    _mf_row('level', 0.0, -2.5, 75.0, 118.0, 37.0, 12.875, 23.0),
    _mf_row('closing_survey', None, -22.5, 7.5, 155.0, 22.0, 0.125, 0.25),
]

MODEL_FINDER_PLAN = {
    'grid': {'fs_hz': 2048.0, 'n_pts': 2048, 'df_hz': 1.0, 'band_hz': [30.0, 600.0], 'frame_s': 1.0},
    'gauges': [{'channel': 1, 'label': 'Base X', 'unit': 'g', 'role': 'control'},
               {'channel': 2, 'label': 'Base Y', 'unit': 'g', 'role': 'control'},
               {'channel': 3, 'label': 'Tip', 'unit': 'g', 'role': 'limit'}],
    'drives': [{'channel': 4, 'label': 'Shaker X', 'ceiling_vrms': 2.0, 'peak_v': 6.0},
               {'channel': 5, 'label': 'Shaker Y', 'ceiling_vrms': 2.0, 'peak_v': 6.0}],
    'series': [{'name': 'Acceptance', 'below_highest_db': 6.0, 'control_rms': _mf_rms(0.53125),
                'shaped_to': False},
               {'name': 'Qualification', 'below_highest_db': 0.0,
                'control_rms': _mf_rms(_MF_FULL_RMS), 'shaped_to': True}],
    'ceiling_percent': 75.0, 'ceiling_db': _MF_CEILING_DB,
    'burst': {'frames': 32, 'time_s': 37.0, 'entry_db': [-12.0, -6.0, -3.0]},
    'growth_cap_db': 3.0, 'gauge_drop_db': 10.0, 'limit_gauge_drop_db': 10.0, 'budget_s': 120.0, 'budget_from': 'configuration', 'rows': _MF_ROWS,
    'time_s': sum(r['time_s'] for r in _MF_ROWS),
    'full_level_s': sum(r['full_level_s'] for r in _MF_ROWS),
    'ceiling_s': sum(r['ceiling_s'] for r in _MF_ROWS),
    'monitors_without_limit': [],
    'longest_s': sum(r['time_s'] for r in _MF_ROWS) + 264.0,
}

MODEL_FINDER_CHECK = {
    'ok': True, 'errors': [],
    'warnings': [{'reason': 'plan_note',
                  'message': 'A drive has no shaker record: its force, velocity and stroke are '
                             'not checked.'}],
    'runs_here': {'allowed': True, 'reason': None, 'message': None}, 'plan': MODEL_FINDER_PLAN,
}


def _mf_protections(dips: dict | None = None) -> dict:
    return {
        'measured_limit': {'on': True, 'label': 'Limit on the Measured Response',
                           'settings': {'cut_db': 2.0, 'hold_db': 1.0, 'early_db': 2.5,
                                        'false_cut_percent': 1.0, 'move_shift_percent': 2.0,
                                        'move_db': 3.0, 'quick_db': 3.0, 'frame_db': 5.0}, 'changed': None},
        'widened_dips': {'on': dips is None, 'label': 'Widened Dips',
                         'settings': {'shift_percent': 4.0, 'slack_db': 3.0}, 'changed': dips},
        'neighbor_bound': {'on': True, 'label': 'Bound Against Neighboring Lines',
                           'settings': {'octaves': 0.375, 'over_db': 10.0}, 'changed': None},
    }


def _mf_burst(n: int, asked_db: float, share: float, verdict: dict, over_db: float) -> dict:
    at = _MF_FULL_RMS * share
    return {
        'n': n, 'asked_db': asked_db, 'response_db': _MF_CEILING_DB + asked_db, 'kind': 'ladder',
        'outcome': {'what': 'completed', 'message': 'Played to its level.', 'worst': None},
        'reached_db': asked_db, 'stages_db': [-12.0, -6.0, -3.0, 0.0], 'time_s': 37.0,
        'level': n, 'measured_db': _MF_CEILING_DB + asked_db + 0.5,
        'ceiling_s': 5.75 * n,
        'controls': [{'channel': c, 'asked_rms': at, 'predicted_rms': at, 'measured_rms': at * 1.0625,
                      'error_rms_db': 0.75, 'largest_error_db': -2.5, 'largest_error_hz': 143.0}
                     for c in (1, 2)],
        'drives': [{'channel': c, 'rms_v': share, 'ceiling_percent': share * 50} for c in (4, 5)],
        'headroom': [{'channel': c, 'headroom_db': -over_db, 'hz': 143.0} for c in (1, 2, 3)],
        'worst_measured': {'over_db': over_db + 1.5, 'channel': 1, 'hz': 143.0, 'frames': 32,
                           'stage_db': 0.0},
        'highest': {'over_db': over_db + 2.5, 'channel': 1, 'hz': 143.0, 'frames': 2,
                    'stage_db': 0.0},
        'worst_expected': {'over_db': over_db, 'channel': 1, 'hz': 143.0},
        'over_limit': {'time_s': 0.0, 'equivalents': [{'exponent': 4.0, 'seconds': 0.0},
                                                      {'exponent': 8.0, 'seconds': 0.0}]},
        'lowered_lines': {'neighbor_bound': 4, 'widened_dips': 12, 'growth_cap': 0,
                          'response_limits': 0},
        'verdict': verdict,
    }


_MF_SMOOTH = {'what': 'level_dependent', 'label': 'Level Dependent and Smooth',
              'message': 'The response changed with level, smoothly and within its bounds.',
              'reasons': ['Resonance 1 moved -1.40 percent; one step may move it 2 percent.'],
              'error_rms_db': [0.75, 0.75], 'away_rms_db': [0.25, 0.25], 'share_of_bound': 0.5,
              'half_step': False}
_MF_ABRUPT = {**_MF_SMOOTH, 'what': 'abrupt', 'label': 'Abrupt',
              'message': 'The response changed by more than a smooth change with level explains.',
              'reasons': [('Resonance 1 at 143.0 Hz moved -4.96 percent in one step, seen most '
                             'at gauge 1.')], 'share_of_bound': 1.75}


def _mf_coming(*rungs: tuple[float, str]) -> list[dict]:
    return [{'asked_db': db, 'response_db': _MF_CEILING_DB + db, 'kind': kind} for db, kind in rungs]


def _mf_prediction(asked_db: float, share: float, kind: str) -> dict:
    """A burst as the model in hand predicts it."""
    return {'asked_db': asked_db, 'response_db': _MF_CEILING_DB + asked_db, 'kind': kind,
            'gauges': [*_mf_rms(_MF_FULL_RMS * share), {'channel': 3, 'rms': 1.25 * share}],
            'drives': [{'channel': c, 'rms_v': share, 'ceiling_percent': share * 50} for c in (4, 5)],
            'ratings': [],
            'lowered_lines': {'neighbor_bound': 4, 'widened_dips': 12, 'growth_cap': 0,
                              'response_limits': 6},
            'notches': [{'from_hz': 137.0, 'to_hz': 149.0, 'hz': 141.0, 'depth_db': 9.5,
                         'by': 'widened_dips', 'channel': None},
                        {'from_hz': 210.0, 'to_hz': 215.0, 'hz': 212.0, 'depth_db': 3.25,
                         'by': 'response_limits', 'channel': 3}],
            'refused': []}


def _mf_plan(*left: tuple[float, float]) -> dict:
    """The plan with the levels still to come predicted from the model in hand."""
    share = dict(left)
    return {**MODEL_FINDER_PLAN, 'rows': [
        {**r, 'predicted': _mf_prediction(r['level_db'], share[r['level_db']], 'ladder')}
        if r['level_db'] in share else r for r in _MF_ROWS]}


#: `model_finder.status` while an abrupt step holds the run.
MODEL_FINDER_HELD = {
    'run_id': 'model-finder-0001', 'title': 'Bracket Model', 'source': 'SIM',
    'station_class': 'sim', 'state': 'held', 'part': 'climb', 'plan': MODEL_FINDER_PLAN,
    'identity': {'design': {'name': 'Bracket', 'part_number': 'B-1', 'revision': 'B'},
                 'unit': {'serial': '0007'}},
    'ceiling': {'percent': 75.0, 'changed': None}, 'protections': _mf_protections(),
    'clock': {'started_unix': _MF_START - 5, 'elapsed_s': 135.0, 'driven_s': 118.0, 'left_s': 59.0},
    'playing': None, 'next': None, 'upcoming': _mf_coming((0.0, 'ladder')),
    'progress': {'next_db': 0.0, 'levels_done': 2, 'levels_planned': 3, 'driven_s': 118.0,
                 'left_s': 59.0},
    'surveys': [{'part': 'opening_survey_1', 'started_unix': _MF_START, 'time_s': 22.0, 'ceiling_s': 0.25,
                 'stage_db': 0.0},
                {'part': 'opening_survey_2', 'started_unix': _MF_START + 24, 'time_s': 22.0,
                 'ceiling_s': 0.25, 'stage_db': 0.0}],
    'repeat': {'reading': 1.5, 'noise': 1.25, 'current_below': 5.0, 'changed_above': 10.0},
    'bursts': [_mf_burst(1, -6.0, 0.375, _MF_SMOOTH, -6.5), _mf_burst(2, -3.0, 0.53125, _MF_ABRUPT, -3.5)],
    'resonances': [{'mode': 1, 'survey_hz': 143.0, 'hz': 134.0, 'level_db': -3.0,
                    'change_percent': -6.25, 'told_percent': 0.5,
                    'survey_damping_percent': 1.25, 'damping_percent': 2.0,
                    'by_level': [{'level_db': None, 'hz': 143.0, 'damping_percent': 1.25},
                                 {'level_db': -6.0, 'hz': 141.0, 'damping_percent': 1.5},
                                 {'level_db': -3.0, 'hz': 134.0, 'damping_percent': 2.0}]}],
    'exposure': {'driven_s': 118.0, 'ceiling_s': 17.75, 'budget_s': 120.0, 'left_s': 102.25,
                 'highest': [{'channel': 1, 'rms': 0.625}, {'channel': 2, 'rms': 0.625},
                             {'channel': 3, 'rms': 0.875}]},
    'hold': {'what': 'abrupt',
             'message': 'The last step was abrupt. The drives are at zero until a person releases '
                        'the run.',
             'reasons': _MF_ABRUPT['reasons'], 'part': 'climb', 'since_unix': _MF_START + 130,
             'actions': ['continue', 'end_climb']},
    'released': [], 'closing': None, 'model': None, 'model_problem': None,
    'record': {'folder': '/home/operator/Hertzforge_Data/20231114-221320_model_finder_model-finder-0001',
               'streams': True, 'problem': None},
    'end': None,
}

#: The same run before that, while the step from -6 dB plays its half step.
MODEL_FINDER_PLAYING = {
    **MODEL_FINDER_HELD, 'state': 'running', 'hold': None,
    'plan': _mf_plan((-6.0, 0.375), (-3.0, 0.53125), (0.0, 0.75)),
    'progress': {**MODEL_FINDER_HELD['progress'], 'next_db': -3.0, 'levels_done': 1,
                 'driven_s': 81.0, 'left_s': 96.0},
    'clock': {'started_unix': _MF_START - 5, 'elapsed_s': 100.0, 'driven_s': 101.0, 'left_s': 113.0},
    'bursts': [{**MODEL_FINDER_HELD['bursts'][0], 'verdict': {**_MF_SMOOTH, 'half_step': True}}],
    'exposure': {**MODEL_FINDER_HELD['exposure'], 'driven_s': 81.0, 'ceiling_s': 6.25,
                 'left_s': 113.75},
    'playing': {**{k: v for k, v in _mf_prediction(-4.5, 0.4375, 'half_step').items()
                   if k in ('asked_db', 'response_db', 'kind')},
                'stages_db': [-12.0, -6.0, -3.0, 0.0], 'stage': 2, 'level_db': -7.5,
                'settling': False, 'frames': 5, 'frames_planned': 8, 'burst_frames': 21,
                'burst_frames_planned': 56, 'held': None, 'time_s': 20.0, 'ceiling_s': 1.25,
                'highest': {'over_db': -7.5, 'channel': 1, 'hz': 143.0, 'frames': 2, 'stage_db': -3.0},
                'predicted': {
                    **_mf_prediction(-4.5, 0.4375, 'half_step'),
                    'ratings': [{'channel': 4, 'label': 'velocity (peak)', 'unit': 'in/s',
                                 'predicted': 3.5, 'rating': 40.0, 'percent': 8.75}]}},
    'upcoming': _mf_coming((-3.0, 'ladder'), (0.0, 'ladder')),
}

#: Between two bursts, with the next one worked out.
MODEL_FINDER_NEXT = {
    **MODEL_FINDER_PLAYING, 'playing': None, 'next': _mf_prediction(-4.5, 0.4375, 'half_step'),
    'clock': {'started_unix': _MF_START - 5, 'elapsed_s': 85.0, 'driven_s': 81.0, 'left_s': 133.0},
    'upcoming': _mf_coming((-4.5, 'half_step'), (-3.0, 'ladder'), (0.0, 'ladder')),
}

#: A run whose first survey followed the drives too poorly to make a model from.
MODEL_FINDER_FAILED = {
    **MODEL_FINDER_HELD, 'state': 'finished', 'part': None, 'hold': None,
    'progress': {'next_db': None, 'levels_done': 0, 'levels_planned': 3, 'driven_s': 0.0,
                 'left_s': 0.0},
    'surveys': [], 'repeat': None, 'bursts': [], 'resonances': [],
    'exposure': {'driven_s': 0.0, 'ceiling_s': 0.25, 'budget_s': 120.0, 'left_s': 119.75,
                 'highest': []},
    'clock': {'started_unix': _MF_START - 5, 'elapsed_s': 30.0, 'driven_s': 0.0, 'left_s': 0.0},
    'upcoming': [], 'model_problem': 'A run that failed stores no model.',
    'end': {'outcome': 'failed', 'reason': 'poor_coherence',
            'message': 'The run could not go on: The gauges do not follow the drives: the '
                       "survey's median coherence is 0.12. The survey may be too near the noise, "
                       "or the station's delay longer than can be found. Check the wiring and the "
                       'sensitivities, or raise the survey.',
            'emergency_stop': True, 'by': None, 'at_unix': _MF_START + 25, 'stopped_at': None,
            'part': 'opening_survey_1', 'hold': None, 'left_out': None},
}

_MF_GAUGE_FELL = 'Control gauge 1 read 20 dB under what the levels before predict.'

#: `model_finder.status` while a run on a station that needs a ceiling a person typed is held,
#: after the person lowered it once.
MODEL_FINDER_TYPED_CEILING = {
    **MODEL_FINDER_HELD,
    'ceiling': {
        'percent': 75.0,
        'changed': {'by': 'A. Person at Control Room (controller)', 'at_unix': _MF_START - 60,
                    'reason': 'The ceiling for this article.'},
        'needed': True,
        'typed': {
            'for': {'design': 'Bracket', 'part_number': 'B-1', 'unit': '0007',
                    'setup_sha256': 'sha256:' + '3c' * 32},
            'given': [{'percent': 75.0, 'by': 'A. Person', 'seat': 'Control Room (controller)',
                       'reason': 'The ceiling for this article.', 'at_unix': _MF_START - 60},
                      {'percent': 60.0, 'by': 'A. Person', 'seat': 'Control Room (controller)',
                       'reason': 'Lowered while it was held.', 'at_unix': _MF_START + 140}],
            'highest_percent': 53.125}},
}

#: `model_finder.status` while a control gauge that fell holds the run.
MODEL_FINDER_GAUGE_HELD = {
    **MODEL_FINDER_HELD,
    'bursts': [MODEL_FINDER_HELD['bursts'][0], {**MODEL_FINDER_HELD['bursts'][1], 'verdict': None}],
    'resonances': [{'mode': 1, 'survey_hz': 143.0, 'hz': 141.0, 'level_db': -6.0,
                    'change_percent': -1.5, 'told_percent': 0.5,
                    'survey_damping_percent': 1.25, 'damping_percent': 1.5,
                    'by_level': [{'level_db': None, 'hz': 143.0, 'damping_percent': 1.25},
                                 {'level_db': -6.0, 'hz': 141.0, 'damping_percent': 1.5}]}],
    'hold': {'what': 'control_gauge',
             'message': 'A control gauge fell far under its prediction. The drives are at zero until '
                        'a person releases the run.',
             'reasons': [_MF_GAUGE_FELL,
                         ('Every level is shaped to what the control gauges read, so the next would '
                          'drive the article harder to make up for this one. No higher level is played, '
                          'and the model does not take this one. Check the gauge, its cable and its '
                          'input.')],
             'part': 'climb', 'since_unix': _MF_START + 130, 'actions': ['continue', 'end_climb']},
}

#: A run on channels where a check of a stored model held a run before it. Nothing is driven yet.
MODEL_FINDER_EARLIER_HOLD = {
    **MODEL_FINDER_HELD, 'part': 'noise', 'plan': MODEL_FINDER_PLAN,
    'progress': {'next_db': None, 'levels_done': 0, 'levels_planned': 3, 'driven_s': 0.0,
                 'left_s': 177.0},
    'surveys': [], 'repeat': None, 'bursts': [], 'resonances': [],
    'exposure': {'driven_s': 0.0, 'ceiling_s': 0.0, 'budget_s': 120.0, 'left_s': 120.0,
                 'highest': []},
    'clock': {'started_unix': _MF_START - 5, 'elapsed_s': 0.0, 'driven_s': 0.0, 'left_s': 177.0},
    'upcoming': [],
    'hold': {'what': 'earlier_hold',
             'message': 'An earlier run on these channels was held and no person has acknowledged '
                        'it. Nothing is driven until a person releases this run.',
             'reasons': [("An earlier hold still awaits a person's acknowledgment: a check on "
                         'serial SN 1 of the model in /home/operator/hertzforge/models/bracket '
                         'held its run 0f8c2a4e-5b1d-4c7a-9e36-7d2b8a5c1f04 because the reading '
                         'is over the upper gate.')],
             'part': 'noise', 'since_unix': _MF_START - 5, 'actions': ['continue']},
}

#: The reading of closing surveys that did not match.
_MF_DIFFERENT = {
    'verdict': 'different', 'size': 'changed', 'label': 'Different at the End of the Run',
    'message': 'The closing survey does not match the opening one. It differs by 24.0% in the worst '
               'third octave, Changed against the gates of 5.0% and 10.0%. The closing surveys ran '
               'for 44 s and did not see it coming back; a low-level survey later will show whether '
               'it recovers.',
    'reading': 24.0, 'stage_db': 0.0,
}

#: The same run finished after a person ended the climb, its model stored.
MODEL_FINDER_FINISHED = {
    **MODEL_FINDER_HELD, 'state': 'finished', 'part': None, 'hold': None,
    'progress': {**MODEL_FINDER_HELD['progress'], 'driven_s': 140.0, 'left_s': 0.0},
    'clock': {'started_unix': _MF_START - 5, 'elapsed_s': 229.0, 'driven_s': 140.0, 'left_s': 0.0},
    'upcoming': [],
    'surveys': [*MODEL_FINDER_HELD['surveys'],
                {'part': 'closing_survey', 'started_unix': _MF_START + 200, 'time_s': 22.0,
                 'ceiling_s': 0.25, 'stage_db': 0.0}],
    'exposure': {**MODEL_FINDER_HELD['exposure'], 'driven_s': 140.0, 'ceiling_s': 18.0, 'left_s': 102.0},
    'released': [{'hold': 'abrupt', 'asked_db': -3.0, 'action': 'end_climb',
                  'reason': 'The bracket may have slipped', 'by': 'R. Example',
                  'seat': 'Shell', 'at_unix': _MF_START + 199}],
    'closing': {**_MF_DIFFERENT, 'current_below': 5.0, 'changed_above': 10.0, 'surveys': 2,
                'after_s': 22.0, 'original': None, 'again': [], 'may_survey_again': True, 'set_aside': []},
    'model': {'folder': '/home/operator/Hertzforge_Data/'
                        '20231114-221320_model_finder_model-finder-0001/model',
              'content_hash': 'sha256:' + '0f' * 32, 'made_by': 'model_finder',
              'design': MODEL_FINDER_HELD['identity']['design'], 'unit': {'serial': '0007'},
              'levels': 3, 'highest_db': -5.5, 'reached_db': -6.0, 'band_hz': [30.0, 600.0], 'df_hz': 1.0,
              'stored_unix': _MF_START + 225},
    'end': {'outcome': 'climb_ended', 'reason': 'ended_at_hold',
            'message': 'The climb was ended at a hold.',
            'emergency_stop': False, 'by': 'R. Example', 'at_unix': _MF_START + 224,
            'stopped_at': None, 'part': 'closing_survey', 'hold': None, 'left_out': None},
}

#: The run a fallen control gauge held, once a person let it go on to its closing survey.
MODEL_FINDER_GAUGE_ENDED = {
    **MODEL_FINDER_FINISHED, 'bursts': MODEL_FINDER_GAUGE_HELD['bursts'],
    'resonances': MODEL_FINDER_GAUGE_HELD['resonances'],
    'released': [{'hold': 'control_gauge', 'asked_db': -3.0, 'action': 'continue',
                  'reason': 'The gauge came off', 'by': 'R. Example', 'seat': 'Shell',
                  'at_unix': _MF_START + 199}],
    'closing': {**MODEL_FINDER_FINISHED['closing'], 'verdict': 'not_judged_setup', 'size': None,
                'label': 'Not Judged',
                'message': 'Gauge 1 read 20 dB under the opening survey and the others did not, so it '
                           'was set aside. The others match the opening survey.',
                'reading': 1.5,
                'set_aside': [{'channel': 1, 'under_db': 20.0, 'others_db': 0.0, 'silent': False}]},
    'model': {**MODEL_FINDER_FINISHED['model'], 'levels': 2, 'highest_db': -6.0, 'reached_db': -6.5},
    'end': {**MODEL_FINDER_FINISHED['end'], 'reason': 'control_gauge',
            'message': f'{_MF_GAUGE_FELL} No higher level was played.', 'by': 'R. Example'},
}

#: A run stopped after a burst was cut on a limit, and that the register could not take: nobody was
#: waited for, and the hold stays open.
MODEL_FINDER_HOLD_OPEN = {
    **MODEL_FINDER_FINISHED, 'released': [], 'closing': None,
    'surveys': MODEL_FINDER_HELD['surveys'],
    'end': {**MODEL_FINDER_FINISHED['end'], 'outcome': 'operator_stop', 'reason': None,
            'by': 'Shell',
            'message': 'The run was stopped; the drives were ramped down. A hold was raised: A burst '
                       'was cut on a response limit and the run ended there. Gauge 1 read 4.0 dB over '
                       'its limit at 143.00 Hz. The hold stays open on these channels until a person '
                       "acknowledges it. It could not be written to the service's register of holds. "
                       'Until it can be, no test drives these channels, no Model Finder run is armed '
                       'and nothing starts from a stored model.',
            'part': 'climb',
            'hold': {'what': 'burst_over_limit', 'part': 'climb', 'recorded': False}},
}

_MF_BROKEN_OFF = {
    **MODEL_FINDER_HELD['bursts'][1], 'verdict': None, 'headroom': [], 'time_s': 3.25,
    'outcome': {'what': 'stopped', 'worst': None,
                'message': 'It was aborted by Shell after 3.2 s, before its level was measured. The '
                           'level is not in the model.'},
    'highest': {'over_db': -4.0, 'channel': 1, 'hz': 143.0, 'frames': 1, 'stage_db': 0.0},
    'controls': [{**c, 'measured_rms': None, 'error_rms_db': None, 'largest_error_db': None,
                  'largest_error_hz': None} for c in MODEL_FINDER_HELD['bursts'][1]['controls']],
}

#: A run a person aborted inside its second burst: what it broke off is left out and named.
MODEL_FINDER_ABORTED = {
    **MODEL_FINDER_HOLD_OPEN, 'bursts': [MODEL_FINDER_HELD['bursts'][0], _MF_BROKEN_OFF],
    'resonances': MODEL_FINDER_GAUGE_HELD['resonances'],
    'model': None, 'model_problem': 'An aborted run stores no model.',
    'end': {'outcome': 'aborted', 'reason': None, 'message': 'Aborted by Shell. The drives are at zero.',
            'emergency_stop': True, 'by': 'Shell', 'at_unix': _MF_START + 131,
            'stopped_at': {'samples': 256, 'of': 4096}, 'part': 'climb', 'hold': None,
            'left_out': {'part': 'climb', 'burst': 2, 'asked_db': _MF_BROKEN_OFF['asked_db'],
                         'time_s': 3.25, 'highest': _MF_BROKEN_OFF['highest'],
                         'ended_by': 'abort', 'by': 'Shell',
                         'message': 'Not finished, left out: the burst 3.0 dB under the ceiling. It '
                                    'was aborted by Shell after 3.2 s of drive. The reading nearest '
                                    'to a cut was gauge 1, 4.0 dB under its limit at 143.00 Hz.'}},
}

_MF_BACK = {'label': 'Came Back After 25 min', 'size': None, 'reading': 2.0, 'stage_db': 0.0,
            'message': 'A survey taken 25 min after the run matches the opening one.'}

#: That run once two surveys taken again were done: the second one matches.
MODEL_FINDER_CAME_BACK = {
    **MODEL_FINDER_FINISHED,
    'progress': {**MODEL_FINDER_FINISHED['progress'], 'driven_s': 184.0},
    'clock': {**MODEL_FINDER_FINISHED['clock'], 'driven_s': 184.0},
    'surveys': [*MODEL_FINDER_FINISHED['surveys'],
                *({'part': 'survey_again', 'started_unix': _MF_START + at, 'time_s': 22.0,
                   'ceiling_s': 0.25, 'stage_db': 0.0} for at in (344, 1724))],
    'exposure': {**MODEL_FINDER_FINISHED['exposure'], 'driven_s': 184.0, 'ceiling_s': 18.5,
                 'left_s': 101.5},
    'closing': {**MODEL_FINDER_FINISHED['closing'], **_MF_BACK, 'verdict': 'came_back',
                'original': _MF_DIFFERENT, 'may_survey_again': False,
                'again': [{'verdict': 'different', 'size': 'drifted',
                           'label': 'Still Different After 2 min',
                           'message': 'A survey taken 2 min after the run does not match the opening '
                                      'one. It differs by 8.0% in the worst third octave, Drifted '
                                      'against the gates of 5.0% and 10.0%.',
                           'reading': 8.0, 'started_unix': _MF_START + 344, 'since_run_s': 120.0,
                           'stage_db': 0.0, 'time_s': 22.0, 'ceiling_s': 0.25,
                           'by': 'R. Example', 'seat': 'Shell'},
                          {**_MF_BACK, 'verdict': 'current', 'started_unix': _MF_START + 1724,
                           'since_run_s': 1500.0, 'time_s': 22.0, 'ceiling_s': 0.25,
                           'by': 'R. Example', 'seat': 'Shell'}]},
}

_MF_LINES = [100.0, 143.0, 200.0]

MODEL_FINDER_TEXT_GOLDENS = {
    'request_model_finder_configure': {
        'type': 'request', 'id': 220, 'method': 'model_finder.configure',
        'params': {'config': MODEL_FINDER_CONFIG},
    },
    'response_model_finder_validate': {
        'type': 'response', 'id': 221, 'result': {'check': MODEL_FINDER_CHECK},
    },
    'request_model_finder_set_ceiling': {
        'type': 'request', 'id': 222, 'method': 'model_finder.set_ceiling',
        'params': {'ceiling_percent': 90, 'reason': 'The qualification level is the one in doubt.'},
    },
    'request_model_finder_type_ceiling': {
        'type': 'request', 'id': 234, 'method': 'model_finder.set_ceiling',
        'params': {'ceiling_percent': 50, 'reason': 'The ceiling for this article.',
                   'operator': 'A. Person'},
    },
    'request_model_finder_set_protection': {
        'type': 'request', 'id': 223, 'method': 'model_finder.set_protection',
        'params': {'protection': 'widened_dips', 'on': False,
                   'reason': 'This article is linear by an earlier model.'},
    },
    'request_model_finder_arm': {
        'type': 'request', 'id': 224, 'method': 'model_finder.arm', 'params': {},
    },
    'request_model_finder_start': {
        'type': 'request', 'id': 225, 'method': 'model_finder.start', 'params': {},
    },
    'request_model_finder_release': {
        'type': 'request', 'id': 226, 'method': 'model_finder.release',
        'params': {'action': 'end_climb', 'reason': 'The joint is to be looked at first.',
                   'operator': 'R. Example'},
    },
    'request_model_finder_stop': {
        'type': 'request', 'id': 227, 'method': 'model_finder.stop', 'params': {},
    },
    'request_model_finder_frf': {
        'type': 'request', 'id': 228, 'method': 'model_finder.frf', 'params': {'gauge': 1, 'drive': 4},
    },
    'response_model_finder_frf': {
        'type': 'response', 'id': 228,
        'result': {'run_id': 'model-finder-0001', 'gauge': 1, 'drive': 4, 'unit': 'g/V',
                   'frequency_hz': _MF_LINES,
                   'levels': [{'level': k, 'level_db': db, 'magnitude': [0.5, peak, 0.25],
                               'phase_deg': [0.0, 90.0, 180.0], 'coherence': [1.0, 0.875, 1.0],
                               'singular_values': [[0.75, peak, 0.5], [0.25, 0.25, 0.125]]}
                              for k, db, peak in [(0, None, 4.0), (1, -6.0, 3.5), (2, -3.0, 2.0)]],
                   'surveys': [{'part': 'opening_survey_2', 'magnitude': [0.5, 4.0, 0.25],
                                'phase_deg': [0.0, 90.0, 180.0], 'coherence': [1.0, 0.875, 1.0],
                                'singular_values': [[0.75, 4.0, 0.5], [0.25, 0.25, 0.125]]}]}},
    'request_model_finder_burst': {
        'type': 'request', 'id': 229, 'method': 'model_finder.burst', 'params': {'burst': 2, 'gauge': 1},
    },
    'response_model_finder_burst': {
        'type': 'response', 'id': 229,
        'result': {'run_id': 'model-finder-0001', 'burst': 2, 'gauge': 1, 'unit': 'g²/Hz',
                   'frequency_hz': _MF_LINES, 'asked': [0.0005] * 3,
                   'predicted': [0.0005, 0.00025, 0.0005], 'measured': [0.0005, 0.000125, 0.0005],
                   'limit': [0.002] * 3,
                   'drives': [{'channel': c, 'psd': [0.001, 0.0001, 0.001]} for c in (4, 5)]}},
    'request_model_finder_frf_matrix': {
        'type': 'request', 'id': 233, 'method': 'model_finder.frf_matrix',
        'params': {'levels': [0, 2]},
    },
    'response_model_finder_frf_matrix': {
        'type': 'response', 'id': 233,
        'result': {'run_id': 'model-finder-0001',
                   'gauges': [{'channel': c, 'unit': 'g/V'} for c in (1, 2)], 'drives': [4, 5],
                   'frequency_hz': _MF_LINES, 'lines_per_point': 4,
                   'levels': [{'level': k, 'level_db': db,
                               'magnitude': [[[0.5, peak, 0.25], [0.125, 0.25, 0.125]],
                                             [[0.25, 0.5, 0.125], [0.5, peak, 0.25]]]}
                              for k, db, peak in [(0, None, 4.0), (2, -3.0, 2.0)]]}},
    'request_model_finder_live': {
        'type': 'request', 'id': 232, 'method': 'model_finder.live', 'params': {'gauge': 1},
    },
    'response_model_finder_live': {
        'type': 'response', 'id': 232,
        'result': {'run_id': 'model-finder-0001', 'gauge': 1, 'unit': 'g²/Hz', 'what': 'burst',
                   'part': 'climb', 'asked_db': -4.5, 'kind': 'half_step', 'stage_db': -3.0,
                   'frames': 5, 'frequency_hz': _MF_LINES, 'asked': [0.00025] * 3,
                   'predicted': [0.00025, 0.000125, 0.00025],
                   'measured': [0.00028125, 0.0001875, 0.00021875], 'limit': [0.002] * 3,
                   'worst': {'over_db': -7.5, 'channel': 1, 'hz': 143.0}}},
    'event_model_finder_playing': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 411, 'data': MODEL_FINDER_PLAYING,
    },
    'event_model_finder_next': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 404, 'data': MODEL_FINDER_NEXT,
    },
    'event_model_finder_typed_ceiling': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 421,
        'data': MODEL_FINDER_TYPED_CEILING,
    },
    'event_model_finder_earlier_hold': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 396,
        'data': MODEL_FINDER_EARLIER_HOLD,
    },
    'event_model_finder_failed': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 398, 'data': MODEL_FINDER_FAILED,
    },
    'event_model_finder_status': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 420, 'data': MODEL_FINDER_HELD,
    },
    'event_model_finder_finished': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 431, 'data': MODEL_FINDER_FINISHED,
    },
    'request_model_finder_survey_again': {
        'type': 'request', 'id': 234, 'method': 'model_finder.survey_again',
        'params': {'operator': 'R. Example'},
    },
    'event_model_finder_came_back': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 447, 'data': MODEL_FINDER_CAME_BACK,
    },
    'event_model_finder_gauge_held': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 421, 'data': MODEL_FINDER_GAUGE_HELD,
    },
    'event_model_finder_gauge_ended': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 432, 'data': MODEL_FINDER_GAUGE_ENDED,
    },
    'event_model_finder_hold_open': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 433, 'data': MODEL_FINDER_HOLD_OPEN,
    },
    'event_model_finder_aborted': {
        'type': 'event', 'topic': 'model_finder.status', 'seq': 434, 'data': MODEL_FINDER_ABORTED,
    },
    'response_error_model_finder_hold_not_recorded': {
        'type': 'response', 'id': 235,
        'error': {'code': 'refused', 'reason': 'model_hold_not_recorded',
                  'message': "The service's register of holds in /home/operator/Hertzforge_Data/"
                             'model_holds cannot be written: Permission denied. Nothing starts from '
                             'a stored model, and no Model Finder run is armed, until it can be.'},
    },
    'response_error_model_finder_simulator_only': {
        'type': 'response', 'id': 230,
        'error': {'code': 'refused', 'reason': 'simulator_only',
                  'message': 'The Model Finder runs only on the simulator. Select the simulator to '
                             'run it.'},
    },
}


def _rotation(a: float, b: float, c: float) -> list[list[float]]:
    """Rz(a) Ry(b) Rx(c), a rotation that puts no principal axis along a coordinate axis."""
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    return [[ca * cb, ca * sb * sc - sa * cc, ca * sb * cc + sa * sc],
            [sa * cb, sa * sb * sc + ca * cc, sa * sb * cc - ca * sc],
            [-sb, cb * sc, cb * cc]]


def _rotated(principal: list[float], r: list[list[float]]) -> list[float]:
    """R diag(principal) R^T as xx yy zz xy yz xz: a tensor whose principal stresses are known."""
    t = [[sum(r[i][k] * principal[k] * r[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
    return [t[0][0], t[1][1], t[2][2], t[0][1], t[1][2], t[2][0]]


def _scalars_of(principal: list[float], tensor: list[float]) -> dict:
    """Every scalar of a tensor, from principal stresses known by construction, not by solving
    for them: what the shell's closed form and the Python reference are both held to."""
    s1, s2, s3 = sorted(principal, reverse=True)
    names = ['xx', 'yy', 'zz', 'xy', 'yz', 'xz']
    return {'von_mises': math.sqrt(((s1 - s2) ** 2 + (s2 - s3) ** 2 + (s3 - s1) ** 2) / 2),
            'tresca': s1 - s3, 'max_principal': s1, 'mid_principal': s2, 'min_principal': s3,
            **dict(zip(names, tensor))}


def _stress_scalars() -> dict:
    """The stress scalars' golden cases (`viz/stress.ts`, `core.stress_scalars`): tensors with
    known principal stresses, and a modal sum whose von Mises is formed from the summed tensor."""
    cases = []
    for name, principal, angles in [
            ('uniaxial', [100.0, 0.0, 0.0], (0.0, 0.0, 0.0)),
            ('pure shear', [50.0, 0.0, -50.0], (math.pi / 4, 0.0, 0.0)),
            ('hydrostatic', [-30.0, -30.0, -30.0], (0.3, 0.2, 0.1)),
            ('two equal', [80.0, 80.0, -20.0], (0.7, -0.4, 1.1)),
            ('general', [120.0, -35.0, 10.0], (0.5, 0.9, -0.6))]:
        tensor = _rotated(principal, _rotation(*angles))
        cases.append({'name': name, 'tensor': tensor, 'expected': _scalars_of(principal, tensor)})
    # two modes at two elements; each element's two shapes share principal axes, so the sum's
    # principal stresses are the same sum of theirs and known without solving
    q = [2.0, -1.0]
    elements = [([30.0, -10.0, 5.0], [10.0, 20.0, -15.0], (0.4, 0.3, -0.8)),
                ([-5.0, 60.0, 12.0], [25.0, -8.0, 4.0], (-1.2, 0.6, 0.25))]
    shapes = [[], []]
    summed = []
    for first, second, angles in elements:
        r = _rotation(*angles)
        shapes[0].append(_rotated(first, r))
        shapes[1].append(_rotated(second, r))
        principal = [q[0] * a + q[1] * b for a, b in zip(first, second)]
        summed.append(_scalars_of(principal, _rotated(principal, r)))
    sample = {'modes': 2, 'elements': 2, 'samples': 3, 'k': 1,
              'shapes': [v for mode in shapes for element in mode for v in element],
              # modal coordinates [M, S]: sample 1 is q
              'values': [0.5, q[0], -0.25, 1.5, q[1], 0.75],
              'expected': summed}
    return {'components': ['xx', 'yy', 'zz', 'xy', 'yz', 'xz'], 'cases': cases, 'modal_sum': sample}


# --- MIMO TWR (PROTOCOL.md, "MIMO TWR") ---
#
# The configuration is the one the golden run folder (schema/golden/runs/mimo_twr/) runs. The
# review state, the live frame and a subscription's data are a small run: controls 1 and 2,
# drives 3 and 4, a record of four frames at 4 Hz, two lines; every value exact in binary.

MTWR_CONFIG = {
    'title': 'Golden MIMO TWR', 'operator': 'Operator', 'article': 'Bracket',
    'notes': 'the golden run folder',
    'specification': {'document': 'Example procedure', 'clause': '4.2'},
    'fs_hz': 8192.0,
    'channels': [*({'channel': str(c), 'role': 'control'} for c in range(1, 5)),
                 *({'channel': str(d), 'role': 'drive', 'ceiling_vpk': 10} for d in range(5, 9))],
    'reference': {'sha256': '468607aaa3a4a5d597fa01da8ba1d969a0aa44db75fc5add187d17310a33dd6c',
                  'columns': [{'column': f'c{c}', 'channel': str(c + 1)} for c in range(4)]},
    'conditioning': {'highpass_hz': 5.0, 'lead_in_s': 0.05, 'lead_out_s': 0.05},
    'identification': {'grid_points': 128, 'coherence_floor': 0.1, 'max_drive_vrms': 2.0},
    'ladder': {'rungs_db': [0], 'max_plays_per_rung': 3},
    'limits': {'first_drive_ratio': 2.0},
    'tolerances': {'gate_pct': 25.0},
    'band_hz': [10.0, 2000.0],
}

MTWR_QUANTITIES = ['reference', 'response', 'control_error', 'error', 'envelope', 'drive',
                   'limit', 'frf', 'coherence', 'condition', 'prediction', 'error_by_play', 'law', 'scope',
                   'readings', 'plays']

MTWR_SUBSCRIBE_PLOTS = [
    {'id': 'ref', 'quantity': 'reference', 'channel': '2', 'points': 64},
    {'id': 'drv', 'quantity': 'drive'},
    {'id': 'frf', 'quantity': 'frf', 'channel': '2'},
    {'id': 'coh', 'quantity': 'coherence'},
    {'id': 'cond', 'quantity': 'condition'},
    {'id': 'pred', 'quantity': 'prediction'},
    {'id': 'conv', 'quantity': 'error_by_play'},
    {'id': 'law', 'quantity': 'law'},
    {'id': 'run', 'quantity': 'readings'},
    {'id': 'plays', 'quantity': 'plays'},
    {'id': 'resp', 'quantity': 'response'},
]


def _mtwr_counts(done=0, at_rung=0):
    return {'done': done, 'at_rung': at_rung, 'of_rung': 8, 'repeats': 0, 'of_repeats': 0}


def _mtwr_control(channel, passed, rms):
    return {'channel': channel, 'passed': passed, 'rms_error_pct': rms,
            'peak_error_pct': rms / 2, 'spectral_error_db': 1.5, 'short_time_rms_db': -0.25,
            'correlation': 0.875}


MTWR_LAST = {'passed': True, 'global_rms_error_pct': 12.5,
             'controls': [_mtwr_control('1', True, 12.5), _mtwr_control('2', True, 12.5)]}

MTWR_STATE_REVIEW = {
    'run_id': 'mimo-twr-0003', 'state': 'review', 'phase': 'awaiting_review',
    'title': 'Bracket replication', 'source': 'SIM',
    'station': {'kind': 'sim', 'class': 'sim', 'devices': []},
    'structure': 'twr-linear-4x4',
    'grid': {'fs_hz': 4, 'record_len': 4, 'df_hz': 1, 'record_s': 1, 'section_start': 0,
             'section_len': 4, 'actual': True},
    'clock': 'shared', 'shape': 'square', 'controls': 2, 'drives': 2, 'limits': 0, 'monitors': 0,
    'mode': 'auto', 'levels_db': [-6, 0], 'level_db': None, 'rung': None,
    'plays': _mtwr_counts(), 'progress': None, 't_s': 2.5, 'alarm': False,
    'identification': {'grid_points': 2, 'grid_df_hz': 1, 'level_db': -12, 'level_rule': 'under_reference',
                       'passed': True, 'coherence_mean': [0.9375, 0.875], 'trusted_frac': [1, 0.5],
                       'condition_max': 2.5, 'lag_frames': 0},
    'prediction': {
        'held': False, 'grid_df_hz': 1, 'trusted_pct': 75, 'condition_max': 2.5,
        'controls': [{'channel': c, 'unreachable_pct': u, 'untrusted_pct': n,
                      'unreachable_total_pct': t, 'gate_pct': 25, 'held': False,
                      'peak_velocity': None, 'displacement_pkpk': None, 'note': None}
                     for c, u, n, t in [('1', 0.5, 1.2, 1.3), ('2', 1.25, 3, 3.25)]],
        'drives': [{'channel': d, 'peak_v': p, 'rms_v': r, 'ceiling_v': 10, 'over_ceiling': False}
                   for d, p, r in [('3', 1.5, 0.5), ('4', 2.25, 0.75)]]},
    'segmenting': None, 'last_play': None,
    'law': {'id': 'matrix', 'name': 'matrix', 'version': '0.1.0', 'sha256': None, 'params': {}},
    'misses': 0,
    'record': None, 'end': None, 'unseen_hold': None,
}

MTWR_LIVE = {
    'run_id': 'mimo-twr-0003', 'source': 'SIM', 'state': 'running', 'phase': 'iterating',
    'mode': 'auto', 't_s': 7.5, 'level_db': 0, 'rung': 1, 'plays': _mtwr_counts(2, 1),
    'play': {'index': 2, 'kind': 'play', 'frames_done': 2, 'frames': 4},
    'last': MTWR_LAST,
}


def _mtwr_data_build() -> tuple[dict, dict]:
    a = _Arr()
    t = [0.0, 0.25, 0.5, 0.75]
    f = [1.0, 2.0]
    plays = [1.0, 2.0]
    gain = _axis('Gain', 'g/V', 'log')
    phase = _axis('Phase', 'deg', 'linear')
    unitless = _axis('Coherence', None, 'linear')
    play_x = _axis('Play', None, 'linear')
    law_keys = [('corrected_lines', 2.0), ('clamped_lines', 0.0), ('peak_scale', 1.0)]

    def reading(label, value, unit, status):
        return {'label': label, 'value': value, 'unit': unit, 'status': status}

    plots = [
        {'id': 'ref', 'quantity': 'reference', 'channel': '2', 'views': [
            _spectrum('Reference', _TIME, _axis('Reference', 'g', 'linear'),
                      [a.series('Reference', 'reference', t, [0.0, -0.5, 0.75, 0.0])], 'time')]},
        {'id': 'drv', 'quantity': 'drive', 'views': [
            _spectrum('Drive', _TIME, _axis('Drive', 'V', 'linear'),
                      [a.series('Drive', 'drive', t, [0.0, 1.5, -1.0, 0.0])], 'time')]},
        {'id': 'frf', 'quantity': 'frf', 'channel': '2', 'views': [
            _spectrum('Identification Gain', _FREQ, gain,
                      [a.series('To drive 3', 'measured', f, [0.5, 0.25]),
                       a.series('To drive 4', 'measured', f, [1.0, 2.0])], 'frequency'),
            _spectrum('Identification Phase', _FREQ, phase,
                      [a.series('To drive 3', 'measured', f, [-90.0, 45.0]),
                       a.series('To drive 4', 'measured', f, [0.0, -22.5])], 'frequency')]},
        {'id': 'coh', 'quantity': 'coherence', 'views': [
            _spectrum('Coherence', _FREQ, unitless,
                      [a.series('Coherence', 'measured', f, [1.0, 0.875]),
                       a.series('Coherence floor', 'tolerance', f, [0.5, 0.5])], 'frequency')]},
        {'id': 'cond', 'quantity': 'condition', 'views': [
            _spectrum('Conditioning', _FREQ, _axis('Condition number', None, 'log'),
                      [a.series('Condition number', 'measured', f, [2.5, 1.5])], 'frequency')]},
        {'id': 'pred', 'quantity': 'prediction', 'views': [
            {'view': 'table', 'title': 'Prediction',
             'columns': ['Channel', 'Kind', 'Unreachable (%)', 'Gate (%)', 'Held', 'Peak (V)',
                         'Rms (V)', 'Ceiling (V)'],
             'rows': [['1', 'control', '0.5', '25', 'no', '', '', ''],
                      ['2', 'control', '1.25', '25', 'no', '', '', ''],
                      ['3', 'drive', '', '', '', '1.5', '0.5', '10'],
                      ['4', 'drive', '', '', '', '2.25', '0.75', '10']]}]},
        {'id': 'conv', 'quantity': 'error_by_play', 'views': [
            {'view': 'spectrum', 'title': 'Convergence', 'x': play_x,
             'y': _axis('Error', '%', 'log'),
             'series': [a.series('Control 1', 'measured', plays, [40.0, 12.5]),
                        a.series('Control 2', 'measured', plays, [35.0, 12.5]),
                        a.series('Gate 1', 'tolerance', plays, [25.0, 25.0]),
                        a.series('Gate 2', 'tolerance', plays, [25.0, 25.0])]}]},
        {'id': 'law', 'quantity': 'law', 'views': [
            {'view': 'spectrum', 'title': 'Law', 'x': play_x, 'y': _axis('Value', None, 'linear'),
             'series': [a.series(k, 'measured', [2.0], [v]) for k, v in law_keys]},
            {'view': 'reading', 'title': 'Law Values',
             'rows': [*(reading(k, int(v), None, 'info') for k, v in law_keys),
                      reading('Unusable calls in a row', 0, None, 'pass')]}]},
        {'id': 'run', 'quantity': 'readings', 'views': [
            {'view': 'reading', 'title': 'Run',
             'rows': [reading('Level', 0, 'dB', 'info'), reading('Plays', 2, None, 'info'),
                      reading('Last error', 12.5, '%', 'pass'), reading('Gate', 25, '%', 'info'),
                      reading('Station time', 7.5, 's', 'info')]}]},
        {'id': 'plays', 'quantity': 'plays', 'views': [
            {'view': 'table', 'title': 'Plays',
             'columns': ['Play', 'Kind', 'Rung (dB)', 'At rung', 'Global error (%)', 'Passed',
                         'Drive peak (V)', 'Limited', 'Trip'],
             'rows': [['1', 'play', '-6', '1', '37.5', 'no', '1.125', 'no', ''],
                      ['2', 'play', '0', '1', '12.5', 'yes', '2.25', 'no', '']]}]},
        {'id': 'resp', 'quantity': 'response', 'views': []},
    ]
    return ({'type': 'event', 'topic': 'mimo_twr.data', 'seq': 403,
             'data': {**MTWR_LIVE, 'plots': plots}}, a.arrays)


MTWR_TEXT_GOLDENS = {
    'request_mimo_twr_configure': {
        'type': 'request', 'id': 1, 'method': 'mimo_twr.configure',
        'params': {'config': MTWR_CONFIG},
    },
    'event_mimo_twr_state': {
        'type': 'event', 'topic': 'mimo_twr.state', 'seq': 401, 'data': MTWR_STATE_REVIEW,
    },
    'request_mimo_twr_subscribe': {
        'type': 'request', 'id': 41, 'method': 'mimo_twr.subscribe',
        'params': {'rate_hz': 2, 'plots': MTWR_SUBSCRIBE_PLOTS},
    },
    'response_mimo_twr_subscribe': {
        'type': 'response', 'id': 41,
        'result': {'default': False, 'rate_hz': 2,
                   'plots': [{**p, 'points': 1024} if p['quantity'] in ('drive', 'response')
                             else p for p in MTWR_SUBSCRIBE_PLOTS],
                   'quantities': MTWR_QUANTITIES},
    },
    # A manual rung change (PROTOCOL.md, "Running a MIMO TWR Test"): to a rung by its place,
    # and the move the ladder does not offer now, refused by name.
    'request_mimo_twr_level': {
        'type': 'request', 'id': 42, 'method': 'mimo_twr.level', 'params': {'rung': 0},
    },
    'response_mimo_twr_level': {
        'type': 'response', 'id': 42, 'result': {'level_db': -12},
    },
    'response_error_mimo_twr_level_not_available': {
        'type': 'response', 'id': 43,
        'error': {'code': 'refused', 'reason': 'level_not_available',
                  'message': 'The rung at -6 dB has not passed: the ladder goes up after a pass.',
                  'detail': {'rung': 1, 'asked': 2}},
    },
}


def main() -> None:
    HERE.mkdir(exist_ok=True)

    # a response carrying a spectrum and a reading; UTF-8 in the unit,
    # f64 data, and a u32 array whose 12 bytes force padding before the next
    write('response_spectrum', {
        'type': 'response', 'id': 7,
        'result': {'views': [
            {'view': 'spectrum', 'title': 'PSD Against Specification',
             'x': {'label': 'Frequency', 'unit': 'Hz', 'scale': 'log'},
             'y': {'label': 'PSD', 'unit': 'g²/Hz', 'scale': 'log'},
             'series': [
                 {'name': 'Control', 'role': 'measured', 'x': {'$array': 'a0'}, 'y': {'$array': 'a1'}},
                 {'name': 'Specification', 'role': 'reference', 'x': {'$array': 'a2'}, 'y': {'$array': 'a3'}},
             ],
             'link': 'frequency'},
            {'view': 'reading', 'title': 'Overall',
             'rows': [{'label': 'Control rms', 'value': 6.06, 'unit': 'g', 'status': 'pass'},
                      {'label': 'Lines in tolerance', 'value': 'all', 'unit': None, 'status': 'info'}]},
        ], 'counts': {'$array': 'a4'}},
    }, {
        'a0': ('f64', [5], [20.0, 80.0, 350.0, 1000.0, 2000.0]),
        'a1': ('f64', [5], [0.0101, 0.0398, 0.0403, 0.0396, 0.0099]),
        'a2': ('f64', [4], [20.0, 80.0, 1000.0, 2000.0]),
        'a3': ('f64', [4], [0.01, 0.04, 0.04, 0.01]),
        'a4': ('u32', [3], [3, 1, 4]),
    })

    # limits that say which side of them is out, under names that do not say it or say it of
    # something else: a two-sided band, and a mode's half-power band, which is no limit
    write('response_spectrum_limits', {
        'type': 'response', 'id': 33,
        'result': {'views': [
            {'view': 'spectrum', 'title': 'Kurtosis by frame, 1 outside its band',
             'x': {'label': 'Time', 'unit': 's', 'scale': 'linear'},
             'y': {'label': 'Kurtosis', 'unit': None, 'scale': 'linear'},
             'series': [
                 {'name': 'kurtosis', 'role': 'measured', 'x': {'$array': 'a0'},
                  'y': {'$array': 'a1'}},
                 {'name': 'band', 'role': 'tolerance', 'x': {'$array': 'a2'},
                  'y': {'$array': 'a3'}, 'limit_side': 'lower'},
                 {'name': 'band, above', 'role': 'tolerance', 'x': {'$array': 'a4'},
                  'y': {'$array': 'a5'}, 'limit_side': 'upper'}]},
            {'view': 'spectrum', 'title': 'Tone 1: 1 pass through 1 mode, 0 too fast',
             'x': {'label': 'Time', 'unit': 's', 'scale': 'linear'},
             'y': {'label': 'Frequency', 'unit': 'Hz', 'scale': 'log'},
             'series': [
                 {'name': 'Tone 1 sweep', 'role': 'measured', 'x': {'$array': 'a6'},
                  'y': {'$array': 'a7'}},
                 {'name': '100 Hz, Q 25: half-power band, lower', 'role': 'tolerance',
                  'x': {'$array': 'a8'}, 'y': {'$array': 'a9'}, 'limit_side': 'none'},
                 {'name': '100 Hz, Q 25: half-power band, upper', 'role': 'tolerance',
                  'x': {'$array': 'a10'}, 'y': {'$array': 'a11'}, 'limit_side': 'none'}]},
        ]},
    }, {
        'a0': ('f64', [4], [0.5, 1.5, 2.5, 3.5]),
        'a1': ('f64', [4], [3.0, 3.25, 4.5, 2.75]),
        'a2': ('f64', [2], [0.5, 3.5]),
        'a3': ('f64', [2], [2.5, 2.5]),
        'a4': ('f64', [2], [0.5, 3.5]),
        'a5': ('f64', [2], [3.5, 3.5]),
        'a6': ('f64', [3], [0.0, 30.0, 60.0]),
        'a7': ('f64', [3], [50.0, 100.0, 200.0]),
        'a8': ('f64', [2], [0.0, 60.0]),
        'a9': ('f64', [2], [98.0, 98.0]),
        'a10': ('f64', [2], [0.0, 60.0]),
        'a11': ('f64', [2], [102.0, 102.0]),
    })

    # a thinned trace marked with the request that drew it, which a zoomed plot sends again
    # with its span (`request_op_run_span`)
    write('response_spectrum_span', {
        'type': 'response', 'id': 32,
        'result': {'views': [
            {'view': 'spectrum', 'title': 'Time History',
             'x': {'label': 'Time', 'unit': 's', 'scale': 'linear'},
             'y': {'label': 'Force', 'unit': 'lbf', 'scale': 'linear'},
             'series': [{'name': '1Z+', 'role': 'measured', 'x': {'$array': 'a0'},
                         'y': {'$array': 'a1'}}],
             'span': {'method': 'op.run',
                      'params': {'op': 'project.plot',
                                 'params': {'data': 'Time History', 'records': '1'}},
                      'view': 0}},
        ], 'project': {'title': 'Bracket Survey', 'file': None, 'modified': False,
                       'objects': [{'name': 'Time History', 'kind': 'time_history',
                                    'records': 1, 'units_defined': True, 'groups': []}]}},
    }, {
        'a0': ('f64', [4], [0.0, 0.25, 0.5, 0.75]),
        'a1': ('f64', [4], [-1.5, 2.0, -0.75, 1.25]),
    })

    # an event carrying f32 data with a 2-D shape and u32 connectivity
    write('event_shape', {
        'type': 'event', 'topic': 'demo.shape', 'seq': 42,
        'data': {'views': [
            {'view': 'shape3d', 'title': 'Two Triangles', 'unit': 'm',
             'nodes': {'$array': 'n'}, 'triangles': {'$array': 't'},
             'modes': [{'index': 1, 'frequency_hz': 12.5, 'damping': None, 'shape': {'$array': 's'}},
                       {'index': 2, 'frequency_hz': 31.0, 'damping': 0.02, 'shape': {'$array': 'r'},
                        'shape_imag': {'$array': 'i'}}]},
        ]},
    }, {
        'n': ('f32', [4, 3], [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0]),
        't': ('u32', [2, 3], [0, 1, 2, 0, 2, 3]),
        's': ('f32', [4, 3], [0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 1.0, 0.0, 0.0, 0.25]),
        # a complex mode: the second has an imaginary part, so it travels
        'r': ('f32', [4, 3], [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0]),
        'i': ('f32', [4, 3], [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0]),
    })

    # the Random live display: three views, every series stepped on the run's lines
    write('event_random_live', random_live(), random_live_arrays())

    # one connection's subscribed data: a control, a response and a time plot
    write('event_random_data', random_data(), random_data_arrays())

    # one connection's MIMO data: a packed matrix block, a coherence pair, a heatmap
    write('event_mimo_random_data', *_mimo_data_build())

    # a waterfall of two records; f32 values with u32 offsets. No NaN gap:
    # the expected JSON must parse in JavaScript, which has no NaN literal
    write('response_waterfall', {
        'type': 'response', 'id': 9,
        'result': {'views': [
            {'view': 'waterfall', 'title': 'Two PSDs',
             'x': {'label': 'Frequency', 'unit': 'Hz', 'scale': 'linear'},
             'z': {'label': 'PSD', 'unit': '(m/s²)²/Hz', 'scale': 'log'},
             'records': ['101Z+', '102Z+'],
             'offsets': {'$array': 'o'}, 'x_values': {'$array': 'x'},
             'z_values': {'$array': 'z'}, 'x_range': [10.0, 40.0],
             'page': {'number': 1, 'count': 2, 'records': 4}},
        ]},
    }, {
        'o': ('u32', [3], [0, 4, 8]),
        'x': ('f32', [8], [10.0, 20.0, 30.0, 40.0, 10.0, 20.0, 30.0, 40.0]),
        'z': ('f32', [8], [0.5, 1.0, 0.25, 0.125, 2.0, 0.75, 1.0, 0.5]),
    })

    # measured motion on a mesh: three DOFs of four samples, two on one node
    write('response_motion', {
        'type': 'response', 'id': 11,
        'result': {'views': [
            {'view': 'shape3d', 'title': 'Capture 1 of 2, Acceleration', 'unit': 'm',
             'nodes': {'$array': 'n'}, 'lines': {'$array': 'l'}, 'modes': [],
             'link': 'time',
             'motion': {'label': 'Time', 'unit': 's', 'start': 0.0, 'step': 0.25,
                        'quantity': 'Acceleration', 'value_unit': 'm/s²',
                        'node': {'$array': 'd'}, 'direction': {'$array': 'u'},
                        'values': {'$array': 'v'}, 'peak': 2.5}},
        ]},
    }, {
        'n': ('f32', [3, 3], [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 2.0, 0.0, 0.0]),
        'l': ('u32', [2, 2], [0, 1, 1, 2]),
        'd': ('u32', [3], [1, 1, 2]),
        'u': ('f32', [3, 3], [0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]),
        'v': ('f32', [3, 4], [0.0, 1.5, 0.0, -1.5, 0.0, 2.0, 0.0, -2.0, 0.5, 0.0, -0.5, 0.0]),
    })

    # a matrix of three rows by two columns, f32
    write('response_matrix', {
        'type': 'response', 'id': 10,
        'result': {'views': [
            {'view': 'matrix', 'title': 'Two Sets',
             'rows': {'label': 'Identified', 'ticks': ['10.0 Hz', '20.0 Hz', '31.0 Hz'],
                      'indices': [0, 2, 3]},
             'columns': {'label': 'FE model', 'ticks': ['10.1 Hz', '30.5 Hz']},
             'values': {'$array': 'm'}, 'value_label': 'MAC', 'value_range': [0.0, 1.0]},
        ]},
    }, {
        'm': ('f32', [3, 2], [0.75, 0.125, 0.0, 0.25, 0.0625, 0.5]),
    })

    # a request that carries an array: a piece of a file a browser sends by its contents, u8
    write('request_upload', {
        'type': 'request', 'id': 11, 'method': 'project.upload',
        'params': {'name': 'modal.nc4', 'size': 13, 'offset': 8, 'upload': 'u1',
                   'data': {'$array': 'p'}},
    }, {
        'p': ('u8', [5], [137, 72, 68, 70, 13]),
    })

    # text frames: the hello both services send, the analysis service's, and an error response,
    # no arrays
    (HERE / 'hello.json').write_text(json.dumps(
        {'type': 'hello', 'protocol': 'sds/1', 'service': 'analysis', 'version': '0.1.0',
         'interface': '1.1'}) + '\n')
    # the analysis service's own: its interface, and how often it names unanswered requests
    (HERE / 'hello_analysis.json').write_text(json.dumps(
        {'type': 'hello', 'protocol': 'sds/1', 'service': 'analysis', 'version': '0.1.0',
         'interface': '2.3', 'working_s': 2.0}) + '\n')
    (HERE / 'response_error.json').write_text(json.dumps(
        {'type': 'response', 'id': 8,
         'error': {'code': 'not_found', 'message': "No operation named 'random.nope'; catalog.list names the ones that exist."}}) + '\n')

    # classical shock: the live frame (no arrays), a pulse, a subscription's data, a preview
    write('event_shock_live', {'type': 'event', 'topic': 'shock.live', 'seq': 139,
                               'data': SHOCK_LIVE}, {})
    write('event_shock_pulse', *_shock_pulse_build())
    write('event_shock_data', *_shock_data_build())
    write('response_shock_preview', *_shock_preview_build())

    # SRS shock: the live frame (no arrays), a pulse, a subscription's data, a preview
    write('event_srs_live', {'type': 'event', 'topic': 'srs.live', 'seq': 149,
                             'data': SRS_LIVE}, {})
    write('event_srs_pulse', *_srs_pulse_build())
    write('event_srs_data', *_srs_data_build())
    write('response_srs_preview', *_srs_preview_build())

    # Sine: the live frame, a subscription's data, a profile's validation
    write('event_sine_live', *_sine_live_build())
    write('event_sine_data', *_sine_data_build())
    write('response_sine_profile_validate', *_sine_validate_build())

    # Mixed Mode: the live frame and a subscription's data
    for name, (message, arrays) in MIXED_BUILT_BINARY.items():
        write(name, *_with_octave(
            message, {k: (t, list(sh), list(v)) for k, (t, sh, v) in arrays.items()}))

    # TWR: the live frame, a subscription's data, an import and a preview
    write('event_twr_live', *_twr_live_build())
    write('event_twr_data', *_twr_data_build())
    write('response_twr_reference_import', *_twr_import_build())
    write('response_twr_reference_preview', *_twr_preview_build())

    # Explorer: the live frame and a subscription's data
    write('event_explorer_live', *_explorer_live_build())
    write('event_explorer_data', *_explorer_data_build())

    # MIMO Shock: the live frame (no arrays), a pulse of each target kind, a subscription's data
    write('event_mimo_shock_live', {'type': 'event', 'topic': 'mimo_shock.live', 'seq': 209,
                                    'data': MSHOCK_LIVE}, {})
    write('event_mimo_shock_pulse', *_mshock_pulse_build())
    write('event_mimo_shock_pulse_spectrum', *_mshock_pulse_spectrum_build())
    write('event_mimo_shock_data', *_mshock_data_build())

    # MIMO Sine: the live frame, a finished pass, a subscription's data
    write('event_mimo_sine_live', *_msine_live_build())
    write('event_mimo_sine_sweep', *_msine_sweep_build())
    write('event_mimo_sine_data', *_msine_data_build())

    # Recorder: the live frame and a subscription's data (its golden run folder,
    # schema/golden/runs/recorder/, is written by the control service's own test)
    write('event_recorder_live', *_recorder_live_build())
    write('event_recorder_data', *_with_octave(*_recorder_data_build()))

    # Playback: the live frame (its golden run folder, schema/golden/runs/playback/, is
    # written by the control service's own test)
    write('event_playback_live', *_playback_live_build())

    # Modal Test: the live frame (its golden run folders, schema/golden/runs/modal_test/,
    # are written by the control service's own test)
    write('event_modal_test_live', *_modal_live_build())

    # MIMO TWR: the live frame between plays (no arrays; the scope is drawn only during a play)
    # and a subscription's data (its golden run folder, schema/golden/runs/mimo_twr/, is
    # written by the control service's own test)
    write('event_mimo_twr_live', {'type': 'event', 'topic': 'mimo_twr.live', 'seq': 402,
                                  'data': {**MTWR_LIVE, 'views': []}}, {})
    write('event_mimo_twr_data', *_mtwr_data_build())

    (HERE / 'stress_scalars.json').write_text(
        json.dumps(_stress_scalars(), indent=1) + '\n', encoding='utf-8')

    for name, message in {**TEXT_GOLDENS, **MIMO_TEXT_GOLDENS, **SHOCK_TEXT_GOLDENS,
                          **SRS_TEXT_GOLDENS, **SINE_TEXT_GOLDENS, **MIXED_TEXT_GOLDENS, **MIXED_BUILT_TEXT,
                          **TWR_TEXT_GOLDENS, **EXPLORER_TEXT_GOLDENS,
                          **RECORDER_TEXT_GOLDENS, **MSHOCK_TEXT_GOLDENS, **MSINE_TEXT_GOLDENS,
                          **PLAYBACK_TEXT_GOLDENS, **DRIVE_TEXT_GOLDENS,
                          **ARTICLE_MODEL_TEXT_GOLDENS,
                          **MODAL_TEXT_GOLDENS, **MODEL_FINDER_TEXT_GOLDENS,
                          **MTWR_TEXT_GOLDENS}.items():
        (HERE / f'{name}.json').write_text(
            json.dumps(message, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
