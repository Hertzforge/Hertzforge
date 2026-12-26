"""The operations a recipe may name: each measures a run (and, for a comparison, a second run)
and gives one row per channel of named numbers. Nothing here judges: the recipe's criteria are
applied to these numbers by `verdict`.

Every operation reads the samples a `data.RunData` holds and writes nothing. Spectra are Welch
estimates (Hann window, half overlap) of the reference channel's cross spectrum with each
channel: the frequency response H = Gxy / Gxx and the coherence |Gxy|^2 / (Gxx Gyy).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import signal

from .data import Channel, RunData


class CheckError(ValueError):
    """An operation that cannot measure this run, with the reason (the recipe is not judged)."""


@dataclass
class Row:
    """One channel's numbers. `group` is what the recipe's criteria select by; a measure that
    could not be taken is absent and `why` says why."""
    channel: int
    label: str
    group: str
    measures: dict[str, float] = field(default_factory=dict)
    why: dict[str, str] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Measured:
    """What an operation measured: a row per channel, and the facts it used."""
    rows: list[Row]
    #: the facts the operation used beyond each row (the reference channel, the band, the
    #: prediction), part of the evidence
    facts: dict[str, Any] = field(default_factory=dict)


def _axis(direction: str | None) -> tuple[str, float] | None:
    """'Z+' as ('Z', +1.0); None for a direction that does not read as an axis and a sign."""
    if not direction:
        return None
    text = direction.strip().upper()
    if len(text) == 2 and text[0] in 'XYZ' and text[1] in '+-':
        return text[0], 1.0 if text[1] == '+' else -1.0
    if len(text) == 1 and text in 'XYZ':
        return text, 1.0
    return None


def _reference(data: RunData, index: int) -> Channel:
    """The reference channel: the one `index` names, or (0) the first control input."""
    if index:
        channel = data.channel(int(index))
        if channel is None:
            raise CheckError(f'the run has no enabled input channel {index} to refer to')
        return channel
    channel = next((c for c in data.channels if c.role == 'control'), None)
    if channel is None:
        raise CheckError('the run has no control input; name the reference channel')
    return channel


def _segment(data: RunData, seconds: float) -> int:
    n = round(seconds * data.rate)
    n = max(16, min(n, data.samples.shape[0]))
    if data.samples.shape[0] < 2 * n:
        raise CheckError(f'the stream holds {data.samples.shape[0]} frames, fewer than two '
                         f'segments of {n}')
    return n


def _spectra(data: RunData, ref: Channel, nper: int) -> tuple[np.ndarray, np.ndarray,
                                                               np.ndarray, np.ndarray]:
    """(frequencies, Gxx of the reference, Gxy for every column, Gyy for every column)."""
    x = data.samples[:, ref.column]
    f, gxx = signal.welch(x, fs=data.rate, nperseg=nper)
    _, gxy = signal.csd(x[:, None], data.samples, fs=data.rate, nperseg=nper, axis=0)
    _, gyy = signal.welch(data.samples, fs=data.rate, nperseg=nper, axis=0)
    return f, gxx, gxy, gyy


def _band(f: np.ndarray, low: float, high: float) -> np.ndarray:
    keep = (f >= low) & (f <= high) & (f > 0)
    if not keep.any():
        raise CheckError(f'no spectral line falls in {low:g} to {high:g} Hz')
    return keep


def _number(params: Mapping[str, Any], name: str) -> float:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CheckError(f'parameter {name!r} is not a number')
    return float(value)


def transfer_to_reference(data: RunData, params: Mapping[str, Any],
                          inputs: Mapping[str, RunData]) -> Measured:
    """In-axis and polarity: each channel's response to the reference channel over a band
    below the first resonance, where a fixture moves as a rigid body. A channel in the
    reference's axis reads the same motion: `gain` (|H|, averaged over the band) near 1,
    `coherence` near 1, and `polarity_as_table` 1 when the sign of H (its real part, averaged)
    is the sign the two directions in the table say (Z+ against Z+ is +, Z- against Z+ is -),
    else 0. The sign is read only where the channel's coherence reaches `coherence_min`: below
    it H is noise, and its sign says nothing (a dead channel has no polarity to pass). A
    channel in another axis reads little: its `gain` is the cross-axis fraction."""
    low, high = _number(params, 'low_hz'), _number(params, 'high_hz')
    least = _number(params, 'coherence_min')
    ref = _reference(data, int(params.get('reference') or 0))
    ref_axis = _axis(ref.direction)
    if ref_axis is None:
        raise CheckError(f'the reference channel {ref.index} ({ref.label}) has no direction in '
                         'the table, so no channel can be put in or out of its axis')
    nper = _segment(data, _number(params, 'segment_s'))
    f, gxx, gxy, gyy = _spectra(data, ref, nper)
    keep = _band(f, low, high)
    rows = []
    for c in data.channels:
        if c.index == ref.index:
            continue
        h = gxy[keep, c.column] / gxx[keep]
        coh = np.abs(gxy[keep, c.column]) ** 2 / (gxx[keep] * gyy[keep, c.column])
        axis = _axis(c.direction)
        row = Row(c.index, c.label, 'no_direction' if axis is None else
                  'in_axis' if axis[0] == ref_axis[0] else 'cross_axis',
                  data={'direction': c.direction, 'reference_direction': ref.direction})
        coh = np.nan_to_num(coh)
        row.measures['coherence'] = float(np.mean(coh))
        row.measures['gain'] = float(np.mean(np.abs(h)))
        mean_h = complex(np.mean(h))
        row.measures['phase_deg'] = float(np.degrees(np.angle(mean_h)))
        if axis is None:
            row.why['polarity_as_table'] = 'the table gives this channel no direction'
        elif row.measures['coherence'] < least:
            row.why['polarity_as_table'] = (
                f'its coherence with the reference, {row.measures["coherence"]:.3g}, is below '
                f'{least:g}, so its sign cannot be read')
        elif axis[0] == ref_axis[0]:
            expected = axis[1] * ref_axis[1]
            row.data['expected_sign'] = '+' if expected > 0 else '-'
            row.data['measured_sign'] = '+' if mean_h.real > 0 else '-'
            row.measures['polarity_as_table'] = 1.0 if np.sign(mean_h.real) == expected else 0.0
        rows.append(row)
    return Measured(rows, {'reference_channel': ref.index, 'reference_direction': ref.direction,
                           'band_hz': [low, high], 'lines': int(keep.sum()),
                           'segment_frames': nper})


def profile_rms(breakpoints: list[dict[str, Any]]) -> tuple[float, float, float]:
    """(rms, lowest Hz, highest Hz) of a PSD profile given by its breakpoints (frequency and
    PSD), straight lines between them on log-log axes, as a profile is drawn."""
    points = sorted((float(b['freq_hz']), float(b['psd_g2_hz'])) for b in breakpoints
                    if isinstance(b, dict) and isinstance(b.get('freq_hz'), (int, float))
                    and isinstance(b.get('psd_g2_hz'), (int, float)))
    if len(points) < 2 or any(f <= 0 or p <= 0 for f, p in points):
        raise CheckError('the setup\'s profile has fewer than two breakpoints with a frequency '
                         'and a PSD above zero')
    f = np.geomspace(points[0][0], points[-1][0], 4000)
    psd = np.exp(np.interp(np.log(f), np.log([p[0] for p in points]),
                           np.log([p[1] for p in points])))
    return float(np.sqrt(np.trapezoid(psd, f))), points[0][0], points[-1][0]


def _profile(data: RunData) -> list[dict[str, Any]]:
    setup = data.run.setup
    for path in (('resolved', 'profile', 'breakpoints'), ('config', 'profile', 'breakpoints')):
        value: Any = setup
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, list) and all('psd_g2_hz' in b for b in value
                                           if isinstance(b, dict)):
            return value
    raise CheckError('the run\'s setup holds no PSD profile to predict from')


def level_against_prediction(data: RunData, params: Mapping[str, Any],
                             inputs: Mapping[str, RunData]) -> Measured:
    """The low-level read: each channel's RMS over the profile's band, and for the control
    channel (and any channel `predictions` names, by its full-level RMS) the prediction scaled
    to the run's level, 10^(dB/20) of the full-level RMS, and the error between them in dB.
    `rms_of_range` is the RMS as a fraction of the channel's range, which a dead channel reads
    as nearly 0. The run's level is the `level_db` parameter, or the run log's last level."""
    level = params.get('level_db')
    if level is None:
        level = data.level_db()
        if level is None:
            raise CheckError('the run log names no level and no level_db was given')
    if isinstance(level, bool) or not isinstance(level, (int, float)):
        raise CheckError('parameter \'level_db\' is not a number')
    full, low, high = profile_rms(_profile(data))
    scale = 10.0 ** (float(level) / 20.0)
    ref = _reference(data, int(params.get('reference') or 0))
    predictions = params.get('predictions') or {}
    if not isinstance(predictions, Mapping):
        raise CheckError('parameter \'predictions\' maps a channel number to its full-level RMS')
    nper = _segment(data, _number(params, 'segment_s'))
    f, gyy = signal.welch(data.samples, fs=data.rate, nperseg=nper, axis=0)
    keep = _band(f, low, high)
    df = float(f[1] - f[0])
    rows = []
    for c in data.channels:
        rms = float(np.sqrt(np.sum(gyy[keep, c.column]) * df))
        row = Row(c.index, c.label, 'control' if c.index == ref.index else 'monitor')
        row.measures['rms'] = rms
        if c.range_max:
            row.measures['rms_of_range'] = rms / c.range_max
        else:
            row.why['rms_of_range'] = 'the table gives this channel no range'
        predicted = (full if c.index == ref.index
                     else predictions.get(str(c.index), predictions.get(c.index)))
        if isinstance(predicted, (int, float)) and not isinstance(predicted, bool) \
                and predicted > 0:
            row.measures['predicted_rms'] = float(predicted) * scale
            row.measures['level_error_db'] = (20.0 * np.log10(rms / (float(predicted) * scale))
                                              if rms > 0 else -999.0)
        else:
            row.why['level_error_db'] = 'no prediction for this channel'
        rows.append(row)
    return Measured(rows, {'reference_channel': ref.index, 'level_db': float(level),
                           'full_level_rms': full, 'band_hz': [low, high],
                           'segment_frames': nper})


def signature_against(data: RunData, params: Mapping[str, Any],
                      inputs: Mapping[str, RunData]) -> Measured:
    """The pre and post signature: each channel's response to the reference channel in this
    run (post) against the same in the `reference_run` (pre), over a band, on the lines where
    the coherence before is at least `coherence_min`. `change_db` is the largest change of |H| in
    dB; `polarity_same` is 1 when the two responses agree in sign (the real part of
    H_post conj(H_pre), summed over the lines, is above zero), else 0; `peak_shift_pct` is the
    shift of the largest peak of |H|, in percent of its frequency before, where there is a
    peak at least `peak_ratio` times the band's median."""
    pre = inputs.get('reference_run')
    if pre is None:
        raise CheckError('the signature needs the run before (reference_run)')
    low, high = _number(params, 'low_hz'), _number(params, 'high_hz')
    least, ratio = _number(params, 'coherence_min'), _number(params, 'peak_ratio')
    index = int(params.get('reference') or 0)
    ref_post, ref_pre = _reference(data, index), _reference(pre, index)
    if ref_post.index != ref_pre.index:
        raise CheckError(f'the reference channel is {ref_pre.index} before and '
                         f'{ref_post.index} after')
    if abs(pre.rate - data.rate) > 1e-9:
        raise CheckError(f'the runs were sampled at {pre.rate:g} and {data.rate:g} Hz')
    nper = _segment(data, _number(params, 'segment_s'))
    f, gxx, gxy, gyy = _spectra(data, ref_post, nper)
    _f0, gxx0, gxy0, gyy0 = _spectra(pre, ref_pre, nper)
    keep = _band(f, low, high)
    rows = []
    for c in data.channels:
        if c.index == ref_post.index:
            continue
        row = Row(c.index, c.label, 'response', data={'reference_run_uid':
                                                       pre.run.manifest.get('run_uid')})
        before = pre.channel(c.index)
        if before is None:
            row.why.update({k: 'the run before has no such channel' for k in
                            ('change_db', 'polarity_same', 'peak_shift_pct')})
            rows.append(row)
            continue
        h = gxy[keep, c.column] / gxx[keep]
        h0 = gxy0[keep, before.column] / gxx0[keep]
        coh = np.nan_to_num(np.abs(gxy[keep, c.column]) ** 2 / (gxx[keep] * gyy[keep, c.column]))
        coh0 = np.nan_to_num(np.abs(gxy0[keep, before.column]) ** 2
                             / (gxx0[keep] * gyy0[keep, before.column]))
        # the lines the run before reads clearly are the signature; a channel that reads
        # nothing there now (dead, unplugged) is a change, not a line left out
        good = (coh0 >= least) & (np.abs(h0) > 0)
        row.measures['lines_judged'] = float(good.sum())
        row.measures['coherence_after'] = float(np.mean(coh[good])) if good.any() else 0.0
        if not good.any():
            row.why.update({k: f'no line has coherence of at least {least:g} in the run before'
                            for k in ('change_db', 'polarity_same', 'peak_shift_pct')})
            rows.append(row)
            continue
        change = 20.0 * np.log10(np.maximum(np.abs(h[good]), 1e-12) / np.abs(h0[good]))
        row.measures['change_db'] = float(np.max(np.abs(change)))
        row.data['change_db_at_hz'] = float(f[keep][good][int(np.argmax(np.abs(change)))])
        if row.measures['coherence_after'] >= least:
            row.measures['polarity_same'] = 1.0 if float(
                np.sum((h[good] * np.conj(h0[good])).real)) > 0 else 0.0
        else:
            row.why['polarity_same'] = (
                f'its coherence on the signature\'s lines is {row.measures["coherence_after"]:.3g}'
                f' now, below {least:g}, so its sign cannot be read')
        mag0, mag = np.abs(h0), np.abs(h)
        peak0 = int(np.argmax(mag0))
        if mag0[peak0] >= ratio * float(np.median(mag0)):
            fk = f[keep]
            row.measures['peak_shift_pct'] = float(
                100.0 * abs(fk[int(np.argmax(mag))] - fk[peak0]) / fk[peak0])
            row.data['peak_hz_before'] = float(fk[peak0])
            row.data['peak_hz_after'] = float(fk[int(np.argmax(mag))])
        else:
            row.why['peak_shift_pct'] = (f'no peak of at least {ratio:g} times the median in '
                                         'the run before')
        rows.append(row)
    return Measured(rows, {'reference_channel': ref_post.index, 'band_hz': [low, high],
                           'coherence_min': least, 'segment_frames': nper,
                           'reference_run': pre.reference()})


#: the operations a recipe may name, by name
OPERATIONS: dict[str, Callable[[RunData, Mapping[str, Any], Mapping[str, RunData]], Measured]] = {
    'transfer_to_reference': transfer_to_reference,
    'level_against_prediction': level_against_prediction,
    'signature_against': signature_against,
}

# the confirmation runs' operations, kept in a module of their own (`probes`)
from .probes import OPERATIONS as _PROBES

OPERATIONS.update(_PROBES)

# the operations on a derivation in a project (`specify`)
from .specify import OPERATIONS as _SPECIFY

OPERATIONS.update(_SPECIFY)
