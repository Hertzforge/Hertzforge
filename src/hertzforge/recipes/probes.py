"""The confirmation runs' own operations: the low-level probe, TEDS against the channel table,
the truth gauge against the control channel, and the amplifier's projection to full level.

Like `checks`, each reads a `data.RunData` and gives one row per channel of named numbers, and
nothing here judges: the recipe's criteria do (`verdict`). A measure that cannot be taken on a
row is left out with the reason (`Row.why`); an operation that cannot measure the run at all
raises `checks.CheckError` with the reason, and the recipe is not judged.

- `probe_channels`: each input's IEPE bias where the run folder records one, its noise floor
  (the noise it reads outside the test band, carried across the band, as a fraction of its
  range), its dropouts (stream gaps, samples that are not numbers, and runs of samples stuck at
  one value) and its response (how far the test band stands above that noise, in dB).
- `teds_against_table`: each input's TEDS record (`teds.json` in the run folder) against its
  table row: the sensitivity's error in percent, and whether the serial number and units agree.
- `gauge_against_control`: a named level-check channel against the control channel over the
  test band: the level error in dB and the coherence.
- `drive_projection`: each drive's rms, measured at a low level once the loop was engaged,
  projected to full level against the drive ceiling of the run's setup.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from typing import Any

import numpy as np
from scipy import signal

from .checks import CheckError, Measured, Row, _number, _profile, _reference, _segment, profile_rms
from .data import RunData

#: the TEDS file a run folder may hold, and its format
TEDS_FILE = 'teds.json'
TEDS_FORMAT = 'hertzforge-teds/1'


def _band_or_profile(data: RunData, params: Mapping[str, Any]) -> tuple[float, float]:
    """The test band: `low_hz` and `high_hz`, or (both 0) the setup's profile's band."""
    low, high = _number(params, 'low_hz'), _number(params, 'high_hz')
    if low > 0 and high > low:
        return low, high
    if low == 0 and high == 0:
        _rms, low, high = profile_rms(_profile(data))
        return low, high
    raise CheckError(f'the band {low:g} to {high:g} Hz is not a band; give both edges, or 0 '
                     'and 0 for the setup\'s profile')


def _noise_band(data: RunData, params: Mapping[str, Any], low: float,
                high: float) -> tuple[float, float]:
    """Where an input reads only noise: `noise_band_hz`, or (0, 0) the band above the test
    band (from 1.25 times its top to 0.45 of the sample rate) when that is at least a tenth
    of the Nyquist band wide, else the band below it (from 1 Hz to its bottom over 1.25)."""
    given = params.get('noise_band_hz')
    if not (isinstance(given, list) and len(given) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in given)):
        raise CheckError('parameter \'noise_band_hz\' is [low, high], or [0, 0] for the band '
                         'outside the test band')
    if given[0] > 0 and given[1] > given[0]:
        return float(given[0]), float(given[1])
    nyquist = data.rate / 2.0
    above = (1.25 * high, 0.9 * nyquist)
    if above[1] - above[0] >= 0.1 * nyquist:
        return above
    below = (1.0, low / 1.25)
    if below[1] - below[0] >= 2.0:
        return below
    raise CheckError(f'the test band {low:g} to {high:g} Hz leaves no band of noise alone at '
                     f'{data.rate:g} Hz; name one (noise_band_hz)')


def _stuck_runs(x: np.ndarray, least: int) -> tuple[int, int]:
    """(how many runs of at least `least` samples hold one value, the longest such run)."""
    same = np.diff(x) == 0
    if not same.any():
        return 0, 0
    edges = np.diff(np.concatenate(([0], same.astype(np.int8), [0])))
    lengths = np.flatnonzero(edges == -1) - np.flatnonzero(edges == 1) + 1
    long = lengths[lengths >= least]
    return int(long.size), int(long.max()) if long.size else 0


def _iepe(row: Mapping[str, Any]) -> float | None:
    value = row.get('iepe_bias_v')
    if row.get('interface') == 'iepe' and isinstance(value, (int, float)) \
            and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _drive_alongside(data: RunData) -> np.ndarray | None:
    """The run's first drive over the frames of its input samples, or None when the run has
    no drive stream covering them."""
    drives = data.run.streams.get('drives')
    if drives is None or not drives.channels:
        return None
    parts = [block for _first, block in drives.blocks(1 << 16)]
    if not parts:
        return None
    drive = np.concatenate(parts).astype(np.float64)
    description = drives.description if isinstance(drives.description, dict) else {}
    first = description.get('first_station_frame')
    at = data.first_frame - (int(first) if isinstance(first, int) else 0)
    n = data.samples.shape[0]
    if at < 0 or at + n > drive.shape[0]:
        return None
    return drive[at:at + n, 0] if drive.ndim == 2 else drive[at:at + n]


def probe_channels(data: RunData, params: Mapping[str, Any],
                   inputs: Mapping[str, RunData]) -> Measured:
    """The low-level probe, one row per input (group `input`): `recorded_iepe_bias_v`, the IEPE
    bias the run folder's table records for an IEPE row (what the table says, not a measured
    bias; an IEPE row whose table records none says so and is not checked); `drive_coherence`,
    the mean coherence over the test band between the row and the drive (the control channel
    where the run has no drive stream), so a floating input that picks up hum or noise is no
    response; `noise_of_range`, the rms of the noise band's
    density carried across the test band, over the row's range; `response_db`, the test band's
    mean density over the noise band's; and `dropouts`, the stream's gaps plus, on the row,
    samples that are not numbers and runs of at least `stuck_frames` samples at one value."""
    low, high = _band_or_profile(data, params)
    noise_low, noise_high = _noise_band(data, params, low, high)
    least = int(_number(params, 'stuck_frames'))
    if least < 2:
        raise CheckError('parameter \'stuck_frames\' is at least 2')
    nper = _segment(data, _number(params, 'segment_s'))
    stream = data.run.streams[data.stream]
    gaps = stream.description.get('gaps') if isinstance(stream.description, dict) else None
    gap_count = len(gaps) if isinstance(gaps, list) else 0
    finite = np.isfinite(data.samples)
    f, gyy = signal.welch(np.where(finite, data.samples, 0.0), fs=data.rate, nperseg=nper,
                          axis=0)
    band = (f >= low) & (f <= high)
    noise = (f >= noise_low) & (f <= noise_high)
    if band.sum() < 2 or noise.sum() < 2:
        raise CheckError(f'fewer than two spectral lines in the test band or the noise band '
                         f'at {f[1] - f[0]:g} Hz a line')
    rows_by_index = {int(r['index']): r for r in data.run.rows
                     if isinstance(r, dict) and 'index' in r}
    clean = np.where(finite, data.samples, 0.0)
    against = _drive_alongside(data)
    against_name = 'drive'
    if against is None:
        against = clean[:, _reference(data, 0).column]
        against_name = 'control channel'
    against = np.where(np.isfinite(against), against, 0.0)
    rows = []
    without_bias = []
    for c in data.channels:
        table_row = rows_by_index.get(c.index, {})
        row = Row(c.index, c.label, 'input')
        bias = _iepe(table_row)
        if bias is not None:
            row.measures['recorded_iepe_bias_v'] = bias
        elif table_row.get('interface') == 'iepe':
            without_bias.append(c.index)
            row.why['recorded_iepe_bias_v'] = ('the table records no IEPE bias for this IEPE '
                                               'channel, so its bias is not checked')
        fc, coh = signal.coherence(against, clean[:, c.column], fs=data.rate, nperseg=nper)
        lines = (fc >= low) & (fc <= high)
        row.measures['drive_coherence'] = float(np.mean(np.nan_to_num(coh[lines])))
        x = data.samples[:, c.column]
        bad = int((~finite[:, c.column]).sum())
        runs, longest = _stuck_runs(x[finite[:, c.column]], least)
        row.measures['dropouts'] = float(gap_count + bad + runs)
        row.data.update({'stream_gaps': gap_count, 'not_a_number': bad, 'stuck_runs': runs,
                         'longest_stuck_frames': longest})
        in_band = float(np.mean(gyy[band, c.column]))
        floor = float(np.mean(gyy[noise, c.column]))
        row.data['noise_density'] = math.sqrt(floor)
        row.measures['response_db'] = (10.0 * math.log10(in_band / floor) if floor > 0
                                       and in_band > 0 else (999.0 if in_band > 0 else -999.0))
        if c.range_max:
            row.measures['noise_of_range'] = math.sqrt(floor * (high - low)) / c.range_max
        else:
            row.why['noise_of_range'] = 'the table gives this channel no range'
        rows.append(row)
    facts: dict[str, Any] = {'band_hz': [low, high], 'noise_band_hz': [noise_low, noise_high],
                             'segment_frames': nper, 'stuck_frames': least,
                             'stream_gaps': gap_count, 'coherence_against': against_name}
    if without_bias:
        facts['iepe_rows_without_bias'] = without_bias
    return Measured(rows, facts)


def _teds(folder: str) -> dict[int, dict[str, Any]]:
    path = os.path.join(folder, TEDS_FILE)
    if not os.path.isfile(path):
        raise CheckError(f'the run folder holds no TEDS data ({TEDS_FILE}), so no channel\'s '
                         'TEDS can be read against the table')
    try:
        with open(path, encoding='utf-8') as f:
            body = json.load(f)
    except (OSError, ValueError) as error:
        raise CheckError(f'{TEDS_FILE} cannot be read: {error}') from None
    if not isinstance(body, dict) or body.get('format') != TEDS_FORMAT \
            or not isinstance(body.get('channels'), list):
        raise CheckError(f'{TEDS_FILE} is not {TEDS_FORMAT} with a list of channels')
    out = {}
    for one in body['channels']:
        if isinstance(one, dict) and isinstance(one.get('index'), int) \
                and not isinstance(one.get('index'), bool):
            out[int(one['index'])] = one
    return out


def teds_against_table(data: RunData, params: Mapping[str, Any],
                       inputs: Mapping[str, RunData]) -> Measured:
    """TEDS against the channel table, one row per input (group `input`): `sensitivity_error_pct`,
    |table - TEDS| over TEDS in percent; `serial_matches` and `units_match` (1 or 0) where both
    the TEDS record and the table give one. A row with no TEDS record has no measure and says
    so. Read from `teds.json` in the run folder (`{"format": "hertzforge-teds/1", "channels":
    [{"index", "sensitivity_mv_per_eu", "units", "serial_number", "make", "model"}]}`); a run
    folder without one is not judged."""
    teds = _teds(data.folder)
    rows_by_index = {int(r['index']): r for r in data.run.rows
                     if isinstance(r, dict) and 'index' in r}
    rows = []
    for c in data.channels:
        table_row = rows_by_index.get(c.index, {})
        record = teds.get(c.index)
        row = Row(c.index, c.label, 'input')
        if record is None:
            row.why.update({k: f'no TEDS record for channel {c.index}'
                            for k in ('sensitivity_error_pct', 'serial_matches', 'units_match')})
            rows.append(row)
            continue
        given, table = record.get('sensitivity_mv_per_eu'), table_row.get(
            'sensitivity_mv_per_eu')
        row.data.update({'teds_sensitivity_mv_per_eu': given,
                         'table_sensitivity_mv_per_eu': table})
        if isinstance(given, (int, float)) and not isinstance(given, bool) and given > 0 \
                and isinstance(table, (int, float)) and not isinstance(table, bool):
            row.measures['sensitivity_error_pct'] = 100.0 * abs(float(table) - float(given)) \
                / float(given)
        else:
            row.why['sensitivity_error_pct'] = ('the TEDS record or the table gives no '
                                                'sensitivity above zero')
        for measure, key in (('serial_matches', 'serial_number'), ('units_match', 'units')):
            a, b = record.get(key), table_row.get(key)
            if isinstance(a, str) and a.strip() and isinstance(b, str) and b.strip():
                row.measures[measure] = 1.0 if a.strip() == b.strip() else 0.0
                row.data[f'teds_{key}'], row.data[f'table_{key}'] = a, b
            else:
                row.why[measure] = f'the TEDS record or the table gives no {key}'
        rows.append(row)
    return Measured(rows, {'teds_file': TEDS_FILE, 'teds_channels': sorted(teds)})


def gauge_against_control(data: RunData, params: Mapping[str, Any],
                          inputs: Mapping[str, RunData]) -> Measured:
    """The truth gauge: the level-check channel `gauge` against the control channel
    (`reference`, 0 for the first control input) over the test band (`low_hz`, `high_hz`, 0 and
    0 for the setup's profile). One row (group `gauge`): `level_error_db`, 20 log10 of the
    gauge's rms over the control's in the band; `coherence`, the two channels' mean coherence
    over the band; and `sign_agrees`, 1 when the gauge reads in phase with the control, read
    only where the coherence reaches `coherence_min`."""
    index = int(_number(params, 'gauge'))
    if index <= 0:
        raise CheckError('no level-check channel is named (gauge); the sequence step names it')
    ref = _reference(data, int(params.get('reference') or 0))
    gauge = data.channel(index)
    if gauge is None:
        raise CheckError(f'the run has no enabled input channel {index} to read as the gauge')
    if gauge.index == ref.index:
        raise CheckError(f'the gauge is the control channel {index} itself')
    low, high = _band_or_profile(data, params)
    nper = _segment(data, _number(params, 'segment_s'))
    x, y = data.samples[:, ref.column], data.samples[:, gauge.column]
    f, gxx = signal.welch(x, fs=data.rate, nperseg=nper)
    _f, gyy = signal.welch(y, fs=data.rate, nperseg=nper)
    _f, gxy = signal.csd(x, y, fs=data.rate, nperseg=nper)
    keep = (f >= low) & (f <= high) & (f > 0)
    if keep.sum() < 2:
        raise CheckError(f'fewer than two spectral lines fall in {low:g} to {high:g} Hz')
    df = float(f[1] - f[0])
    control_rms = math.sqrt(float(np.sum(gxx[keep])) * df)
    gauge_rms = math.sqrt(float(np.sum(gyy[keep])) * df)
    row = Row(gauge.index, gauge.label, 'gauge',
              data={'control_channel': ref.index, 'control_rms': control_rms,
                    'gauge_rms': gauge_rms})
    if control_rms > 0 and gauge_rms > 0:
        row.measures['level_error_db'] = 20.0 * math.log10(gauge_rms / control_rms)
    else:
        row.why['level_error_db'] = 'the gauge or the control channel reads nothing in the band'
    coh = np.nan_to_num(np.abs(gxy[keep]) ** 2 / (gxx[keep] * gyy[keep]))
    row.measures['coherence'] = float(np.mean(coh))
    least = _number(params, 'coherence_min')
    if row.measures['coherence'] >= least:
        # both read in the control's axis and direction: the gauge's response to the
        # control is in phase (its real part, summed over the band, above zero)
        row.measures['sign_agrees'] = 1.0 if float(np.sum(gxy[keep].real)) > 0 else 0.0
    else:
        row.why['sign_agrees'] = (f'the coherence, {row.measures["coherence"]:.3g}, is below '
                                  f'{least:g}, so the sign cannot be read')
    return Measured([row], {'reference_channel': ref.index, 'gauge_channel': gauge.index,
                            'band_hz': [low, high], 'segment_frames': nper})


def _ceiling(data: RunData) -> float:
    """The drive ceiling of the run's own setup: a recipe cannot raise it."""
    setup = data.run.setup if isinstance(data.run.setup, dict) else {}
    for part in ('resolved', 'config'):
        control = setup.get(part, {}).get('control') if isinstance(setup.get(part),
                                                                     dict) else None
        value = control.get('drive_ceiling_vrms') if isinstance(control, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
    raise CheckError('the run\'s setup names no drive ceiling (control.drive_ceiling_vrms); '
                     'the projection has nothing to stand against')


def _engaged_frame(data: RunData, state: str) -> int | None:
    """The station frame of the first log entry that moves the run into `state`."""
    for entry in data.run.log:
        d = entry.get('data') if isinstance(entry, dict) else None
        if isinstance(d, dict) and d.get('to') == state and isinstance(entry.get('frame'), int):
            return int(entry['frame'])
    return None


def drive_projection(data: RunData, params: Mapping[str, Any],
                     inputs: Mapping[str, RunData]) -> Measured:
    """The amplifier's projection: from the log entry that moves the run into `after_state`
    on, the run is cut into blocks of `block_s`. The control's rms in a block is taken over the
    profile's band only, so content outside it (which the profile does not ask for, and the
    drive did not make) cannot shrink the gain. A block whose in-band control rms stands within
    `levels_db` of the profile's full-level rms is a low-level block, and in each such block
    each drive's whole rms over the control's in-band rms is its gain. The drive at
    `full_level_db` is the median gain times the full-level rms scaled to that level. One row
    per drive (group `drive`): `projected_vrms`, and `headroom_db`, 20 log10 of the ceiling over
    the projection less `nonlinearity_margin_db`, the margin kept for an amplifier and shaker
    that do not scale linearly up to full level. The ceiling is the setup's own
    `control.drive_ceiling_vrms`; no parameter raises it."""
    full, band_low, band_high = profile_rms(_profile(data))
    level = _number(params, 'full_level_db')
    margin = _number(params, 'nonlinearity_margin_db')
    if margin < 0:
        raise CheckError('parameter \'nonlinearity_margin_db\' is at least 0')
    ceiling = _ceiling(data)
    ref = _reference(data, int(params.get('reference') or 0))
    span = params.get('levels_db')
    if not (isinstance(span, list) and len(span) == 2 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in span)
            and span[0] < span[1]):
        raise CheckError('parameter \'levels_db\' is [low, high] in dB of full level')
    state = params.get('after_state')
    if not isinstance(state, str) or not state:
        raise CheckError('parameter \'after_state\' names the state the loop drives in')
    drives = data.run.streams.get('drives')
    if drives is None or not drives.channels:
        raise CheckError('the run has no drive stream to project')
    first = _engaged_frame(data, state)
    if first is None:
        raise CheckError(f'the run log never says the run went to {state!r}, so no block is '
                         'known to be under control')
    parts = [block for _first, block in drives.blocks(1 << 16)]
    drive = np.concatenate(parts).astype(np.float64)
    description = drives.description if isinstance(drives.description, dict) else {}
    drive_first = description.get('first_station_frame')
    drive_first = int(drive_first) if isinstance(drive_first, int) else 0
    n = max(16, round(_number(params, 'block_s') * data.rate))
    x = data.samples[:, ref.column]
    start = max(first - data.first_frame, 0)
    lines = np.fft.rfftfreq(n, 1.0 / data.rate)
    in_band = (lines >= band_low) & (lines <= band_high)
    gains: list[np.ndarray] = []
    levels = []
    for at in range(start, x.shape[0] - n + 1, n):
        spectrum = np.fft.rfft(x[at:at + n])
        # Parseval: the block's mean square carried by the profile's band alone (the lines
        # other than 0 and Nyquist count twice in a one-sided spectrum)
        weight = np.where((lines > 0) & (lines < data.rate / 2.0), 2.0, 1.0)
        power = float(np.sum(weight[in_band] * np.abs(spectrum[in_band]) ** 2)) / n ** 2
        control = math.sqrt(power)
        if control <= 0:
            continue
        level_db = 20.0 * math.log10(control / full)
        if not span[0] <= level_db <= span[1]:
            continue
        d0 = at + data.first_frame - drive_first
        if d0 < 0 or d0 + n > drive.shape[0]:
            continue
        rms = np.sqrt(np.mean(drive[d0:d0 + n] ** 2, axis=0))
        gains.append(rms / control)
        levels.append(level_db)
    if not gains:
        raise CheckError(f'no block of {n} frames after {state!r} has the control within '
                         f'{span[0]:g} to {span[1]:g} dB of full level')
    gain = np.median(np.stack(gains), axis=0)
    target = full * 10.0 ** (level / 20.0)
    rows = []
    rows_by_index = {int(r['index']): r for r in data.run.rows
                     if isinstance(r, dict) and 'index' in r}
    for k, index in enumerate(drives.channels):
        label = str(rows_by_index.get(int(index), {}).get('description') or f'ch{index}')
        projected = float(gain[k]) * target
        row = Row(int(index), label, 'drive',
                  data={'gain_v_per_unit': float(gain[k]), 'ceiling_vrms': ceiling})
        row.measures['projected_vrms'] = projected
        if projected > 0:
            row.measures['headroom_db'] = 20.0 * math.log10(ceiling / projected) - margin
        else:
            row.why['headroom_db'] = 'the drive read nothing in the low-level blocks'
        rows.append(row)
    return Measured(rows, {'reference_channel': ref.index, 'full_level_rms': full,
                           'full_level_db': level, 'ceiling_vrms': ceiling,
                           'nonlinearity_margin_db': margin, 'control_band_hz': [band_low,
                                                                                band_high],
                           'after_state': state, 'block_frames': n, 'blocks': len(gains),
                           'levels_db_measured': [min(levels), max(levels)]})


#: the operations this module adds to `checks.OPERATIONS`
OPERATIONS = {
    'probe_channels': probe_channels,
    'teds_against_table': teds_against_table,
    'gauge_against_control': gauge_against_control,
    'drive_projection': drive_projection,
}
