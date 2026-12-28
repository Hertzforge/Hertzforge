"""What holds a profile away from its limit: the breakpoints allowed, the slopes allowed, or the
ends of the limit's own band. Shape Profile's refusal, its finding and Suggest all say it from
here, so the advice is always about what is in the way."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from itertools import pairwise
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core.band_cover import MEAN_SQUARE
from hertzforge.core.field_limit import FieldLimit
from hertzforge.core.profile_shape import fewest_breakpoints, plateau
from hertzforge.core.progress import Ticker
from hertzforge.core.ranges import digits, low_to_high
from hertzforge.core.wording import count_of

#: steeper ramps tried, in dB per octave either way, gentlest first. This project's own
STEEPER = (9.0, 12.0, 18.0, 24.0, 36.0, 48.0)
#: the share of a limit's mean square a band has to hold for what is outside it to be called its
#: ends. This project's own
BAND_HOLDS = 0.9


class Binding(NamedTuple):
    """`what` holds the profile: 'breakpoints', 'slopes', 'band', or '' for nothing; `why` and
    `do`, a sentence each; the `action` a finding offers; and the fewest `breakpoints` that hold
    the overshoot wanted, where the count is what is in the way."""

    what: str
    why: str = ''
    do: str = ''
    action: str = 'add_breakpoints'
    breakpoints: int | None = None

    @property
    def words(self) -> str:
        """Why, and what to do, together."""
        return f'{self.why} {self.do}'.strip()


def _held(limit: FieldLimit, wanted: float, slopes: Sequence[float], band_rule: str
          ) -> int | None:
    """The fewest breakpoints that hold `wanted` with these slopes, or None where no number
    does."""
    try:
        return plateau(limit, wanted, slopes, band_rule=band_rule).breakpoints
    except ValueError as error:
        if 'stays within' not in str(error):
            raise
        return None


def _part(limit: FieldLimit, start: int, stop: int) -> FieldLimit:
    from dataclasses import replace

    held, edges = slice(start, stop), limit.fieldset.band_edges
    fieldset = replace(limit.fieldset, frequencies=limit.fieldset.frequencies[held],
                       levels=limit.fieldset.levels[:, held],
                       band_edges=None if edges is None else edges[start:stop + 1])
    return replace(limit, fieldset=fieldset, frequencies=limit.frequencies[held], levels=limit.levels[held],
                   mean_db=limit.mean_db[held],
                   scatter_db=None if limit.scatter_db is None else limit.scatter_db[held])


def _inside(limit: FieldLimit, wanted: float, slopes: Sequence[float], band_rule: str
            ) -> tuple[float, float, float] | None:
    """(from, to, share of the mean square) of the part of the limit these slopes can follow,
    where it leaves out only the ends and little of the level; None where there is none.

    The least a profile of these slopes can be at a line is the highest of the ramps that come
    down from every other line. Where that is over the limit by more than is wanted, no count of
    breakpoints helps."""
    f = np.asarray(limit.frequencies, dtype=float)
    points, y = limit.covered()
    x = np.log2(points)
    rise, fall = max(slopes), -min(slopes)
    down = np.maximum.accumulate(y + fall * x) - fall * x
    up = np.maximum.accumulate((y - rise * x)[::-1])[::-1] + rise * x
    least = np.maximum(down, up)
    past = points[least - y > wanted + 1e-9]
    # an edge between two bands is of the lines either side
    over = np.unique(np.clip([np.searchsorted(f, past), np.searchsorted(f, past, 'right') - 1],
                             0, f.size - 1))
    if not over.size:
        return None
    edges = np.concatenate([[-1], over, [f.size]])
    whole, best = limit.fieldset.area(limit.levels), None
    for before, after in pairwise(edges):
        if after - before < 4:                      # fewer than three lines are no band
            continue
        low, high = int(before) + 1, int(after)
        outside = [np.arange(0, low), np.arange(high, f.size)]
        # a limit that comes back within reach beyond a skirt has a resonance there, not an end
        if any(side.size and 2 * np.isin(side, over).sum() < side.size for side in outside):
            continue
        inside = _part(limit, low, high)
        share = float(inside.fieldset.area(inside.levels) / whole)
        if share >= BAND_HOLDS and (best is None or share > best[2]):
            best = low, high, share
    if best is None or _held(_part(limit, *best[:2]), wanted, slopes, band_rule) is None:
        return None
    return float(f[best[0]]), float(f[best[1] - 1]), best[2]


def binding(limit: FieldLimit, shape: str, most: int, wanted: float, slopes: Sequence[float],
            ceiling: int, progress: Callable[[int, int], None] | None = None, *,
            band_rule: str = MEAN_SQUARE, most_overshoot: float = np.inf) -> Binding:
    """What keeps a profile of `shape` from holding `wanted` dB over `limit` with `most`
    breakpoints; `ceiling` is the most a form takes, `band_rule` how a profile is held to a limit of
    bands, and `most_overshoot` the most that can be allowed, past which no more is advised."""
    can_allow = wanted < most_overshoot
    if shape != 'plateau':
        need = fewest_breakpoints(limit, wanted, ceiling, progress, band_rule=band_rule)
    else:
        Ticker(progress).busy()
        need = _held(limit, wanted, slopes, band_rule)
    if need is not None and need <= most:
        return Binding('', breakpoints=need)
    if need is not None and need <= ceiling:
        return Binding('breakpoints', f'The number of breakpoints is what holds it: {need} keep '
                       f'within {wanted:g} dB.', f'Allow '
                                                 f'{count_of(need, "breakpoint")}.', breakpoints=need)
    if need is not None or shape != 'plateau':
        return Binding('breakpoints', f'It takes more than the {ceiling} breakpoints a profile may '
                       f'have to keep within {wanted:g} dB.', ('Allow more overshoot, or b' if can_allow
                                                               else 'B') + 'and the '
                       'sources first (Octave Bands, at Reduce).', 'smooth_limit', need)
    stated = _inside(limit, wanted, slopes, band_rule)
    if stated is not None:
        # inward, so that what is typed as it is said is still inside
        low, high, share = digits(stated[0], 1), digits(stated[1], -1), stated[2]
        return Binding('band', 'The ends of the band are what hold it, and no number of '
                       f'breakpoints does: the limit falls away outside '
                       f'{low_to_high(low, high)} '
                       'Hz faster than the slopes allow, and '
                       f'{100.0 * np.sqrt(share):.4g} % of its rms is inside.',
                       f'State the band, From {low} To {high} Hz, if that is what the '
                       'test covers; or allow steeper slopes.', 'state_band')
    base = f'The slopes are what hold it, and no number of breakpoints does: within {wanted:g} ' \
           f'dB the limit cannot be followed at {_said(slopes)} dB per octave.'
    steepest = max(abs(each) for each in slopes)
    more = set(slopes)
    tried = [each for each in STEEPER if each > steepest]
    ticker = Ticker(progress)
    ticker.add(len(tried) + 1)
    for ramp in tried:
        ticker.tick()
        more |= {-ramp, ramp}
        if _held(limit, wanted, sorted(more), band_rule) is not None:
            return Binding('slopes', base, f'Allow steeper slopes ({_said(more)}), '
                           'which hold it, or choose Straight lines.', 'steepen_slopes')
    return Binding('slopes', base, 'Choose Straight lines' + (', or allow more overshoot.' if can_allow else '.'),
                   'steepen_slopes')


def _said(slopes: Any) -> str:
    return ', '.join(f'{each:g}' for each in sorted(slopes))
