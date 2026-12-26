"""A matrix specification put on the lines a several-shaker module runs.

A module estimates on a frame of a power of two points, so its lines are its sample rate over
that number apart. A specification whose lines end where a frame's do is played as it stands
(`setup_convert.specification_frame`). One whose lines do not, or for a station that runs at one
rate, is read at the module's own lines here, and the largest change that makes is stated.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..core.ranges import hertz, lasting
from ..core.wording import count_of
from .setup_convert import (
    BAND_SHARE_OF_RATE,
    MOST_INLINE_POINTS_AT_LEAST,
    ConversionRefused,
    no_gap,
)

#: the sample rates and the shortest frame the several-shaker modules take, as the control
#: service checks them
LOWEST_RATE_HZ, HIGHEST_RATE_HZ, SHORTEST_FRAME = 256.0, 204_800.0, 64
#: the sample rate over the highest line a test's reference may use, as the control service has it
RATE_OVER_TOP = 2.56
#: the longest frame taken. The control service states the shortest and that it is a power of two,
#: and no longest: this is this project's own, 256 times the frame the modules start with
LONGEST_FRAME = 1 << 20
#: the longest frame offered here. This project's own
LONGEST_OFFERED = 65_536
#: a change of a level in decibels, or of a coherence, under this is none
_NOTHING = 1e-9


def number_of(value: Any) -> float:
    """A number as it was sent, with one of more digits than a float holds as infinite."""
    try:
        return float(value)
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def why_not(fs_hz: float, n_pts: float) -> str | None:
    """Why the several-shaker modules cannot run frames of `n_pts` at `fs_hz`; None where they
    can. Asked before a line is made: a frame has half its points in lines."""
    fs_hz, points = number_of(fs_hz), number_of(n_pts)
    if not math.isfinite(fs_hz):
        return 'a sample rate is a number of hertz'
    if not math.isfinite(points) or points != int(points):
        return 'a frame is a whole number of points'
    if not LOWEST_RATE_HZ <= fs_hz <= HIGHEST_RATE_HZ:
        return (f'{hertz(fs_hz)} is outside the {hertz(LOWEST_RATE_HZ, HIGHEST_RATE_HZ)} the '
                'module samples at')
    if n_pts < SHORTEST_FRAME:
        return f'a frame of {n_pts} points is shorter than the {SHORTEST_FRAME} the module takes'
    if n_pts > LONGEST_FRAME:
        return (f'a frame of {points:,.0f} points is longer than the {LONGEST_FRAME:,} taken here'
                if points < 1e15 else f'a frame is at most {LONGEST_FRAME:,} points')
    if int(n_pts) & (int(n_pts) - 1):
        return f'a frame of {n_pts} points is not a power of two'
    return None


def run_at(rate_hz: float, points: int) -> tuple[bool, str]:
    """Whether the several-shaker modules run the lines of a frame of `points` at a record's
    `rate_hz`, and that in a sentence, with what does run them where they do not."""
    df = rate_hz / points
    refusal = why_not(rate_hz, points)
    lines = f'lines {hertz(df)} apart'
    if refusal is None:
        return True, (f'The several-shaker modules run {lines} at the record\'s {hertz(rate_hz)}, '
                      f'in frames of {points} points.')
    own = 1 << (max(points, SHORTEST_FRAME) - 1).bit_length()
    while own * df < LOWEST_RATE_HZ:
        own *= 2
    other = (f' They run them at {hertz(own * df)}, in frames of {own} points.'
             if why_not(own * df, own) is None else '')
    near = 1 << (points.bit_length() - 1)
    if points & (points - 1) and why_not(rate_hz, near) is None:
        other += (f' At the record\'s rate, a frame of {lasting(near / rate_hz)} ({near} points, '
                  f'lines '
                  f'{hertz(rate_hz / near)} apart) runs as it is.')
    return False, (f'The several-shaker modules do not run {lines} at the record\'s '
                   f'{hertz(rate_hz)}: '
                   f'{refusal}.{other}')


def offered(spec: Any) -> dict[str, Any]:
    """The lines to offer a specification: its own where it is on evenly spaced ones, by the
    shortest frame of a power of two points with room above its highest line, and otherwise a
    sample rate of a power of two hertz and the shortest frame whose lines are no further apart
    than the closest two of the specification."""
    f = np.asarray(spec.abscissa, dtype=float)
    steps, top = np.diff(f), float(f[-1])
    df = float(np.min(steps))
    if np.allclose(steps, df, rtol=1e-6, atol=0.0):
        points = SHORTEST_FRAME
        while points * df < max(LOWEST_RATE_HZ, top / BAND_SHARE_OF_RATE) * (1 - 1e-9):
            points *= 2
        if points * df <= HIGHEST_RATE_HZ:
            return {'fs_hz': points * df, 'n_pts': points, 'df_hz': df}
    rate = LOWEST_RATE_HZ
    while top > rate * BAND_SHARE_OF_RATE and rate * 2 <= HIGHEST_RATE_HZ:
        rate *= 2
    points = SHORTEST_FRAME
    while rate / points > df * (1 + 1e-9) and points < LONGEST_OFFERED:
        points *= 2
    return {'fs_hz': rate, 'n_pts': points, 'df_hz': rate / points}


def on_lines(spec: Any, fs_hz: float, n_pts: int) -> tuple[Any, dict[str, Any]]:
    """`spec` read at the lines of a frame of `n_pts` at `fs_hz`, and what that changed.

    Each new line inside the band is the mix of the two lines about it, which keeps a spectral
    matrix positive semi-definite, as the control service reads a reference given inline. A
    specification drawn as a power law between breakpoints has its levels read on that law, and
    each pair keeps the coherence and phase of the mix. The limits keep their ratio to the level.

    Returns
    -------
    tuple
        The specification on the new lines, and `fs_hz`, `n_pts`, `df_hz`, `band_hz` (the first
        and last line holding it now), `band_before_hz`, `largest_change_db` (signed: the new
        lines read back at the old ones, over the old), `at_hz`, `channel` (where that change
        is; the first line and the first channel when no level changed), and
        `largest_coherence_change`.

    Raises
    ------
    ConversionRefused
        For lines the module does not run, a band above what the rate holds, and too few lines.
    """
    from ..core.data import Specification, autospectrum

    refused = why_not(fs_hz, n_pts)
    if refused:
        raise ConversionRefused(refused)
    f = np.asarray(spec.abscissa, dtype=float)
    if len(f) < 2 or np.any(np.diff(f) <= 0):
        raise ConversionRefused('its lines do not go up in frequency')
    no_gap(f, [np.real(np.atleast_2d(spec.ordinate)[k]) for k in range(spec.num_records)
               if autospectrum(spec, k)])
    values = np.nan_to_num(np.atleast_2d(np.asarray(spec.ordinate)).astype(complex))
    refs = list(spec.reference_dof or spec.response_dof)
    autos = {spec.response_dof[k]: k for k in range(spec.num_records) if autospectrum(spec, k)}
    level = np.real(values[list(autos.values())])
    written = np.flatnonzero(np.any(level > 0.0, axis=0))
    if len(written) < 2:
        raise ConversionRefused('it holds fewer than two lines')
    lo, hi = float(f[written[0]]), float(f[written[-1]])
    if hi > fs_hz / RATE_OVER_TOP * (1 + 1e-9):
        raise ConversionRefused(f'it reaches {hertz(hi)}, and a test sampled at {hertz(fs_hz)} '
                                f'holds '
                                f'lines up to {hertz(fs_hz / RATE_OVER_TOP)}: choose a higher rate')
    df = fs_hz / n_pts
    new = df * np.arange(n_pts // 2 + 1)
    inside = (new >= lo - 1e-9 * df) & (new <= hi + 1e-9 * df) & (new > 0)
    if inside.sum() < MOST_INLINE_POINTS_AT_LEAST:
        raise ConversionRefused(f'its band, {hertz(lo, hi)}, holds '
                                f'{count_of(int(inside.sum()), "line")} '
                                f'{hertz(df)} apart, and a reference holds at least '
                                f'{MOST_INLINE_POINTS_AT_LEAST}: use a longer frame')
    held, g = slice(written[0], written[-1] + 1), new[inside]

    def mixed(rows: Any, at: Any, on: Any) -> np.ndarray:
        return np.array([np.interp(at, on, row.real) + 1j * np.interp(at, on, row.imag)
                         for row in np.asarray(rows, dtype=complex)])

    at_new = mixed(values[:, held], g, f[held])
    if spec.interpolation == 'log_log':
        scale = {}
        for dof, k in autos.items():
            own = np.real(values[k, held])
            law = (np.exp(np.interp(np.log(g), np.log(f[held]), np.log(own)))
                   if np.all(own > 0) and f[held][0] > 0 else np.real(at_new[k]))
            was = np.real(at_new[k])
            scale[dof] = np.sqrt(np.divide(law, was, out=np.ones_like(law), where=was > 0))
        for k, (a, b) in enumerate(zip(spec.response_dof, refs, strict=True)):
            at_new[k] = at_new[k] * scale[a] * scale[b]
    ordinate = np.zeros((spec.num_records, new.size), dtype=complex)
    ordinate[:, inside] = at_new
    limits = {}
    for key, curve in (spec.limits or {}).items():
        full = np.full(ordinate.shape, np.nan)
        for k in autos.values():
            own = np.real(values[k, held])
            ratio = np.divide(np.real(np.asarray(curve)[k, held]), own,
                              out=np.full(own.size, np.nan), where=own > 0)
            full[k, inside] = np.real(at_new[k]) * np.interp(g, f[held], ratio)
        limits[key] = full
    out = Specification(
        abscissa=new, ordinate=ordinate, response_dof=list(spec.response_dof),
        reference_dof=refs, ordinate_dim=list(spec.ordinate_dim), **limits)
    # read back at the lines it had, as the module reads between its own
    kept = np.flatnonzero((f[held] >= g[0]) & (f[held] <= g[-1]))
    back = mixed(at_new, f[held][kept], g)
    worst = (0.0, float(g[0]), next(iter(autos)))
    for dof, k in autos.items():
        was, now = np.real(values[k, held])[kept], np.real(back[k])
        both = (was > 0) & (now > 0)
        if both.any():
            change = 10.0 * np.log10(now[both] / was[both])
            at = int(np.argmax(np.abs(change)))
            # a change under `_NOTHING` is the arithmetic's last bit, not a change: where it
            # is largest differs from one platform's math library to another's
            if abs(change[at]) > max(abs(worst[0]), _NOTHING):
                worst = (float(change[at]), float(f[held][kept][both][at]), dof)
    moved = 0.0
    for k, (a, b) in enumerate(zip(spec.response_dof, refs, strict=True)):
        if a != b and a in autos and b in autos:
            def coherence(rows: Any, k: int = k, a: str = a, b: str = b) -> np.ndarray:
                under = np.real(rows[autos[a]]) * np.real(rows[autos[b]])
                return np.divide(np.abs(rows[k]) ** 2, under, out=np.zeros(under.size),
                                 where=under > 0)
            off = np.abs(coherence(back) - coherence(values[:, held][:, kept]))
            moved = max(moved, float(off.max(initial=0.0)))
    return out, {'fs_hz': float(fs_hz), 'n_pts': int(n_pts), 'df_hz': df,
                 'band_hz': [float(g[0]), float(g[-1])], 'band_before_hz': [lo, hi],
                 'largest_change_db': 0.0 if abs(worst[0]) < _NOTHING else worst[0],
                 'at_hz': worst[1], 'channel': worst[2],
                 'largest_coherence_change': 0.0 if moved < _NOTHING else moved}


def said(change: dict[str, Any]) -> str:
    """What `on_lines` did, in a sentence."""
    db, band = change['largest_change_db'], change['band_hz']
    if db or change['largest_coherence_change']:
        most = (f'the largest change of a level is {db:+.2g} dB, at {hertz(change["at_hz"])} at '
                f'{change["channel"]}, and of a coherence '
                f'{change["largest_coherence_change"]:.2g}')
    else:
        most = 'no level and no coherence changed'
    return (f'put on the module\'s lines by interpolation: {hertz(change["df_hz"])} apart, frames '
            f'of '
            f'{change["n_pts"]} points at {hertz(change["fs_hz"])}, from {band[0]:g} to '
            f'{hertz(band[1])}; {most}')


__all__ = ['offered', 'on_lines', 'run_at', 'said', 'why_not']
