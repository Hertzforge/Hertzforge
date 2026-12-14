"""The reciprocal shapes that best give back measured FRFs, their poles held.

A modal model is reciprocal: mode r's residue between response j and reference k is
phi_rj phi_rk at unit modal mass (psi_rj psi_rk / A_r for a complex mode), one shape
value per DOF and nothing else. A shape set holds that and no more, so wherever a set is
read, its FRFs are that product.

A fit keeps each reference's participation apart from the shape, because that is what
makes its residual fall mode by mode on FRFs that are not exactly reciprocal. The shapes
it would publish from that take a mode's scale from its drive points alone. Here the
shapes are instead the least squares answer on every FRF at once, under the reciprocal
model, with the poles the fit found:

    H_jk(w) = sum_r b_r(w) phi_rj phi_rk + L_jk l(w) + U_jk u(w)

`b_r` is the mode's frequency response, and `l` and `u` are a lower and an upper residual
term per FRF, free, which take up the tails of the modes outside the lines so the shapes
do not have to.

The model is linear in the shape at a response that is not a reference, once the shapes at
the references are given, so those are the only unknowns searched (variable projection,
Golub and Pereyra 1973); the rows of the drive points, where a reference is also a
response, are quadratic in them and tie the scale. The Jacobian is Kaufman's (1975), which
drops the term of the projection's derivative that is orthogonal to the residual and so
keeps the gradient exact.

Each FRF's equations are first rotated onto the span of the basis (one QR per response),
which keeps every inner product and leaves a few numbers per FRF in place of its lines.

References
----------
1. Golub, G. H., & Pereyra, V. (1973). "The Differentiation of Pseudo-Inverses and
   Nonlinear Least Squares Problems Whose Variables Separate." *SIAM Journal on Numerical
   Analysis*, 10(2), 413-432.
2. Kaufman, L. (1975). "A Variable Projection Method for Solving Separable Nonlinear Least
   Squares Problems." *BIT Numerical Mathematics*, 15, 49-57.
3. Ewins, D. J. (2000). *Modal Testing: Theory, Practice and Application*, 2nd ed.
   Research Studies Press. Residues of a reciprocal model, and residual terms for the
   modes outside the measured range.
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np


def _stacked(values: np.ndarray) -> np.ndarray:
    """Real over imaginary parts along the first axis: a complex least squares in real
    unknowns as a real one."""
    return np.concatenate([values.real, values.imag])


def _span(matrix: np.ndarray) -> np.ndarray:
    """An orthonormal basis of a matrix's columns, the numerically dependent ones left
    out; no columns at all for a matrix of zeros or one with none."""
    u, s, _vt = np.linalg.svd(matrix, full_matrices=False)
    return u[:, s > s.max(initial=0.0) * max(matrix.shape) * np.finfo(float).eps]


def reciprocal_fit(basis: np.ndarray, terms: np.ndarray, target: np.ndarray,
                   root: np.ndarray | None, drive: Mapping[int, int], start: np.ndarray,
                   modal_a: np.ndarray | None = None
                   ) -> tuple[np.ndarray, np.ndarray, float, float] | None:
    """The reciprocal shapes of modes with known poles, by least squares on every FRF.

    Parameters
    ----------
    basis : complex array, (lines, modes, columns)
        Each mode's frequency response at the lines: one column for a real mode, which
        its real residue multiplies; two for a complex mode, which the real and the
        imaginary part of its residue multiply (`ModalFitSession._basis`).
    terms : complex array, (lines, residual terms)
        The residual terms' frequency responses; each FRF takes a free real multiple of
        each. May have no columns.
    target : complex array, (lines, responses, references)
        The measured FRFs at the lines.
    root : array, (lines, responses), optional
        The square root of each equation's weight. Unweighted when omitted.
    drive : mapping of int to int
        The response row of each drive point to its reference: the rows where the shape
        at a reference is also measured as a response. Empty, there is nothing to tie a
        shape's scale to its participation, and no fit.
    start : array, (modes, references)
        The search's start: each mode's participation at each reference, which is its
        shape there for a real mode and its shape there over modal A for a complex one.
    modal_a : complex array, (modes,), optional
        Each complex mode's modal A. Omitted for real modes.

    Returns
    -------
    tuple or None
        (participation, (modes, references); shapes at the responses, (modes, responses);
        the sum of squares at the start; at the end), the last two over the same
        equations. None when the lines give no more equations per FRF than the basis has
        columns, which any FRF then fits, or no reference is a drive point.
    """
    lines, modes, columns = basis.shape
    responses, references = target.shape[1], target.shape[2]
    span = columns * modes
    count = terms.shape[1]
    width = span + count
    if not drive or 2 * lines <= width or modes == 0:
        return None
    is_complex = modal_a is not None
    phi = np.concatenate([basis.reshape(lines, span), terms], axis=1)

    # each response's equations rotated onto the basis: `upper` its triangle,
    # `seen` the FRFs in those coordinates, (responses, references, width)
    seen = np.empty((responses, references, width))
    if root is None:
        q, shared = np.linalg.qr(_stacked(phi))
        seen[:] = (q.T @ _stacked(target.reshape(lines, -1))).reshape(
            width, responses, references).transpose(1, 2, 0)
        upper = None
    else:
        upper = np.empty((responses, width, width))
        for j in range(responses):
            q, upper[j] = np.linalg.qr(_stacked(phi * root[:, j:j + 1]))
            seen[j] = (q.T @ _stacked(target[:, j, :] * root[:, j:j + 1])).T
        shared = None

    def triangle(j: int) -> np.ndarray:
        return shared if upper is None else upper[j]

    free = [j for j in range(responses) if j not in drive]
    unknowns = span + count * references

    def unpack(x: np.ndarray) -> np.ndarray:
        if not is_complex:
            return x.reshape(modes, references)
        half = modes * references
        return (x[:half] + 1j * x[half:]).reshape(modes, references)

    def design(r: np.ndarray, p: np.ndarray) -> np.ndarray:
        """One response's equations for its shape and residual terms, the participation
        given, (references * width, unknowns)."""
        out = np.zeros((references, width, unknowns))
        for k in range(references):
            if not is_complex:
                out[k][:, :modes] = r[:, :modes] * p[:, k].real[None, :]
            else:
                a, b = p[:, k].real[None, :], p[:, k].imag[None, :]
                first, second = r[:, 0:span:2], r[:, 1:span:2]
                out[k][:, 0:span:2] = first * a + second * b
                out[k][:, 1:span:2] = -first * b + second * a
            out[k][:, span + k * count:span + (k + 1) * count] = r[:, span:]
        return out.reshape(references * width, unknowns)

    def projected(p: np.ndarray):
        """For the free responses: each one's design basis, its solved unknowns and what
        the design leaves of it. One basis serves them all when unweighted."""
        if not free:
            return [], np.zeros((unknowns, 0)), np.zeros((references * width, 0))
        if upper is None:
            d = design(shared, p)
            own = _span(d)
            rhs = seen[free].reshape(len(free), -1).T
            theta = np.linalg.lstsq(d, rhs, rcond=None)[0]
            return [own] * len(free), theta, rhs - own @ (own.T @ rhs)
        owns, theta = [], np.empty((unknowns, len(free)))
        left = np.empty((references * width, len(free)))
        for n, j in enumerate(free):
            d = design(upper[j], p)
            own = _span(d)
            rhs = seen[j].ravel()
            theta[:, n] = np.linalg.lstsq(d, rhs, rcond=None)[0]
            left[:, n] = rhs - own @ (own.T @ rhs)
            owns.append(own)
        return owns, theta, left

    tails = {j: _span(triangle(j)[:, span:]) for j in drive}

    def product(p: np.ndarray, j: int, k: int) -> np.ndarray:
        """A drive point's residues with reference k, as the basis columns' multipliers."""
        own = p[:, drive[j]]
        if not is_complex:
            return (own * p[:, k]).real
        z = modal_a * own * p[:, k]
        return np.stack([z.real, z.imag], axis=1).ravel()

    def drive_rows(p: np.ndarray) -> np.ndarray:
        out = np.empty((len(drive), references, width))
        for n, j in enumerate(drive):
            r = triangle(j)
            for k in range(references):
                left = seen[j, k] - r[:, :span] @ product(p, j, k)
                out[n, k] = left - tails[j] @ (tails[j].T @ left)
        return out

    def residuals(x: np.ndarray) -> np.ndarray:
        p = unpack(x)
        return np.concatenate([projected(p)[2].T.ravel(), drive_rows(p).ravel()])

    def jacobian(x: np.ndarray) -> np.ndarray:
        p = unpack(x)
        owns, theta, _left = projected(p)
        block = references * width
        out = np.zeros((len(free) * block + len(drive) * block, x.size))
        half = modes * references
        for r in range(modes):
            for k in range(references):
                rows = slice(k * width, (k + 1) * width)
                moved = []          # d(design)/d(unknown) times theta, per free response
                for n, j in enumerate(free):
                    tri = triangle(j)
                    if not is_complex:
                        moved.append([tri[:, r] * theta[r, n]])
                        continue
                    first, second = tri[:, 2 * r], tri[:, 2 * r + 1]
                    real, imag = theta[2 * r, n], theta[2 * r + 1, n]
                    moved.append([first * real + second * imag,
                                  second * real - first * imag])
                for part in range(2 if is_complex else 1):
                    column = part * half + r * references + k
                    for n in range(len(free)):
                        full = np.zeros(block)
                        full[rows] = moved[n][part]
                        own = owns[n]
                        out[n * block:(n + 1) * block, column] = -(full - own @ (own.T @ full))
        base = len(free) * block
        for n, j in enumerate(drive):
            tri, own = triangle(j), drive[j]
            for k in range(references):
                at = base + (n * references + k) * width
                for r in range(modes):
                    # the product p[r, own] p[r, k] moves with each of its two factors
                    for which, other in ((own, k), (k, own)):
                        if not is_complex:
                            steps = [tri[:, r] * p[r, other].real]
                        else:
                            dz = modal_a[r] * p[r, other]
                            first, second = tri[:, 2 * r], tri[:, 2 * r + 1]
                            steps = [first * dz.real + second * dz.imag,
                                     -first * dz.imag + second * dz.real]
                        for part, step in enumerate(steps):
                            step = step - tails[j] @ (tails[j].T @ step)
                            out[at:at + width, part * half + r * references + which] -= step
        return out

    from scipy.optimize import least_squares

    x0 = np.asarray(start)
    x0 = (np.concatenate([x0.real.ravel(), x0.imag.ravel()]) if is_complex
          else x0.real.ravel().astype(float))
    before = float(np.sum(residuals(x0) ** 2))
    found = least_squares(residuals, x0, jac=jacobian, method='trf', x_scale='jac',
                          xtol=1e-13, ftol=1e-13, gtol=1e-13, max_nfev=200)
    p = unpack(found.x)
    _owns, theta, _left = projected(p)
    shapes = np.zeros((modes, responses), dtype=complex if is_complex else float)
    if is_complex:
        shapes[:, free] = theta[0:span:2] + 1j * theta[1:span:2]
        for j, k in drive.items():
            shapes[:, j] = modal_a * p[:, k]
    else:
        shapes[:, free] = theta[:modes]
        for j, k in drive.items():
            shapes[:, j] = p[:, k].real
    return (p if is_complex else p.real), shapes, before, float(2.0 * found.cost)
