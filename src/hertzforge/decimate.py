"""Peak-keeping decimation: fewer points, with every peak kept.

A record of a million samples is too many to draw point for point, and
keeping every n-th sample can skip the one large peak that was the
reason to look at the record. Peak-keeping decimation cuts the samples
into equal slices and keeps each slice's smallest and largest value at
their own abscissa positions, so no resonance, dropout or shock is lost.
It is the same method as pyqtgraph's `peak` downsampling.

The report, the 3-D waterfall and the traces the service sends all use
this module. It works on all
of an object's records at once, because the waterfall passes it hundreds
of them. It needs only numpy.

This thinning is for drawing, never for a record anything is computed
from: its points sit at uneven times, and an anti-alias filter ahead of
it would take off the peaks it exists to keep. A record taken to a lower
sample rate for analysis goes through `core.resample`, which filters
first.

A plot zoomed into part of a record asks for that part again. Inside a
`drawing_window`, `peak_decimate` and `peak_decimate_rows` keep the
samples in the window thinned to the window's own budget, which is
every sample once the window holds fewer, and thin the rest as before,
so a curve drawn from the answer is the samples where the plot looks
and the record's outline everywhere else.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

#: the span of the abscissa a plot shows, and the points it can draw
#: across it; None draws the whole record at the caller's budget
_WINDOW: ContextVar[tuple[float, float, int] | None] = ContextVar(
    'hertzforge_drawing_window', default=None)
#: while watched, one entry for each call that left samples out
_THINNED: ContextVar[list[int] | None] = ContextVar(
    'hertzforge_thinned', default=None)


@contextmanager
def drawing_window(low: float, high: float, points: int) -> Iterator[None]:
    """Thin for a plot that shows `low` to `high` of the abscissa and
    can draw `points` across it.

    Every `peak_decimate` and `peak_decimate_rows` in the block keeps
    the samples from `low` to `high`, and the sample on either side so
    the curve runs on past the plot's edges, thinned to `points` (all of
    them when they are as few), and the rest thinned to the caller's
    budget. A context variable carries the window, so it reaches only
    the thread that set it.
    """
    if not low < high:
        raise ValueError(f'a drawing window runs from low to high, not {low} to {high}')
    if points < 2:
        raise ValueError(f'a drawing window draws at least 2 points, not {points}')
    token = _WINDOW.set((float(low), float(high), int(points)))
    try:
        yield
    finally:
        _WINDOW.reset(token)


def drawing_span() -> tuple[float, float, int] | None:
    """The `drawing_window` this thread is in, as (low, high, points), or None when a
    view is drawn whole. A view that is asked for again only for a plot's span reads
    this to leave out what the plot does not draw."""
    return _WINDOW.get()


@contextmanager
def watching() -> Iterator[list[int]]:
    """A list that gains an entry each time a thinning in the block
    leaves samples out: empty when everything was drawn whole."""
    seen: list[int] = []
    token = _THINNED.set(seen)
    try:
        yield seen
    finally:
        _THINNED.reset(token)


def _noted() -> None:
    seen = _THINNED.get()
    if seen is not None:
        seen.append(1)

# Vectorized over whole records because of the waterfall: as a per-bin
# Python loop the same work took 10.6 s on a 320-record million-sample
# history, and batched it is 1.3 s (both measured).


def peak_decimate(x: ArrayLike, y: ArrayLike,
                  budget: int) -> tuple[np.ndarray, np.ndarray]:
    """`x` and `y` thinned to at most `budget` points that keep every
    extreme.

    The samples are cut into `budget // 2` slices, and each slice keeps
    its smallest and largest value. `y` must be real: a caller with
    complex data takes the component it wants first, because the
    extremes of a complex value are not defined. Input at or under the
    budget is returned as given.

    NaN marks a gap (a specification is NaN outside its band) and is
    never kept as an extreme. A slice that is all NaN keeps its first
    point, so the gap is still drawn as a gap.
    """
    x = np.asarray(x)
    y = np.asarray(y)
    if len(x) <= budget:
        return x, y
    keep = _kept(x, y[np.newaxis], budget)[0]
    return x[keep], y[keep]


def peak_decimate_rows(x: ArrayLike, rows: ArrayLike,
                       budget: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """`peak_decimate` for every record of one object at once.

    `rows` is a (records, samples) array on the shared abscissa `x`. The
    result is one (x, y) pair per record, and the records no longer share
    an abscissa: each keeps its own extremes at their own positions. The
    whole block is decimated in one vectorized pass.
    """
    x = np.asarray(x)
    rows = np.atleast_2d(np.asarray(rows))
    if rows.shape[1] <= budget:
        return [(x, rows[k]) for k in range(rows.shape[0])]
    kept = _kept(x, rows, budget)
    return [(x[keep], rows[k][keep]) for k, keep in enumerate(kept)]


def _kept(x: np.ndarray, rows: np.ndarray, budget: int) -> list[np.ndarray]:
    """Per record, the sorted sample indices `peak_decimate_rows` keeps:
    each slice's extremes, finer inside a `drawing_window`."""
    _noted()
    window = _WINDOW.get()
    if window is None or len(x) != rows.shape[1]:
        return _extreme_indices(rows, budget // 2)
    low, high, points = window
    with np.errstate(invalid='ignore'):
        below = np.flatnonzero(x < low)
        above = np.flatnonzero(x > high)
        inside = (x >= low) & (x <= high)
    # the sample before the window and the one after it, so the line
    # leaves the plot at its edges and a window narrower than one
    # sample still has two to draw between
    if below.size:
        inside[below[-1]] = True
    if above.size:
        inside[above[0]] = True
    fine = np.flatnonzero(inside)
    coarse = np.flatnonzero(~inside)
    near = _part(rows, fine, points)
    far = _part(rows, coarse, budget)
    return [np.union1d(a, b) for a, b in zip(near, far, strict=True)]


def _part(rows: np.ndarray, indices: np.ndarray, budget: int) -> list[np.ndarray]:
    """Per record, the samples of `indices` kept within `budget`: all of
    them when they fit."""
    if indices.size <= budget:
        return [indices] * rows.shape[0]
    return [indices[keep] for keep in _extreme_indices(rows[:, indices], max(1, budget // 2))]


def kept_edges(edges: Sequence[Any], keep: Sequence[int]) -> list[Any]:
    """The bin edges of a stepped curve thinned to the bins `keep` (sorted).

    A density is drawn flat across each bin; once bins are dropped, each
    kept one is drawn flat from its own left edge to the next kept bin's,
    the first from the curve's first edge and the last to its last. Every
    kept value then covers its own bin, a peak is drawn where it was, and
    the curve is still a staircase over the whole span rather than a line
    through bin centers. One more edge than there are bins kept."""
    keep = [int(i) for i in keep]
    return [edges[0], *(edges[i] for i in keep[1:]), edges[-1]]


def shared_peak_indices(rows: ArrayLike, budget: int) -> np.ndarray:
    """The samples of one shared abscissa to keep, at most `budget` of
    them, so that every row keeps its extremes.

    `peak_decimate_rows` gives each row its own positions, which suits
    curves drawn on their own. Rows that share an abscissa on the page,
    a measurement and the limits shaded about it, must keep one set of
    positions between them, or a band is shaded between points that are
    not above each other. This keeps, for every slice of the samples,
    the smallest and largest value of every row, with the slices as fine
    as the budget allows, and the first and last sample so the extent is
    unchanged. The first missing sample of each gap is kept too, while
    the gaps fit a quarter of the budget, so a thinned curve breaks
    where its data does instead of being drawn across the gap. Rows with
    fewer than `budget` samples keep them all.

    Parameters
    ----------
    rows : array_like
        (rows, samples) values on one abscissa; NaN marks a gap.
    budget : int
        The most samples to keep, at least two for each row and two for
        the ends.

    Returns
    -------
    numpy.ndarray
        Sorted sample indices.

    Raises
    ------
    ValueError
        If the budget cannot hold one slice's extremes for every row.
    """
    rows = np.atleast_2d(np.asarray(rows, dtype=float))
    count, samples = rows.shape
    budget = int(budget)
    if samples <= budget:
        return np.arange(samples)
    if budget < 2 * count + 2:
        raise ValueError(f'{budget} points cannot keep the extremes of '
                         f'{count} curves; at least {2 * count + 2} can')
    ends = np.array([0, samples - 1])
    # a slice's extremes skip a missing sample, so a lone NaN would be
    # thinned away and the line drawn straight across it; the start of
    # every gap is kept with the ends while there is room for it beside
    # the coarsest slicing's extremes
    missing = ~np.isfinite(rows)
    opened = missing.copy()
    opened[:, 1:] &= ~missing[:, :-1]
    gaps = np.flatnonzero(opened.any(axis=0))
    if len(gaps) <= min(budget // 4, budget - 2 * count - 2):
        ends = np.union1d(ends, gaps)

    def kept(bins):
        return np.unique(np.concatenate(
            [ends, *_extreme_indices(rows, bins)]))

    # the most slices whose extremes fit: rows that rise and fall
    # together share most of theirs, so the answer usually lies well
    # above budget / (2 * rows), and a bisection finds it in a dozen
    # vectorized passes
    low, high = 1, budget // 2
    best = kept(low)
    while low < high:
        middle = (low + high + 1) // 2
        trial = kept(middle)
        if len(trial) <= budget:
            low, best = middle, trial
        else:
            high = middle - 1
    return best


def _extreme_indices(rows: np.ndarray, bins: int) -> list[np.ndarray]:
    """Per record, the sorted sample indices keeping each slice's extremes.

    Slices are a uniform chunk with the tail padded, rather than
    `linspace` edges, because a uniform chunk is what one `reshape`
    and one `argmin` over the whole block can answer — the per-bin
    Python loop this replaces was the entire cost of a large
    waterfall. Infinities stand in for NaN during the argmin/argmax
    so an all-gap slice cannot raise; such a slice keeps its first
    sample instead, and the gap survives.
    """
    n, m = rows.shape
    chunk = -(-m // bins)
    padded = np.full((n, bins * chunk), np.nan)
    padded[:, :m] = rows
    shaped = padded.reshape(n, bins, chunk)
    finite = np.isfinite(shaped)
    any_finite = finite.any(axis=-1)
    lo = np.argmin(np.where(finite, shaped, np.inf), axis=-1)
    hi = np.argmax(np.where(finite, shaped, -np.inf), axis=-1)
    starts = np.arange(bins) * chunk
    # an all-gap slice keeps its start; slices entirely in the padding
    # (starts past the data) are dropped below
    lo = starts + np.where(any_finite, lo, 0)
    hi = starts + np.where(any_finite, hi, 0)
    real = starts < m
    return [np.unique(np.concatenate([row_lo[real], row_hi[real]]))
            for row_lo, row_hi in zip(lo, hi)]


def envelope_rows(x: ArrayLike, rows: ArrayLike, bins: int
                  ) -> tuple[np.ndarray, np.ndarray]:
    """Every record of one object thinned onto the same bins, at most
    `bins` of them: two points a bin, the bin's least and greatest value
    in the order they occurred, at the bin's first and last sample time.

    `peak_decimate_rows` keeps each record's extremes at their own
    positions, so a page carrying two dozen records carries two dozen
    abscissas. An envelope on common bins lets a report's time-history
    page share one abscissa among its curves, and draws the same
    picture, since a bin is far narrower than a pixel at any zoom the
    page offers. Input with at most two points a bin is returned as
    given.

    Returns ``(axis, envelope)``: the shared abscissa and a (records,
    points) array.
    """
    # The shared axis halved the size of a report's time-history page
    # (2026-09-20).
    x = np.asarray(x, dtype=float)
    rows = np.atleast_2d(np.asarray(rows, dtype=float))
    n, m = rows.shape
    if m <= 2 * bins:
        return x, rows
    chunk = -(-m // bins)
    real = int(-(-m // chunk))
    padded = np.full((n, real * chunk), np.nan)
    padded[:, :m] = rows
    shaped = padded.reshape(n, real, chunk)
    finite = np.isfinite(shaped)
    lo = np.argmin(np.where(finite, shaped, np.inf), axis=-1)
    hi = np.argmax(np.where(finite, shaped, -np.inf), axis=-1)
    least = np.take_along_axis(shaped, lo[..., None], axis=-1)[..., 0]
    most = np.take_along_axis(shaped, hi[..., None], axis=-1)[..., 0]
    any_finite = finite.any(axis=-1)
    least = np.where(any_finite, least, np.nan)
    most = np.where(any_finite, most, np.nan)
    # the extreme that came first goes at the bin's start
    first_is_low = lo <= hi
    start = np.where(first_is_low, least, most)
    end = np.where(first_is_low, most, least)
    starts = np.arange(real) * chunk
    ends = np.minimum(starts + chunk - 1, m - 1)
    axis = np.column_stack([x[starts], x[ends]]).ravel()
    out = np.empty((n, 2 * real))
    out[:, 0::2] = start
    out[:, 1::2] = end
    return axis, out
