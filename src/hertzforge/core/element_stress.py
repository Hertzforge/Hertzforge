"""The rms von Mises stress of a model's elements under a random response, and two of them compared.

An element shape set holds each mode's stress at each element's rule points per unit modal
displacement (`element_shapes`). Under a random response the modal displacements have a
covariance C, the real part of their CPSD integrated over a band, and the mean square of von
Mises stress at a point is trace(G C), with G the point's stress shapes through von Mises'
quadratic form (`stress_scalars.mean_square_von_mises`) [1]_. An element's mean square is the
average over its volume: its rule points' values by their weights. The covariance is as large as
the modes, so a mesh of any size costs its stress shapes once and no spectrum element by element.

The form is symmetric, so the imaginary part of the modal response CPSD moves no mean square. That
of the force CPSD does, through the modes' own phases, and is read as the package stores it.

A mode at 0 Hz strains nothing: what its shape holds is round-off, and its displacement at 0 Hz
is unbounded, so it is left out, as the 3-D view draws it at zero.

Two stresses on the same elements are compared as a ratio in dB, test over field (`compare`). The
two are often read on two models, a component on its service structure and on a test fixture, whose
meshes number the component's elements differently, so an element is matched by its place and
volume and not by its id. The scores are weighted by volume, so refining a corner of the mesh does
not change what the corner counts for.

References
----------
.. [1] D. J. Segalman, C. W. G. Fulcher, G. M. Reese and R. V. Field, "An efficient method for
   calculating R.M.S. von Mises stress in a random vibration environment," *Journal of Sound and
   Vibration* 230 (2), 2000, 393-410.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .data import Psd
from .element_shapes import ElementShapeSet
from .shapes import ShapeSet
from .stress_scalars import mean_square_von_mises

#: the most elements' stress shapes formed at once, which bounds the working arrays
CHUNK = 4096
#: the frequency lines whose modal CPSD is formed at once: every mode against every other at
#: every line of a fine spectrum is far larger than the covariance it is summed into
LINES = 256
#: how far, as a share of an element's size (the cube root of its volume), another model's element
#: may lie from it, and how much their volumes may differ, and still be the same element
REACH = 0.01
#: the ratio in dB that counts as agreement when none is given
TOLERANCE_DB = 3.0


@dataclass(frozen=True)
class ElementStress:
    """Each element's rms von Mises stress over a band.

    Attributes:
        element: The element ids.
        xyz: Each element's centroid, (elements, 3), as the element shape set holds it.
        volume: Each element's volume, m^3.
        rms: Each element's rms von Mises stress, Pa: the root of its mean square averaged over
            its volume.
        band: The band it was summed over, Hz.
        comment: One line, what it was read from.
    """

    element: np.ndarray
    xyz: np.ndarray
    volume: np.ndarray
    rms: np.ndarray
    band: tuple[float, float]
    comment: str = ''


@dataclass(frozen=True)
class StressComparison:
    """One stress over another on the elements both hold, in the test's order.

    `ratio_db` is 20 log10 of the test's rms over the field's: not a number where the field has no
    stress, which is not judged, and minus infinity where the field has some and the test none.
    The scores are over the judged elements, each weighted by its volume, and are not numbers when
    none was judged.

    Attributes:
        element: The matched elements, by the test's ids.
        field_element: The same elements, by the field's ids.
        volume: Each one's volume, m^3.
        test: The test's rms stress, Pa.
        field: The field's rms stress, Pa.
        ratio_db: The test over the field, dB.
        tolerance_db: What counts as agreement.
        error_db: The root mean square of the ratio.
        mean_db: The mean ratio.
        within: The share of the judged volume whose ratio is within the tolerance, 0 to 1.
        judged: How many elements were judged.
        unmatched: How many of the test's elements, and of the field's, the other does not hold.
    """

    element: np.ndarray
    field_element: np.ndarray
    volume: np.ndarray
    test: np.ndarray
    field: np.ndarray
    ratio_db: np.ndarray
    tolerance_db: float
    error_db: float
    mean_db: float
    within: float
    judged: int
    unmatched: tuple[int, int]


def _widths(density: Psd, band: tuple[float, float] | None) -> tuple[np.ndarray, tuple[float, float]]:
    """How much of each line's bin lies in the band, Hz, and the band read: every line's own when
    none is given. The bins are the density's, clipped as `Psd.area` clips them, so an element's
    rms and a channel's over one band are over the same hertz."""
    if density.interpolation != 'bin':
        raise ValueError('the density is written at breakpoints, and stress is summed line by '
                         'line: read it onto lines first')
    if len(density.abscissa) < 2:
        raise ValueError('the density has fewer than two frequency lines, so no line has a width')
    left, right = density.bin_bounds()
    low, high = (float(left[0]), float(right[-1])) if band is None else map(float, band)
    if not (np.isfinite([low, high]).all() and low < high):
        raise ValueError(f'the band runs from a lower frequency to a higher one, not {low:g} to '
                         f'{high:g} Hz')
    width = np.maximum(np.minimum(right, high) - np.maximum(left, low), 0.0)
    if not width.any():
        raise ValueError(f'the density has no line from {low:g} to {high:g} Hz: it runs from '
                         f'{density.abscissa[0]:g} to {density.abscissa[-1]:g} Hz')
    return width, (max(low, float(left[0])), min(high, float(right[-1])))


def _at_lines(density: Psd, lines: Any) -> Psd:
    out = copy.copy(density)
    out.abscissa = density.abscissa[lines]
    out.ordinate = density.ordinate[:, lines]
    return out


def covariance_of_responses(density: Psd, modes: Sequence[int],
                            band: tuple[float, float] | None = None
                            ) -> tuple[np.ndarray, tuple[float, float]]:
    """The covariance of the modal displacements of `modes` (from 0) over a band, from their CPSD
    (`modal_response.modal_response_density` with `quantity='displacement'`), and the band read.

    Every pair of the modes has to be there. A density of modal velocity or acceleration, and a
    value in the band that is not a number, are refused by name."""
    from .transform import MODAL, _hermitian_block

    wanted = f'{MODAL["length"]}**2/frequency'
    names = [f'M{int(m) + 1}' for m in modes]
    held = {(density.response_dof[i], (density.reference_dof or density.response_dof)[i]): i
            for i in range(density.num_records)}
    for (row, column), i in held.items():
        if row in names and column in names and density.known_dim(i) != wanted:
            raise ValueError(f'stress follows modal displacement, and the record {row} against '
                             f'{column} is {density.known_dim(i)}: compute the modal responses '
                             'as displacement')
    width, read = _widths(density, band)
    lines = np.flatnonzero(width)
    values = np.asarray(density.ordinate)[:, lines]
    for (row, column), i in held.items():
        if row in names and column in names and not np.isfinite(values[i]).all():
            at = density.abscissa[lines[~np.isfinite(values[i])][0]]
            raise ValueError(f'the modal response {row} against {column} is not a number at '
                             f'{at:g} Hz')
    block = _hermitian_block(held, values, names, 'modal response density')
    return np.einsum('f,fmn->mn', width[lines], block.real), read


def covariance_of_forces(forces: Psd, shapes: ShapeSet, modes: Sequence[int],
                         band: tuple[float, float] | None = None
                         ) -> tuple[np.ndarray, tuple[float, float]]:
    """The covariance of the modal displacements of `modes` (from 0, in rising order) that a
    force CPSD at the DOFs of `shapes` makes over a band, and the band read. The modal response
    CPSD (`modal_response.modal_response_density`) is formed some lines at a time and summed."""
    from .modal_response import modal_response_density

    width, read = _widths(forces, band)
    lines = np.flatnonzero(width)
    bad = ~np.isfinite(np.asarray(forces.ordinate)[:, lines])
    if bad.any():
        record, line = (int(v) for v in np.argwhere(bad)[0])
        raise ValueError(f'the force CPSD {forces.response_dof[record]} against '
                         f'{forces.reference_dof[record]} is not a number at '
                         f'{forces.abscissa[lines[line]]:g} Hz')
    total = np.zeros((len(modes), len(modes)))
    for start in range(0, len(lines), LINES):
        at = lines[start:start + LINES]
        part = modal_response_density(_at_lines(forces, at), shapes, modes=modes,
                                      quantity='displacement')
        # every picked mode against every other, in order, as it lays them out
        total += (part.ordinate.real @ width[at]).reshape(total.shape)
    return total, read


def element_stress(shapes: ElementShapeSet, covariance: Any, band: tuple[float, float],
                   comment: str = '') -> ElementStress:
    """Each element's rms von Mises stress under modal displacements of a known covariance.

    Parameters
    ----------
    shapes : ElementShapeSet
        The stress shapes. Modes at 0 Hz are left out, whatever the covariance holds for them.
    covariance : array_like
        (modes, modes), in the set's own order: `covariance_of_forces`,
        `covariance_of_responses`, or one measured on a run.
    band : tuple of float
        The band the covariance was summed over, Hz, kept with the result.
    comment : str, optional
        What it was read from.

    Returns
    -------
    ElementStress
        One value per element, in `shapes.elements` order.
    """
    c = np.asarray(covariance, dtype=np.float64)
    if c.shape != (shapes.num_shapes, shapes.num_shapes):
        raise ValueError(f'the covariance is {c.shape} and the set holds {shapes.num_shapes} modes')
    elements = shapes.elements
    if not len(elements):
        raise ValueError('the element shape set holds no elements')
    straining = np.flatnonzero(shapes.frequency > 0.0)
    if not len(straining):
        raise ValueError('every mode of the set is at 0 Hz, and a rigid-body mode strains nothing')
    c = c[np.ix_(straining, straining)]
    if not np.isfinite(c).all():
        raise ValueError("the modal displacements' covariance holds a value that is not a number")
    c = (c + c.T) / 2.0
    level = np.linalg.eigvalsh(c)
    if level[0] < -1e-8 * max(level[-1], 0.0) or level[-1] < 0.0:
        raise ValueError("the modal displacements' covariance is not one motion could have (it "
                         'has a negative mean square): the CPSD it came from is not positive '
                         'semidefinite')
    order = np.argsort(elements)
    owner = order[np.searchsorted(elements, shapes.element, sorter=order)]
    volume = np.bincount(owner, shapes.weight, len(elements))
    total = np.zeros(len(elements))
    inside = np.flatnonzero(shapes.point > 0)          # the rule's points, not the centroid
    for start in range(0, len(inside), CHUNK * 8):
        rows = inside[start:start + CHUNK * 8]
        # the modes a set holds are real here: `modal_frf` refuses a complex one
        square = mean_square_von_mises(np.real(shapes.tensors('stress', rows, straining)), c)
        total += np.bincount(owner[rows], square * shapes.weight[rows], len(elements))
    if not np.isfinite(total).all():
        named = int(elements[~np.isfinite(total)][0])
        raise ValueError(f'the stress shapes of element {named} hold a value that is not a number')
    centroid = np.flatnonzero(shapes.point == 0)
    return ElementStress(elements.copy(), shapes.xyz[centroid].copy(), volume,
                         np.sqrt(total / volume), (float(band[0]), float(band[1])), comment)


def _matched(test: ElementStress, field: ElementStress) -> tuple[np.ndarray, np.ndarray]:
    """The rows of the test's elements, and of the field's, that are the same element."""
    from scipy.spatial import cKDTree

    size = np.cbrt(test.volume)
    gap, near = cKDTree(field.xyz).query(test.xyz)
    same = (gap <= REACH * size) & (np.abs(field.volume[near] / test.volume - 1.0) <= REACH)
    rows, partners = np.flatnonzero(same), near[same]
    held, counts = np.unique(partners, return_counts=True)
    if (counts > 1).any():
        twice = int(held[counts > 1][0])
        a, b = test.element[rows[partners == twice]][:2]
        raise ValueError(f"the test's elements {a} and {b} are at one place, so the field's "
                         f'element {field.element[twice]} matches both')
    return rows, partners


def compare(test: ElementStress, field: ElementStress,
            tolerance_db: float = TOLERANCE_DB) -> StressComparison:
    """One stress over another on the elements both hold, in dB, with its volume-weighted scores.

    Parameters
    ----------
    test, field : ElementStress
        The stress judged and the one it is judged against. An element of one is an element of
        the other when their centroids and volumes agree to `REACH` of its size, so both models
        hold the component in one place; elements only one of them holds are counted and left out.
    tolerance_db : float, default 3
        The ratio, up or down, that counts as agreement.
    """
    from .field_to_lab import stress_error

    if not (np.isfinite(tolerance_db) and tolerance_db > 0):
        raise ValueError(f'the tolerance is above 0 dB, not {tolerance_db}')
    rows, partners = _matched(test, field)
    if not len(rows):
        raise ValueError('the two stresses share no element: none of the test\'s is at the place '
                         "of one of the field's with its volume")
    got, want, volume = test.rms[rows], field.rms[partners], test.volume[rows]
    ratio = stress_error(got, want, tolerance_db=tolerance_db).error_db
    judged = ~np.isnan(ratio)
    share = np.where(judged, volume, 0.0)
    scores = (float('nan'),) * 3
    if judged.any():
        share = share / share.sum()
        r = np.where(judged, ratio, 0.0)
        scores = (float(np.sqrt(share @ r ** 2)), float(share @ r),
                  float(share @ (judged & (np.abs(r) <= tolerance_db))))
    return StressComparison(
        test.element[rows], field.element[partners], volume, got, want, ratio,
        float(tolerance_db), *scores, int(judged.sum()),
        (len(test.element) - len(rows), len(field.element) - len(rows)))
