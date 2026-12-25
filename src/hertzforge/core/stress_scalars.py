"""Scalars of a stress tensor, and stress through modal superposition.

A stress tensor is held as its six components, xx, yy, zz, xy, yz, xz, the shear components being
the tensor's own (not engineering strains). Its scalars are what a model is colored by: von Mises,
Tresca, the three principal stresses, or one component.

Stress is linear in the modal coordinates, so an element's stress at an instant is the sum over
modes of its stress shape times the mode's coordinate then, and a response never has to be stored
point by point in time: the shapes are as large as the modes. Von Mises and the principal stresses
are not linear, so they are formed from the summed tensor, never summed mode by mode.

These are the reference formulas. The 3-D view forms the same scalars each frame from the summed
tensor (`ui/src/lib/viz/stress.ts`), and both are held to `schema/golden/stress_scalars.json`. The
principal stresses here are the eigenvalues of the symmetric tensor; the shell uses the closed
form through the invariants, so the two are independent checks of each other.
"""

from __future__ import annotations

from typing import Any

import numpy as np

#: the six components, in the order a tensor holds them
COMPONENTS = ('xx', 'yy', 'zz', 'xy', 'yz', 'xz')
#: every scalar a model can be colored by
SCALARS = ('von_mises', 'tresca', 'max_principal', 'mid_principal', 'min_principal', *COMPONENTS)
#: how each scalar is named on a legend
LABELS = {'von_mises': 'Von Mises stress', 'tresca': 'Tresca stress',
          'max_principal': 'Largest principal stress', 'mid_principal': 'Middle principal stress',
          'min_principal': 'Smallest principal stress',
          **{c: f'Stress {c}' for c in COMPONENTS}}
#: how many tensors of a clip are summed at once when its peak is found, which bounds the work arrays
CHUNK = 500_000
#: von Mises squared as a quadratic form of xx, yy, zz, xy, yz, xz
MISES = np.zeros((6, 6))
MISES[:3, :3] = 1.5 * np.eye(3) - 0.5
MISES[3:, 3:] = 3.0 * np.eye(3)


def signed(scalar: str) -> bool:
    """Whether the scalar can be below zero, so its color scale runs from minus its peak."""
    return scalar not in ('von_mises', 'tresca')


def _checked(scalar: str) -> str:
    if scalar not in SCALARS:
        raise ValueError(f'{scalar!r} is not a stress scalar; one of ' + ', '.join(SCALARS))
    return scalar


def _tensor(t: Any) -> np.ndarray:
    t = np.asarray(t, dtype=np.float64)
    if t.shape[-1:] != (6,):
        raise ValueError(f'a stress tensor has six components (xx yy zz xy yz xz), not {t.shape[-1:]}')
    return t


def von_mises(tensor: Any) -> np.ndarray:
    """Von Mises stress of each tensor (..., 6): the square root of three times J2."""
    t = _tensor(tensor)
    xx, yy, zz, xy, yz, xz = np.moveaxis(t, -1, 0)
    j2 = ((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) / 6 + xy ** 2 + yz ** 2 + xz ** 2
    return np.sqrt(3 * j2)


def principal_stresses(tensor: Any) -> np.ndarray:
    """The principal stresses of each tensor (..., 6) as (..., 3), largest first."""
    t = _tensor(tensor)
    xx, yy, zz, xy, yz, xz = np.moveaxis(t, -1, 0)
    full = np.stack([np.stack([xx, xy, xz], -1), np.stack([xy, yy, yz], -1),
                     np.stack([xz, yz, zz], -1)], -2)
    return np.linalg.eigvalsh(full)[..., ::-1]


def stress_scalar(tensor: Any, scalar: str) -> np.ndarray:
    """One scalar of each tensor (..., 6): von Mises, Tresca, a principal stress or a component."""
    scalar = _checked(scalar)
    t = _tensor(tensor)
    if scalar == 'von_mises':
        return von_mises(t)
    if scalar in COMPONENTS:
        return t[..., COMPONENTS.index(scalar)]
    p = principal_stresses(t)
    if scalar == 'tresca':
        return p[..., 0] - p[..., 2]
    return p[..., ('max_principal', 'mid_principal', 'min_principal').index(scalar)]


def modal_stress(shapes: Any, coordinates: Any) -> np.ndarray:
    """Each element's stress tensor from its stress shapes and the modal coordinates.

    Args:
        shapes: (modes, elements, 6), each mode's stress per unit modal coordinate.
        coordinates: (modes,) at one instant, or (modes, samples) over a clip.

    Returns:
        (elements, 6) for one instant, or (samples, elements, 6).
    """
    s = _tensor(shapes)
    q = np.asarray(coordinates, dtype=np.float64)
    if s.ndim != 3 or q.shape[0] != s.shape[0]:
        raise ValueError(f'{s.shape[0] if s.ndim == 3 else "no"} stress shapes for '
                         f'{q.shape[0]} modal coordinates')
    if q.ndim == 1:
        return np.einsum('m,mec->ec', q, s)
    return np.einsum('ms,mec->sec', q, s)


def mean_square_von_mises(shapes: Any, covariance: Any) -> np.ndarray:
    """The mean square of von Mises stress at each place under modal displacements of a known
    covariance: trace(G C), with C the covariance and G the place's stress shapes through von
    Mises' quadratic form. It is exact for any zero-mean response, whatever its distribution.

    The product is taken through C S, so the (modes, modes) form of a place is never made: over
    a mesh those would be far larger than the shapes.

    Args:
        shapes: (modes, places, 6), each mode's stress per unit modal displacement.
        covariance: (modes, modes), real and symmetric.

    Returns:
        (places,), never below zero.
    """
    s = _tensor(shapes)
    c = np.asarray(covariance, dtype=np.float64)
    if s.ndim != 3 or c.shape != (s.shape[0], s.shape[0]):
        raise ValueError(f'stress shapes of {s.shape} and a covariance of {c.shape}: not (modes, '
                         'places, 6) and (modes, modes)')
    moved = (c @ s.reshape(s.shape[0], -1)).reshape(s.shape)
    return np.maximum(np.einsum('mpc,mpc->p', s @ MISES, moved), 0.0)


def _reach(tensor: np.ndarray, scalar: str) -> np.ndarray:
    """No less than a principal scalar's magnitude at each tensor (..., 6), and cheap to find:
    a principal stress is the mean stress plus at most two thirds of von Mises (a third for the
    middle one), and Tresca is at most 2/sqrt(3) of von Mises."""
    mises = von_mises(tensor)
    if scalar == 'tresca':
        return mises * (2 / np.sqrt(3))
    mean = np.abs(tensor[..., 0] + tensor[..., 1] + tensor[..., 2]) / 3
    return mean + mises * (1 / 3 if scalar == 'mid_principal' else 2 / 3)


def _peak(tensor: np.ndarray, scalar: str, above: float = 0.0) -> float:
    """The largest magnitude of a scalar over tensors (n, 6), or `above` when none is past it.
    The principal stresses are an eigenvalue solve each, so they are found only where `_reach`
    says one could be past the largest found so far; the answer is the one solving every tensor
    gives. A tensor that is not finite is passed over."""
    if scalar == 'von_mises' or scalar in COMPONENTS:
        values = np.abs(stress_scalar(tensor, scalar))
        return max(above, float(np.max(values, initial=0.0, where=np.isfinite(values))))
    reach = _reach(tensor, scalar)
    reach[~np.isfinite(reach)] = 0.0
    while reach.size:
        # the tensors that reach furthest first: their peak rules most of the others out
        few = np.argpartition(reach, -64)[-64:] if reach.size > 64 else np.arange(reach.size)
        above = max(above, float(np.abs(stress_scalar(tensor[few], scalar))[reach[few] > 0].max(
            initial=0.0)))
        reach[few] = 0.0
        # the bound is met exactly in pure shear and the like, where round-off decides
        left = reach * (1 + 1e-12) > above
        tensor, reach = tensor[left], reach[left]
    return above


def clip_peak(shapes: Any, coordinates: Any, scalar: str) -> float:
    """The largest value of a scalar over every element and every sample of a clip, its magnitude
    for a scalar that can be negative: the top of a color scale every frame of the clip shares.
    The samples are summed a chunk at a time, so a long clip never holds every frame at once.
    NaN samples are passed over; 0.0 when nothing is finite."""
    scalar = _checked(scalar)
    s = _tensor(shapes)
    q = np.asarray(coordinates, dtype=np.float64)
    if q.ndim == 1:
        q = q[:, None]
    if s.ndim != 3 or q.shape[0] != s.shape[0]:
        raise ValueError(f'{s.shape[0] if s.ndim == 3 else "no"} stress shapes for '
                         f'{q.shape[0]} modal coordinates')
    one = scalar in COMPONENTS
    if one:
        s = s[..., COMPONENTS.index(scalar)]
    flat = s.reshape(s.shape[0], -1)
    samples = max(1, CHUNK // max(1, s.shape[1]))
    peak = 0.0
    for start in range(0, q.shape[1], samples):
        # a matrix product, many times faster than `modal_stress`, which keeps the sample axis
        with np.errstate(all='ignore'):
            summed = q[:, start:start + samples].T @ flat
        if one:
            values = np.abs(summed)
            peak = max(peak, float(np.max(values, initial=0.0, where=np.isfinite(values))))
        else:
            peak = _peak(summed.reshape(-1, 6), scalar, peak)
    return peak


def mode_peaks(shapes: Any, scalar: str, shapes_imag: Any = None) -> np.ndarray:
    """Each mode's largest value of a scalar over its elements and its cycle: a mode's own color
    scale. A real mode's stress is its shape times the sine of the phase, so its peak is the
    shape's; a complex mode's tensor turns through its cycle, which is sampled at 64 points."""
    scalar = _checked(scalar)
    s = _tensor(shapes)
    if shapes_imag is None:
        return np.array([_peak(mode, scalar) for mode in s])
    im = _tensor(shapes_imag)
    theta = np.linspace(0, 2 * np.pi, 64, endpoint=False)
    return np.array([clip_peak(np.stack([s[m], im[m]]), np.stack([np.sin(theta), np.cos(theta)]),
                               scalar) for m in range(len(s))])
