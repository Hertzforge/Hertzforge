"""A reference for a multi-shaker random test, derived from records.

A multi-input random test is controlled to a cross-spectral density
matrix at every frequency line: the control channels' autospectra on the
diagonal, and off it how each pair moves together. This module makes that
matrix from the matrices of several records of the environment. The
records are combined, their cross terms are kept or dropped by a stated
rule, and the levels are set by one of two methods.

**The matrices.** A cross term here is conj(X_a)·X_b, as everywhere in
the core. Every record is on the same lines, in the same channels and
units; a matrix is never interpolated, since a cross term read between
lines has a phase nothing measured. A record's `averages` is the number of
independent averages its estimate is worth, half its statistical degrees
of freedom (`Psd.statistical_dof`), and its `weight` its share of the
service, usually its time. Each record is checked for realizability
(`matrix_checks.judge_lines`), on the coherence matrix, and its smallest
eigenvalue at every line is kept on the result.

**The average.** The records' matrices are averaged with their weights,
the complex cross terms included. An average of positive semi-definite
matrices with positive weights is positive semi-definite. The largest of
each entry is not, in general, and is not offered.

**The method 'annex'** (`derive_annex`) follows the outline for the
spectral density domain in Annex E of the multi-exciter method of
MIL-STD-810H: the weighted average, a repair where it is not positive
definite, the levels scaled channel by channel, the time compressed channel by
channel, and a margin for variation between units. The scaling is

    S_new = D S D,   D diagonal and real,

which changes every autospectrum by D_ii^2 and leaves every coherence and
phase as it was. For a channel whose average has rms s, service time T and
fatigue exponent m, the rms at a test time t that does the same damage is
s (T / t)^(1/m) (`fatigue.exaggeration`). The outline goes through an
intermediate step, each channel raised to the highest rms of the records
with a time of its own, T (s / s_highest)^m, before all channels are
brought to one time; the two steps multiply out to the one factor above,
and the intermediate time is reported. The exponent has no default. The
annex's own is `ANNEX_EXPONENT`.

The result is held to no more than `CAP_DB` above the highest measured
level in each channel, in both readings of that rule: the channel's rms
over the band against the highest rms of the records, and its density at
each line against the highest of the records at that line. Going past it
takes a stated reason.

**The method 'limit_rebuild'** (`derive_limit_rebuild`) is this project's
own proposal and not standard practice. The levels are a statistical limit
of the records' autospectra (`field_limit.field_limit`), and the cross
terms are the averaged matrix's coherency, C = D_a^-1 S_a D_a^-1 with D_a
the root of the averaged diagonal. The reference is G = D C D, with D the
root of the limit. It is realizable whenever the average is: for any
vector x,

    x^H D C D x = (D_a^-1 D x)^H S_a (D_a^-1 D x) >= 0,

because D and D_a are real and diagonal. It says nothing about the spread
of coherence and phase between records, which no published limit covers.

**Coherence too low to trust.** Two unrelated channels do not show a
coherence of zero: the estimate from n averages has a mean of 1 / n, and
stands above x with probability (1 - x)^(n - 1). `coherence_threshold` is
the level such an estimate stays under with a stated probability,

    1 - (1 - confidence)^(1 / (n - 1)).

A pair is set to zero at the lines where the average's coherence is under
it, so that estimation noise is not handed to a controller as a
requirement. For matrices mapped through a model (`field_to_lab`) the n is
the field records' own, inherited, and the threshold then guards against
their scatter and not against the model's error. The n of an average of records is worked out line by line
from the variance of the weighted sum, (sum w G)^2 / sum(w^2 G^2 / n), so
a loud record with few averages counts as what it is. The confidence is
this project's choice. The annex suggests a coherence near zero where the
one asked for is under `ANNEX_COHERENCE_FLOOR`, offered as
`coherence_floor`.

**Cross terms in chosen bands.** `cross_bands` keeps the cross terms
inside the bands given and sets them to zero elsewhere.

**Repairs.** Where the average is not positive definite, every cross term
of the line is reduced by one factor until it is
(`reduced_cross_terms`), so that its Cholesky decomposition exists. That
is the annex's own step (`repair='reduced'`, the default): it raises no
coherence, moves no phase and leaves a pair at zero there. Setting a pair
to zero can make a matrix unrealizable, so the matrix is judged again
after it and repaired the same way.

`repair='nearest'` uses, on the average alone, the nearest realizable
matrix with the same diagonal (`matrix_checks.check_spectral_matrix`, the
repair `made_realizable` makes). It is not the annex's step, and the
result says so: it moves the cross terms least as a whole, but it can
raise a coherence, and the matrix it gives is singular. Whatever the
repair, a pair is judged against the noise threshold by its coherence as
averaged. Every line repaired is on the result.

**When only levels exist** (`from_levels`), the cross terms are none, or
those of the response to independent drives
(`independent_drive_coherency`), and the result says which. That is the
standard's independent-drives method and not a minimum-drive one:
correlated drives may need less. More often than not no independent drives
give a set of levels exactly. At such lines the cross terms are left at
none, or taken from the nearest independent drives and labeled
approximate, as the caller says (`UNMET`), and a finding on the result
names the lines and how far the levels were from being met.

References
----------
The outline the annex method follows is the first; the threshold on a
coherence is from the distribution in the second.

1. MIL-STD-810H with Change 1 (2022), *Environmental Engineering
   Considerations and Laboratory Tests*, Method 527.2, Annex E:
   paragraphs 4.5.3 (time compression), 4.5.5.1 (independent drives), 4.7
   (low coherence), 5.2 (tolerances) and 6.1.1 (the outline).
2. Carter, G. C., Knapp, C. H., & Nuttall, A. H. (1973). "Estimation of
   the magnitude-squared coherence function via overlapped fast Fourier
   transform processing." *IEEE Transactions on Audio and
   Electroacoustics*. The distribution of a coherence estimate.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from ..units import dimension_of, si_factor
from .data import HARDWARE, SIM
from .fatigue import checked_b, exaggeration
from .matrix_checks import (
    REALIZABLE_TOLERANCE,
    Realizability,
    check_spectral_matrix,
    flagged_runs,
    judge_lines,
)

if TYPE_CHECKING:                                    # pragma: no cover
    from ..io.reference_convert import NativeReference
    from .data import Specification

#: the annex's own fatigue exponent, on the rms; offered by name and
#: never taken unless a caller passes it
ANNEX_EXPONENT = 7.0

#: how far above the highest measured level a compressed and margined
#: level may stand, in decibels: the annex's guidance
CAP_DB = 3.0

#: the coherence under which the annex suggests asking for one near zero;
#: offered by name, never taken unless a caller passes it
ANNEX_COHERENCE_FLOOR = 0.2

#: the probability that two unrelated channels read under the threshold a
#: pair is zeroed at. No published value was found; this is the project's
COHERENCE_CONFIDENCE = 0.95

#: how far above zero the smallest eigenvalue of the coherence matrix is
#: brought when the cross terms are reduced: enough that rounding leaves
#: the matrix positive definite, and the project's own choice
REDUCED_MARGIN = 1e-9

#: how an average that is not positive definite is repaired, the default
#: first: every cross term reduced by one factor, the annex's step, or the
#: nearest realizable matrix, which is not
REPAIRS = ('reduced', 'nearest')

#: what `from_levels` does with the cross terms at a line whose levels no
#: independent drives give, the default first: leave them at none, or take
#: those of the nearest drives and say they are approximate
UNMET = ('none', 'approximate')

#: how near, in decibels, independent drives have to come to every level of
#: a line for its cross terms to be called theirs: the solver's rounding and
#: no more. The project's own choice
LEVELS_MET_DB = 0.01

#: the methods `derive` takes, the default first
METHODS = ('annex', 'limit_rebuild')

STANDING = {
    'annex': 'follows the outline in MIL-STD-810H Method 527.2 Annex E',
    'limit_rebuild': 'a method proposed by this project, not standard practice',
    'levels': 'levels entered by the caller',
}


# ---- the records -----------------------------------------------------------

@dataclass(frozen=True, eq=False)
class RecordMatrix:
    """One record's cross-spectral density matrix.

    Attributes:
        frequencies: The lines, in Hz, increasing.
        matrix: Lines x n x n, conj(X_a)·X_b, one-sided densities.
        channels: A name per channel.
        averages: The independent averages the estimate is worth.
        weight: The record's share in the average, usually its service
            time; positive.
        unit: The channels' unit (the matrix is its square per hertz):
            one for all, or one per channel; '' when not declared.
        label: The record's name in messages.
        source: `data.SIM`, `data.HARDWARE`, or None when nothing has said.
    """

    frequencies: np.ndarray
    matrix: np.ndarray
    channels: tuple[str, ...]
    averages: float
    weight: float
    unit: str | tuple[str, ...] = ''
    label: str = ''
    source: str | None = None

    def __post_init__(self) -> None:
        f = np.asarray(self.frequencies, dtype=np.float64)
        m = np.asarray(self.matrix, dtype=np.complex128)
        channels = tuple(str(c) for c in self.channels)
        name = self.label or 'the record'
        n = len(channels)
        if not n or len(set(channels)) != n or not all(c.strip() for c in channels):
            raise ValueError(f'{name}: each channel needs a name of its own')
        if f.ndim != 1 or not f.size or not np.isfinite(f).all() or (np.diff(f) <= 0).any():
            raise ValueError(f'{name}: the lines are increasing frequencies in Hz')
        if m.shape != (f.size, n, n):
            raise ValueError(f'{name}: the matrix is {m.shape}; it must be lines x channels '
                             f'x channels, {(f.size, n, n)}')
        for what, value in (('averages', self.averages), ('weight', self.weight)):
            if not (np.isfinite(value) and value > 0):
                raise ValueError(f'{name}: {what} is a positive number, not {value:g}')
        units = ((self.unit,) * n if isinstance(self.unit, str)
                 else tuple(str(u) for u in self.unit))
        if len(units) != n:
            raise ValueError(f'{name}: {len(units)} units for {n} channels')
        for key, value in (('frequencies', f), ('matrix', m), ('channels', channels),
                           ('averages', float(self.averages)),
                           ('weight', float(self.weight)), ('unit', units)):
            object.__setattr__(self, key, value)


@dataclass(frozen=True, eq=False)
class RecordCheck:
    """One record's realizability, on the lines used."""

    label: str
    averages: float
    weight: float
    reading: Realizability

    @property
    def smallest_eigenvalue(self) -> np.ndarray:
        """The smallest eigenvalue of the coherence matrix at each line."""
        return self.reading.smallest

    @property
    def realizable(self) -> bool:
        """Whether every line of the record is realizable."""
        return self.reading.realizable


@dataclass(frozen=True, eq=False)
class Repair:
    """Lines whose cross terms were changed: to be positive definite when
    `how` is 'reduced', to be realizable when it is 'nearest'."""

    #: when it was made: 'average' or 'cross terms'
    stage: str
    #: 'nearest' or 'reduced'
    how: str
    frequencies: np.ndarray
    #: the most negative eigenvalue over the largest, before
    worst_eigenvalue: float
    #: negative eigenvalues found, over the lines
    negative: int
    #: the largest change in any pair's coherence
    coherence_change: float

    def describe(self) -> str:
        """What was repaired, where and by how much, in a sentence."""
        if self.how == 'nearest':
            was = 'realizable'
            how = 'were replaced by the nearest realizable matrix with the same levels'
        else:
            was, how = 'positive definite', 'had every cross term reduced by one factor'
        return (f'{self.frequencies.size} lines from {self.frequencies[0]:g} to '
                f'{self.frequencies[-1]:g} Hz were not {was} after the {self.stage} '
                f'step and {how}; the largest coherence change is '
                f'{self.coherence_change:.3g}')


@dataclass(frozen=True)
class Zeroed:
    """How many lines of one pair were set to zero, and why."""

    pair: tuple[str, str]
    low_coherence: int
    outside_bands: int


# ---- tolerances ------------------------------------------------------------

@dataclass(frozen=True)
class ToleranceSet:
    """The bands a test is judged in, as data, with their source.

    `asd_db` holds (highest frequency, decibels either way), in order.
    The coherence band applies where the reference's coherence is at least
    `coherence_from`, and so does the phase band, which widens to
    `fast_phase_deg` within `fast_phase_lines` lines of a line where the
    reference's phase changes faster than `fast_phase_rate` degrees per
    hertz. Under `coherence_from` coherence and phase are not judged.
    """

    name: str
    reference: str
    asd_db: tuple[tuple[float, float], ...]
    overall_percent: float
    coherence: float
    coherence_from: float
    phase_deg: float
    fast_phase_deg: float
    fast_phase_rate: float
    fast_phase_lines: int

    def asd_db_at(self, frequencies: Any) -> np.ndarray:
        """The band on an autospectrum at each frequency, decibels."""
        f = np.asarray(frequencies, dtype=float)
        out = np.full(f.shape, np.nan)
        for top, decibels in reversed(self.asd_db):
            out[f <= top] = decibels
        return out

    def phase_deg_at(self, frequencies: Any, coherence: Any, phase_deg: Any) -> np.ndarray:
        """The band on one pair's phase at each line, degrees, from the
        reference's own coherence and phase; not a number where any phase
        is accepted."""
        f = np.asarray(frequencies, dtype=float)
        coherence = np.asarray(coherence, dtype=float)
        phase = np.asarray(phase_deg, dtype=float)
        judged = np.isfinite(phase) & (np.nan_to_num(coherence) >= self.coherence_from)
        out = np.where(judged, self.phase_deg, np.nan)
        if f.size > 1:
            turn = np.abs((np.diff(phase) + 180.0) % 360.0 - 180.0)
            # a phase is only read where the coherence gives it a meaning
            fast = (turn / np.diff(f) > self.fast_phase_rate) & judged[1:] & judged[:-1]
            for k in np.flatnonzero(fast):
                near = slice(max(k - self.fast_phase_lines, 0),
                             k + 2 + self.fast_phase_lines)
                out[near] = np.where(judged[near], self.fast_phase_deg, np.nan)
        return out


#: the multi-exciter method's own recommendations, a starting point it says
#: a test plan refines. A caller attaches it (`with_tolerances`)
MIL_STD_810H_527 = ToleranceSet(
    name='MIL-STD-810H Method 527.2',
    reference='MIL-STD-810H with Change 1, Method 527.2, Annex E, paragraph 5.2',
    asd_db=((500.0, 3.0), (np.inf, 6.0)), overall_percent=15.0, coherence=0.1,
    coherence_from=0.5, phase_deg=10.0, fast_phase_deg=40.0, fast_phase_rate=10.0,
    fast_phase_lines=3)


# ---- the result ------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class ResponseTransform:
    """The matrix that takes the physical control channels to the
    reference's rows, real or complex, one for every line."""

    matrix: np.ndarray
    rows: tuple[str, ...]
    columns: tuple[str, ...]

    def __post_init__(self) -> None:
        t = np.asarray(self.matrix)
        if t.ndim != 2 or t.shape != (len(self.rows), len(self.columns)):
            raise ValueError(f'the transformation is {t.shape}; its labels say '
                             f'{len(self.rows)} rows by {len(self.columns)} columns')
        if not np.isfinite(t).all():
            raise ValueError('the transformation holds a value that is not a number')
        for what, names in (('row', self.rows), ('column', self.columns)):
            if len(set(names)) != len(names) or not all(str(x).strip() for x in names):
                raise ValueError(f'each {what} of the transformation needs a name of its own')
        rank = int(np.linalg.matrix_rank(t)) if t.size else 0
        if not t.size or rank < t.shape[0]:
            raise ValueError(f'the transformation has rank {rank} and {t.shape[0]} rows; each '
                             'row must be a combination the others do not give')
        object.__setattr__(self, 'matrix', t)


@dataclass(frozen=True, eq=False)
class ReferenceMatrix:
    """A derived reference and everything it rests on.

    `matrix` is lines x n x n, conj(X_a)·X_b, in `units` (one per channel)
    squared per hertz, on the lines of the band alone. `highest` is the
    largest of the records' autospectra at each line, lines x n, and
    `average` the records' weighted average before anything was changed;
    both are None when the levels were entered. `levels` says per channel
    how its level was reached. `standing` says whether the method is a
    published one or this project's proposal, and `cross_terms` how the
    cross terms were obtained. `findings` are what a person should decide
    on, as plain values.
    """

    frequencies: np.ndarray
    matrix: np.ndarray
    channels: tuple[str, ...]
    units: tuple[str, ...]
    method: str
    cross_terms: str
    settings: dict[str, Any]
    levels: tuple[dict[str, Any], ...] = ()
    source: str | None = None
    records: tuple[RecordCheck, ...] = ()
    average: np.ndarray | None = None
    highest: np.ndarray | None = None
    repairs: tuple[Repair, ...] = ()
    zeroed: tuple[Zeroed, ...] = ()
    notes: tuple[str, ...] = ()
    tolerances: ToleranceSet | None = None
    transform: ResponseTransform | None = None
    #: per channel, the SI unit's dimension when the unit alone does not say
    dimensions: tuple[str | None, ...] = field(default=())
    findings: tuple[dict[str, Any], ...] = ()

    @property
    def standing(self) -> str:
        """Where the method comes from, and whether it is a proposal."""
        return STANDING[self.method]

    @property
    def proposed(self) -> bool:
        """Whether the method is this project's own proposal."""
        return self.method == 'limit_rebuild'

    @property
    def simulated(self) -> bool:
        """Whether any source was simulated."""
        return self.source == SIM

    @property
    def autospectra(self) -> np.ndarray:
        """The levels, lines x n."""
        return _diagonal(self.matrix)

    def realizability(self) -> Realizability:
        """The matrix judged line by line, as `matrix_checks` does."""
        return judge_lines(self.frequencies, self.matrix, self.channels)

    def coherence(self, i: int, j: int) -> np.ndarray:
        """The ordinary coherence of channels `i` and `j` at each line."""
        from .data import ordinary_coherence
        d = self.autospectra
        return ordinary_coherence(d[:, i], d[:, j], self.matrix[:, i, j])

    def phase(self, i: int, j: int) -> np.ndarray:
        """The phase of the cross term in degrees, not a number where the
        cross term is zero."""
        term = self.matrix[:, i, j]
        return np.where(term != 0, np.degrees(np.angle(term)), np.nan)

    def with_tolerances(self, tolerances: ToleranceSet) -> ReferenceMatrix:
        """This reference with a tolerance set attached. None is attached
        by any derivation."""
        return replace(self, tolerances=tolerances)

    def describe(self) -> str:
        """The reference, its repairs and its notes in sentences."""
        head = (f'{len(self.channels)} channels, {self.frequencies.size} lines from '
                f'{self.frequencies[0]:g} to {self.frequencies[-1]:g} Hz; {self.standing}; '
                f'cross terms: {self.cross_terms}')
        said = [head]
        if self.simulated:
            said.insert(0, 'SIMULATED')
        return '. '.join([*said, *(r.describe() for r in self.repairs), *self.notes,
                          *(f['effect'] for f in self.findings)])

    def limit_lines(self) -> dict[str, np.ndarray]:
        """The attached set's autospectrum band as lines about the
        reference, lines x n, by the names a specification uses. They are
        the warning lines: the set states no abort. Empty with no set."""
        if self.tolerances is None:
            return {}
        factor = 10.0 ** (self.tolerances.asd_db_at(self.frequencies)[:, None] / 10.0)
        return {'warning_lower': self.autospectra / factor,
                'warning_upper': self.autospectra * factor}

    def to_specification(self) -> Specification:
        """The reference as a `Specification` with cross terms, in SI.

        It has no place for the response transformation, which only the
        reference file carries. With cross terms 'none' the pairs are left
        out, which is how a specification says nothing was asked of them.
        """
        from .data import Specification

        n = len(self.channels)
        if any(self.units) and not all(self.units):
            raise ValueError('some channels have a unit and others none; declare every '
                             'channel\'s or none')
        dims: list[str | None] = []
        scale = np.ones(n)
        for i, unit in enumerate(self.units):
            known = self.dimensions[i] if self.dimensions else None
            dim = known or (dimension_of(unit) if unit else None)
            if unit and dim is None:
                raise ValueError(f'{self.channels[i]}: {unit!r} is not a unit of a quantity '
                                 'a specification is written in')
            dims.append(dim)
            scale[i] = si_factor(unit) if unit else 1.0
        matrix = self.matrix * scale[:, None] * scale[None, :]
        limits = {k: v * scale ** 2 for k, v in self.limit_lines().items()}
        rows, resp, refs, said, bands = [], [], [], [], {k: [] for k in limits}
        blank = np.full(self.frequencies.size, np.nan)
        for i in range(n):
            for j in range(n):
                if i != j and self.cross_terms == CROSS_NONE:
                    continue
                rows.append(matrix[:, i, j])
                resp.append(self.channels[i])
                refs.append(self.channels[j])
                said.append(f'{dims[i]}**2/frequency' if dims[i] == dims[j]
                            else f'{dims[i]}*{dims[j]}/frequency')
                for key, values in limits.items():
                    bands[key].append(values[:, i] if i == j else blank)
        spec = Specification(
            self.frequencies, np.asarray(rows), response_dof=resp, reference_dof=refs,
            ordinate_dim=said if any(self.units) else None,
            comment=f'{self.standing}; cross terms: {self.cross_terms}',
            **{k: np.asarray(v) for k, v in bands.items()})
        spec.interpolation = 'bin'
        spec.source = self.source
        return spec

    def to_native(self, *, df_hz: float, lines: int, unit: str | None = None,
                  source: str | None = None, assumptions: Sequence[str] = (),
                  created_unix_secs: int | None = None) -> NativeReference:
        """The controller's reference on its grid of `lines` lines `df_hz`
        apart, through `io.reference_convert.build`.

        Every cross term is conjugated here, once, to the controller's
        E[X X^H]; the response transformation, G_v = T G T^H there, is
        written as it is. `unit` is the text the file states, the channels'
        own when they share one. What the file has no field for (the
        method, the cross terms' origin, repairs, a simulated source) is
        written into its provenance in words.
        """
        from ..io import reference_convert as rc

        if unit is None:
            shared = set(self.units)
            unit = (shared.pop() or 'not declared') if len(shared) == 1 else \
                ', '.join(f'{c} in {u or "not declared"}'
                          for c, u in zip(self.channels, self.units))
        labels = [r.label for r in self.records if r.label]
        source = source or (', '.join(labels) if labels else STANDING[self.method])
        if self.simulated:
            source = f'SIMULATED: {source}'
        limits = self.limit_lines()
        ref = rc.build(np.conj(self.matrix), self.frequencies, df_hz=df_hz, lines=lines,
                       labels=list(self.channels), unit=unit, limits=limits,
                       conjugate_on_import=False,
                       method='field_data' if self.records else 'direct', source=source,
                       created_unix_secs=created_unix_secs)
        conjugated = ('the cross terms were held as conj(X_a) X_b and were conjugated once to '
                      'E[X X^H]')
        said = [f'{self.method}: {self.standing}', f'cross terms: {self.cross_terms}',
                conjugated]
        if self.simulated:
            said.insert(0, 'derived from a simulated source')
        said += [f'{key}: {value}' for key, value in self.settings.items()
                 if value is not None]
        said += [f'record {r.label or k + 1}: weight {r.weight:g}, {r.averages:g} averages'
                 for k, r in enumerate(self.records)]
        said += [r.describe() for r in self.repairs]
        said += [*self.notes, *(f'{f["kind"]}: {f["effect"]}' for f in self.findings),
                 *assumptions]
        if self.tolerances is not None:
            t = self.tolerances
            said.append(f'alarm lines are the autospectrum band of {t.reference}')
        ref.provenance['assumptions'] = said
        # not an import: there is no file whose convention was in question
        ref.provenance['conjugated_on_import'] = None
        if self.repairs:
            ref.provenance['repair'] = {
                'lines_repaired': int(np.unique(np.concatenate(
                    [r.frequencies for r in self.repairs])).size),
                'eigenvalues_clamped': int(sum(r.negative for r in self.repairs)),
                'worst_relative_eigenvalue': min(r.worst_eigenvalue for r in self.repairs),
                'max_coherence_change': max(r.coherence_change for r in self.repairs),
                'clamp_rel': REALIZABLE_TOLERANCE, 'reject_rel': rc.ANY_DEPTH}
        if self.transform is not None:
            t = self.transform
            ref.response_transformation = rc.Transformation(
                np.asarray(t.matrix, dtype=np.complex128)[None], list(t.rows),
                list(t.columns))
        return ref

    def write(self, folder: str | os.PathLike, *, df_hz: float, lines: int,
              **settings: Any) -> str:
        """Write the controller's reference folder (`to_native`). Returns
        the content hash."""
        from ..io import reference_convert as rc
        return rc.write(self.to_native(df_hz=df_hz, lines=lines, **settings), folder)


# ---- the parts -------------------------------------------------------------

CROSS_AVERAGE = "the records' weighted average coherence and phase"
CROSS_NONE = 'none (levels only)'
CROSS_INDEPENDENT = 'independent drives (the response to uncorrelated drives)'


def _diagonal(matrix: np.ndarray) -> np.ndarray:
    return np.real(np.einsum('kii->ki', matrix)).copy()


def _congruence(matrix: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """D M D for the real diagonal D of each line, `scale` lines x n."""
    return matrix * scale[:, :, None] * scale[:, None, :]


def coherency(matrix: np.ndarray) -> np.ndarray:
    """Each matrix scaled to a unit diagonal, lines x n x n: a pair's entry
    has the root of its coherence as magnitude, and its phase. Every
    autospectrum must be above zero."""
    out = _congruence(matrix, 1.0 / np.sqrt(_diagonal(matrix)))
    at = np.arange(matrix.shape[-1])
    out[:, at, at] = 1.0
    return out


def coherence_threshold(averages: Any, confidence: float = COHERENCE_CONFIDENCE) -> np.ndarray:
    """The coherence two unrelated channels read under with probability
    `confidence`, from `averages` independent averages:
    1 - (1 - confidence)^(1 / (averages - 1)). One where there is no more
    than one average, since a single one always reads a coherence of one.
    """
    confidence = float(confidence)
    if not 0.0 < confidence < 1.0:
        raise ValueError(f'a confidence is strictly between 0 and 1, not {confidence:g}')
    n = np.asarray(averages, dtype=float)
    return np.where(n > 1.0,
                    1.0 - (1.0 - confidence) ** (1.0 / np.maximum(n - 1.0, 1e-12)), 1.0)


def reduced_cross_terms(coherence_matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit-diagonal Hermitian matrices with every cross term of a line
    multiplied by one factor, the largest that leaves the smallest
    eigenvalue at `REDUCED_MARGIN`. Returns the matrices and the factor per
    line, one where nothing was needed. With C = I + E the eigenvalues of
    I + r E are 1 - r + r lambda, so the factor is exact and no search is
    made; a zero stays zero and every phase stays as it was."""
    c = np.asarray(coherence_matrix, dtype=np.complex128)
    smallest = np.linalg.eigvalsh(c)[:, 0]
    factor = np.where(smallest < REDUCED_MARGIN,
                      (1.0 - REDUCED_MARGIN) / (1.0 - np.minimum(smallest, 0.5)), 1.0)
    out = c * factor[:, None, None]
    at = np.arange(c.shape[-1])
    out[:, at, at] = 1.0
    return out, factor


def _repaired(f: np.ndarray, c: np.ndarray, channels: Sequence[str], stage: str,
              how: str) -> tuple[np.ndarray, list[Repair]]:
    """The coherence matrix repaired where it needs it: where it is not
    realizable for 'nearest', not positive definite for 'reduced'."""
    reading = judge_lines(f, c, channels)
    # half the margin, so that a line already brought to it is let be
    failing = (reading.failing if how == 'nearest'
               else reading.smallest < 0.5 * REDUCED_MARGIN)
    if not failing.any():
        return c, []
    if how == 'nearest':
        fixed = check_spectral_matrix(f, c, channels).matrix(repaired=True)
    else:
        fixed = c.copy()
        fixed[failing], _factor = reduced_cross_terms(c[failing])
    eigenvalues = reading.eigenvalues[:, failing]
    change = np.abs(np.abs(fixed[failing]) ** 2 - np.abs(c[failing]) ** 2)
    return fixed, [Repair(stage, how, f[failing],
                          float(np.min(eigenvalues[0] / eigenvalues[-1])),
                          int(np.sum(eigenvalues < -REALIZABLE_TOLERANCE * eigenvalues[-1])),
                          float(change.max()))]


def _with_cross_rules(f: np.ndarray, c: np.ndarray, measured: np.ndarray,
                      channels: Sequence[str],
                      averages: np.ndarray | None, confidence: float | None,
                      floor: float, bands: Any
                      ) -> tuple[np.ndarray, list[Zeroed], list[Repair]]:
    """The coherence matrix with untrusted and unwanted pairs at zero, and
    judged again. Whether a pair is noise is read from `measured`, the
    average before any repair; the floor is on the coherence asked for."""
    if not (np.isfinite(floor) and 0.0 <= floor <= 1.0):
        raise ValueError(f'a coherence floor is from 0 to 1, not {floor:g}')
    n = len(channels)
    outside = np.zeros(f.size, dtype=bool)
    if bands is not None:
        if not len(bands):
            raise ValueError('no band to keep cross terms in was given; leave the bands out to '
                             'keep them everywhere')
        outside[:] = True
        for low, high in bands:
            if not (np.isfinite(low) and np.isfinite(high) and low < high):
                raise ValueError(f'a band is two frequencies, the lower first, not '
                                 f'({low:g}, {high:g})')
            inside = (f >= low) & (f <= high)
            if not inside.any():
                raise ValueError(f'no line of the reference is from {low:g} to {high:g} Hz')
            outside &= ~inside
    threshold = (np.zeros_like(averages) if averages is not None and confidence is None
                 else np.zeros((f.size, n)) if averages is None
                 else coherence_threshold(averages, confidence))
    out, zeroed = c.copy(), []
    for i in range(n):
        for j in range(i + 1, n):
            # the pair is trusted no further than its worse channel
            least = np.maximum(threshold[:, i], threshold[:, j])
            held = c[:, i, j] != 0
            read = np.abs(measured[:, i, j]) ** 2
            # one average reads a coherence of one whatever the channels do,
            # and a repair gives no pair a coherence it was measured without
            low = held & ((read < least) | (least >= 1.0) | (read == 0)
                          | (np.abs(c[:, i, j]) ** 2 < floor))
            cut = low | (held & outside)
            out[cut, i, j] = out[cut, j, i] = 0.0
            if cut.any():
                zeroed.append(Zeroed((channels[i], channels[j]), int(low.sum()),
                                     int((held & outside & ~low).sum())))
    repairs: list[Repair] = []
    if zeroed:
        out, repairs = _repaired(f, out, channels, 'cross terms', 'reduced')
    return out, zeroed, repairs


@dataclass(frozen=True, eq=False)
class Combined:
    """The records on their shared lines, averaged: what both methods
    start from."""

    frequencies: np.ndarray
    channels: tuple[str, ...]
    units: tuple[str, ...]
    #: records x lines x n
    diagonals: np.ndarray
    average: np.ndarray
    #: the independent averages the average is worth, lines x n
    averages: np.ndarray
    checks: tuple[RecordCheck, ...]
    source: str | None
    notes: tuple[str, ...]


def combined_source(sources: Sequence[str | None]) -> str | None:
    """Simulated when any source is; hardware only when every one is."""
    if any(s == SIM for s in sources):
        return SIM
    return HARDWARE if sources and all(s == HARDWARE for s in sources) else None


def combine(records: Sequence[RecordMatrix], band: tuple[float, float] | None = None
            ) -> Combined:
    """Check the records and take their weighted average.

    `band` is the frequencies used; every line above 0 Hz when omitted.
    Refused, with the record named: records on other lines, channels or
    units than the first; a value that is not a number; a matrix that is
    not Hermitian; an autospectrum at or below zero.
    """
    records = list(records)
    if not records:
        raise ValueError('no records given; a reference is derived from at least one')
    first = records[0]
    f = first.frequencies
    keep = f > 0.0
    if band is not None:
        low, high = (float(v) for v in band)
        if not (np.isfinite(low) and np.isfinite(high) and 0.0 < low < high):
            raise ValueError('a band is two positive frequencies, the lower first')
        if low < f[0] * (1 - 1e-9) or high > f[-1] * (1 + 1e-9):
            raise ValueError(f'the band {low:g} to {high:g} Hz reaches past the records\' '
                             f'lines, {f[0]:g} to {f[-1]:g} Hz')
        keep &= (f >= low) & (f <= high)
    if keep.sum() < 2:
        raise ValueError('fewer than two lines above 0 Hz are in the band')
    f = f[keep]
    checks, matrices, notes = [], [], []
    for k, r in enumerate(records):
        name = r.label or f'record {k + 1}'
        if (r.frequencies.shape != first.frequencies.shape
                or not np.allclose(r.frequencies, first.frequencies, rtol=1e-9, atol=0)):
            raise ValueError(f'{name} is on other lines than the first record; estimate every '
                             'record at one line spacing, since a matrix is not interpolated')
        if r.channels != first.channels:
            raise ValueError(f'{name} has channels {", ".join(r.channels)}; the first record '
                             f'has {", ".join(first.channels)}, in that order')
        if r.unit != first.unit:
            raise ValueError(f'{name} is not in the first record\'s units')
        m = r.matrix[keep]
        bad = ~np.isfinite(m).all(axis=(1, 2))
        if bad.any():
            raise ValueError(f'{name} holds a value that is not a number at '
                             f'{f[bad][0]:g} Hz')
        d = _diagonal(m)
        if (d <= 0).any():
            line, i = np.argwhere(d <= 0)[0]
            raise ValueError(f'{name}: {r.channels[i]} has no level at {f[line]:g} Hz; a dead '
                             'channel is not a measurement')
        reading = judge_lines(f, m, r.channels)
        if (reading.asymmetry > reading.tolerance).any():
            at = f[np.argmax(reading.asymmetry)]
            raise ValueError(f'{name} is not Hermitian at {at:g} Hz: a cross term is not the '
                             'conjugate of its mirror')
        checks.append(RecordCheck(name, r.averages, r.weight, reading))
        if reading.failing.any():
            spans = ', '.join(f'{a:g} to {b:g} Hz' for a, b in reading.bands())
            notes.append(f'{name} is not realizable at {int(reading.failing.sum())} lines '
                         f'({spans}), which a measured matrix should be; check its data')
        if r.averages < len(r.channels):
            notes.append(f'{name} has {r.averages:g} averages for {len(r.channels)} channels, '
                         'so its matrix is singular')
        matrices.append(0.5 * (m + np.conj(np.swapaxes(m, 1, 2))))
    weights = np.array([r.weight for r in records])
    stack = np.asarray(matrices)
    average = np.tensordot(weights / weights.sum(), stack, axes=1)
    diagonals = np.asarray([_diagonal(m) for m in matrices])
    shares = weights[:, None, None] * diagonals
    counts = np.array([r.averages for r in records])[:, None, None]
    worth = shares.sum(axis=0) ** 2 / (shares ** 2 / counts).sum(axis=0)
    return Combined(f, first.channels, first.unit, diagonals, average, worth, tuple(checks),
                    combined_source([r.source for r in records]), tuple(notes))


#: a level rule: the combined records to (levels lines x n, one row of
#: words per channel, the settings to state, notes)
LevelRule = Callable[[Combined], tuple[np.ndarray, list[dict[str, Any]], dict[str, Any],
                                       list[str]]]


def _mean_square(f: np.ndarray, levels: np.ndarray) -> np.ndarray:
    """The area under densities at lines, lines last but one."""
    return np.tensordot(levels, np.gradient(f), axes=([-2], [0]))


def annex_levels(*, exponent: float | Sequence[float], service_seconds: float,
                 test_seconds: float, margin_db: float,
                 accept_above_cap: str = '') -> LevelRule:
    """The level rule of `derive_annex`."""
    for name, value in (('service time', service_seconds), ('test time', test_seconds)):
        if not (np.isfinite(value) and value > 0):
            raise ValueError(f'the {name} is a positive number of seconds, not {value:g}')
    if not (np.isfinite(margin_db) and margin_db >= 0):
        raise ValueError(f'the margin is zero or more decibels, not {margin_db:g}')
    reason = str(accept_above_cap).strip()

    def rule(c: Combined):
        n = len(c.channels)
        exponents = ([float(exponent)] * n if np.ndim(exponent) == 0
                     else [float(m) for m in exponent])       # type: ignore[union-attr]
        if len(exponents) != n:
            raise ValueError(f'{len(exponents)} exponents for {n} channels')
        base = _diagonal(c.average)
        highest = c.diagonals.max(axis=0)
        mean = _mean_square(c.frequencies, base)
        most = _mean_square(c.frequencies, c.diagonals).max(axis=0)
        cap = 10.0 ** (CAP_DB / 10.0)
        out, rows, notes = np.empty_like(base), [], []
        for i, m in enumerate(exponents):
            ratio = service_seconds / test_seconds
            compression = exaggeration(ratio, m)
            asked = compression * 10.0 ** (margin_db / 10.0)
            factor = asked if reason else min(asked, cap * most[i] / mean[i])
            level = factor * base[:, i]
            over = level > cap * highest[:, i] * (1 + 1e-12)
            if not reason:
                level = np.minimum(level, cap * highest[:, i])
            out[:, i] = level
            reached = float(_mean_square(c.frequencies, level[:, None])[0])
            rows.append({
                'channel': c.channels[i], 'exponent': checked_b(m),
                'average_rms': float(np.sqrt(mean[i])),
                'highest_record_rms': float(np.sqrt(most[i])),
                'seconds_at_highest_rms':
                    float(service_seconds * (mean[i] / most[i]) ** (m / 2.0)),
                'compression_db': float(10 * np.log10(compression)),
                'margin_db': float(margin_db),
                'overall_change_db': float(10 * np.log10(reached / mean[i])),
                'rms': float(np.sqrt(reached)),
                'held_by_overall_cap': bool(factor < asked * (1 - 1e-12)),
                'lines_held_by_cap': 0 if reason else int(over.sum())})
            if reason and (over.any() or factor * mean[i] > cap * most[i] * (1 + 1e-12)):
                notes.append(f'{c.channels[i]} stands more than {CAP_DB:g} dB above its '
                             f'highest measured level, accepted: {reason}')
            elif not reason and (over.any() or factor < asked * (1 - 1e-12)):
                notes.append(f'{c.channels[i]} was held to {CAP_DB:g} dB above its highest '
                             'measured level, so it carries less than the compression and '
                             'margin asked for')
        weights = np.array([r.weight for r in c.checks])
        total = float(weights.sum())
        # weights that add up to one, or are each one, are shares and not times
        if not (np.isclose(total, service_seconds, rtol=1e-6) or np.isclose(total, 1.0)
                or np.all(weights == 1.0)):
            notes.append(f'the records\' weights total {total:g} and the service time is '
                         f'{service_seconds:g} s; if the weights are times in service, the '
                         'two should agree')
        if test_seconds > service_seconds:
            notes.append('the test is longer than the service, so the compression lowers '
                         'the levels')
        if margin_db > CAP_DB:
            notes.append(f'the margin is above the annex\'s {CAP_DB:g} dB')
        return out, rows, {
            'exponent': exponents[0] if len(set(exponents)) == 1 else tuple(exponents),
            'service_seconds': float(service_seconds), 'test_seconds': float(test_seconds),
            'margin_db': float(margin_db), 'accept_above_cap': reason or None}, notes

    return rule


def limit_levels(**settings: Any) -> LevelRule:
    """The level rule of `derive_limit_rebuild`: `settings` are
    `field_limit.field_limit`'s."""
    def rule(c: Combined):
        from .data import Psd
        from .field_limit import field_limit, gather

        out, rows, notes = np.empty(c.average.shape[:2]), [], []
        highest = c.diagonals.max(axis=0)
        for i, name in enumerate(c.channels):
            spectra = Psd(c.frequencies, c.diagonals[:, :, i],
                          response_dof=[name] * len(c.diagonals))
            limit = field_limit(gather(spectra), **settings)
            out[:, i] = limit.levels
            over = 10 * np.log10(limit.levels / highest[:, i])
            rows.append({'channel': name, 'limit': limit.describe(),
                         'rests_on': limit.rests_on, 'factor': limit.factor,
                         'most_above_highest_db': float(over.max()),
                         'rms': float(np.sqrt(_mean_square(c.frequencies,
                                                           out[:, i:i + 1])[0]))})
        notes.append('no limit on the spread of coherence and phase between records is '
                     'claimed: the cross terms are the average')
        return out, rows, {'limit': rows[0]['limit'], 'rests_on': rows[0]['rests_on']}, notes

    return rule


def rebuild(c: Combined, method: str, rule: LevelRule, *,
            coherence_confidence: float | None = COHERENCE_CONFIDENCE,
            coherence_floor: float = 0.0,
            cross_bands: Sequence[tuple[float, float]] | None = None,
            repair: str = REPAIRS[0]) -> ReferenceMatrix:
    """D C D: the levels a rule gives, and the averaged coherency after the
    cross-term rules and their repairs."""
    if repair not in REPAIRS:
        raise ValueError(f'the repair is {" or ".join(map(repr, REPAIRS))}, not {repair!r}')
    measured = coherency(c.average)
    c0, first = _repaired(c.frequencies, measured, c.channels, 'average', repair)
    kept, zeroed, second = _with_cross_rules(
        c.frequencies, c0, measured, c.channels, c.averages, coherence_confidence,
        coherence_floor, cross_bands)
    levels, rows, settings, notes = rule(c)
    if repair == 'nearest':
        singular = np.linalg.eigvalsh(kept)[:, 0] < 0.5 * REDUCED_MARGIN
        if first or singular.any():
            notes.append('the nearest-matrix repair was asked for, which is not the annex\'s '
                         f'step: {int(singular.sum())} lines of the reference are not positive '
                         'definite')
    matrix = _congruence(kept, np.sqrt(levels))
    at = np.arange(len(c.channels))
    matrix[:, at, at] = levels
    bands = (None if cross_bands is None
             else tuple((float(a), float(b)) for a, b in cross_bands))
    said = CROSS_AVERAGE
    if bands is not None:
        said += ' from ' + ', '.join(f'{a:g} to {b:g} Hz' for a, b in bands) + ', none outside'
    return ReferenceMatrix(
        c.frequencies, matrix, c.channels, c.units, method, said,
        {**settings, 'coherence_confidence': coherence_confidence,
         'coherence_floor': float(coherence_floor) or None, 'cross_bands': bands,
         'repair': repair},
        tuple(rows), c.source, c.checks, c.average, c.diagonals.max(axis=0),
        tuple(first + second), tuple(zeroed), (*c.notes, *notes))


# ---- the derivations -------------------------------------------------------

def derive_annex(records: Sequence[RecordMatrix], *, exponent: float | Sequence[float],
                 service_seconds: float, test_seconds: float, margin_db: float,
                 accept_above_cap: str = '', band: tuple[float, float] | None = None,
                 coherence_confidence: float | None = COHERENCE_CONFIDENCE,
                 coherence_floor: float = 0.0,
                 cross_bands: Sequence[tuple[float, float]] | None = None,
                 repair: str = REPAIRS[0]) -> ReferenceMatrix:
    """A reference by the standard's outline (see the module's text).

    Parameters
    ----------
    records : sequence of RecordMatrix
        The records, on one set of lines.
    exponent : float or sequence
        The fatigue exponent on the rms, one or one per channel. It has no
        default; the annex's is `ANNEX_EXPONENT`.
    service_seconds, test_seconds : float
        The service time the average stands for, and the test's.
    margin_db : float
        The margin for variation between units, in decibels.
    accept_above_cap : str, default ''
        A reason for letting a level stand more than `CAP_DB` above the
        highest measured one. Without one the levels are held there.
    band : (float, float), optional
        The frequencies of the reference.
    coherence_confidence : float or None, default `COHERENCE_CONFIDENCE`
        Zero a pair where its coherence is under `coherence_threshold` at
        this confidence; None leaves every pair as averaged.
    coherence_floor : float, default 0
        Zero a pair where its coherence is under this, too.
    cross_bands : sequence of (float, float), optional
        Keep cross terms in these bands alone.
    repair : str, default 'reduced'
        One of `REPAIRS`, for an average that is not positive definite. The
        default is the annex's.
    """
    rule = annex_levels(exponent=exponent, service_seconds=service_seconds,
                        test_seconds=test_seconds, margin_db=margin_db,
                        accept_above_cap=accept_above_cap)
    return rebuild(combine(records, band), 'annex', rule,
                   coherence_confidence=coherence_confidence,
                   coherence_floor=coherence_floor, cross_bands=cross_bands, repair=repair)


def derive_limit_rebuild(records: Sequence[RecordMatrix], *, statistic: str = 'tolerance',
                         band: tuple[float, float] | None = None,
                         coherence_confidence: float | None = COHERENCE_CONFIDENCE,
                         coherence_floor: float = 0.0,
                         cross_bands: Sequence[tuple[float, float]] | None = None,
                         repair: str = REPAIRS[0], **limit: Any) -> ReferenceMatrix:
    """A reference with a statistical limit for its levels and the records'
    averaged coherence and phase: this project's own proposal, not standard
    practice, and the result says so (`proposed`, `standing`).

    `statistic` and `limit` (`coverage`, `confidence`, `k`, `sigma_db`) are
    `field_limit.field_limit`'s, with its defaults; the rest are
    `derive_annex`'s. The rebuild G = D C D is realizable whenever the
    average is, by the argument in the module's text. The records count
    alike in the limit, whatever their weights.
    """
    return rebuild(combine(records, band), 'limit_rebuild',
                   limit_levels(statistic=statistic, **limit),
                   coherence_confidence=coherence_confidence,
                   coherence_floor=coherence_floor, cross_bands=cross_bands, repair=repair)


def derive(records: Sequence[RecordMatrix], method: str = 'annex',
           **settings: Any) -> ReferenceMatrix:
    """A reference by one of `METHODS`, with that method's settings."""
    if method not in METHODS:
        raise ValueError(f'unknown method {method!r}; one of ' + ', '.join(METHODS))
    return (derive_annex if method == 'annex' else derive_limit_rebuild)(records, **settings)


# ---- levels alone ----------------------------------------------------------

def independent_drive_coherency(levels: np.ndarray, frf: np.ndarray
                                ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The coherency of the response to uncorrelated drives that give the
    levels, lines x n x n (conj(X_a)·X_b), with the drives' densities,
    lines x drives, and how far the response to them is from each level, in
    decibels, lines x n: minus infinity on a channel they leave still, which
    has no cross terms.

    At each line, with H the response over the drives (`frf`, lines x n x
    drives, response over drive with its usual phase) and y the levels, the
    response to uncorrelated drives of densities x has the autospectra
    |H|^2 x, squared entry by entry. The drives are

        minimize sum(x)  subject to  |H|^2 x = y,  x >= 0

    and, where no such x exists, the x >= 0 with the least
    ||(|H|^2 x - y) / y||. The least is over uncorrelated drives only, in
    the drives' own units: correlated drives may need less. The response,
    H diag(x) H^H, is realizable by construction. Where the levels are not
    met, a matrix with this coherency and the levels asked for is not the
    response to these drives, nor to any independent ones.
    """
    from scipy.optimize import linprog, nnls

    y = np.asarray(levels, dtype=float)
    h = np.asarray(frf, dtype=np.complex128)
    if h.ndim != 3 or h.shape[:2] != y.shape or not h.shape[2]:
        raise ValueError(f'the frequency response is {h.shape}; it must be lines x channels x '
                         f'drives, {y.shape} first')
    if not np.isfinite(h).all():
        raise ValueError('the frequency response holds a value that is not a number')
    power = np.abs(h) ** 2
    if (power.sum(axis=2) <= 0).any():
        line, i = np.argwhere(power.sum(axis=2) <= 0)[0]
        raise ValueError(f'no drive moves channel {i + 1} at line {line + 1}, so no drive '
                         'gives it a level')
    drives = np.empty((y.shape[0], h.shape[2]))
    for k in range(len(y)):
        # rows over their levels, so each channel's miss counts as a share,
        # and columns to one size, so the solver sees numbers near one
        a = power[k] / y[k][:, None]
        size = np.maximum(a.max(axis=0), np.finfo(float).tiny)
        x, miss = nnls(a / size, np.ones(y.shape[1]))
        # one solution when the columns are independent; else the least sum
        if miss < 1e-9 and np.linalg.matrix_rank(a / size) < h.shape[2]:
            cost = 1.0 / size
            least = linprog(cost / cost.max(), A_eq=a / size, b_eq=np.ones(y.shape[1]),
                            bounds=(0, None), method='highs')
            if least.success:
                x = least.x
        drives[k] = x / size
    reached = np.einsum('kij,kj->ki', power, drives)
    response = np.einsum('kia,ka,kja->kij', np.conj(h), drives, h)
    at = np.arange(y.shape[1])
    # a channel left still has no cross terms; one on its diagonal lets the
    # rest be scaled
    response[:, at, at] = np.where(reached > 0, reached, 1.0)
    with np.errstate(divide='ignore'):
        return coherency(response), drives, 10 * np.log10(reached / y)


def _out_of_reach(f: np.ndarray, error: np.ndarray, channels: Sequence[str], unmet: str
                  ) -> dict[str, Any]:
    """The finding for the lines whose levels independent drives do not
    give; `error` is lines x n, decibels."""
    missed = np.abs(error).max(axis=1) > LEVELS_MET_DB
    line, i = np.unravel_index(int(np.argmax(np.abs(error))), error.shape)
    worst = float(error[line, i])
    far = (f'{channels[i]} at {f[line]:g} Hz is left still' if np.isinf(worst) else
           f'{channels[i]} at {f[line]:g} Hz is off by {worst:+.1f} dB')
    done = ('the cross terms are none there' if unmet == 'none' else
            'the cross terms there are those of the nearest such drives and are approximate')
    return {
        'kind': 'levels_out_of_reach',
        'where': {'channel': channels[i], 'frequency': float(f[line]),
                  'bands': flagged_runs(f, missed), 'count': int(missed.sum()),
                  'of': int(f.size)},
        'size': {'worst_db': None if np.isinf(worst) else worst, 'allowed_db': LEVELS_MET_DB},
        'effect': f'independent drives of this setup cannot give the levels at '
                  f'{int(missed.sum())} of {f.size} lines; at worst {far}. The levels stand as '
                  f'given and {done}',
        'default_action': 'none_there',
        'actions': ['none_there', 'accept_approximate', 'change_levels', 'change_setup'],
        'person_only': True}


def from_levels(frequencies: Any, levels: Any, channels: Sequence[str], *,
                cross: str, frf: Any = None, unmet: str | None = None,
                unit: str | Sequence[str] = '',
                sources: Sequence[str | None] = ()) -> ReferenceMatrix:
    """A reference from autospectra alone.

    Parameters
    ----------
    frequencies, levels : array-like
        The lines above 0 Hz, and the densities, lines x channels.
    channels : sequence of str
        A name per channel.
    cross : str
        'none', every cross term zero, or 'independent_drives', those of
        `independent_drive_coherency`. It has no default: it is a choice.
    frf : array-like, optional
        For 'independent_drives', and refused otherwise: response over
        drive, lines x channels x drives, on the same lines.
    unmet : str, optional
        For 'independent_drives', and refused otherwise: one of `UNMET`, the
        cross terms at the lines where independent drives do not give the
        levels. The first, 'none', when omitted.
    unit : str or sequence of str
        The channels' unit.
    sources : sequence, optional
        Where the levels and the frequency response came from; the result
        is simulated when any is.
    """
    f = np.asarray(frequencies, dtype=float)
    y = np.asarray(levels, dtype=float)
    n = len(channels)
    if y.shape != (f.size, n):
        raise ValueError(f'the levels are {y.shape}; they must be lines x channels, '
                         f'{(f.size, n)}')
    if not (np.isfinite(y).all() and (y > 0).all()):
        raise ValueError('every channel needs a level above zero at every line')
    if (f <= 0).any():
        raise ValueError('a reference has no level at 0 Hz')
    findings: list[dict[str, Any]] = []
    if unmet is not None and unmet not in UNMET:
        raise ValueError(f'unmet is {" or ".join(map(repr, UNMET))}, not {unmet!r}')
    if cross == 'none':
        for what, given in (('a frequency response', frf), ('unmet', unmet)):
            if given is not None:
                raise ValueError(f'{what} sets nothing when the cross terms are none')
        c = np.broadcast_to(np.eye(n, dtype=np.complex128), (f.size, n, n)).copy()
        said = CROSS_NONE
    elif cross == 'independent_drives':
        if frf is None:
            raise ValueError('independent drives need the frequency response from the drives '
                             'to the channels')
        unmet = unmet or UNMET[0]
        c, _drives, error = independent_drive_coherency(y, frf)
        said = CROSS_INDEPENDENT
        missed = np.abs(error).max(axis=1) > LEVELS_MET_DB
        if missed.any():
            findings.append(_out_of_reach(f, error, channels, unmet))
            if unmet == 'none':
                c[missed] = np.eye(n)
            spans = ', '.join(f'{a:g} to {b:g} Hz' for a, b in flagged_runs(f, missed))
            said = (CROSS_NONE if unmet == 'none' and missed.all() else
                    f'{said}, {unmet} at {int(missed.sum())} of {f.size} lines ({spans}) where '
                    'they cannot give the levels')
    else:
        raise ValueError(f"cross is 'none' or 'independent_drives', not {cross!r}")
    # the record's own checks on lines, names and units
    held = RecordMatrix(f, _congruence(c, np.sqrt(y)), tuple(channels), 1.0, 1.0,
                        unit if isinstance(unit, str) else tuple(unit))
    at = np.arange(n)
    held.matrix[:, at, at] = y
    return ReferenceMatrix(f, held.matrix, held.channels, held.unit, 'levels', said, {},
                           source=combined_source(list(sources)), findings=tuple(findings))
