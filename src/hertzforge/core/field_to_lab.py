"""From field gauges to lab control points: a field spectral density
matrix expanded through mode shapes to points nobody measured, the
check that says how far to trust it, and the lab test it leads to
previewed before it is run.

Two cautions come with every result here, and every report carries them
(`CAUTIONS`):

- **Accurate expansion of acceleration does not guarantee accurate
  strain.** Strain and stress weigh the modes differently from
  acceleration, so a set of gauges matched closely can hide a stress
  that is not, and the other way about. Where the model has stress or
  strain shapes, `stress_error` reads it; the gauge errors do not.
- **A boundary condition that differs between service and the lab is not
  corrected here.** The mode shapes, the frequencies and the loads
  between the article and what holds it change with the mounting. A
  target that is right at the gauges says nothing of that change.

Everything is an array on one frequency axis: a spectral density matrix
is (lines, channels, channels), one-sided, each cross term stored as
conj(X_a) X_b as everywhere in the package; a shape matrix is (DOFs,
modes), which is what `transform.matrix_at(shapes, dofs).values` gives;
a frequency response matrix is (lines, gauges, drives). Shapes from a
model and shapes from a test are the same input, and `compare_shapes`
says how well one stands for the other.

Expansion
---------
The field motion is fitted by the modes at the gauges and the fit read
at the targets,

    T = Phi_target pinv(Phi_field),    G_target = conj(T) G_field T^T,

which is T G T^H for real shapes, and the form complex shapes need with
the cross terms stored as they are here. It is made band by band, each
band with only the modes a stated rule (`ModeRule`) gives it, so the
gauges needed are set by the modes active in a band and not by all the
modes there are. A band whose gauges are fewer than its modes, or
cannot tell them apart, has no one answer: it is refused, unless the
caller accepts a regularized fit and states its weight, when

    T = Phi_target (Phi_field^H Phi_field + lambda I)^-1 Phi_field^H,

with lambda the weight times the largest squared singular value of
Phi_field in that band.

**What a mapped matrix is worth.** T is the same at every frame, so
the matrix mapped from an average of n frames is the average of n mapped
frames: it has the field's averages, and two targets with nothing in
common read a coherence over `reference_matrix.coherence_threshold` as
often as two gauges would. That count is of the field's scatter alone.
The model's own error is not in it, does not fall with more averages,
and is what the check below reads.

The check is made every time. Each measurement point is left out in turn,
every channel at it, predicted from the other points and compared with
what it measured. The question is how well the model reads a point with
no gauge, so one axis of a triaxial gauge is not left out alone: the two
that stay carry most of the motion of that point, and the error reads far
too low. It can be asked for by name (`leave_out='channel'`) and is
labeled optimistic. Leaving out points is not a bound either: it reads the
error at the points measured, with one point fewer. On the package's BARC
model, with twenty layouts of eight triaxial points drawn at random and
exact shapes, 5 of the 60 bands whose rms error left out by point was
within 3 dB had a true one over it at the other points, against 16 of 82
by channel. The error left out does follow the true one from band to band
of one layout; it does not say which of two layouts is the better. A band passes when
every gauge in it was predicted, on the share of its lines the caller
asks for, and each is within the amount the caller gives. Where some
gauges could not be predicted from the rest the band is 'checked in
part', which is not a pass: the target may rest on just those. The model
is used up to the first band that does not pass, unless the caller
accepts by name one checked in part. Above
that, `splice_zone_level` puts the caller's zone level at each point,
with no coherence between them, and labels every line with where it came
from.

The check cannot see one thing. Two modes nearly alike at every gauge are
nearly alike at the gauge left out too, and a mode all but still at every
gauge is still there too, so it passes whatever share the fit gives them,
and a target where they show can be far off. What a gauge's error becomes
at a target is read from T. With x the gauges' motion and d their errors
the target is off by T d, and T_t the row of T for target t,

    |T_t d| <= |T_t| |d|  at that target,    |T d| <= |T|_2 |d|  over all,

for any errors at all, with |T|_2 the largest singular value. Where the
gauges' errors have one rms and are uncorrelated with one another, the rms
error at t is |T_t| times that rms, exactly. T is unchanged when a mode is
scaled by one number at gauges and targets, which divides its row of
pinv(Phi_field) and multiplies its column of Phi_target, and so are these
gains (`BandFit.target_gain`, `BandFit.gain`). A band is listed as
`Expansion.poorly_conditioned` when at some target

    |T_t| x gauge error > 10^(allowed_db / 20) - 1,

the gauge error being stated as a share of the gauges' rms motion. That
takes the errors as uncorrelated and of one rms, and the target as moving as
much as the gauges do. It assumes one kind of motion: |T_t| is a pure number
only where target t is of the kind the gauges are. A rotation among
translational gauges has a gain in radians per length, which changes with the
model's unit of length, and the same is so of a stress. `expand` is told which
targets are of the gauges' kind, and the others are not judged by this look
(`Expansion.not_judged`): neither listed nor passed. It compares one standard deviation, so it is not a
bound on the decibels: a target that moves less than the gauges is off by
more. A regularized fit is listed always, since what it holds back is an
error T does not show.

The gauge error's default, `GAUGE_ERROR`, is this project's own size, 5
percent, not a published one. It lies between the 3 and the 10 percent it was
swept against, on ten triaxial gauges, four modes and six targets, counting
the cases the check passed. At 3 dB allowed, two modes more and more alike
and 3 percent gain error, it missed none of 140 cases with a target over
3 dB off and listed 130 of the 419 others. At 1 dB allowed it missed none of
231 over 1 dB and listed 141 of 320. With 10 percent gain error, twice what
it assumes, it missed 18 of 233 at 3 dB; and with one mode 50 times weaker
at the gauges than at the targets, 15 of 349, listing 160 of the 174 others.
It errs toward looking. Nothing is refused for it.

The condition number of the band's shapes at the gauges is kept beside it.
It changes with the scaling of the modes and settles nothing.

The lab preview
---------------
The drives that would make a target S at the controls are

    S_vv = conj(Z) S Z^T

for an inverse Z of the lab's frequency response matrix H at the
controls, and every gauge's response to them is conj(H) S_vv H^T with
the H of all the gauges. The inverses (`METHODS`):

- **pseudo_inverse**: the plain pseudo-inverse, the least squares fit.
- **scaled**: each control scaled to a target autospectrum of one at
  the line, solved, and scaled back, so a quiet control counts as much
  as a loud one. With as many drives as controls or more it is the
  plain one whenever the controls can all be met. The published
  description (1) scales the target matrix and does not print how
  the plant is treated; scaling both is the only form in which the
  drives come back in their own units, and it is the form here.
- **tikhonov**: Z = (H^H H + lambda I)^-1 H^H, with lambda a stated
  weight times the largest squared singular value of H at that line.
- **iterative_tikhonov**: only the target's autospectra are used. From
  small independent drives, each pass predicts the controls' matrix,
  takes its coherence and phase, puts them on the target's autospectra,
  and solves again through the Tikhonov inverse. The passes are the
  published ones of (1), and ten of them the count of a published
  comparison (2) that found an iterative phase and coherence matched
  Tikhonov method to give the least error of these four. That the two
  are one method is this project's reading: the equations of (2), its
  regularization weight and its stopping rule were not obtained, so the
  weight is a parameter and the count is fixed by the caller.

Each inverse gives drives that are realizable where the target is; the
drives are checked all the same and the reading returned.

References
----------
The derivation methods and the comparison of them are the first two;
the expansion band by band is the third; the mean square von Mises
stress is the last.

1. Ross, Jacobs, Tipton, Nelson, Cross, Hunter, & Harvie. "6-DOF Shaker
   Test Input Derivation from Field Test." *IMAC XXXV*. The scaled solve and the iteration that keeps the field
   autospectra and takes the cross terms from the prediction.
2. Nelson, G. (2017). "A Systematic Evaluation of Test Specification
   Derivation Methods for Multi-Axis Vibration Testing." The comparison
   of the four methods and the sum-of-spectra errors.
3. Mayes, Ankers, & Daborn (2020). "Predicting System Response at
   Unmeasured Locations." Expansion of a sparse field set by bands.
4. Segalman, D. J., Fulcher, C. W. G., Reese, G. M., & Field, R. V.
   (2000). "An Efficient Method for Calculating R.M.S. von Mises Stress
   in a Random Vibration Environment." *Journal of Sound and Vibration*.
   The mean square of von Mises stress as a quadratic form.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np

from .decibels import db_ratio
from .drive_prediction import TIKHONOV, inverse_from_svd, regularized_inverse, through
from .progress import Ticker
from .ranges import hertz
from .wording import Needs, agreeing, count_of

if TYPE_CHECKING:                                    # pragma: no cover
    from .matrix_checks import Realizability
    from .shapes import ShapeSet

#: what every report here carries: the two things it does not settle
CAUTIONS = (
    ('accurate expansion of acceleration does not guarantee accurate strain: '
     'the error at the gauges and the error in stress are different questions'),
    ('boundary conditions that differ between service and the lab are not '
     'corrected here, and a match at the gauges does not show their effect'))

#: the ways the drives are estimated
METHODS = ('pseudo_inverse', 'scaled', 'tikhonov', 'iterative_tikhonov')

#: the passes of the iterative method, the count of the published comparison
ITERATIONS = 10

#: the rms error assumed of a gauge, as a share of the gauges' motion, when
#: none is stated: this project's own (see the module's text)
GAUGE_ERROR = 0.05

#: the autospectrum tolerance a gauge is counted against, dB, and the
#: tolerance on its overall level, percent: those of MIL-STD-810H with
#: Change 1 (2022), Method 527.2, Annex E, 5.2, which allows 6 dB over
#: 500 Hz. The 3 dB is held at every frequency here, this project's own
TOLERANCE_DB = 3.0
TOLERANCE_PERCENT = 15.0

#: how a line of a spliced matrix is labeled
MODEL, ZONE, NOTHING = 'model', 'zone', 'none'

#: what is left out at a time to check the model, the default first, and
#: what each is worth
LEAVE_OUT = {
    'point': 'each measurement point was left out whole',
    'channel': ('one channel was left out at a time, which is optimistic: the other '
                'channels at its point stayed in')}

#: what the left-out check says of a band
PASS, FAIL, IN_PART, UNCHECKED = 'pass', 'fail', 'checked in part', 'not checked'

#: how the gauges' errors in a band become the one number reported
STATISTICS = ('rms', 'worst')


# ---- reading the inputs -------------------------------------------------------

def _axis(frequency: Any) -> np.ndarray:
    f = np.asarray(frequency, dtype=float)
    if f.ndim != 1 or f.size < 2:
        raise ValueError('the frequency axis needs at least two lines')
    if not np.isfinite(f).all() or (np.diff(f) <= 0).any() or f[0] < 0:
        raise ValueError('the frequency lines have to be finite, not below zero and rising')
    return f


def _names(labels: Any, count: int, what: str) -> tuple[str, ...]:
    names = (tuple(f'{what} {k + 1}' for k in range(count)) if labels is None
             else tuple(str(name) for name in labels))
    if len(names) != count:
        raise ValueError(f'{len(names)} labels for {count} {what}s')
    if len(set(names)) != count:
        raise ValueError(f'two {what}s have the same label')
    return names


def _places(points: Any, names: Sequence[str], leave_out: str) -> tuple[str, ...]:
    """The measurement point of each channel: as given, or the node of its
    DOF label."""
    from .data import parse_dof

    if leave_out not in LEAVE_OUT:
        raise ValueError(f'the gauges are left out by {" or ".join(LEAVE_OUT)}, not '
                         f'{leave_out!r}')
    if points is not None:
        said = tuple(str(p) for p in points)
        if len(said) != len(names):
            raise ValueError(f'{count_of(len(said), "point")} for {count_of(len(names), "gauge")}')
        return said
    if leave_out == 'channel':
        return tuple(names)
    nodes = [parse_dof(name)[0] for name in names]
    if None in nodes:
        raise ValueError(f'nothing says which point {names[nodes.index(None)]!r} is at, so a '
                         'point cannot be left out whole: give the point of each gauge, '
                         'or label the gauges by DOF, such as 12X+')
    return tuple(str(node) for node in nodes)


def _matrix(frequency: np.ndarray, density: Any, names: Sequence[str], what: str,
            used: np.ndarray | None = None) -> np.ndarray:
    """A spectral density matrix read for use on the lines `used`: square,
    finite, every channel alive, and realizable; each refusal names the
    channel or the line."""
    from .matrix_checks import judge_lines

    s = np.asarray(density, dtype=np.complex128)
    n = len(names)
    if s.shape != (len(frequency), n, n):
        raise ValueError(f'{what} is {s.shape}, not (lines, channels, channels) = '
                         f'{(len(frequency), n, n)}')
    used = np.ones(len(frequency), dtype=bool) if used is None else used
    if not used.any():
        raise ValueError(f'{what} has no line in the bands given')
    bad = np.argwhere(~np.isfinite(s[used]))
    if len(bad):
        line, a, b = bad[0]
        raise ValueError(f'{what} is not a number at {names[a]} against {names[b]}, '
                         f'{hertz(frequency[used][line])}')
    level = np.real(np.einsum('lii->li', s[used]))
    dead = [names[k] for k in np.flatnonzero(~(level > 0).any(axis=0))]
    if dead:
        raise ValueError(f'{what} has no power at {", ".join(dead)}: a dead channel would '
                         'be read as a point that does not move')
    reading = judge_lines(frequency[used], s[used], names)
    if reading.failing.any():
        first = frequency[used][np.flatnonzero(reading.failing)[0]]
        raise ValueError(f'{what} is not realizable at '
                         f'{count_of(int(reading.failing.sum()), "line")}, '
                         f'the first at {hertz(first)}: no signals have it. Repair it first '
                         '(matrix_checks.made_realizable)')
    return s


def _phi(shapes: Any, modes: int, what: str) -> np.ndarray:
    phi = np.asarray(shapes)
    if phi.ndim != 2 or not phi.shape[0] or phi.shape[1] != modes:
        raise ValueError(f'the {what} shapes are {phi.shape}, not (DOFs, '
                         f'{count_of(modes, "mode")})')
    bad = np.flatnonzero(~np.isfinite(phi).all(axis=1))
    if len(bad):
        raise ValueError(f'the {what} shapes have no value at row {bad[0] + 1}: the set may '
                         'not hold that DOF')
    return phi


def _modes(frequency: Any) -> np.ndarray:
    f = np.asarray(frequency, dtype=float)
    if f.ndim != 1 or not f.size or not np.isfinite(f).all() or (f < 0).any():
        raise ValueError('the mode frequencies have to be one finite list, none below zero')
    return f


def _bands(bands: Any) -> list[tuple[float, float]]:
    read = [(float(low), float(high)) for low, high in bands]
    if not read:
        raise Needs('no band was given', 'bands')
    for low, high in read:
        if not (np.isfinite([low, high]).all() and 0 <= low < high):
            raise ValueError(f'{hertz(low, high)} is not a band')
    for (_, before), (after, _) in pairwise(read):
        if after < before:
            raise ValueError('the bands have to rise without overlapping')
    return read


def _band_lines(frequency: np.ndarray, bands: list[tuple[float, float]]) -> list[np.ndarray]:
    """The lines of each band: its low edge is its own, its high edge the
    next band's, or its own when no band starts there."""
    starts = {low for low, _high in bands}
    return [np.flatnonzero((frequency >= low) & ((frequency < high) | (
        (frequency == high) & (high not in starts)))) for low, high in bands]


def _weight(regularize: float | None) -> float | None:
    if regularize is None:
        return None
    if not (np.isfinite(regularize) and regularize > 0):
        raise ValueError(f'the Tikhonov weight has to be above zero, not {regularize!r}')
    return float(regularize)


def _least(least_lines: float) -> float:
    if not 0.0 < least_lines <= 1.0:
        raise ValueError('the share of lines a gauge is judged on is above 0 and up to 1, not '
                         f'{least_lines!r}')
    return float(least_lines)


def _decibels(got: Any, wanted: Any) -> np.ndarray:
    """10 log10 of got over wanted; not a number where nothing was wanted,
    minus infinity where something was wanted and nothing came."""
    got, wanted = np.real(np.asarray(got)), np.real(np.asarray(wanted))
    with np.errstate(divide='ignore', invalid='ignore'):
        return np.where((wanted > 0) & (got >= 0), 10 * np.log10(got / wanted), np.nan)


def _root_mean_square(values: np.ndarray, axis: int | None = None) -> Any:
    """The rms of the values that are numbers; not a number of none."""
    good = ~np.isnan(values)
    count = good.sum(axis=axis)
    total = np.where(good, values, 0.0) ** 2
    with np.errstate(divide='ignore', invalid='ignore'):
        return np.sqrt(total.sum(axis=axis) / count)


# ---- which modes a band uses --------------------------------------------------

@dataclass(frozen=True)
class ModeRule:
    """Which modes a band is fitted with, by one of two rules, neither a
    default: `factor`, every mode from the band's low edge over the factor
    to its high edge times it; or `nearest`, that many modes nearest the
    band, those inside it first and then by the ratio of frequencies.

    A mode at 0 Hz is a rigid-body mode. Its acceleration per force does
    not fall off with frequency, so with `rigid` (this project's default)
    such modes are in every band and are not counted by `nearest`. Without
    it they are in none.
    """

    factor: float | None = None
    nearest: int | None = None
    rigid: bool = True

    def __post_init__(self) -> None:
        if (self.factor is None) == (self.nearest is None):
            raise ValueError('a mode rule is a factor or a count of nearest modes: give one')
        if self.factor is not None and not (np.isfinite(self.factor) and self.factor >= 1):
            raise ValueError(f'the factor is at least 1, not {self.factor!r}')
        if self.nearest is not None and (self.nearest != int(self.nearest) or self.nearest < 1):
            raise ValueError(f'the count of modes is a whole number above 0, not {self.nearest!r}')

    def pick(self, mode_frequency: Any, low: float, high: float) -> np.ndarray:
        """The indices of the modes the band `low` to `high` uses, rising."""
        f = _modes(mode_frequency)
        moving = np.flatnonzero(f > 0)
        if self.factor is not None:
            chosen = moving[(f[moving] >= low / self.factor) & (f[moving] <= high * self.factor)]
        else:
            with np.errstate(divide='ignore'):
                away = np.maximum(0.0, np.maximum(np.log(low / f[moving]),
                                                  np.log(f[moving] / high)))
            chosen = moving[np.argsort(away, kind='stable')[:int(self.nearest)]]
        still = np.flatnonzero(f == 0) if self.rigid else np.zeros(0, dtype=int)
        return np.sort(np.concatenate([still, chosen])).astype(int)

    def describe(self) -> str:
        """The rule in words."""
        words = (f'modes within a factor of {self.factor:g} of the band'
                 if self.factor is not None else f'the {count_of(int(self.nearest), "mode")} '
                                                 f'nearest the band')
        return words + (', and the rigid-body modes' if self.rigid else ', no rigid-body modes')


@dataclass(frozen=True)
class BandFit:
    """How one band was fitted: its edges in Hz, the `modes` used (indices)
    and the `condition` number of their shapes at the gauges, infinite when
    the gauges cannot tell them apart. The condition number depends on how
    the modes are scaled. `gain` and `target_gain` do not: the most the
    gauges' error can grow by over the targets together, and at each target
    (see the module's text); None in a refused band. `weight` is the Tikhonov weight
    where a regularized fit was used and None where it was not. `refused`
    says why the band has no fit, and is None when it has one."""

    low: float
    high: float
    modes: tuple[int, ...]
    gauges: int
    condition: float
    weight: float | None
    refused: str | None
    gain: float | None = None
    target_gain: tuple[float, ...] | None = None


def _fit(phi: np.ndarray, weight: float | None) -> tuple[np.ndarray | None, float,
                                                         float | None, str | None]:
    """(inverse, condition, weight used, refusal) of the shapes at the
    gauges, (gauges, modes)."""
    gauges, modes = phi.shape
    if not modes:
        return None, float('nan'), None, 'the rule gives this band no mode'
    if not gauges:
        return None, float('inf'), None, 'there is no gauge'
    sigma = np.linalg.svd(phi, compute_uv=False)
    rank = int((sigma > sigma[0] * max(phi.shape) * np.finfo(float).eps).sum())
    condition = float(sigma[0] / sigma[-1]) if rank == modes else float('inf')
    if rank == modes:
        return np.linalg.pinv(phi), condition, None, None
    if rank and weight is not None:
        inverse, _kept = regularized_inverse(phi[None], method='tikhonov', weight=weight)
        return inverse[0], condition, weight, None
    short = (f'{count_of(gauges, "gauge")} for {count_of(modes, "mode")}' if gauges < modes else
             f'the {count_of(gauges, "gauge")} cannot tell the {count_of(modes, "mode")} apart')
    return None, condition, None, (f'{short}: the fit has no one answer. Use fewer modes or '
                                   'more gauges, or accept a regularized fit by its weight')


def band_map(field_shapes: Any, target_shapes: Any, mode_frequency: Any, low: float, high: float,
             rule: ModeRule, *, regularize: float | None = None, same_kind: Any = None
             ) -> tuple[BandFit, np.ndarray | None]:
    """How one band was fitted, and its matrix T, (targets, gauges), which takes the gauges to the
    targets; None in place of T where the band has no one answer. `expand` applies it to a field
    matrix, and `core.component_map` holds it to apply later, so the two cannot differ.

    The arguments are as `expand` takes them, for the band from `low` to `high`."""
    modes, weight = _modes(mode_frequency), _weight(regularize)
    field, target = (_phi(shapes, len(modes), what) for shapes, what in
                     ((field_shapes, 'field'), (target_shapes, 'target')))
    alike = np.ones(len(target), dtype=bool) if same_kind is None else np.asarray(same_kind, bool)
    picked = rule.pick(modes, low, high)
    inverse, condition, taken, refused = _fit(field[:, picked], weight)
    matrix, gains = None, (None, None)
    if inverse is not None:
        matrix = target[:, picked] @ inverse
        # over all only among targets of one kind, since the rest are in other units
        gains = (float(np.linalg.norm(matrix[alike], 2)) if alike.any() else None,
                 tuple(np.linalg.norm(matrix, axis=1).tolist()))
    return BandFit(low, high, tuple(int(k) for k in picked), len(field), condition, taken,
                   refused, *gains), matrix


def gain_allowed(allowed_db: float, gauge_error: float = GAUGE_ERROR) -> float:
    """The gain from the gauges to a target above which a band needs a look,
    where a target may be `allowed_db` off and a gauge is off by the share
    `gauge_error` (see the module's text)."""
    if not (np.isfinite(gauge_error) and gauge_error > 0):
        raise ValueError(f'the gauge error is a share above zero, not {gauge_error:g}')
    return float((db_ratio(allowed_db, 20.0, 'the error allowed') - 1.0) / gauge_error)


# ---- the expansion and its check ------------------------------------------------

@dataclass(frozen=True)
class LeaveOneOut:
    """Each gauge predicted from the others and compared with what it
    measured. A gauge here is one channel; `points` says which measurement
    point each is at, and `leave_out` whether its whole point was left out
    or it alone (`LEAVE_OUT`).

    `error_db` is (lines, gauges), 10 log10 of predicted over measured
    autospectrum, not a number where nothing was predicted or measured.
    `band_db` is its rms over the lines of each band, (bands, gauges), and
    `rms_db` its rms over every line, per gauge. `judged_db` sums each band
    up in one number, by `statistic`, over the gauges that were predicted;
    a band is not passed by it but gauge by gauge. `limit` is the frequency
    the model is used up to, in Hz, and `reason` why it stops there. A
    gauge whose absence leaves too few for the band's modes was not checked
    there, and reads not a number.

    `lines_judged`, (bands, gauges), is the share of the band's lines each
    gauge was judged on. By band: `status` is `PASS` (every gauge judged on
    at least the share asked, each `band_db` within `allowed_db`), `FAIL`
    (a gauge over it), `IN_PART` (none over it, some not judged on enough
    lines or at all) or `UNCHECKED` (none judged); `unchecked` names the
    gauges not judged on enough lines, and `unchecked_share` is their share.
    `accepted` are the bands checked in part that the caller let pass.
    """

    frequency: np.ndarray
    bands: tuple[tuple[float, float], ...]
    gauges: tuple[str, ...]
    error_db: np.ndarray
    band_db: np.ndarray
    rms_db: np.ndarray
    judged_db: np.ndarray
    allowed_db: float
    statistic: str
    limit: float
    reason: str
    leave_out: str
    points: tuple[str, ...]
    lines_judged: np.ndarray
    status: tuple[str, ...]
    unchecked: tuple[tuple[str, ...], ...]
    unchecked_share: np.ndarray
    accepted: tuple[tuple[float, float], ...]

    @property
    def worst(self) -> tuple[tuple[str, float, float] | None, ...]:
        """By band, the gauge of the largest `band_db`, that error and how
        far it is over `allowed_db`, in dB, below zero where it is within;
        None for a band with no gauge judged."""
        out = []
        for errors in self.band_db:
            if np.isnan(errors).all():
                out.append(None)
                continue
            k = int(np.nanargmax(errors))
            out.append((self.gauges[k], float(errors[k]), float(errors[k]) - self.allowed_db))
        return tuple(out)


def leave_one_out(frequency: Any, density: Any, field_shapes: Any, mode_frequency: Any,
                  bands: Any, rule: ModeRule, *, allowed_db: float,
                  regularize: float | None = None, statistic: str = 'rms',
                  gauges: Any = None, points: Any = None,
                  leave_out: str = 'point', least_lines: float = 1.0,
                  accept_in_part: Any = ()) -> LeaveOneOut:
    """Leave each measurement point out in turn, predict its gauges from
    the rest through the modes, and read the error and the frequency the
    model is good to.

    The bands are read upward, and the model stops at the first where a
    gauge's error passes `allowed_db` or where a gauge could not be
    checked: a band with no evidence, or with evidence at some gauges
    alone, is not one the model passed. A higher band that reads well is
    not used past one that does not.

    Parameters
    ----------
    frequency, density, field_shapes, mode_frequency, bands, rule, regularize, gauges
        As `expand` takes them.
    allowed_db : float
        The error the model may have, in dB. It has no default.
    statistic : {'rms', 'worst'}, default 'rms'
        How the gauges' band errors become the one number reported for a
        band: their rms, or the largest. The default is this project's own.
        A band passes only when every gauge does, whatever this is.
    points : sequence, optional
        The measurement point each gauge is at, one name per channel. Read
        from the labels when omitted (`gauges` as DOFs, 12X+ and 12Y+ at
        one point), and refused when they do not say.
    leave_out : {'point', 'channel'}, default 'point'
        What is left out at a time (`LEAVE_OUT`). By channel is optimistic
        wherever a point has more than one.
    least_lines : float, default 1
        The share of a band's lines a gauge has to be judged on to pass
        there. The default, all of them, is this project's own.
    accept_in_part : sequence of (float, float), optional
        Bands, by the edges given in `bands`, to pass although some of
        their gauges could not be checked. A band with a gauge over the
        allowed error, or with none checked, is not passed by it.

    Returns
    -------
    LeaveOneOut
    """
    f, bands = _axis(frequency), _bands(bands)
    where = _band_lines(f, bands)
    modes = _modes(mode_frequency)
    phi = _phi(field_shapes, len(modes), 'field')
    names = _names(gauges, len(phi), 'gauge')
    places = _places(points, names, leave_out)
    used = np.zeros(len(f), dtype=bool)
    used[np.concatenate(where)] = True
    s = _matrix(f, density, names, 'the field matrix', used)
    return _left_out(f, s, phi, modes, bands, where, rule, allowed_db, _weight(regularize),
                     statistic, names, places, leave_out, least_lines, accept_in_part)


def _left_out(f, s, phi, modes, bands, where, rule, allowed_db, weight, statistic, names,
              places, leave_out, least_lines, accept_in_part):
    if statistic not in STATISTICS:
        raise ValueError(f'the statistic is {" or ".join(STATISTICS)}, not {statistic!r}')
    if not (np.isfinite(allowed_db) and allowed_db > 0):
        raise ValueError(f'the allowed error is a number of dB above zero, not {allowed_db!r}')
    least_lines = _least(least_lines)
    accepted = tuple((float(low), float(high)) for low, high in accept_in_part)
    for low, high in accepted:
        if (low, high) not in bands:
            raise ValueError(f'{hertz(low, high)} is not one of the bands, so it cannot be '
                             'accepted')
    count = len(phi)
    at = np.array(places)
    groups = ([np.flatnonzero(at == place) for place in dict.fromkeys(places)]
              if leave_out == 'point' else [np.array([g]) for g in range(count)])
    error = np.full((len(f), count), np.nan)
    band_db = np.full((len(bands), count), np.nan)
    lines_judged = np.zeros((len(bands), count))
    for b, ((low, high), lines) in enumerate(zip(bands, where)):
        chosen = phi[:, rule.pick(modes, low, high)]
        for left in groups:
            rest = np.setdiff1d(np.arange(count), left)
            inverse, _condition, _used, refused = _fit(chosen[rest], weight)
            if refused or not len(lines):
                continue
            rows = chosen[left] @ inverse
            predicted = np.real(np.einsum('lii->li', through(
                np.broadcast_to(rows, (len(lines), *rows.shape)), s[np.ix_(lines, rest, rest)])))
            error[np.ix_(lines, left)] = _decibels(np.maximum(predicted, 0.0),
                                                   s[lines[:, None], left, left])
        band_db[b] = _root_mean_square(error[lines], axis=0)
        if len(lines):
            lines_judged[b] = (~np.isnan(error[lines])).mean(axis=0)
    judged = np.full(len(bands), np.nan)
    for b, row in enumerate(band_db):
        read = row[~np.isnan(row)]
        if len(read):
            judged[b] = _root_mean_square(read) if statistic == 'rms' else read.max()
    status, unchecked, said = [], [], []
    for (low, high), errors, share in zip(bands, band_db, lines_judged):
        over = np.flatnonzero(errors > allowed_db)
        # a rounding short of the share asked is not short of it
        short = np.flatnonzero(share < least_lines - 1e-12)
        unchecked.append(tuple(names[g] for g in short))
        band = hertz(low, high)
        if not share.any():
            status.append(UNCHECKED)
            said.append(f'{band} was not checked: no gauge there could be predicted from the '
                        'rest')
        elif len(over):
            status.append(FAIL)
            worst = int(np.nanargmax(errors))
            said.append(f'{band} fails: {len(over)} of {count_of(count, "gauge")} '
                        f'{agreeing(len(over), "are")} over the '
                        f'{allowed_db:g} dB allowed, the worst {names[worst]} by an rms error of '
                        f'{errors[worst]:.2f} dB')
        elif len(short):
            status.append(IN_PART)
            said.append(f'{band} was {IN_PART}: {len(short)} of {count_of(count, "gauge")} could '
                        f'not be '
                        f'judged on {100 * least_lines:.3g} percent of its lines ('
                        + ', '.join(f'{names[g]}' + (f' on {100 * share[g]:.3g} percent'
                                                     if share[g] else '') for g in short) + ')')
        else:
            status.append(PASS)
            said.append('')
    limit, reason = bands[-1][1], 'every band is within the allowed error'
    let = [words for band, state, words in zip(bands, status, said)
           if state == IN_PART and band in accepted]
    if let:
        reason = ('every band is within the allowed error at the gauges that could be checked; '
                  + '; '.join(let) + ', and was accepted')
    for band, state, words in zip(bands, status, said):
        if state != PASS and not (state == IN_PART and band in accepted):
            limit, reason = band[0], words
            break
    return LeaveOneOut(f, tuple(bands), names, error, band_db, _root_mean_square(error, axis=0),
                       judged, float(allowed_db), statistic, float(limit), reason, leave_out,
                       places, lines_judged, tuple(status), tuple(unchecked),
                       np.array([len(u) / count for u in unchecked]), accepted)


@dataclass(frozen=True)
class Expansion:
    """A field matrix expanded to the target points.

    `density` is (lines, targets, targets), not a number on lines in no
    band or in a refused one. `bands` says how each band was fitted and
    `check` what leaving each gauge out showed; `check.limit` is how far up
    the expansion should be used, and nothing here cuts it off there:
    `splice_zone_level` does. `notes` carries the cautions.
    """

    frequency: np.ndarray
    density: np.ndarray
    gauges: tuple[str, ...]
    targets: tuple[str, ...]
    rule: ModeRule
    bands: tuple[BandFit, ...]
    check: LeaveOneOut
    notes: tuple[str, ...]
    gauge_error: float = GAUGE_ERROR
    not_judged: tuple[str, ...] = ()

    def judged_gains(self, fit: BandFit) -> dict[str, float]:
        """The gain at each target of the gauges' kind, by its name."""
        return {target: gain for target, gain in zip(self.targets, fit.target_gain or ())
                if target not in self.not_judged}

    @property
    def poorly_conditioned(self) -> tuple[BandFit, ...]:
        """The bands fitted where the gauges' error grows at a target to more
        than the error allowed (`gain_allowed`), and those regularized. A
        target in `not_judged` lists no band."""
        most = gain_allowed(self.check.allowed_db, self.gauge_error)
        return tuple(fit for fit in self.bands if not fit.refused
                     and (fit.weight is not None or max(self.judged_gains(fit).values(), default=0.0) > most))


def expand(frequency: Any, density: Any, field_shapes: Any, target_shapes: Any,
           mode_frequency: Any, bands: Any, rule: ModeRule, *, allowed_db: float,
           regularize: float | None = None, statistic: str = 'rms',
           gauges: Any = None, targets: Any = None, points: Any = None,
           leave_out: str = 'point', least_lines: float = 1.0,
           accept_in_part: Any = (), gauge_error: float = GAUGE_ERROR,
           same_kind: Any = None) -> Expansion:
    """Expand a field spectral density matrix to points not measured, band
    by band through the modes, with the leave-one-out check made beside it.

    Parameters
    ----------
    frequency : array_like
        The lines, in Hz.
    density : array_like
        The field matrix, (lines, gauges, gauges), of one kind of motion.
    field_shapes, target_shapes : array_like
        The same modes at the gauges and at the targets, (DOFs, modes), of
        one scaling (`transform.matrix_at(shapes, dofs).values`).
    mode_frequency : array_like
        Each mode's frequency, in Hz; 0 for a rigid-body mode.
    bands : sequence of (float, float)
        Each band's edges in Hz, rising and not overlapping.
    rule : ModeRule
        Which modes each band uses.
    allowed_db : float
        The leave-one-out error the model may have (`leave_one_out`).
    regularize : float, optional
        Accept a Tikhonov fit of this weight in a band whose gauges do not
        resolve its modes. Such bands are refused when omitted. A band the
        gauges do resolve is never regularized.
    statistic, points, leave_out, least_lines, accept_in_part
        As `leave_one_out` takes them.
    gauge_error : float, default `GAUGE_ERROR`
        The rms error of a gauge, as a share of the gauges' motion, that
        the look at each band's gain assumes.
    same_kind : sequence of bool, optional
        Whether each target is the kind of motion the gauges are; every one
        when omitted. The look at the gains leaves out one that is not.
    gauges, targets : sequence of str, optional
        Labels.

    Returns
    -------
    Expansion

    Raises
    ------
    ValueError
        When every band is refused, or an input cannot be read: a gauge
        that is dead or not a number, a matrix no signals have, shapes with
        no value at a DOF.
    """
    most = gain_allowed(allowed_db, gauge_error)
    f, edges = _axis(frequency), _bands(bands)
    where = _band_lines(f, edges)
    modes = _modes(mode_frequency)
    field = _phi(field_shapes, len(modes), 'field')
    target = _phi(target_shapes, len(modes), 'target')
    gauges = _names(gauges, len(field), 'gauge')
    targets = _names(targets, len(target), 'target')
    places = _places(points, gauges, leave_out)
    alike = np.ones(len(target), dtype=bool) if same_kind is None else np.asarray(same_kind, bool)
    if alike.shape != (len(target),):
        raise ValueError(f'same_kind says {alike.size} targets of {len(target)}')
    weight = _weight(regularize)
    used = np.zeros(len(f), dtype=bool)
    used[np.concatenate(where)] = True
    s = _matrix(f, density, gauges, 'the field matrix', used)

    out = np.full((len(f), len(target), len(target)), np.nan + 0j)
    fits = []
    for (low, high), lines in zip(edges, where):
        fit, matrix = band_map(field, target, modes, low, high, rule, regularize=weight,
                               same_kind=alike)
        if matrix is not None and len(lines):
            out[lines] = through(np.broadcast_to(matrix, (len(lines), *matrix.shape)), s[lines])
        elif matrix is not None:
            fit = replace(fit, refused='the frequency axis has no line in this band', gain=None,
                          target_gain=None)
        fits.append(fit)
    if all(fit.refused for fit in fits):
        raise ValueError('every band is refused; the first, '
                         f'{hertz(fits[0].low, fits[0].high)}: {fits[0].refused}')
    notes = [f'{hertz(fit.low, fit.high)} refused: {fit.refused}' for fit in fits
             if fit.refused]
    notes += [f'{hertz(fit.low, fit.high)}: a regularized fit, Tikhonov weight '
              f'{fit.weight:g}' for fit in fits if fit.weight is not None]
    for fit in fits:
        if fit.refused or fit.target_gain is None:
            continue
        if not alike.any():
            continue
        worst = int(np.argmax(np.where(alike, fit.target_gain, -1.0)))
        notes.append(
            f'{hertz(fit.low, fit.high)}: an error at the gauges is '
            f'{fit.target_gain[worst]:.3g} '
            f'times as large at {targets[worst]}, the most of any target'
            + ('' if alike.all() else ' of the gauges\' kind')
            + ('' if fit.target_gain[worst] <= most else
               f', over the {most:.3g} that needs a look with {100 * gauge_error:g} percent of error '
               f'at a gauge and {allowed_db:g} dB allowed: that target can be far off, and leaving '
               'gauges out cannot see it')
            + f'; the condition number of the fit is {fit.condition:.3g}, which depends on how the '
              'modes are scaled')
    check = _left_out(f, s, field, modes, edges, where, rule, allowed_db, weight, statistic,
                      gauges, places, leave_out, least_lines, accept_in_part)
    notes.append(LEAVE_OUT[leave_out])
    notes += [f'{hertz(low, high)}: {100 * share:.3g} percent of the gauges '
              'could not be '
              f'checked ({", ".join(short)})'
              for (low, high), share, short in zip(edges, check.unchecked_share, check.unchecked)
              if short]
    notes.append(f'the model is good to {hertz(check.limit)}: {check.reason}')
    return Expansion(f, out, gauges, targets, rule, tuple(fits), check,
                     (*notes, *CAUTIONS), float(gauge_error),
                     tuple(name for name, same in zip(targets, alike) if not same))


@dataclass(frozen=True)
class Spliced:
    """An expansion below its limit and a zone level above it.

    `source` labels every line: 'model', 'zone' or 'none' (neither had a
    value, and the matrix is not a number there). `step_db` is each
    target's zone level over the model's at the splice, in dB, not a
    number where the two do not meet.
    """

    frequency: np.ndarray
    density: np.ndarray
    source: np.ndarray
    targets: tuple[str, ...]
    limit: float
    step_db: np.ndarray
    notes: tuple[str, ...]


def levels_alone(levels: np.ndarray) -> np.ndarray:
    """A matrix at each line that holds the levels given, (lines, targets), and no coherence
    between targets: a zone's level says nothing of how two points in it move together."""
    count = levels.shape[1]
    out = np.zeros((len(levels), count, count), dtype=complex)
    at = np.arange(count)
    out[:, at, at] = levels
    return out


def splice_zone_level(expansion: Expansion, zone_level: Any, *,
                      limit: float | None = None) -> Spliced:
    """The expansion up to the limit of the model, and above it each
    target at its zone's level with no coherence between targets.

    A line below the limit that the expansion has no value on (a refused
    band, a line in no band) takes the zone level too.

    Parameters
    ----------
    expansion : Expansion
        What `expand` returned.
    zone_level : array_like
        The zone's autospectrum on the expansion's lines, (lines,) for
        every target or (lines, targets), in the field matrix's units. Not
        a number where the zone has no level.
    limit : float, optional
        The frequency the model is used below, in Hz; the check's own limit
        when omitted. A limit above the check's is the caller's to choose,
        and is noted.
    """
    f, count = expansion.frequency, len(expansion.targets)
    zone = np.asarray(zone_level, dtype=float)
    if zone.shape == (len(f),):
        zone = np.repeat(zone[:, None], count, axis=1)
    if zone.shape != (len(f), count):
        raise ValueError(f'the zone level is {zone.shape}, not ({len(f)},) or '
                         f'({len(f)}, {count})')
    if (zone < 0).any() or np.isinf(zone).any():
        raise ValueError('a zone level is a density: finite and not below zero')
    good_to = expansion.check.limit
    limit = good_to if limit is None else float(limit)
    if np.isnan(limit):
        raise ValueError('the limit is not a number')
    # the top edge of the last band is a line of that band
    below = (f <= limit) if limit >= expansion.bands[-1].high else (f < limit)
    model = below & np.isfinite(expansion.density).all(axis=(1, 2))
    zoned = ~model & np.isfinite(zone).all(axis=1)
    source = np.where(model, MODEL, np.where(zoned, ZONE, NOTHING))
    out = np.full_like(expansion.density, np.nan + 0j)
    out[model] = expansion.density[model]
    out[zoned] = levels_alone(zone[zoned])
    at = np.arange(count)
    step = np.full(count, np.nan)
    last = np.flatnonzero(model)
    if len(last) and last[-1] + 1 < len(f) and zoned[last[-1] + 1]:
        k = last[-1]
        step = _decibels(zone[k + 1], np.real(out[k, at, at]))
    notes = [(f'{count_of(int(model.sum()), "line")} from the model, {int(zoned.sum())} from the '
              f'zone level '
              f'with zero coherence, {int((source == NOTHING).sum())} with neither')]
    if limit > good_to:
        notes.append(f'the model is used to {hertz(limit)}, past the {hertz(good_to)} its check '
                     'supports')
    return Spliced(f, out, source, expansion.targets, limit, step, (*notes, *CAUTIONS))


# ---- are the shapes fit for the job ---------------------------------------------

@dataclass(frozen=True)
class ShapeComparison:
    """Two shape sets compared at the gauges. `mac` is (first's modes,
    second's modes). `best` is, for each of the first's modes, the second's
    mode of highest MAC, `best_mac` that MAC, and `frequency_percent` how
    far that mode's frequency is from the first's, in percent of the
    first's (not a number for a rigid-body mode). One of the second's modes
    may be the best of several of the first's, which says the gauges do not
    tell those apart. `dofs` is how many DOFs it was read on."""

    mac: np.ndarray
    best: np.ndarray
    best_mac: np.ndarray
    frequency_percent: np.ndarray
    dofs: int

    def below(self, minimum: float) -> list[int]:
        """The first set's modes whose best MAC does not reach `minimum`:
        the modes the second set does not stand for. A MAC that is not a
        number does not reach it."""
        return [int(k) for k in np.flatnonzero(~(self.best_mac >= minimum))]


def compare_shapes(first: ShapeSet, second: ShapeSet, dofs: Any = None) -> ShapeComparison:
    """Compare two shape sets at the gauges, by `shapes.cross_mac`: a
    test's against a model's, to see whether the model's are fit to expand
    through.

    A MAC on few DOFs is easily high, one on a single DOF always 1, so
    read it with `dofs`. `dofs` are the gauges' DOF labels; every DOF both
    sets hold when omitted.

    Raises ValueError when a DOF named is missing from either set, or the
    sets share none.
    """
    from .shapes import ShapeSet, cross_mac, shared_columns
    from .transform import matrix_at

    if dofs is not None:
        dofs = [str(d) for d in dofs]
        for which, shapes in (('first', first), ('second', second)):
            missing = matrix_at(shapes, dofs).missing
            if missing:
                raise ValueError(f'the {which} shape set has no {", ".join(missing)}')
        first = ShapeSet(first.frequency, first.damping, dofs, matrix_at(first, dofs).values.T,
                         modal_mass=first.modal_mass, unscaled=first.unscaled,
                         reference_only=getattr(first, 'reference_only', None))
    with np.errstate(divide='ignore', invalid='ignore'):
        mac = cross_mac(first, second)
    best = np.argmax(np.where(np.isnan(mac), -1.0, mac), axis=1)
    rows = np.arange(len(best))
    ours, theirs = np.asarray(first.frequency), np.asarray(second.frequency)
    with np.errstate(divide='ignore', invalid='ignore'):
        percent = np.where(ours > 0, 100.0 * (theirs[best] / ours - 1.0), np.nan)
    return ShapeComparison(mac, best, mac[rows, best], percent,
                           len(shared_columns(first, second)[0]))


# ---- choosing the points --------------------------------------------------------

@dataclass(frozen=True)
class PointChoice:
    """Points chosen to resolve the modes of the bands of interest:
    `points` index the candidates given, `modes` are the modes wanted and
    `planned` those the choice could be made for (fewer when the points
    measure fewer directions than there are modes). `band_condition` is
    the condition number, band by band, of the band's shapes at the points,
    infinite where they cannot tell its modes apart."""

    points: tuple[int, ...]
    modes: tuple[int, ...]
    planned: tuple[int, ...]
    band_condition: tuple[float, ...]


def _candidate_blocks(shapes: Any, modes: int) -> np.ndarray:
    """(places, directions, modes): one direction a place, or three."""
    phi = np.asarray(shapes, dtype=float)
    blocks = phi[:, None, :] if phi.ndim == 2 else phi
    if blocks.ndim != 3 or blocks.shape[1] not in (1, 3) or blocks.shape[2] != modes:
        raise ValueError(f'the candidate shapes are {phi.shape}, not (points, '
                         f'{count_of(modes, "mode")}) '
                         f'or (points, 3, {count_of(modes, "mode")})')
    return blocks


def _allowed(blocks: np.ndarray, allowed: Any) -> np.ndarray:
    keep = np.isfinite(blocks).all(axis=(1, 2))
    if allowed is not None:
        allowed = np.asarray(allowed, dtype=bool)
        if allowed.shape != keep.shape:
            raise ValueError(f'{count_of(allowed.size, "flag")} for '
                             f'{count_of(keep.size, "candidate point")}')
        keep = keep & allowed
    return keep


def _wanted(mode_frequency: Any, bands: Any, rule: ModeRule) -> tuple[list[np.ndarray],
                                                                       np.ndarray]:
    each = [rule.pick(mode_frequency, low, high) for low, high in _bands(bands)]
    union = np.unique(np.concatenate(each)).astype(int)
    if not len(union):
        raise ValueError('the rule gives the bands no mode to resolve')
    return each, union


def _choice(blocks, points, each, union, planned) -> PointChoice:
    flat = blocks[list(points)].reshape(-1, blocks.shape[2])
    condition = tuple(_fit(flat[:, modes], None)[1] for modes in each)
    return PointChoice(tuple(int(p) for p in points), tuple(int(m) for m in union),
                       tuple(int(m) for m in planned), condition)


def choose_points(shapes: Any, count: int, mode_frequency: Any, bands: Any,
                  rule: ModeRule, *, allowed: Any = None) -> PointChoice:
    """Choose `count` points by Effective Independence
    (`instrumentation.effective_independence`), for the modes the bands of
    interest use.

    Parameters
    ----------
    shapes : array_like
        The modes at the candidates: (points, modes) for points measured in
        one direction, (points, 3, modes) for tri-axial ones. A point with
        a value that is not a number is not offered.
    count : int
        How many points.
    mode_frequency, bands, rule
        As `expand` takes them; the modes resolved are those any band uses.
    allowed : array_like of bool, optional
        Which candidates may be chosen.
    """
    from .instrumentation import effective_independence

    modes = _modes(mode_frequency)
    blocks = _candidate_blocks(shapes, len(modes))
    keep = _allowed(blocks, allowed)
    each, union = _wanted(modes, bands, rule)
    if blocks.shape[1] == 3:
        offered, sensors = blocks[:, :, union], {'triaxial': int(count)}
    else:
        # a single direction goes in as the third of a block, the one a
        # uni-axial sensor measures there
        offered = np.zeros((len(blocks), 3, len(union)))
        offered[:, 2] = blocks[:, 0, union]
        sensors = {'triaxial': 0, 'uniaxial': int(count)}
    # zero, not not-a-number: these places are not offered, and the
    # arithmetic must not see them
    offered = np.where(keep[:, None, None], offered, 0.0)
    placement = effective_independence(offered, **sensors, allowed=keep,
                                       lowest=np.argsort(modes[union], kind='stable'))
    points = sorted(placement.triaxial) or sorted(k for k, _axis in placement.uniaxial)
    return _choice(blocks, points, each, union, union[placement.planned])


def random_points(shapes: Any, count: int, mode_frequency: Any, bands: Any,
                  rule: ModeRule, *, seed: int, allowed: Any = None) -> PointChoice:
    """`count` points chosen at random from the same candidates and read
    the same way, the baseline `choose_points` is worth comparing with.
    `seed` makes the choice repeatable."""
    modes = _modes(mode_frequency)
    blocks = _candidate_blocks(shapes, len(modes))
    pool = np.flatnonzero(_allowed(blocks, allowed))
    each, union = _wanted(modes, bands, rule)
    if not 0 < int(count) <= len(pool):
        raise ValueError(f'{count_of(count, "point")} from {count_of(len(pool), "candidate")}')
    points = np.sort(np.random.default_rng(seed).choice(pool, int(count), replace=False))
    return _choice(blocks, points, each, union, union)


def choose_gauges_and_controls(shapes: Any, gauges: int, controls: int, mode_frequency: Any,
                               bands: Any, rule: ModeRule, *, gauge_allowed: Any = None,
                               control_allowed: Any = None) -> tuple[PointChoice, PointChoice]:
    """The field gauges and then the lab control points, each by
    `choose_points`, from one list of candidates. No point is in both: a
    control where a gauge was needs no expansion, and a point kept out of
    the gauges can show what the expansion is worth. The gauges choose
    first. Which candidates each may take is `gauge_allowed` and
    `control_allowed`. Returns (gauges, controls)."""
    first = choose_points(shapes, gauges, mode_frequency, bands, rule, allowed=gauge_allowed)
    left = np.ones(len(np.asarray(shapes)), dtype=bool)
    if control_allowed is not None:
        left = left & np.asarray(control_allowed, dtype=bool)
    left[list(first.points)] = False
    return first, choose_points(shapes, controls, mode_frequency, bands, rule, allowed=left)


# ---- the error report -------------------------------------------------------------

@dataclass(frozen=True)
class ErrorReport:
    """A predicted response against a wanted one, as plain data.

    Per gauge:

    - `error_db`, (lines, gauges): 10 log10 of the predicted over the
      wanted autospectrum. Not a number where nothing was wanted; minus
      infinity where something was and nothing was predicted.
    - `rms_db`: its rms over the lines judged. `mean_db`: its mean.
    - `cumulative_db`: the published cumulative error, the sum over the
      lines of |10 log10 predicted - 10 log10 wanted|. It grows with the
      number of lines, so it compares runs on one axis only.
    - `lines_within`: the share of lines within `tolerance_db`.
    - `rms_wanted`, `rms_predicted`: the overall levels over the lines
      judged, and `level_percent` the second's error against the first in
      percent.

    Per line, the published sum-of-spectra errors,
    e = 10 log10(sum predicted) - 10 log10(sum wanted):

    - `sum_asd_db`: the sums are over the autospectra.
    - `sum_csd_db`: the sums are over the cross terms, None when either
      matrix was given as autospectra alone. The source's sum was not
      obtained in full; here it is of the magnitudes, each pair of gauges
      once, so phase does not enter it.

    Over the gauges: `share_within_db`, the share whose `rms_db` is within
    `tolerance_db`, and `share_within_percent`, the share whose overall
    level is within `tolerance_percent`. Both are of the gauges judged at
    any line (`judged`), and not a number when there are none.
    `lines_judged` is the share of the lines each gauge was judged on, and
    one judged on fewer than the share asked is within neither: it is
    counted as a gauge judged, not as a pass, and noted.
    """

    frequency: np.ndarray
    gauges: tuple[str, ...]
    error_db: np.ndarray
    rms_db: np.ndarray
    mean_db: np.ndarray
    cumulative_db: np.ndarray
    lines_within: np.ndarray
    rms_wanted: np.ndarray
    rms_predicted: np.ndarray
    level_percent: np.ndarray
    sum_asd_db: np.ndarray
    sum_csd_db: np.ndarray | None
    tolerance_db: float
    tolerance_percent: float
    judged: int
    share_within_db: float
    share_within_percent: float
    notes: tuple[str, ...]
    lines_judged: np.ndarray

    def rows(self) -> list[dict[str, Any]]:
        """One row per gauge, for a table."""
        return [{'gauge': name, 'rms_db': float(self.rms_db[k]),
                 'mean_db': float(self.mean_db[k]),
                 'cumulative_db': float(self.cumulative_db[k]),
                 'lines_within': float(self.lines_within[k]),
                 'lines_judged': float(self.lines_judged[k]),
                 'rms_wanted': float(self.rms_wanted[k]),
                 'rms_predicted': float(self.rms_predicted[k]),
                 'level_percent': float(self.level_percent[k])}
                for k, name in enumerate(self.gauges)]


def _autospectra(density: Any, lines: int, what: str) -> tuple[np.ndarray, np.ndarray | None]:
    s = np.asarray(density)
    if s.ndim == 3 and s.shape[0] == lines and s.shape[1] == s.shape[2]:
        return np.real(np.einsum('lii->li', s)), s
    if s.ndim == 2 and s.shape[0] == lines:
        return np.real(s), None
    raise ValueError(f'{what} is {s.shape}, not (lines, gauges, gauges) or (lines, gauges) '
                     f'on {count_of(lines, "line")}')


def error_report(frequency: Any, predicted: Any, wanted: Any, *, gauges: Any = None,
                 tolerance_db: float = TOLERANCE_DB,
                 tolerance_percent: float = TOLERANCE_PERCENT,
                 least_lines: float = 1.0) -> ErrorReport:
    """Read a predicted response against the wanted one (`ErrorReport`
    defines every number).

    Each is (lines, gauges, gauges), or (lines, gauges) of autospectra
    alone. A line where either has no value is judged at no gauge that
    lacks it, and its bin counts in neither overall level. `least_lines` is
    the share of the lines a gauge has to be judged on to count as within a
    tolerance; the default, all of them, is this project's own.
    """
    from .compliance import rms

    f, least_lines = _axis(frequency), _least(least_lines)
    got, got_matrix = _autospectra(predicted, len(f), 'the predicted response')
    want, want_matrix = _autospectra(wanted, len(f), 'the wanted response')
    if got.shape != want.shape or not got.shape[1]:
        raise ValueError(f'{got.shape[1]} predicted gauges against {want.shape[1]} wanted')
    names = _names(gauges, got.shape[1], 'gauge')
    both = np.isfinite(got) & np.isfinite(want)
    got, want = np.where(both, got, np.nan), np.where(both, want, np.nan)
    error = _decibels(got, want)
    seen = ~np.isnan(error)
    count = seen.sum(axis=0)
    none = count == 0

    def per_gauge(values: np.ndarray) -> np.ndarray:
        total = np.where(seen, values, 0.0).sum(axis=0)
        return np.where(none, np.nan, total)

    with np.errstate(divide='ignore', invalid='ignore'):
        mean = per_gauge(error) / count
        within = per_gauge(np.abs(error) <= tolerance_db) / count
        rms_want = np.array([rms(f, want[:, k]) for k in range(len(names))])
        rms_got = np.array([rms(f, got[:, k]) for k in range(len(names))])
        percent = np.where(rms_want > 0, 100.0 * (rms_got / rms_want - 1.0), np.nan)
    rms_db = _root_mean_square(error, axis=0)
    whole = both.all(axis=1)
    sum_asd = np.where(whole, _decibels(got.sum(axis=1), want.sum(axis=1)), np.nan)
    sum_csd = None
    if got_matrix is not None and want_matrix is not None and len(names) > 1:
        a, b = np.triu_indices(len(names), 1)
        sum_csd = _decibels(np.abs(got_matrix[:, a, b]).sum(axis=1),
                            np.abs(want_matrix[:, a, b]).sum(axis=1))
    judged = int((~none).sum())
    share = count / len(f)
    enough = share >= least_lines - 1e-12
    notes = [f'{name} was not judged: no line has a level wanted there and one predicted'
             for name, empty in zip(names, none) if empty]
    notes += [f'{names[k]} was judged on {count[k]} of {count_of(len(f), "line")}, fewer than asked, and '
              'does not count as within the tolerances'
              for k in np.flatnonzero(~none & ~enough)]
    return ErrorReport(
        f, names, error, rms_db, mean, per_gauge(np.abs(error)), within, rms_want, rms_got,
        percent, sum_asd, sum_csd, float(tolerance_db), float(tolerance_percent), judged,
        float((enough & (rms_db <= tolerance_db))[~none].mean()) if judged else float('nan'),
        float((enough & (np.abs(percent) <= tolerance_percent))[~none].mean())
        if judged else float('nan'),
        (*notes, *CAUTIONS), share)


# ---- stress and strain ---------------------------------------------------------------

#: von Mises squared as a quadratic form of xx, yy, zz, xy, yz, xz
_MISES = np.zeros((6, 6))
_MISES[:3, :3] = 1.5 * np.eye(3) - 0.5
_MISES[3:, 3:] = 3.0 * np.eye(3)


def rms_stress(frequency: Any, modal_density: Any, stress_shapes: Any) -> np.ndarray:
    """The rms stress, or strain, at chosen locations under random modal
    responses.

    `modal_density` is the modal displacements' spectral density matrix,
    (lines, modes, modes) (`modal_response.modal_response_density` with
    `quantity='displacement'`). `stress_shapes` is each mode's stress per
    unit modal displacement: (modes, locations, 6), tensors in the order
    `stress_scalars.COMPONENTS`, for the rms von Mises stress; or (modes,
    locations), one component or a strain gauge
    (`element_shapes.gauge_strains`), for its own rms.

    The mean square of von Mises stress is the trace of its quadratic form
    with the stress's covariance, exact for any zero-mean response; the
    stress itself is not Gaussian, being never below zero. A rigid-body
    mode has no stress and an unbounded displacement at 0 Hz: leave it out.
    """
    from .compliance import rms

    f = _axis(frequency)
    q = np.asarray(modal_density, dtype=np.complex128)
    shapes = np.asarray(stress_shapes, dtype=float)
    if shapes.ndim == 2:
        form = np.einsum('ml,nl->lmn', shapes, shapes)
    elif shapes.ndim == 3 and shapes.shape[2] == 6:
        form = np.einsum('mlc,cd,nld->lmn', shapes, _MISES, shapes)
    else:
        raise ValueError(f'the stress shapes are {shapes.shape}, not (modes, locations) or '
                         '(modes, locations, 6)')
    if q.shape != (len(f), len(shapes), len(shapes)):
        raise ValueError(f'the modal density is {q.shape}, not (lines, modes, modes) = '
                         f'{(len(f), len(shapes), len(shapes))}')
    if not (np.isfinite(q).all() and np.isfinite(shapes).all()):
        raise ValueError('the modal density or the stress shapes hold a value that is not a '
                         'number; a rigid-body mode has no displacement at 0 Hz')
    # the form is symmetric, so the imaginary parts of the cross terms cancel
    density = np.einsum('lmn,fmn->fl', form, np.real(q))
    return np.array([rms(f, np.maximum(column, 0.0)) for column in density.T])


@dataclass(frozen=True)
class StressError:
    """The rms stress a test makes against the field's, by location:
    `error_db` is 20 log10 of the first over the second, not a number where
    the field has none. `share_within_db` is the share of the `judged`
    locations within `tolerance_db`."""

    locations: tuple[str, ...]
    predicted: np.ndarray
    wanted: np.ndarray
    error_db: np.ndarray
    tolerance_db: float
    judged: int
    mean_db: float
    share_within_db: float


def stress_error(predicted: Any, wanted: Any, *, locations: Any = None,
                 tolerance_db: float = TOLERANCE_DB) -> StressError:
    """Compare rms stress (or strain) at the same locations, each side as
    `rms_stress` gives it."""
    got, want = np.asarray(predicted, dtype=float), np.asarray(wanted, dtype=float)
    if got.ndim != 1 or got.shape != want.shape or not got.size:
        raise ValueError(f'rms stress at {got.shape} locations against {want.shape}')
    error = _decibels(got ** 2, want ** 2)
    read = error[~np.isnan(error)]
    return StressError(
        _names(locations, len(got), 'location'), got, want, error, float(tolerance_db),
        len(read), float(read.mean()) if len(read) else float('nan'),
        float((np.abs(read) <= tolerance_db).mean()) if len(read) else float('nan'))


# ---- the lab test, previewed ------------------------------------------------------------

@dataclass(frozen=True)
class LabPreview:
    """A lab test predicted from its target and the lab's frequency
    response matrix. It is a prediction, open loop, whatever the matrix
    was measured on.

    `drive` is the drives' spectral density matrix, (lines, drives,
    drives), and `drive_rms` each drive's rms in its own unit;
    `realizable` is the reading of the drive matrix. `response` is every
    gauge's predicted matrix, (lines, gauges, gauges); `controls` and
    `others` index its gauges. `condition` is the condition number of the
    plant at the controls, by line. `control_error` reads the controls
    against the target. `gauge_error` reads the other gauges against the
    field, and is None when no field was given or there are none.
    `parameters` are the method's own.
    """

    frequency: np.ndarray
    method: str
    parameters: dict[str, float]
    drives: tuple[str, ...]
    gauges: tuple[str, ...]
    controls: tuple[int, ...]
    others: tuple[int, ...]
    drive: np.ndarray
    drive_rms: np.ndarray
    realizable: Realizability
    response: np.ndarray
    condition: np.ndarray
    control_error: ErrorReport
    gauge_error: ErrorReport | None
    notes: tuple[str, ...]

    @property
    def control_response(self) -> np.ndarray:
        """The controls' predicted matrix, (lines, controls, controls)."""
        at = np.array(self.controls)
        return self.response[:, at[:, None], at]


def _tikhonov(plant: np.ndarray, weight: float) -> np.ndarray:
    """The Tikhonov inverse with lambda a share of each line's own largest
    squared singular value: each line is put at a largest of one, inverted
    by the package's one routine, and put back."""
    u, sigma, vh = np.linalg.svd(plant, full_matrices=False)
    top = np.where(sigma[:, 0] > 0, sigma[:, 0], 1.0)
    inverse, _kept = inverse_from_svd(u, sigma / top[:, None], vh, method='tikhonov',
                                      weight=weight, scale=1.0)
    return inverse / top[:, None, None]


def _root_levels(density: np.ndarray) -> np.ndarray:
    return np.sqrt(np.maximum(np.real(np.einsum('lii->li', density)), 0.0))


def _over(values: np.ndarray) -> np.ndarray:
    """One over each value, and zero for zero: a silent channel stays out."""
    return np.where(values > 0, 1.0 / np.where(values > 0, values, 1.0), 0.0)


def estimate_drives(plant: Any, target: Any, method: str, *, weight: float = TIKHONOV,
                    iterations: int = ITERATIONS) -> np.ndarray:
    """The drives' spectral density matrix, (lines, drives, drives), that
    a method of `METHODS` gives for a target at the controls. The module
    docstring says what each does and what of it was published.

    Parameters
    ----------
    plant : array_like
        The frequency response matrix at the controls, (lines, controls,
        drives).
    target : array_like
        The target matrix, (lines, controls, controls). The iterative
        method reads only its autospectra.
    method : str
        One of `METHODS`.
    weight : float
        The Tikhonov weight, a share of each line's largest squared
        singular value. The default, 0.001, is this package's own choice.
        Used by the two Tikhonov methods.
    iterations : int, default 10
        The iterative method's passes.
    """
    if method not in METHODS:
        raise ValueError(f'the method is one of {", ".join(METHODS)}, not {method!r}')
    h = np.asarray(plant, dtype=np.complex128)
    s = np.asarray(target, dtype=np.complex128)
    if h.ndim != 3 or not all(h.shape) or s.shape != (len(h), h.shape[1], h.shape[1]):
        raise ValueError(f'the lab FRFs are {h.shape} and the target {s.shape}, not (lines, '
                         'controls, drives) and (lines, controls, controls)')
    if not (np.isfinite(h).all() and np.isfinite(s).all()):
        raise ValueError('the lab FRFs or the target hold a value that is not a number')
    if method == 'pseudo_inverse':
        return through(np.linalg.pinv(h), s)
    level = _root_levels(s)
    if method == 'scaled':
        scale = _over(level)
        return through(np.linalg.pinv(scale[:, :, None] * h),
                       scale[:, :, None] * s * scale[:, None, :])
    inverse = _tikhonov(h, _weight(weight))
    if method == 'tikhonov':
        return through(inverse, s)
    if iterations != int(iterations) or iterations < 1:
        raise ValueError(f'the passes are a whole number above 0, not {iterations!r}')
    # any level of equal, independent drives starts it the same: only the
    # coherence and phase of what they make are read
    drive = np.broadcast_to(np.eye(h.shape[2], dtype=np.complex128),
                            (len(h), h.shape[2], h.shape[2]))
    at = np.arange(h.shape[1])
    for _pass in range(int(iterations)):
        made = through(h, drive)
        scale = level * _over(_root_levels(made))
        wanted = scale[:, :, None] * made * scale[:, None, :]
        # a control nothing reaches still has its level wanted
        wanted[:, at, at] = level ** 2
        drive = through(inverse, wanted)
    return drive


def preview_lab_test(frequency: Any, plant: Any, target: Any, controls: Sequence[int],
                     method: str, *, weight: float = TIKHONOV, iterations: int = ITERATIONS,
                     field: Any = None, gauges: Any = None, drives: Any = None,
                     tolerance_db: float = TOLERANCE_DB,
                     tolerance_percent: float = TOLERANCE_PERCENT,
                     least_lines: float = 1.0) -> LabPreview:
    """Estimate the drives for a target and predict every gauge, by one method;
    `preview_lab_tests` takes several and its arguments are these."""
    return preview_lab_tests(
        frequency, plant, target, controls, (method,), weight=weight, iterations=iterations,
        field=field, gauges=gauges, drives=drives, tolerance_db=tolerance_db,
        tolerance_percent=tolerance_percent, least_lines=least_lines)[0]


def preview_lab_tests(frequency: Any, plant: Any, target: Any, controls: Sequence[int],
                      methods: Sequence[str], *, weight: float = TIKHONOV,
                      iterations: int = ITERATIONS, field: Any = None, gauges: Any = None,
                      drives: Any = None, tolerance_db: float = TOLERANCE_DB,
                      tolerance_percent: float = TOLERANCE_PERCENT, least_lines: float = 1.0,
                      progress: Callable[[int, int], None] | None = None) -> list[LabPreview]:
    """Estimate the drives for a target and predict every gauge, by each method.

    What does not depend on the method, the checks of the plant and the target
    and the plant's condition, is done once.

    Parameters
    ----------
    frequency : array_like
        The lines, in Hz.
    plant : array_like
        The lab setup's frequency response matrix from the drives to all
        the gauges, (lines, gauges, drives), modeled or measured.
    target : array_like
        The target matrix at the controls, (lines, controls, controls), in
        the order of `controls`.
    controls : sequence of int
        Which rows of the plant are the controls.
    methods, weight, iterations
        As `estimate_drives` takes them, each of `methods` in turn.
    field : array_like, optional
        What every gauge should read, (lines, gauges, gauges) or (lines,
        gauges), to judge the gauges that are not controls. Not a number at
        a gauge the field did not measure.
    gauges, drives : sequence of str, optional
        Labels.
    tolerance_db, tolerance_percent, least_lines : float
        As `error_report` takes them.
    progress : callable, optional
        Told ``(done, total)`` as the methods finish; what it raises stops
        the prediction.

    Raises
    ------
    ValueError
        As `estimate_drives`; for a target that is not realizable, dead at a
        control or not a number; or for controls repeated or not in the
        plant.
    """
    from .compliance import rms
    from .matrix_checks import judge_lines

    f = _axis(frequency)
    h = np.asarray(plant, dtype=np.complex128)
    if h.ndim != 3 or h.shape[0] != len(f) or not all(h.shape):
        raise ValueError(f'the plant is {h.shape}, not (lines, gauges, drives) on '
                         f'{count_of(len(f), "line")}')
    gauges = _names(gauges, h.shape[1], 'gauge')
    drives = _names(drives, h.shape[2], 'drive')
    bad = np.argwhere(~np.isfinite(h))
    if len(bad):
        line, row, column = bad[0]
        raise ValueError(f'the plant is not a number at {gauges[row]} over {drives[column]}, '
                         f'{hertz(f[line])}')
    at = [int(c) for c in controls]
    if not at or len(set(at)) != len(at) or min(at) < 0 or max(at) >= len(gauges):
        raise ValueError(f'the controls {at} are not different rows of a plant of '
                         f'{count_of(len(gauges), "gauge")}')
    names = [gauges[c] for c in at]
    s = _matrix(f, target, names, 'the target')
    others = [k for k in range(len(gauges)) if k not in set(at)]
    rows = np.array(at)
    sigma = np.linalg.svd(h[:, at], compute_uv=False)
    with np.errstate(divide='ignore', invalid='ignore'):
        condition = np.where(sigma[:, 0] > 0, sigma[:, 0] / sigma[:, -1], np.nan)
    limits = {'tolerance_db': tolerance_db, 'tolerance_percent': tolerance_percent,
              'least_lines': least_lines}
    held = None
    if field is not None:
        wanted, _full = _autospectra(field, len(f), 'the field')
        if wanted.shape[1] != len(gauges):
            raise ValueError(f'the field has {count_of(wanted.shape[1], "gauge")} and the plant '
                             f'{len(gauges)}')
        if others:
            pick = np.ix_(np.arange(len(f)), others, others)
            held = np.asarray(field)[pick] if _full is not None else wanted[:, others]

    def by(method: str) -> LabPreview:
        drive = estimate_drives(h[:, at], s, method, weight=weight, iterations=iterations)
        response = through(h, drive)
        gauge_error = None if held is None else error_report(
            f, response[pick], held, gauges=[gauges[k] for k in others], **limits)
        reading = judge_lines(f, drive, drives)
        parameters: dict[str, float] = {}
        if method in ('tikhonov', 'iterative_tikhonov'):
            parameters['weight'] = float(weight)
        notes = ['predicted open loop from the lab FRFs given, not measured']
        if method == 'iterative_tikhonov':
            parameters['iterations'] = int(iterations)
            notes.append('only the target\'s autospectra were used: the coherence and phase are '
                         'what the lab FRFs and these drives make')
        if len(at) > h.shape[2]:
            notes.append(f'{count_of(len(at), "control")} for {count_of(h.shape[2], "drive")}: '
                         'the drives cannot meet '
                         'every target')
        if reading.failing.any():
            notes.append(f'the drives are not realizable at '
                         f'{count_of(int(reading.failing.sum()), "line")}')
        return LabPreview(
            f, method, parameters, drives, gauges, tuple(at), tuple(others), drive,
            np.array([rms(f, np.real(drive[:, k, k])) for k in range(len(drives))]), reading,
            response, condition,
            error_report(f, response[:, rows[:, None], rows], s, gauges=names, **limits),
            gauge_error, (*notes, *CAUTIONS))

    ticker = Ticker(progress)
    ticker.add(len(methods))
    out = []
    for method in methods:
        out.append(by(method))
        ticker.tick()
    return out
