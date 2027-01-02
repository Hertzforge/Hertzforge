"""The transmissibility from a structure's gauges to a component, line by line.

A system-level lab test, or a model, gives the FRFs from a set of force locations to the reference
gauges, H_k, and to the points of the component, H_t. Where a field is made of the same forces, the
motion at the points is T times the motion at the gauges, with T = H_t pinv(H_k), whatever those
forces were and however they went together. `transmissibility` gives T at every line of the FRFs, and
`core.drive_prediction.through` takes a matrix of the field through it.

**From the responses alone** (`from_responses`), where no drive signal was kept, T is G_tk pinv(G_kk) of the
run's own matrix, which without noise is the same T for the forces that run applied and for no others.
Noise on a gauge adds to G_kk and to nothing else, so the estimate is low by it: by 1/(1 + n) for one gauge
whose noise is n times its signal.

**A direction the gauges hardly see is dropped or held down.** An error of one percent in the FRFs can
be all of the answer in a direction whose singular value is a hundredth of the largest. `truncated`
drops a direction under a share of the line's largest singular value, and `tikhonov` divides each by
sigma^2 + w sigma_1^2, line by line. Where nothing is chosen, `chosen_inverse` looks at the singular
values: a truncation that drops the same number of directions at every line is taken, and where the
number changes from line to line the weight is, since a direction that comes and goes makes a map that
jumps between neighbouring lines, and a map that jumps cannot be read between them. Each force is
first scaled to one rms over the gauges, so that no unit of a force decides what is dropped.

**Between the lines** (`between_lines`) a matrix is read by its real and imaginary parts, each along a
straight line. An entry of T goes through zero and turns by half a cycle there, which a magnitude and
an unwrapped phase follow badly: on a simulated bar that way was 22 dB wrong at a line where this one
was 1.2 dB. The error goes with the square of the spacing over the width of a resonance. Nothing is given past the
first or the last line.

**The share of a field the map carries** (`inside`) is the part of the gauges' power that lies in the
directions its forces can make there. A field forced where the map's forces were not has motion outside
them, which the map drops. The part inside may be made by those other forces too, and is then given to the
wrong ones: a high share does not show that the map is right.

In the package's convention a cross-spectral density is conj(X_a)·X_b.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

from .drive_prediction import TRUNCATION, inverse_from_svd

#: the two inverses, and what each is called
INVERSES = {'truncated': 'truncation', 'tikhonov': 'a Tikhonov weight'}
#: the Tikhonov weight, a share of each line's largest squared singular value: at the condition the
#: truncation drops a direction, half of it is kept. This project's own
WEIGHT = TRUNCATION ** 2


class Carried(NamedTuple):
    """What a set of forces makes of a map: at each line `matrix`, targets by gauges; `directions`,
    gauges by forces, the motions of the gauges the forces make there as orthonormal columns, zero
    for one that was dropped; `rank`, how many were kept; `condition`, the largest singular value
    over the smallest; and the `inverse` with its `amount` and `why` it was taken."""

    matrix: np.ndarray
    directions: np.ndarray
    rank: np.ndarray
    condition: np.ndarray
    inverse: str
    amount: float
    why: str


def chosen_inverse(sigma: np.ndarray, truncation: float = TRUNCATION) -> tuple[str, str]:
    """(which inverse the singular values ask for, why in words); `sigma` is lines by directions,
    the largest first."""
    kept = _kept(sigma, truncation).sum(axis=1)
    least, most = int(kept.min()), int(kept.max())
    if least == sigma.shape[1]:
        return 'truncated', (f'the condition is under {1.0 / truncation:.3g} at every line, so no '
                             'direction is dropped')
    if least == most:
        return 'truncated', f'the same {least} of {sigma.shape[1]} directions are kept at every line'
    return 'tikhonov', (f'the directions within {1.0 / truncation:.3g} of the largest go from '
                        f'{least} to {most} over the lines, and dropping them would make the map jump')


def _kept(sigma: np.ndarray, truncation: float) -> np.ndarray:
    return (sigma > 0.0) & (sigma >= truncation * sigma[:, :1])


def independent_directions(density: np.ndarray) -> float:
    """About how many independent motions a matrix (lines, channels, channels) has, the median over its
    lines: the square of the sum of its eigenvalues over the sum of their squares. One where all of it
    moves together, and n for n of equal power that are not correlated."""
    s = np.asarray(density)
    power, squared = np.real(np.einsum('kii->k', s)) ** 2, (np.abs(s) ** 2).sum(axis=(1, 2))
    good = squared > 0.0
    return float(np.median(power[good] / squared[good])) if good.any() else 0.0


def transmissibility(at_gauges: np.ndarray, at_targets: np.ndarray, *, inverse: str = '',
                     truncation: float = TRUNCATION, weight: float = WEIGHT) -> Carried:
    """T = H_t pinv(H_k) at every line.

    Parameters
    ----------
    at_gauges, at_targets : ndarray
        The FRFs, (lines, gauges, forces) and (lines, targets, forces), each force in one unit in
        both.
    inverse : str
        One of `INVERSES`, or '' to take what `chosen_inverse` says.
    truncation, weight : float
        The amount of each.
    """
    size = np.sqrt(np.mean(np.sum(np.abs(at_gauges) ** 2, axis=1), axis=0))
    size[size == 0.0] = 1.0
    u, sigma, vh = np.linalg.svd(at_gauges / size, full_matrices=False)
    held = chosen_inverse(sigma, truncation) if not inverse else (inverse, 'chosen')
    solved, _kept_count = _inverse(u, sigma, vh, held[0], truncation, weight)
    return _carried((at_targets / size) @ solved, u, sigma, held, truncation, weight)


def from_responses(at_gauges: np.ndarray, to_targets: np.ndarray, *, inverse: str = '',
                   truncation: float = TRUNCATION, weight: float = WEIGHT) -> Carried:
    """T = G_tk pinv(G_kk) at every line, from a run's own matrix.

    Parameters
    ----------
    at_gauges : ndarray
        (lines, gauges, gauges), each cross term conj(X_a)·X_b.
    to_targets : ndarray
        (lines, targets, gauges), the same way.
    inverse, truncation, weight
        As `transmissibility` takes them: the singular values here are the square roots of the
        matrix's own, which are what a motion has and not what its power has.
    """
    # the matrix of the motions themselves is the conjugate of the one this package holds
    values, u = np.linalg.eigh(np.conj(at_gauges))
    sigma, u = np.sqrt(np.maximum(values[:, ::-1], 0.0)), u[:, :, ::-1]
    held = chosen_inverse(sigma, truncation) if not inverse else (inverse, 'chosen')
    largest = np.where(sigma[:, :1] > 0.0, sigma[:, :1], 1.0)
    share = sigma / largest
    if held[0] == 'truncated':
        gain = np.divide(1.0, share ** 2, out=np.zeros_like(share), where=_kept(sigma, truncation))
    else:
        gain = 1.0 / (share ** 2 + weight)
    solved = (u * (gain / largest ** 2)[:, None, :]) @ np.conj(np.swapaxes(u, 1, 2))
    return _carried(np.conj(to_targets) @ solved, u, sigma, held, truncation, weight)


def _inverse(u: np.ndarray, sigma: np.ndarray, vh: np.ndarray, inverse: str, truncation: float,
             weight: float) -> tuple[np.ndarray, np.ndarray]:
    """The inverse of each line, its weight a share of that line's own largest singular value."""
    largest = np.where(sigma[:, :1] > 0.0, sigma[:, :1], 1.0)
    solved, kept = inverse_from_svd(u, sigma / largest, vh, method=inverse, tolerance=truncation,
                                    weight=weight, scale=1.0)
    return solved / largest[:, :, None], kept


def _carried(matrix: np.ndarray, u: np.ndarray, sigma: np.ndarray, held: tuple[str, str],
             truncation: float, weight: float) -> Carried:
    kept = _kept(sigma, truncation if held[0] == 'truncated' else np.sqrt(weight))
    with np.errstate(divide='ignore', invalid='ignore'):
        condition = np.where(sigma[:, -1] > 0.0, sigma[:, 0] / sigma[:, -1], np.inf)
    return Carried(matrix, u * kept[:, None, :], kept.sum(axis=1), condition, held[0],
                   float(truncation if held[0] == 'truncated' else weight), held[1])


def inside(lines: np.ndarray, directions: np.ndarray, frequency: np.ndarray, density: np.ndarray
           ) -> tuple[np.ndarray, np.ndarray]:
    """(the power of a matrix at the gauges that lies in the directions a map's forces make, all of its
    power), at each of `frequency`, within `lines`. Between two lines of the map each of the two is
    asked, and they count by how near they are."""
    f = np.asarray(frequency, dtype=float)
    if not within(lines, f).all():
        raise ValueError('a map is not read past the lines it holds')
    k, part = _between(lines, f)
    # the motion itself has the conjugate of the density as this package holds it
    low, high = (np.real(np.einsum('kgi,kgh,khi->k', np.conj(directions[at]), np.conj(density),
                                   directions[at])) for at in (k, np.minimum(k + 1, len(lines) - 1)))
    return low * (1.0 - part) + high * part, np.real(np.einsum('kgg->k', density))


# ---- between the lines --------------------------------------------------------------------------


def within(lines: np.ndarray, frequency: np.ndarray) -> np.ndarray:
    """Which of `frequency` lie between the first and the last of `lines`, rounding apart."""
    return ((frequency >= lines[0] * (1.0 - 1e-9)) & (frequency <= lines[-1] * (1.0 + 1e-9)))


def between_lines(lines: np.ndarray, held: np.ndarray, frequency: np.ndarray) -> np.ndarray:
    """An array held at `lines` read at `frequency`, the real and the imaginary parts each along a
    straight line; ValueError for a frequency outside them, since nothing is extrapolated."""
    f = np.asarray(frequency, dtype=float)
    if not within(lines, f).all():
        raise ValueError('a map is not read past the lines it holds')
    if len(lines) == 1:
        return np.repeat(held, f.size, axis=0)
    k, part = _between(lines, f)
    part = part.reshape(-1, *([1] * (held.ndim - 1)))
    return held[k] * (1.0 - part) + held[k + 1] * part


def _between(lines: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the line under each of `f`, how far it is from there to the next, from 0 to 1)."""
    if len(lines) == 1:
        return np.zeros(f.size, dtype=int), np.zeros(f.size)
    k = np.clip(np.searchsorted(lines, f, side='right') - 1, 0, len(lines) - 2)
    return k, np.clip((f - lines[k]) / (lines[k + 1] - lines[k]), 0.0, 1.0)
