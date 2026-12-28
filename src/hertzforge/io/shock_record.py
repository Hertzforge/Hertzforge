"""Whether a several-shaker shock test can hold a shock specification in one record.

MIMO Shock plays a target spectrum as one record: a wavelet for each of its bands, one after another
from the highest to the lowest, a lead before them and four periods of the lowest after. The
wavelets are of the half cycles usual for the bands' spacing (`usual_half_cycles`) where the record
holds them, and of the most it does hold where it does not (`half_cycles`), `HALF_CYCLES` at the
fewest. They are to end within three quarters of the record, and a record is at most
`LONGEST_RECORD` samples, so a low frequency is held at a low sample rate or not at all. The numbers
here are the control service's own (`crates/hertzforge-mimo-shock`, `crates/hertzforge-srs`)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from ..core.ranges import digits, hertz, lasting
from ..core.shock_synthesis import RATE_RATIO
from ..core.specify_findings import SpecifyFinding

#: the longest record the module takes, in samples, and the share the target ends within
LONGEST_RECORD, SHARE_PLAYED = 16_384, 0.75
#: the fewest half cycles of a wavelet, the periods of the lowest that follow them, and the lead, s
HALF_CYCLES, TAIL_PERIODS, LEAD_S = 5, 4.0, 0.05
#: the sample rate a draft of the module opens with, and those tried below it, Hz
DEFAULT_RATE = 51_200.0
RATES = (DEFAULT_RATE, 25_600.0, 20_480.0, 12_800.0, 10_240.0, 8_192.0, 6_400.0, 5_120.0, 4_096.0,
         3_200.0, 2_560.0, 2_048.0, 1_600.0, 1_280.0, 1_024.0)
#: the lowest sample rate over the highest band the module is given where no rate has
#: `RATE_RATIO` of it and a record that holds the target. This project's own
LEAST_RATIO = 2.56


def centres(bands: Mapping[str, Any]) -> np.ndarray:
    """The bands' centers as the control service steps them: from the lowest frequency up, to the
    first at or over the highest."""
    step, out = 2.0 ** (1.0 / float(bands['bands_per_octave'])), [float(bands['f_lo_hz'])]
    while out[-1] < float(bands['f_hi_hz']) / (1.0 + 1e-9):
        out.append(out[-1] * step)
    return np.array(out)


def seconds(at: np.ndarray) -> float:
    """How long the target of bands centered `at` these frequencies plays, its lead left out."""
    return float(np.sum(HALF_CYCLES / (2.0 * at)) + TAIL_PERIODS / at[0])


def holds(at: np.ndarray, rate: float) -> bool:
    """Whether the module's longest record holds the target at a sample rate."""
    return round(LEAD_S * rate) + math.ceil(seconds(at) * rate) <= SHARE_PLAYED * LONGEST_RECORD


def usual_half_cycles(per_octave: float) -> int:
    """The half cycles the module gives a wavelet at a spacing of the bands: 5 at a third of an
    octave or wider, and 4 more for each halving of it, to 21."""
    return min(HALF_CYCLES + 4 * max(math.ceil(math.log2(per_octave / 3.0) - 1e-9), 0), 21)


def half_cycles(bands: Mapping[str, Any], rate: float) -> int:
    """The half cycles the module takes at a sample rate, for a target its longest record holds:
    the usual, or the most that fit with each wavelet a whole number of cycles after the one above
    it."""
    at, usual = centres(bands), usual_half_cycles(float(bands['bands_per_octave']))
    room = SHARE_PLAYED * LONGEST_RECORD - round(LEAD_S * rate)
    tail = TAIL_PERIODS / at[0]
    if math.ceil((np.sum(usual / (2.0 * at)) + tail) * rate) <= room:
        return usual
    return next((half for half in range(usual, HALF_CYCLES, -2) if math.ceil(
        (np.sum((half - 1) / (2.0 * at)) + 0.5 / at[0] + tail) * rate) <= room), HALF_CYCLES)


def rate_for(bands: Mapping[str, Any]) -> tuple[float | None, bool]:
    """The highest of `RATES` whose longest record holds the target, None where none does; and
    whether it is `RATE_RATIO` times the highest band, below which a spectrum is not computed."""
    at = centres(bands)
    rate = next((each for each in RATES
                 if each >= LEAST_RATIO * at[-1] and holds(at, each)), None)
    return rate, rate is not None and rate >= RATE_RATIO * at[-1]


def too_long(spec: Any, name: str = '') -> list[SpecifyFinding]:
    """The finding that no several-shaker shock test can hold a specification of several channels;
    none for one the module holds, for one channel, and for one it refuses for another reason."""
    from . import setup_convert as sc

    if len(set(map(str, spec.response_dof))) < 2:
        return []
    try:
        found = sc.mimo_shock_target(spec)
    except sc.ConversionRefused:
        return []
    bands = {'bands_per_octave': 3, **found['target']['bands']}
    if rate_for(bands)[1]:
        return []
    at = centres(bands)
    needed, top = RATE_RATIO * float(at[-1]), float(at[-1])
    longest = SHARE_PLAYED * LONGEST_RECORD / needed
    asked = LEAD_S + seconds(at)
    start = next((float(f) for k, f in enumerate(at) if holds(at[k:], needed)), None)
    way = ('' if start is None else
           f' At that rate it is held from {digits(start, 1)} Hz up: shape it from there, with '
           'the upper end of the band left as it is.')
    return [SpecifyFinding.of(
        'shock_record_too_long', record_name=name, channel_name=', '.join(found['channels']),
        measured=asked, unit='s', measure='of pulse', limit=longest,
        bands=((float(at[0]), top),),
        facts={'channels': found['channels'], 'lowest_hz': float(at[0]), 'highest_hz': top,
               'rate_hz': needed, 'bands_per_octave': int(bands['bands_per_octave']),
               'longest_record': LONGEST_RECORD, 'held_from_hz': start},
        effect=f'No several-shaker shock test can hold it as it is. Its lowest frequency, '
               f'{hertz(float(at[0]))}, makes a pulse of {lasting(asked)}. Its highest, '
               f'{hertz(top)}, needs a sample rate of at least {hertz(needed)}, and at that rate '
               f'the module\'s longest record, {LONGEST_RECORD} samples, holds a pulse of '
               f'{lasting(longest)}.{way}')]


__all__ = ['LONGEST_RECORD', 'RATES', 'centres', 'half_cycles', 'holds', 'rate_for', 'seconds',
           'too_long', 'usual_half_cycles']
