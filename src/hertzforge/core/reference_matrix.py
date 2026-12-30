"""A reference for a multi-shaker random test, derived from records.

A multi-input random test is controlled to a cross-spectral density
matrix at every frequency line: the control channels' autospectra on the
diagonal, and off it how each pair moves together. This module makes that
matrix from the matrices of several records of the environment. The
records are combined, their cross terms are kept or dropped by a stated
rule, and the levels are set by one of three methods.

**The matrices.** A cross term here is conj(X_a)·X_b, as everywhere in
the core. Every record is on the same lines, in the same channels and
units; a matrix is never interpolated, since a cross term read between
lines has a phase nothing measured. A record's `averages` is the number of
independent averages its estimate is worth, half its statistical degrees
of freedom (`Psd.statistical_dof`), and its `weight` its share of the
service, usually its time. Each record is checked for realizability
(`matrix_checks.judge_lines`), on the coherence matrix, and its smallest
eigenvalue at every line is kept on the result.

One motion of every channel, x, has the matrix conj(x) x^T, so the leading
eigenvector of a matrix held this way is the conjugate of the motion, with
every lead a lag. `channel_pattern` takes the conjugate; read a pattern
through it.

**The average.** The records' matrices are averaged with their weights,
the complex cross terms included. An average of positive semi-definite
matrices with positive weights is positive semi-definite. The largest of
each entry is not, in general, and is not offered. Where the records'
phases differ, the averaged matrix shows less coherence than a typical
record, and a reference rebuilt on it inherits that. How far the phases of
each pair agree is on the result (`ReferenceMatrix.phase_agreement`).

**The method 'annex'** (`derive_annex`) follows the outline for the
spectral density domain in Annex E of the multi-exciter method of
MIL-STD-810H: the weighted average, a repair where it is not positive
definite, the levels scaled channel by channel, the time compressed channel by
channel, and a margin for variation between units. The scaling is

    S_new = D S D,   D diagonal and real,

which changes every autospectrum by D_ii^2 and leaves every coherence and
phase as it was. Every level change is applied to the whole matrix this
way. That is the form the outline's Step 10 writes, and what the annex
remarks of its own example, whose phase and coherence are those of the
average; the scaling that keeps both is also as described in Cap, Tipton
and Smallwood (2009). The outline's Step 8 read word for word would leave
the cross-spectral terms alone while the autospectra are raised, which for
3 dB asked delivers 1.46 dB at the median stress point on one simulated
model and 2.76 dB on another (simulated, linear, a regularized drive
estimate, more controls than drives).

For a channel whose average has rms s, service time T and
fatigue exponent m, the rms at a test time t that does the same damage is
s (T / t)^(1/m) (`fatigue.exaggeration`). The outline goes through an
intermediate step, each channel raised to the highest rms of the records
with a time of its own, T (s / s_highest)^m, before all channels are
brought to one time; the two steps multiply out to the one factor above,
and the intermediate time is reported. The exponent has no default. The
annex's own is `ANNEX_EXPONENT`.

**What the average does to damage.** The outline averages the records'
power by time and then applies the time ratio. With shares w_e of the time
and levels s_e that uses the root-mean-square of the levels, where Miner's
rule summed record by record asks for their m-th power mean,

    (sum w_e s_e^m)^(1/m)  against  (sum w_e s_e^2)^(1/2).

The two are equal only when the records have the same level. For m above 2
the first is larger otherwise, and the reference reads low in damage: by
1.24 dB for two records of equal time 6 dB apart, and by 6.1 dB for one
record with 1 % of the time at four times the level of the rest, both at an
exponent of 7.5. The shortfall is on every channel's row of `levels`, over
the band and at the worst line, and is a finding from `SHORTFALL_LOOK_DB`.
Nothing is added for it. It is taken over the records,
whether or not they name one event (`RecordMatrix.event`).

The result is held to no more than `CAP_DB` above the highest measured
level in each channel, in both readings of that rule: the channel's rms
over the band against the highest rms of the records, and its density at
each line against the highest of the records at that line. Going past it
takes a stated reason.

**The method 'damage_weighted'** (`derive_damage_weighted`) is the
Damage-Weighted Sum of the Records. It is not the annex's procedure. The
records of each event are first averaged by weight, as the annex's method
averages records: they are samples of one condition, and their scatter
belongs to a statistical limit and not to damage, so the answer does not
depend on how many were taken. Their independent averages do add up, so
more of them show a fainter coherence. Where that average is under the Miner
sum of the event's own records, by the size above, a finding names the event. With S_e an event's average, T_e its
exposure, T the test time and b the fatigue exponent on the rms, as in
`mission`,

    S = sum (T_e / T)^(2/b) S_e.

The factor follows from Miner's rule. A point of a linear structure driven
by S_e alone has a mean square q_e = h^H S_e h summed over the lines, and a
narrowband Gaussian response of rms q^(1/2) does damage in proportion to
its time and to q^(b/2). So T (a q_e)^(b/2) = T_e q_e^(b/2) gives
a = (T_e / T)^(2/b) on a density, the square of (T_e / T)^(1/b) on the rms.
It holds for every h, so one factor on an event's whole matrix keeps that
event's damage at every point, with its coherence and phase as they were.
That time factor on a whole matrix is as described in Aimé et al. (2024).

Where it is not held, no coherence rule has changed it and the fatigue
exponent is 2 or more, it never gives less narrowband damage at any one linear
response than running each event with its own matrix in the same setup. It does not make up
for a mounting that differs from the field's. This holds when the exponent
used is the material's own. In a test shorter than service, a larger exponent
than the material's gives less damage than the events it replaces: one event
is off by 20 (1/b' - 1/b) log10(T_e / T) dB where b' is used and b is the
material's. Each event is taken by its average. With
x_e = (T_e / T)^(2/b) q_e, Miner's rule over the events asks for
(sum x_e^(b/2))^(2/b), and the sum gives sum x_e, which is no smaller for b
of 2 or more, the least exponent taken. Its excess grows with the number of
events of similar level. For N events alike, each x_e = x, the sum is N x
and Miner's rule asks for (N x^(b/2))^(2/b) = N^(2/b) x, so the excess is
N^(1 - 2/b) in density, the most N events can give. For each factor above
zero the scaled matrix is positive semi-definite, and x^H (sum a_e S_e) x
is a sum of terms that are not negative, so the sum is positive
semi-definite too.

**The damage-equivalent level.** For one control taken alone, with G_e its
density in event e, the level that does the events' damage is exactly

    G = (sum (T_e / T) G_e^(b/2))^(2/b).

Both this method and the annex's put on every channel's row of `levels` how
far each of the two is over it as delivered, its margin included and below
zero where the annex's cap, or a hold on the sum, leaves it under. For a combination
h of controls the same rule asks for (sum (T_e / T) (h^H S_e h)^(b/2))^(2/b),
which is not h^H S h for any one matrix S unless b is 2 or the events'
matrices are proportional. So no single matrix gives equality for every
combination, and the sum is a bound. An excess of the sum over
`EXCESS_LOOK_DB` over the band, less the margin delivered, is a finding.

A published alternative is not implemented here: as described in Proner
and Mucchi (2026), for one base input in several axes, the events'
multi-input damage spectra are summed, phase and coherence are the events'
averages weighted by damage potential, and the autospectra are adjusted
until the test matches the total. That method aims at equal damage on
resonators, where the sum here is simpler and errs high.

The annex's 3 dB cap is a rule of its own procedure and does not hold this
sum, which can pass every record: too high a test is the safer error, since
one too low can end in a failure in the field. How far each channel stands
above its highest measured level is on its row of `levels` and in a note. A
caller may hold it with `hold_db`, a number of decibels above the highest
measured level, over the band and at each line as the annex's cap is; there
is no default, and a hold takes away what the sum is chosen for. The
coherence rules of the annex method act here too: a coherence too low to
trust is zeroed, with the repair after it, because the sum's coherence is an
estimate as the average's is, its averages counted with the factors in place
of the weights. An event's own factor is held to the time-compression cap
besides, 4 on the density (`fatigue.CAP`), and is refused past it, with no
reason accepted. Where a hold, a zeroed pair or a repair acts, what is said
above of damage does not hold. The notes then say that the result can be
under the damage-equivalent level, and for each control held what was asked
for, what is delivered and how far that is from it.

Both this method and the annex's put on every channel's row of `levels`
how far the damage-weighted sum is over the annex method's level with the
same settings, over the band and at the worst line: the annex's held to its
cap, and the sum as it is made, held only where a hold was given.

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

**When only levels exist** (`from_levels`), the cross terms are none,
those of the response to independent drives
(`independent_drive_coherency`), or those of the response to the least
total drive power that gives the levels (`minimum_drive_coherency`), and
the result says which. Independent drives are the standard's method.
Correlated drives may need less. The standard says that minimum-drive
techniques have not been formally established, and the form here is this
project's own. More often than not no independent drives
give a set of levels exactly. At such lines the cross terms are left at
none, or taken from the nearest such drives and labeled
approximate, as the caller says (`UNMET`), and a finding on the result
names the lines and how far the levels were from being met. The fourth
fill, the buzz test (`buzz_test_coherency`), takes coherence and phase
from the laboratory's own low-level run and puts the levels on them, so
the levels are always met.

References
----------
The outline the annex method follows is the first; the threshold on a
coherence is from the distribution in the second.

1. MIL-STD-810H with Change 1 (2022), *Environmental Engineering
   Considerations and Laboratory Tests*, Method 527.2, Annex E:
   VSD Method I (the outline), and paragraphs 4.5.3 (time compression),
   4.5.5.1 (independent drives), 4.7 (low coherence) and 5.2 (tolerances).
2. Carter (1972). "Estimation of the Magnitude-Squared Coherence Function
   (Spectrum)." NUSC TR 4343. And Nuttall (1980). "Approximations to the
   Cumulative Distribution Function of the Magnitude-Squared Coherence
   Estimate." NUSC TR 6327. The distribution of a coherence estimate.
3. Cap, J. S., Tipton, D. G., & Smallwood, D. O. (2009). "The Derivation of
   Random Vibration Specifications from Field Test Data for Use With a Six
   Degree-of-Freedom Shaker Test." *80th Shock and Vibration Symposium*. A
   change of levels that keeps coherence and phase.
4. Smallwood, D. O. (2007). "Multiple-Input Multiple-Output (MIMO) linear
   systems extreme inputs/outputs." *Shock and Vibration*, 14(2), 107-131.
   https://doi.org/10.1155/2007/701837.
   The phases that give the least drive power for stated levels.
5. Musella et al. (2018). *Mechanical Systems and Signal Processing*,
   107. Phases chosen pair by pair can leave no valid matrix.
6. Coletti, K., Davis, R. B., & Schultz, R. (2026). "Pareto-optimal
   target definition for multi-axis random vibration testing." *Mechanical
   Systems and Signal Processing*, 249, 114075. Drives from the levels
   alone, by their misfit and a penalty on the total drive.
7. Aimé et al. (2024). "Multiaxial test-tailored vibration specifications:
   process overview." *ISMA 2024*, 747-758. A whole matrix scaled by the
   time ratio to the power 2/b for a shorter test.
8. Proner & Mucchi (2026). "On the fatigue damage spectrum method:
   Effectiveness of mission synthesis methods for multi axis random
   vibration." *Next Research*, 9, 101773.
   https://doi.org/10.1016/j.nexres.2026.101773.
   Several events combined by matching their multi-input damage spectra.
9. Schultz, R., & Nelson, G. (2022). "Techniques for Modifying MIMO Random
   Vibration Specifications." *IMAC XL*, SAND2021-12857C.
   https://doi.org/10.1007/978-3-031-05415-0_7. Cross terms from the
   coherence and phase of the system identification or buzz test.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from ..units import dimension_of, si_factor
from .data import HARDWARE, SIM
from .decibels import db_ratio
from .fatigue import CAP, checked_b, exaggeration
from .linear_program import linprog
from .matrix_checks import (
    REALIZABLE_TOLERANCE,
    Realizability,
    check_spectral_matrix,
    flagged_runs,
    judge_lines,
)
from .progress import Ticker
from .ranges import hertz, lasting
from .wording import agreeing, count_of

if TYPE_CHECKING:                                    # pragma: no cover
    from ..io.reference_convert import NativeReference
    from .data import Specification

#: the annex's own fatigue exponent, on the rms; offered by name and
#: never taken unless a caller passes it
ANNEX_EXPONENT = 7.0

#: how far above the highest measured level a compressed and margined
#: level may stand, in decibels: the annex's guidance, for its own procedure.
#: The damage-weighted sum is held at no figure but one its caller gives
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

#: what `from_levels` does with the cross terms at a line whose levels the
#: drives of the fill cannot give: leave them at none, the minimum drive's
#: default, or take those of the nearest drives and say they are approximate,
#: the independent drives' default
UNMET = ('none', 'approximate')

#: how `from_levels` fills the cross terms
CROSS_FILLS = ('none', 'independent_drives', 'minimum_drive', 'buzz_test', 'measured', 'constant')

#: the share of lines a low-level run may say nothing of a control at before
#: the buzz test needs a look: this project's own
LOW_LEVEL_SHARE = 0.05

#: the weights the misfit to the levels is relaxed by on the way to the
#: least drive, in units of the power the hardest channel needs by itself.
#: The last leaves a level that drives can give within LEVELS_MET_DB unless
#: 1 % more of that level moves the drive power by some 2,000 such units.
#: This project's own
MISFIT_WEIGHTS = tuple(10.0 ** -k for k in range(9))

#: how near, in decibels, the drives of a fill have to come to every level of
#: a line for its cross terms to be called theirs: the solver's rounding and
#: no more. The project's own choice
LEVELS_MET_DB = 0.01

#: from how far, in decibels at the worst line, the nearest independent drives
#: may miss a level before a person has to accept their cross terms. Past it
#: `independent drives` no longer describes cross terms those drives could give.
#: This project's own size, chosen equal to the usual tolerance of random control
NEAREST_DRIVES_DB = 3.0

#: from how many decibels the annex average's shortfall in damage needs a
#: look. This project's own: 0.5 dB is one standard error of a level from
#: about 75 independent samples, 10 log10(1 + 1 / sqrt(75)), and a band's rms
#: rests on more than that, so a larger shortfall is the records and not
#: the scatter of their estimates. At an exponent of 7.5 it is half as much
#: damage again
SHORTFALL_LOOK_DB = 0.5

#: how many standard errors of a single line's level its shortfall has to
#: pass as well, since the worst of many lines is read. Records of one true
#: level, simulated at exponents of 4 to 12 over 400 lines, stayed under it
#: save in 6 % of the cases at 12 with five averages. This project's own
SHORTFALL_LINE_ERRORS = 3.0

#: over the band, how far the damage-weighted sum may stand over the
#: damage-equivalent level at a control before it is a finding, in decibels.
#: This project's own size: it equals the annex's own cap on raising a level,
#: and does not follow a hold given for the sum
EXCESS_LOOK_DB = CAP_DB

#: how far apart the coherences of one event's records may stand at a line,
#: the largest less the smallest, before they are said to disagree. This
#: project's own, and a size to look at and no more: records of few averages
#: are apart by scatter alone
COHERENCE_SPREAD = 0.3

#: the methods `derive` takes, the default first
METHODS = ('annex', 'limit_rebuild', 'damage_weighted')

STANDING = {
    'annex': 'follows the outline in MIL-STD-810H Method 527.2 Annex E',
    'limit_rebuild': 'a method proposed by this project, not standard practice',
    'damage_weighted': 'the damage-weighted sum of the records, not the procedure of '
                       'MIL-STD-810H Method 527.2 Annex E',
    'levels': 'levels entered by the caller',
}

#: what the damage-weighted sum does and does not do, and the published
#: method beside it, said wherever the sum is used
_NOT_THE_ANNEX = ('The damage-weighted sum is not the procedure of MIL-STD-810H Method 527.2 '
                  'Annex E. ')
#: the over-test the sum was found to give, by the number of events
OVER_TEST = ('grows with the number of events of similar level: in simulation about 1 to 1.5 dB '
             'in stress at two events of equal level, 2 to 3 at four, 4 to 5.5 at ten and 5 to 7.5 at '
             'twenty')
_EXCESS = (f'Its excess {OVER_TEST}. The result states the excess at each control for the records at '
           'hand, which is a '
           'difference in level at the controls and not the excess in stress in the structure')
#: where the simulated figures said of the ways to combine records are from
STUDY = ('this project\'s simulated study (two families of 24 simulated structures, missions of 2 to 20 '
         'events, simulated only, not yet published)')
#: what the study found of the sum, and of the sum held at 3 dB, the one figure it was held at there
_IN_SIMULATION = (f'In {STUDY} it did not under-test where the base motion was met. A laboratory\'s drive '
                  'estimate can still leave parts of the structure short under any rule. ')
_CAP_TAKES = ('A hold takes away what the sum is chosen for and can leave places short: in simulation, held '
              'at 3 dB, 5 to 17 percent of missions had a part of the structure over 1 dB short, and a '
              'mean error near zero can hide it. ')
#: from how many events the study found the average low, whether they differ in level or not
AVERAGE_EVENTS = 4
#: what it found of the time average where the events differ in level, and where they do not
AVERAGE_DIFFERENT = (f'In {STUDY} the average read 2.7 to 4.9 dB low in stress where four or more events '
                     'differed in level by 3 or 6 dB, because the average also lowers coherence')
AVERAGE_ALIKE = (f'In {STUDY} the average still read 1 to 4 dB low in stress for 4 to 20 events of equal '
                 'level, because the average also lowers coherence')
#: what the excess at the controls was found to tell of the stress
EXCESS_IS = ('a difference in level at the controls and not the excess in stress in the structure, and in '
             'simulation it tended to read higher than that excess (over 1 dB high in 16 to 42 percent of '
             'missions)')
#: what the sum is proven to do, and against what: one linear response, the same structure,
#: mounting and drives for every event and for the test
_NEVER_LESS = ('Where it is not held, no coherence rule has changed it and the fatigue exponent is 2 or '
               'more, it never gives less narrowband damage at any one linear response than running each '
               'event with its own matrix in the same setup. It does not make up for a mounting that '
               "differs from the field's. This holds when the exponent used is the material's own. In a "
               "test shorter than service, a larger exponent than the material's gives less damage "
               'than the events it replaces. ')
DAMAGE_WEIGHTED = (
    _NOT_THE_ANNEX + _NEVER_LESS + 'Each event is taken by its average. ' + _IN_SIMULATION
    + 'It is not held above the highest measured level unless a hold is entered, and held it can be '
      'under the damage-equivalent level. ' + _CAP_TAKES + _EXCESS)


def checked_hold(hold_db: float | None) -> float | None:
    """The hold of a damage-weighted sum, None for none: a finite number of
    decibels, zero for the highest measured level itself."""
    if hold_db is None:
        return None
    held = float(hold_db)
    if not (np.isfinite(held) and held >= 0.0):
        raise ValueError('the hold is zero or more decibels above the highest measured level, or not '
                         f'given for a sum that is not held; it is not {held:g}')
    return held


def hold_of(settings: Mapping[str, Any]) -> float | None:
    """What a damage-weighted sum was held at, in decibels above the highest
    measured level, by its `ReferenceMatrix.settings` or by the parameters of
    the step that made it; None where it was not held.

    Settings with no `hold_db` are of a sum made when every one was held at
    `CAP_DB` unless a person had accepted going past it."""
    if 'hold_db' in settings:
        return checked_hold(settings['hold_db'])
    return None if settings.get('accept_above_cap') or settings.get('lift_cap') else CAP_DB


def hold_recorded(params: Mapping[str, Any]) -> dict[str, Any]:
    """What a step of a damage-weighted sum recorded before the hold was a
    figure did, in the parameters there are now: held at `CAP_DB`, or not
    held where it was let past that. Empty for any other step."""
    if (params.get('combine_by') != 'damage_weighted' or params.get('method', 'annex') != 'annex'
            or 'hold_db' in params):
        return {}
    return {'hold_db': hold_of(params), 'lift_cap': False}


def hold_takes(hold_db: float) -> str:
    """What a hold at this figure can cost, and that 3 dB is the one figure
    it was simulated at."""
    return _CAP_TAKES + ('' if hold_db == CAP_DB else
                         f'That was simulated at {CAP_DB:g} dB only, and not at {hold_db:g} dB. ')


def _summed_said(hold_db: float | None, changed: bool) -> str:
    """What is said of a damage-weighted sum made: held at a figure that
    lowered it, or not, and with cross terms zeroed or repaired or not."""
    if hold_db is None and not changed:
        return (_NOT_THE_ANNEX + _NEVER_LESS + 'Each event is taken by its average. ' + _IN_SIMULATION
                + _EXCESS)
    said = _NOT_THE_ANNEX
    if hold_db is not None:
        said += (f'This one is held at {hold_db:g} dB above the highest measured level, and can be under '
                 'the damage-equivalent level: each control held says what was asked for and what is '
                 'delivered. ' + hold_takes(hold_db))
    if changed:
        said += ('Cross terms of this one were set to zero or repaired, and where several controls '
                 'act together it can be under the damage-equivalent level. ')
    return said + _EXCESS


PUBLISHED_ALTERNATIVE = (
    'A published alternative, not implemented here, sums the events\' multi-input damage spectra '
    'and adjusts the autospectra until the test matches, with phase and coherence averaged by '
    'damage potential, as described in Proner and Mucchi (2026). It aims at equal damage, where '
    'the sum used here is simpler and errs high')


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
        event: The event it is a record of; '' for an event of its own.
        event_weight: The event's share of the service time, usually its
            time, the same on each of its records; None when not given.
            Where every record gives one, these are the weights, and
            `weight` divides an event's among its records.
        known_event: The event it was made from where `event` is left ''. It
            says which records are of one event when they are compared, and
            changes no average.
    """

    frequencies: np.ndarray
    matrix: np.ndarray
    channels: tuple[str, ...]
    averages: float
    weight: float
    unit: str | tuple[str, ...] = ''
    label: str = ''
    source: str | None = None
    event: str = ''
    event_weight: float | None = None
    known_event: str = ''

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
        for what, value in (('averages', self.averages), ('weight', self.weight),
                            ('the event\'s weight', self.event_weight)):
            if value is not None and not (np.isfinite(value) and value > 0):
                raise ValueError(f'{name}: {what} is a positive number, not {value:g}')
        units = ((self.unit,) * n if isinstance(self.unit, str)
                 else tuple(str(u) for u in self.unit))
        if len(units) != n:
            raise ValueError(f'{name}: {count_of(len(units), "unit")} for {count_of(n, "channel")}')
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
    event: str = ''
    event_weight: float | None = None
    known_event: str = ''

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

    #: when it was made: 'average', 'sum' or 'cross terms'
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
        return (f'{count_of(self.frequencies.size, "line")} from '
                f'{hertz(self.frequencies[0], self.frequencies[-1])} were not {was} '
                f'after the {self.stage} '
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
                             f'{count_of(len(self.rows), "row")} by '
                             f'{count_of(len(self.columns), "column")}')
        if not np.isfinite(t).all():
            raise ValueError('the transformation holds a value that is not a number')
        for what, names in (('row', self.rows), ('column', self.columns)):
            if len(set(names)) != len(names) or not all(str(x).strip() for x in names):
                raise ValueError(f'each {what} of the transformation needs a name of its own')
        rank = int(np.linalg.matrix_rank(t)) if t.size else 0
        if not t.size or rank < t.shape[0]:
            raise ValueError(f'the transformation has rank {rank} and '
                             f'{count_of(t.shape[0], "row")}; each '
                             'row must be a combination the others do not give')
        object.__setattr__(self, 'matrix', t)


@dataclass(frozen=True, eq=False)
class ReferenceMatrix:
    """A derived reference and everything it rests on.

    `matrix` is lines x n x n, conj(X_a)·X_b, in `units` (one per channel)
    squared per hertz, on the lines of the band alone. `highest` is the
    largest of the records' autospectra at each line, lines x n, and
    `average` the records' weighted average before anything was changed, or
    their damage-weighted sum by that method;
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
    #: per pair, how far the records' phases agree (`agreement_rows`); empty
    #: for one record or levels alone
    phase_agreement: tuple[dict[str, Any], ...] = ()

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
        # the two levels alone: every level again for each pair of a large matrix is most of
        # the time its pairs take
        return ordinary_coherence(self.matrix[:, i, i], self.matrix[:, j, j],
                                  self.matrix[:, i, j])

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
        head = (f'{count_of(len(self.channels), "channel")}, '
                f'{count_of(self.frequencies.size, "line")} from '
                f'{hertz(self.frequencies[0], self.frequencies[-1])}; {self.standing}; '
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

        It is Hermitian to the last digit. It has no place for the response
        transformation, which only the reference file carries. With cross
        terms 'none' the pairs are left out, which is how a specification
        says nothing was asked of them.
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
        # one half written from the other, so that rounding leaves no pair that is not one term
        low, high = np.tril_indices(n, -1)
        matrix[:, low, high] = matrix[:, high, low].conj()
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
CROSS_SUM = "the coherence and phase of the records' damage-weighted sum"
CROSS_NONE = 'none (levels only)'
CROSS_INDEPENDENT = 'independent drives (the response to uncorrelated drives)'
CROSS_CONSTANT = 'one coherence, {:g}, and phase, {:g} degrees, entered for every pair'
CROSS_MEASURED = 'the coherence and phase of the measured matrix named'
#: how the constant fill says what the nearest motion has, where none has what was entered
CROSS_NEAREST = ('; no motion has them at {}, where the nearest that one has is taken: coherence {}, '
                 'phase {}')
CROSS_BUZZ = "buzz test (the coherence and phase of the laboratory's own low-level run)"
#: what the two fills read from FRFs or a low-level run compute, and that their names are not
#: used one way
FILLS_ARE = (
    'Independent drives here reads the FRFs named, measured or modeled, finds at each line the '
    'uncorrelated drives that come nearest the specified levels, and takes the coherence and phase '
    'of the response to those drives. The buzz test here takes the coherence and phase of the '
    "laboratory's own low-level run: its measured matrix, or the response through the FRFs named to "
    'uncorrelated drives, equal unless a density is given for each, whatever the specified levels '
    'are. Published work uses the two names in more than one way, so go by these descriptions and '
    'not by the names')
#: what the buzz test is worth, said wherever it is used
BUZZ_HOLDS = ('the buzz test is offered for its simplicity and its published use. With a laboratory '
              "mounting like the field's it did better than no cross terms in simulation on two model "
              'families, at every regularized or truncated drive estimate tried, by an amount that '
              'depended on the drive estimate. The gain shrinks as the mounting departs from the '
              "field's")
#: and how another fill compared with it, said where the fills are
BUZZ_BESIDE = ('In the same simulations minimum drive did better with a truncated inverse, an '
               'exploratory result')
#: which fill the project recommends where only levels are known, said by the
#: guide, the help and Suggest
CROSS_READING = (
    "Where a low-level run is available, take the buzz test: the laboratory's own low-level "
    'coherence and phase. Where none is, minimum drive is the fallback. Never complete the matrix '
    "with zero by default. This is this project's reading of simulated results, not a tested "
    'procedure. How well either does depends on the drive estimate, so the FRFs or the run used are '
    'recorded and printed beside the cross terms.')
#: what the project recommends for events of different level, said by the guide
#: and the help
COMBINE_READING = (
    'Where events differ in level, run them in turn where the controller and the schedule allow. In '
    'one run, that needs a controller that can change its reference during the run, and whether it '
    'is accepted is for the program to settle. Otherwise take their damage-weighted sum as the single specification, with its excess stated. '
    'Damage axis by axis is not offered as a default. This is this project\'s reading of '
    'simulated results, not a tested procedure.')
CROSS_MINIMUM = ('minimum drive (the response to the least total drive power that gives the '
                 'levels)')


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


def channel_pattern(matrix: Any) -> tuple[np.ndarray, np.ndarray]:
    """The channel pattern that carries the most of each matrix, (..., n),
    and the matrix's eigenvalues, smallest first, (..., n).

    A matrix here holds conj(X_a)·X_b, so one motion x of all the channels
    has the matrix conj(x) x^T, whose eigenvector is conj(x). The pattern
    returned is the conjugate of the leading eigenvector times the root of
    its eigenvalue: x itself, the phase of each entry its lead, up to one
    phase common to all, which no matrix holds. Where the largest
    eigenvalue is repeated no one pattern leads, and the eigenvalues say
    so."""
    values, vectors = np.linalg.eigh(np.asarray(matrix))
    return np.conj(vectors[..., -1]) * np.sqrt(np.maximum(values[..., -1:], 0.0)), values


def column_pattern(column: Any) -> np.ndarray:
    """The channel pattern one reference's column of a matrix holds: the
    records conj(X_a)·X_b of each channel a against the one b, conjugated, so
    the phase of each is its lead over the reference (`channel_pattern` for
    the whole matrix). The magnitudes are the records' own."""
    return np.conj(np.asarray(column))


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
                raise ValueError(f'no line of the reference is from {hertz(low, high)}')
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
    #: the mean resultant length of each pair's phase over the records,
    #: lines x n x n, not a number where a record's phase is only noise;
    #: None for one record
    phase_lengths: np.ndarray | None = None
    #: the pairs an event's records disagree on the coherence of, by event
    #: (`_coherence_spreads`)
    coherence_apart: tuple[tuple[str, int, tuple[dict[str, Any], ...]], ...] = ()


def combined_source(sources: Sequence[str | None]) -> str | None:
    """Simulated when any source is; hardware only when every one is."""
    if any(s == SIM for s in sources):
        return SIM
    return HARDWARE if sources and all(s == HARDWARE for s in sources) else None


def _timed(records: Sequence[RecordMatrix]) -> list[RecordMatrix]:
    """The records weighted by time where every one gives its event's: the
    event's time, divided over its records by their weights."""
    records = list(records)
    if not records or any(r.event_weight is None for r in records):
        return records
    totals: dict[Any, float] = {}
    for k, r in enumerate(records):
        totals[r.event or k] = totals.get(r.event or k, 0.0) + r.weight
    return [replace(r, weight=r.weight * r.event_weight / totals[r.event or k])  # type: ignore[operator]
            for k, r in enumerate(records)]


def combine(records: Sequence[RecordMatrix], band: tuple[float, float] | None = None,
            ticker: Ticker | None = None) -> Combined:
    """Check the records and take their weighted average.

    Where the records' phases differ, the averaged matrix shows less
    coherence than a typical record, and a reference rebuilt on it inherits
    that. `phase_lengths` says how far they agree: |sum w exp(i phase)| /
    sum w for each pair and line, one when every record has the same phase.
    It is read only where every record's coherence is above
    `coherence_threshold` at `COHERENCE_CONFIDENCE`, since the phase of an
    unrelated pair is a random number.

    Where every record gives its event's time (`RecordMatrix.event_weight`)
    the times are the weights, and an event's records divide its time by
    their own.

    `band` is the frequencies used; every line above 0 Hz when omitted.
    `ticker` is told as each record is read, and once for their average.
    Refused, with the record named: records on other lines, channels or
    units than the first; a value that is not a number; a matrix that is
    not Hermitian; an autospectrum at or below zero.
    """
    records = _timed(records)
    if not records:
        raise ValueError('no records given; a reference is derived from at least one')
    ticker = ticker or Ticker(None)
    ticker.add(len(records) + 1)
    first = records[0]
    f = first.frequencies
    keep = f > 0.0
    if band is not None:
        low, high = (float(v) for v in band)
        if not (np.isfinite(low) and np.isfinite(high) and 0.0 < low < high):
            raise ValueError(f'the band is from {hertz(low, high)}; type two frequencies above '
                             'zero, the lower first')
        if low < f[0] * (1 - 1e-9) or high > f[-1] * (1 + 1e-9):
            raise ValueError(f'the band {hertz(low, high)} reaches past the records\' '
                             f'lines, {hertz(f[0], f[-1])}')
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
                             f'{hertz(f[bad][0])}')
        d = _diagonal(m)
        if (d <= 0).any():
            line, i = np.argwhere(d <= 0)[0]
            raise ValueError(f'{name}: {r.channels[i]} has no level at {hertz(f[line])}; a dead '
                             'channel is not a measurement')
        reading = judge_lines(f, m, r.channels)
        if (reading.asymmetry > reading.tolerance).any():
            at = f[np.argmax(reading.asymmetry)]
            raise ValueError(f'{name} is not Hermitian at {hertz(at)}: a cross term is not the '
                             'conjugate of its mirror')
        checks.append(RecordCheck(name, r.averages, r.weight, reading, r.event,
                                  r.event_weight, r.known_event))
        if reading.failing.any():
            spans = ', '.join(hertz(a, b) for a, b in reading.bands())
            notes.append(f'{name} is not realizable at '
                         f'{count_of(int(reading.failing.sum()), "line")} '
                         f'({spans}), which a measured matrix should be; check its data')
        if r.averages < len(r.channels):
            notes.append(f'{name} has {r.averages:g} averages for '
                         f'{count_of(len(r.channels), "channel")}, '
                         'so its matrix is singular')
        matrices.append(0.5 * (m + np.conj(np.swapaxes(m, 1, 2))))
        ticker.tick()
    weights = np.array([r.weight for r in records])
    stack = np.asarray(matrices)
    average = np.tensordot(weights / weights.sum(), stack, axes=1)
    diagonals = np.asarray([_diagonal(m) for m in matrices])
    shares = weights[:, None, None] * diagonals
    counts = np.array([r.averages for r in records])[:, None, None]
    worth = shares.sum(axis=0) ** 2 / (shares ** 2 / counts).sum(axis=0)
    lengths = _phase_lengths(stack, diagonals, weights, [r.averages for r in records])
    apart = _coherence_spreads(f, stack, diagonals, first.channels,
                               [r.event or r.known_event for r in records])
    ticker.tick()
    return Combined(f, first.channels, first.unit, diagonals, average, worth, tuple(checks),
                    combined_source([r.source for r in records]), tuple(notes), lengths,
                    apart)


def _phase_lengths(matrices: np.ndarray, diagonals: np.ndarray, weights: np.ndarray,
                   averages: Sequence[float]) -> np.ndarray | None:
    """`Combined.phase_lengths`, of matrices records x lines x n x n."""
    if len(matrices) < 2:
        return None
    size = np.abs(matrices)
    coherence = size ** 2 / (diagonals[:, :, :, None] * diagonals[:, :, None, :])
    least = coherence_threshold(np.asarray(averages))[:, None, None, None]
    read = ((coherence > least) & (size > 0)).all(axis=0)
    turns = np.divide(matrices, size, out=np.zeros_like(matrices), where=size > 0)
    lengths = np.abs(np.tensordot(weights / weights.sum(), turns, axes=1))
    return np.where(read, np.minimum(lengths, 1.0), np.nan)


def _coherence_spreads(f: np.ndarray, matrices: np.ndarray, diagonals: np.ndarray,
                       channels: Sequence[str], events: Sequence[str]
                       ) -> tuple[tuple[str, int, tuple[dict[str, Any], ...]], ...]:
    """(event, its records, a row per pair) of every event whose records are
    more than `COHERENCE_SPREAD` apart in the coherence of a pair at a line:
    the largest less the smallest over the records. Records that name no
    event are taken as of one. A row has the `pair`, the largest `spread`, the
    line it is at, `at_hz`, the `smallest` and `largest` coherence there, how
    many `lines` are apart, and their `bands`."""
    out = []
    for event in dict.fromkeys(events):
        mine = [k for k, each in enumerate(events) if each == event]
        if len(mine) < 2:
            continue
        rows = []
        for i in range(len(channels)):
            for j in range(i + 1, len(channels)):
                held = np.minimum(np.abs(matrices[mine, :, i, j]) ** 2
                                  / (diagonals[mine, :, i] * diagonals[mine, :, j]), 1.0)
                least, most = held.min(axis=0), held.max(axis=0)
                over = most - least > COHERENCE_SPREAD * (1 + 1e-9)
                if not over.any():
                    continue
                k = int(np.argmax(most - least))
                edges = np.flatnonzero(np.diff(np.concatenate([[False], over, [False]])))
                rows.append({'pair': (channels[i], channels[j]),
                             'spread': float(most[k] - least[k]), 'at_hz': float(f[k]),
                             'smallest': float(least[k]), 'largest': float(most[k]),
                             'lines': int(over.sum()),
                             'bands': tuple((float(f[a]), float(f[b - 1]))
                                            for a, b in edges.reshape(-1, 2))})
        if rows:
            out.append((event, len(mine), tuple(rows)))
    return tuple(out)


def _disagreeing(c: Combined) -> list[dict[str, Any]]:
    """A finding for each event whose records disagree on coherence, with a
    row per pair (`_coherence_spreads`). The spread across the records is
    stated, and nothing is worked out from it."""
    out = []
    for event, records, rows in c.coherence_apart:
        worst = max(rows, key=lambda row: row['spread'])
        whose = f'the {records} records' + (f' of {event}' if event else '')
        out.append({
            'kind': 'coherence_disagrees',
            'where': {'pairs': [row['pair'] for row in rows], 'event': event,
                      'bands': _together([band for row in rows for band in row['bands']])},
            'size': {'spread': worst['spread'], 'limit': COHERENCE_SPREAD, 'records': records,
                     'pairs': [{**row, 'records': records} for row in rows]},
            'effect': f'{whose} have coherences from {worst["smallest"]:.2f} to '
                      f'{worst["largest"]:.2f} between {" and ".join(worst["pair"])} at '
                      f'{hertz(worst["at_hz"])}, where they are farthest apart. The reference '
                      'has one coherence there, made from their average. A look is asked for where '
                      f'the largest less the smallest is over {COHERENCE_SPREAD:g}, a size of this '
                      "project's own. Records of few averages differ by scatter alone, so read it "
                      'beside their averages',
            'default_action': 'keep', 'actions': ['keep', 'add_records'], 'person_only': False})
    return out


def _together(bands: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Bands as they cover the lines: those that overlap are one."""
    out: list[tuple[float, float]] = []
    for low, high in sorted(bands):
        if out and low <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], high))
        else:
            out.append((low, high))
    return out


def agreement_rows(c: Combined) -> tuple[dict[str, Any], ...]:
    """A row per pair of `Combined.phase_lengths` over the band: the `pair`,
    the `mean`, the `least` and the line it is at, `at_hz`, and the `lines`
    read. The three are None for a pair no line of which could be read."""
    if c.phase_lengths is None:
        return ()
    rows = []
    for i in range(len(c.channels)):
        for j in range(i + 1, len(c.channels)):
            held = c.phase_lengths[:, i, j]
            read = np.isfinite(held)
            row: dict[str, Any] = {'pair': (c.channels[i], c.channels[j]), 'mean': None,
                                   'least': None, 'at_hz': None, 'lines': int(read.sum())}
            if read.any():
                k = int(np.nanargmin(held))
                row.update(mean=float(held[read].mean()), least=float(held[k]),
                           at_hz=float(c.frequencies[k]))
            rows.append(row)
    return tuple(rows)


#: a level rule: the combined records to (levels lines x n, one row of
#: words per channel, the settings to state, notes)
LevelRule = Callable[[Combined], tuple[np.ndarray, list[dict[str, Any]], dict[str, Any],
                                       list[str]]]


def _mean_square(f: np.ndarray, levels: np.ndarray) -> np.ndarray:
    """The area under densities at lines, lines last but one."""
    return np.tensordot(levels, np.gradient(f), axes=([-2], [0]))


def _checked_service(service_seconds: float, test_seconds: float, margin_db: float = 0.0
                     ) -> None:
    for name, value in (('service time', service_seconds), ('test time', test_seconds)):
        if not (np.isfinite(value) and value > 0):
            raise ValueError(f'the {name} is a positive number of seconds, not {value:g}')
    if not (np.isfinite(margin_db) and margin_db >= 0):
        raise ValueError(f'the margin is zero or more decibels, not {margin_db:g}')


def _capped(c: Combined, i: int, base: np.ndarray, asked: float, cap_db: float | None
            ) -> tuple[np.ndarray, bool, int]:
    """Channel `i`'s density `base` times `asked`, held to `cap_db` above
    the highest measured in both readings, or not held for None; whether
    the band's rms was held; and the lines held."""
    if cap_db is None:
        return asked * base, False, 0
    cap = 10.0 ** (cap_db / 10.0)
    mean = _mean_square(c.frequencies, base[:, None])[0]
    most = _mean_square(c.frequencies, c.diagonals)[:, i].max()
    highest = c.diagonals[:, :, i].max(axis=0)
    factor = min(asked, cap * most / mean)
    level = factor * base
    over = level > cap * highest * (1 + 1e-12)
    return (np.minimum(level, cap * highest),
            bool(factor < asked * (1 - 1e-12)), int(over.sum()))


def _over_highest(c: Combined, i: int, level: np.ndarray) -> dict[str, float]:
    """How far channel `i`'s density stands above its highest measured, in
    decibels, below zero where it is under: its rms over the band against the
    highest of the records, and the line where it is most."""
    highest = c.diagonals[:, :, i].max(axis=0)
    band = _mean_square(c.frequencies, np.column_stack([level, c.diagonals[:, :, i].T]))
    lines = np.full(level.size, -np.inf)
    there = (highest > 0) & (level > 0)
    lines[there] = 10.0 * np.log10(level[there] / highest[there])
    worst = int(np.argmax(lines))
    return {'over_highest_db': float(10.0 * np.log10(band[0] / band[1:].max())),
            'worst_line_over_highest_db': float(lines[worst]),
            'worst_line_over_highest_hz': float(c.frequencies[worst])}


def _farthest(lines: np.ndarray) -> int:
    """The line farthest from zero decibels: the first of those that differ by
    rounding alone, so that both methods name one."""
    return int(np.argmax(np.round(np.abs(lines), 9)))


def _by_event(checks: Sequence[RecordCheck], by_weight: bool = False
              ) -> tuple[tuple[str, ...], np.ndarray, np.ndarray]:
    """(the events' names, the share of each record in its event's average,
    events x records, and each event's share of the service time).

    An event's share is its own weight where the records give one, or the
    record's where every event has one record. With neither, the records'
    weights would make an event's time depend on how many were taken, which
    is refused, or taken as the average takes it when `by_weight`."""
    keys = [r.event or k for k, r in enumerate(checks)]
    each = list(dict.fromkeys(keys))
    names = tuple(checks[keys.index(key)].event or checks[keys.index(key)].label for key in each)
    weights = np.array([[r.weight if held == key else 0.0
                         for held, r in zip(keys, checks, strict=True)] for key in each])
    totals = weights.sum(axis=1)
    given = [{r.event_weight for held, r in zip(keys, checks, strict=True) if held == key}
             for key in each]
    for name, held in zip(names, given, strict=True):
        if len(held) > 1:
            raise ValueError(f'the records of {name} do not give it one time in service')
    own = [next(iter(held)) for held in given]
    if len(each) > 1 and all(value is not None for value in own):
        shares = np.array(own, dtype=float)
    elif by_weight or len(each) in (1, len(checks)):
        shares = totals
    else:
        raise ValueError('an event has several records, so their weights do not say how long it '
                         f'lasts: give the time in service of each of {", ".join(names)}')
    return names, weights / totals[:, None], shares / shares.sum()


def _equivalent(power: np.ndarray, exposures: np.ndarray, exponent: float) -> np.ndarray:
    """(sum (T_e / T) G_e^(b/2))^(2/b) of events' powers, events first, with
    `exposures` the T_e / T. From the largest, so that no power of a large
    exponent overflows."""
    most = power.max(axis=0)
    return most * (exposures @ (power / most) ** (exponent / 2.0)) ** (2.0 / exponent)


def _compared(c: Combined, i: int, summed: np.ndarray, annexed: np.ndarray, *, exponent: float,
              service_seconds: float, test_seconds: float) -> dict[str, float]:
    """How far one channel's damage-weighted level is over the annex
    method's, and each of them as delivered, its margin included, over the
    damage-equivalent level, in decibels: over the band, and at the line where
    it is farthest."""
    _names, within, shares = _by_event(c.checks, by_weight=True)
    exposures = shares * service_seconds / test_seconds
    events = within @ c.diagonals[:, :, i]
    level = _equivalent(events, exposures, exponent)
    over = _equivalent(_mean_square(c.frequencies, events[:, :, None])[:, 0], exposures, exponent)
    band = _mean_square(c.frequencies, np.stack([summed, annexed], axis=1))
    out = {}
    for key, lines, whole in (
            ('over_annex', summed / annexed, band[0] / band[1]),
            ('over_equivalent', summed / level, band[0] / over),
            ('annex_over_equivalent', annexed / level, band[1] / over)):
        lines = 10.0 * np.log10(lines)
        worst = _farthest(lines)
        out[f'{key}_db' if key.startswith('annex') else f'damage_weighted_{key}_db'
            ] = float(10.0 * np.log10(whole))
        out[f'worst_line_{key}_db'] = float(lines[worst])
        out[f'worst_line_{key}_hz'] = float(c.frequencies[worst])
    return out


def damage_shares(records: Sequence[RecordMatrix], exponent: float,
                  frequencies: np.ndarray | None = None) -> dict[str, dict[str, Any]]:
    """Each event's share of the damage the service does: its time by its rms
    to the power `exponent`, over that of them all.

    Parameters
    ----------
    records : sequence of RecordMatrix
        The records, as the sum of damage reads them; an event's are averaged.
    exponent : float
        The fatigue exponent, on the rms.
    frequencies : ndarray, optional
        The lines the rms is over; every line of the records when omitted.

    Returns
    -------
    dict of str to dict
        By event, `by_channel` its share at each control and `share` their
        mean. Empty for one event.
    """
    names, within, shares = _by_event(records, by_weight=True)  # type: ignore[arg-type]
    if len(names) < 2:
        return {}
    f = records[0].frequencies
    keep = np.ones(f.size, bool) if frequencies is None else np.isin(f, frequencies)
    keep = keep if keep.any() else np.ones(f.size, bool)
    levels = np.stack([np.real(np.diagonal(r.matrix, axis1=1, axis2=2))[keep] for r in records])
    power = _mean_square(f[keep], np.tensordot(within, levels, axes=1))
    done = shares[:, None] * (power / power.max(axis=0)) ** (exponent / 2.0)
    done = done / done.sum(axis=0)
    return {name: {'share': float(np.mean(row)), 'by_channel': {
        channel: float(value) for channel, value in zip(records[0].channels, row, strict=True)}}
        for name, row in zip(names, done, strict=True)}


def damage_factors(shares: Sequence[float], *, exponent: float, service_seconds: float,
                   test_seconds: float) -> tuple[np.ndarray, np.ndarray]:
    """(exposures in seconds, factors on the density) of events that divide
    the service time by `shares`: T_e and (T_e / T)^(2/b), b on the rms (see
    the module's text)."""
    _checked_service(service_seconds, test_seconds)
    held = np.asarray(shares, dtype=float)
    seconds = service_seconds * held / held.sum()
    return seconds, np.array([exaggeration(s / test_seconds, exponent) for s in seconds])


def annex_levels(*, exponent: float | Sequence[float], service_seconds: float,
                 test_seconds: float, margin_db: float,
                 accept_above_cap: str = '') -> LevelRule:
    """The level rule of `derive_annex`."""
    _checked_service(service_seconds, test_seconds, margin_db)
    reason = str(accept_above_cap).strip()

    def rule(c: Combined):
        n = len(c.channels)
        exponents = ([float(exponent)] * n if np.ndim(exponent) == 0
                     else [float(m) for m in exponent])       # type: ignore[union-attr]
        if len(exponents) != n:
            raise ValueError(f'{count_of(len(exponents), "exponent")} for {count_of(n, "channel")}')
        base = _diagonal(c.average)
        highest = c.diagonals.max(axis=0)
        mean = _mean_square(c.frequencies, base)
        most = _mean_square(c.frequencies, c.diagonals).max(axis=0)
        cap = 10.0 ** (CAP_DB / 10.0)
        out, rows, notes = np.empty_like(base), [], []
        _names, within, shares = _by_event(c.checks, by_weight=True)
        for i, m in enumerate(exponents):
            ratio = service_seconds / test_seconds
            compression = exaggeration(ratio, m)
            asked = compression * db_ratio(margin_db, what='a margin')
            factor = asked if reason else min(asked, cap * most[i] / mean[i])
            level = factor * base[:, i]
            over = level > cap * highest[:, i] * (1 + 1e-12)
            if not reason:
                level = np.minimum(level, cap * highest[:, i])
            out[:, i] = level
            reached = float(_mean_square(c.frequencies, level[:, None])[0])
            summed = damage_factors(
                shares, exponent=m, service_seconds=service_seconds,
                test_seconds=test_seconds)[1] @ within @ c.diagonals[:, :, i]
            margin = db_ratio(margin_db, what='a margin')
            held = _capped(c, i, summed, margin, None if reason else CAP_DB)[0]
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
                'lines_held_by_cap': 0 if reason else int(over.sum()),
                **_damage_shortfall(c, i, m),
                **_compared(c, i, margin * summed, level, exponent=m,
                            service_seconds=service_seconds, test_seconds=test_seconds),
                # the sum held as this level is, which tells whether the sum itself is any higher
                'sum_held_alike_over_annex_db': float(10 * np.log10(
                    _mean_square(c.frequencies, held[:, None])[0] / reached))})
            if reason and (over.any() or factor * mean[i] > cap * most[i] * (1 + 1e-12)):
                notes.append(f'{c.channels[i]} stands more than {CAP_DB:g} dB above its '
                             f'highest measured level, accepted: {reason}')
            elif not reason and (over.any() or factor < asked * (1 - 1e-12)):
                notes.append(f'{c.channels[i]} was held to {CAP_DB:g} dB above its highest '
                             'measured level, so it carries less than the compression and '
                             'margin asked for')
        if len(within) < len(c.checks):
            notes.append('the damage-equivalent level takes each event by the average of its '
                         'records, where a finding that the average is low in damage takes the '
                         'records one by one')
        weights = np.array([r.weight for r in c.checks])
        total = float(weights.sum())
        # weights that add up to one, or are each one, are shares and not times
        if not (np.isclose(total, service_seconds, rtol=1e-6) or np.isclose(total, 1.0)
                or np.all(weights == 1.0)):
            notes.append(f'the records\' weights total {total:g} and the service time is '
                         f'{lasting(service_seconds)}; if the weights are times in service, the '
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


def _damage_shortfall(c: Combined, i: int, exponent: float,
                      only: np.ndarray | None = None) -> dict[str, float]:
    """How far channel `i`'s averaged level is under the exponent-power mean
    of the records' levels, in decibels: over the band's rms, and at the line
    where it is most. Nothing for one record, which is its own average.
    Below zero for an exponent under 2, where the average reads high. Of the
    records `only` marks and their own average when given."""
    keep = np.ones(len(c.checks), dtype=bool) if only is None else only
    if keep.sum() < 2:
        return {}
    weights = np.array([r.weight for r in c.checks])[keep]
    shares = weights / weights.sum()

    def under(power: np.ndarray) -> np.ndarray:
        return 10.0 * np.log10(_equivalent(power, shares, exponent)
                               / np.tensordot(shares, power, axes=1))

    lines = under(c.diagonals[keep, :, i])
    worst = int(np.argmax(lines))
    return {'damage_shortfall_db':
                float(under(_mean_square(c.frequencies, c.diagonals[keep])[:, i])),
            'worst_line_shortfall_db': float(lines[worst]),
            'worst_line_hz': float(c.frequencies[worst])}


def events_of(records: Sequence[RecordMatrix | RecordCheck]) -> int:
    """How many events the records are of, one that names none being its own."""
    return len({r.event or r.known_event or k for k, r in enumerate(records)})


def _low_in_damage(c: Combined, rows: Sequence[dict[str, Any]], margin_db: float,
                   event: str = '', only: np.ndarray | None = None) -> list[dict[str, Any]]:
    """A finding for each channel whose average is under the exponent-power
    mean of the records by more than the scatter of an estimate accounts
    for. Of the records of one `event`, which `only` marks, when given."""
    out = []
    fewest = min(r.averages for k, r in enumerate(c.checks) if only is None or only[k])
    at_a_line = max(SHORTFALL_LOOK_DB,
                    float(10.0 * np.log10(1.0 + SHORTFALL_LINE_ERRORS / np.sqrt(fewest))))
    several = not event and events_of(c.checks) >= AVERAGE_EVENTS
    how = (f'{event}\'s records are averaged by weight before its exposure is applied' if event
           else 'the outline averages the records\' power by time and then applies the time ratio')
    for row in rows:
        overall, worst = row.get('damage_shortfall_db'), row.get('worst_line_shortfall_db')
        if overall is None or not (overall > SHORTFALL_LOOK_DB or worst > at_a_line):
            continue
        by_band = overall > SHORTFALL_LOOK_DB
        out.append({
            'kind': 'average_low_in_damage',
            'where': {'channel': row['channel'], 'frequency': row['worst_line_hz'],
                      **({'event': event} if event else {})},
            'size': {'shortfall_db': overall if by_band else worst,
                     'look_db': SHORTFALL_LOOK_DB if by_band else at_a_line,
                     'overall_db': overall, 'worst_line_db': worst, 'margin_db': margin_db,
                     'over': 'the band' if by_band else 'the worst line'},
            'effect': f'{how}. Against a record-by-record Miner sum at the exponent '
                      f'{row["exponent"]:g} the level is {overall:.2f} dB low over the band and '
                      f'{worst:.2f} dB at the worst line, {hertz(row["worst_line_hz"])}, because '
                      f'the records differ in level. Nothing was added for it; the margin asked '
                      f'for is {margin_db:g} dB' + (f'. {AVERAGE_DIFFERENT}' if several else ''),
            'default_action': 'keep', 'actions': ['keep', 'change_levels'],
            'person_only': False})
    return out


def _low_within_events(c: Combined, exponent: float, margin_db: float) -> list[dict[str, Any]]:
    """`_low_in_damage` of each event's own average, for the damage-weighted sum."""
    names, within, _shares = _by_event(c.checks)
    return [found for name, share in zip(names, within, strict=True)
            if (share > 0).sum() > 1
            for found in _low_in_damage(c, [
                {'channel': channel, 'exponent': exponent,
                 **_damage_shortfall(c, i, exponent, share > 0)}
                for i, channel in enumerate(c.channels)], margin_db, name, share > 0)]


def excess_in_damage(row: dict[str, Any]) -> float:
    """How far, in decibels over the band, the damage-weighted sum of a row of
    `levels` stands over the damage-equivalent level as it is delivered, after
    any hold, less the margin asked for: under it where a hold took more than
    the sum is over."""
    return float(row['damage_weighted_over_equivalent_db'] - row['margin_db'])


def _high_in_damage(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """A finding for each channel where the damage-weighted sum stands more
    than `EXCESS_LOOK_DB` over the damage-equivalent level over the band, less
    the margin asked for."""
    excess = excess_in_damage
    return [{
        'kind': 'sum_high_in_damage',
        'where': {'channel': row['channel'],
                  'frequency': row['worst_line_over_equivalent_hz']},
        'size': {'excess_db': excess(row),
                 'look_db': EXCESS_LOOK_DB,
                 'worst_line_db': row['worst_line_over_equivalent_db']},
        'effect': f'the damage-weighted sum is {excess(row):.2f} dB '
                  f'over the damage-equivalent level of {row["channel"]} over the band, less '
                  f'the margin asked for. A look is asked for above {EXCESS_LOOK_DB:g} dB, a size of '
                  'this project\'s own that equals the annex\'s cap on raising a level. The '
                  'excess grows with the number of events of similar level. It is ' + EXCESS_IS,
        'default_action': 'keep', 'actions': ['keep', 'change_levels'], 'person_only': False}
        for row in rows
        if excess(row) > EXCESS_LOOK_DB * (1 + 1e-9)]


def above_highest(row: Mapping[str, Any]) -> str:
    """How far a channel of a damage-weighted sum stands above its highest
    measured level, in words, from its row of `levels`."""
    band, line = row['over_highest_db'], row['worst_line_over_highest_db']
    return (f'{abs(band):.2f} dB {"below" if band < 0 else "above"} its highest measured level over the '
            f'band, and {abs(line):.2f} dB {"below" if line < 0 else "above"} it at its worst line, '
            f'{hertz(row["worst_line_over_highest_hz"])}')


def damage_weighted_levels(*, exponent: float, service_seconds: float, test_seconds: float,
                           margin_db: float, hold_db: float | None = None,
                           accept_above_cap: str = '') -> LevelRule:
    """The level rule of `derive_damage_weighted`, for the records combined by
    `damage_weighted_sum`. The rows have the annex method's names, and its
    changes are over the time-weighted average as there, so that the two
    read side by side."""
    _checked_service(service_seconds, test_seconds, margin_db)
    reason = str(accept_above_cap).strip()
    hold = checked_hold(hold_db)
    if reason and hold is not None:
        raise ValueError('a sum that is held is not let past the cap: give the hold or the reason, '
                         'not both')

    def rule(c: Combined):
        weights = np.array([r.weight for r in c.checks])
        margin = db_ratio(margin_db, what='a margin')
        base = _diagonal(c.average)
        time_mean = np.tensordot(weights / weights.sum(), c.diagonals, axes=1)
        out, rows, notes = np.empty_like(base), [], [PUBLISHED_ALTERNATIVE]

        def band(level: np.ndarray) -> float:
            return float(_mean_square(c.frequencies, level[:, None])[0])

        for i, name in enumerate(c.channels):
            level, held, lines = _capped(c, i, base[:, i], margin, hold)
            annexed = _capped(c, i, time_mean[:, i], margin * exaggeration(
                service_seconds / test_seconds, exponent), None if reason else CAP_DB)[0]
            above = _over_highest(c, i, level)
            mean, total, reached = band(time_mean[:, i]), band(base[:, i]), band(level)
            asked_db = float(10 * np.log10(total / mean)) + margin_db
            got_db = float(10 * np.log10(reached / mean))
            out[:, i] = level
            rows.append({
                'channel': name, 'exponent': checked_b(exponent),
                'average_rms': float(np.sqrt(mean)),
                'highest_record_rms': float(np.sqrt(
                    _mean_square(c.frequencies, c.diagonals)[:, i].max())),
                'compression_db': asked_db - margin_db, 'margin_db': float(margin_db),
                'overall_change_db': got_db, 'rms': float(np.sqrt(reached)),
                'held_by_overall_cap': held, 'lines_held_by_cap': lines, **above,
                **_compared(c, i, level, annexed, exponent=exponent,
                            service_seconds=service_seconds, test_seconds=test_seconds)})
            excess = rows[-1]['damage_weighted_over_equivalent_db']
            if reason:
                if above['worst_line_over_highest_db'] > CAP_DB * (1 + 1e-12):
                    notes.append(f'{name} stands more than {CAP_DB:g} dB above its highest measured '
                                 f'level, accepted: {reason}')
            elif held or lines:
                notes.append(f'{name} was held to {hold:g} dB above its highest measured level: '
                             f'{asked_db:.2f} dB over the records\' time-weighted average was '
                             f'asked for over the band, and {got_db:.2f} dB is delivered, '
                             f'{abs(excess):.2f} dB {"under" if excess < 0 else "over"} the '
                             'damage-equivalent level')
            elif hold is None:
                notes.append(f'{name} stands {above_highest(rows[-1])}, and is not held')
        count = len(_by_event(c.checks)[0])
        if count < len(c.checks):
            notes.append('the records of one event are averaged, and where that average reads low '
                         'in damage against the records, a finding names the event and the channel')
        if count > 1:
            most = 10 * (1 - 2 / exponent) * np.log10(count)
            notes.append(f'{count_of(count, "event")} of like damage would put the sum {most:.2f} '
                         f'dB over the '
                         'damage-equivalent level' + ('' if hold is None else ' before the hold')
                         + ', the most this many can')
        if margin_db > CAP_DB:
            notes.append(f'the margin is above {CAP_DB:g} dB')
        return out, rows, {
            'exponent': float(exponent), 'service_seconds': float(service_seconds),
            'test_seconds': float(test_seconds), 'margin_db': float(margin_db),
            'hold_db': hold, 'accept_above_cap': reason or None}, notes

    return rule


#: what a coverage stated for a matrix is a statement about
COVERAGE_HOLDS = ('the coverage stated holds at each control and each linear combination of them, one at '
                  'a time, and is not a statement about whole flights')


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
        # an envelope states no coverage: what it reaches is said of its count of records
        if limit.confidence is not None and limit.statistic != 'envelope':
            notes.append(COVERAGE_HOLDS)
        notes.append('no limit on the spread of coherence and phase between records is '
                     'claimed: the cross terms are the average')
        return out, rows, {'limit': rows[0]['limit'], 'rests_on': rows[0]['rests_on']}, notes

    return rule


def rebuild(c: Combined, method: str, rule: LevelRule, *,
            coherence_confidence: float | None = COHERENCE_CONFIDENCE,
            coherence_floor: float = 0.0,
            cross_bands: Sequence[tuple[float, float]] | None = None,
            repair: str = REPAIRS[0], ticker: Ticker | None = None) -> ReferenceMatrix:
    """D C D: the levels a rule gives, and the averaged coherency after the
    cross-term rules and their repairs. `ticker` is told as each is done."""
    if repair not in REPAIRS:
        raise ValueError(f'the repair is {" or ".join(map(repr, REPAIRS))}, not {repair!r}')
    ticker = ticker or Ticker(None)
    ticker.add(4)
    measured = coherency(c.average)
    summed = method == 'damage_weighted'
    c0, first = _repaired(c.frequencies, measured, c.channels, 'sum' if summed else 'average',
                          repair)
    ticker.tick()
    kept, zeroed, second = _with_cross_rules(
        c.frequencies, c0, measured, c.channels, c.averages, coherence_confidence,
        coherence_floor, cross_bands)
    ticker.tick()
    levels, rows, settings, notes = rule(c)
    ticker.tick()
    if repair == 'nearest':
        singular = np.linalg.eigvalsh(kept)[:, 0] < 0.5 * REDUCED_MARGIN
        if first or singular.any():
            notes.append('the nearest-matrix repair was asked for, which is not the annex\'s '
                         f'step: {count_of(int(singular.sum()), "line")} of the reference '
                         f'{agreeing(int(singular.sum()), "are")} not positive '
                         'definite')
    if summed:
        held = any(row['held_by_overall_cap'] or row['lines_held_by_cap'] for row in rows)
        notes.insert(0, _summed_said(settings['hold_db'] if held else None,
                                     bool(zeroed or first or second)))
    findings = (_low_in_damage(c, rows, settings['margin_db']) if method == 'annex'
                else [*_low_within_events(c, settings['exponent'], settings['margin_db']),
                      *_high_in_damage(rows)] if summed else [])
    findings = [*findings, *_disagreeing(c)]
    matrix = _congruence(kept, np.sqrt(levels))
    at = np.arange(len(c.channels))
    matrix[:, at, at] = levels
    ticker.tick()
    bands = (None if cross_bands is None
             else tuple((float(a), float(b)) for a, b in cross_bands))
    said = CROSS_SUM if summed else CROSS_AVERAGE
    if bands is not None:
        said += ' from ' + ', '.join(f'{hertz(a, b)}'
                                     for a, b in bands) + ', none outside'
    return ReferenceMatrix(
        c.frequencies, matrix, c.channels, c.units, method, said,
        {**settings, 'coherence_confidence': coherence_confidence,
         'coherence_floor': float(coherence_floor) or None, 'cross_bands': bands,
         'repair': repair},
        tuple(rows), c.source, c.checks, c.average, c.diagonals.max(axis=0),
        tuple(first + second), tuple(zeroed), (*c.notes, *notes), findings=tuple(findings),
        phase_agreement=agreement_rows(c))


# ---- the derivations -------------------------------------------------------

def derive_annex(records: Sequence[RecordMatrix], *, exponent: float | Sequence[float],
                 service_seconds: float, test_seconds: float, margin_db: float,
                 accept_above_cap: str = '', band: tuple[float, float] | None = None,
                 coherence_confidence: float | None = COHERENCE_CONFIDENCE,
                 coherence_floor: float = 0.0,
                 cross_bands: Sequence[tuple[float, float]] | None = None,
                 repair: str = REPAIRS[0],
                 ticker: Ticker | None = None) -> ReferenceMatrix:
    """A reference by the standard's outline (see the module's text).

    Every level change is applied to the whole matrix, with ordinary
    coherence and phase kept: the form of the outline's Step 10, and the
    annex's remark on its example. Step 8 read word for word would leave the
    cross-spectral terms alone, which for 3 dB asked delivers 1.46 dB at the
    median stress point on one simulated model and 2.76 dB on another
    (simulated, linear, a regularized drive estimate, more controls than
    drives).

    The outline averages the records' power by time and then applies the
    time ratio. That equals a record-by-record Miner sum only when the
    records have the same level, and reads low in damage otherwise. The
    shortfall is on each channel's row of `levels`, and is a finding from
    `SHORTFALL_LOOK_DB`. It is that of each control taken alone: the average
    also lowers coherence, and in simulation it read low in stress for events
    of equal level too (`AVERAGE_ALIKE`).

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
    ticker : Ticker, optional
        Told as the work goes on (`core.progress`).
    """
    rule = annex_levels(exponent=exponent, service_seconds=service_seconds,
                        test_seconds=test_seconds, margin_db=margin_db,
                        accept_above_cap=accept_above_cap)
    return rebuild(combine(records, band, ticker), 'annex', rule,
                   coherence_confidence=coherence_confidence,
                   coherence_floor=coherence_floor, cross_bands=cross_bands, repair=repair,
                   ticker=ticker)


def damage_weighted_sum(records: Sequence[RecordMatrix], *, exponent: float,
                        service_seconds: float, test_seconds: float,
                        band: tuple[float, float] | None = None,
                        ticker: Ticker | None = None) -> Combined:
    """The records combined as sum (T_e / T)^(2/b) S_e, S_e the weighted
    average of an event's records: `combine`'s result with that sum for its
    average, and its independent averages and phase agreement counted with
    those factors. A factor over the time-compression cap is refused, and so
    is an event whose time in service nothing gives."""
    if np.ndim(exponent):
        raise ValueError('the damage-weighted sum takes one fatigue exponent, since one factor '
                         'scales the whole matrix of an event')
    records = list(records)
    c = combine(records, band, ticker)
    names, within, shares = _by_event(c.checks)
    seconds, factors = damage_factors(shares, exponent=exponent, service_seconds=service_seconds,
                                      test_seconds=test_seconds)
    k = int(np.argmax(factors))
    if factors[k] > CAP['asd'] * (1.0 + 1e-9):
        raise ValueError(f'{names[k]}: its {lasting(seconds[k])} in {lasting(test_seconds)} raises '
                         f'its density {factors[k]:.3g} times, and no more than {CAP["asd"]:g} is '
                         f'taken; test for at least '
                         f'{lasting(seconds[k] / CAP["asd"] ** (exponent / 2))}')
    parts = combine([replace(r, weight=float(a), event_weight=None)
                     for r, a in zip(records, factors @ within, strict=True)], band, ticker)
    return replace(c, average=parts.average * factors.sum(), averages=parts.averages,
                   phase_lengths=parts.phase_lengths)


def combined_for(method: str, records: Sequence[RecordMatrix],
                 band: tuple[float, float] | None = None, **settings: Any) -> Combined:
    """The records combined as a method takes them: their damage-weighted sum
    by the `settings` of that method, their weighted average for any other."""
    if method != 'damage_weighted':
        return combine(records, band)
    return damage_weighted_sum(records, band=band, **{
        key: settings[key] for key in ('exponent', 'service_seconds', 'test_seconds')
        if key in settings})


def derive_damage_weighted(records: Sequence[RecordMatrix], *, exponent: float,
                           service_seconds: float, test_seconds: float, margin_db: float,
                           hold_db: float | None = None, accept_above_cap: str = '',
                           band: tuple[float, float] | None = None,
                           coherence_confidence: float | None = COHERENCE_CONFIDENCE,
                           coherence_floor: float = 0.0,
                           cross_bands: Sequence[tuple[float, float]] | None = None,
                           repair: str = REPAIRS[0],
                           ticker: Ticker | None = None) -> ReferenceMatrix:
    """The Damage-Weighted Sum of the Records: sum (T_e / T)^(2/b) S_e.

    It is not the procedure of MIL-STD-810H Method 527.2 Annex E. S_e is the
    weighted average of an event's records, so the answer does not depend on
    how many were taken. Where it is not held, no coherence rule has changed
    it and the fatigue exponent is 2 or more, it never gives less narrowband
    damage at any one linear response than running each event with its own
    matrix in the same setup. It does not make up for a mounting that differs
    from the field's. This holds when the exponent used is the material's
    own. In a test shorter than service, a larger exponent than the
    material's gives less damage than the events it replaces. It is not held
    above the highest measured level unless `hold_db` says so, and held it
    can give less. A laboratory's drive estimate can leave parts of the structure short
    under any rule. Its excess grows with the number of events of similar
    level, N^(1 - 2/b) in density for N events alike, and each channel's row
    of `levels` states it for the records at hand, as a difference in level
    at that control and not in stress; over `EXCESS_LOOK_DB` it is a finding. The
    module's text derives the factor from Miner's rule and says why the sum
    is positive semi-definite. The published
    alternative, as described in Proner and Mucchi (2026), adjusts the
    autospectra until the damage is equal, where this sum is simpler and errs
    high; it is not implemented here.

    Parameters
    ----------
    records : sequence of RecordMatrix
        The records, on one set of lines. An event's exposure T_e is its
        share of the service time by `event_weight`, or by the record's
        weight where every event has one record.
    exponent : float
        The fatigue exponent b on the rms, one for every channel; no default.
    service_seconds, test_seconds : float
        The events' time in service together, and the test's, T.
    margin_db : float
        The margin for variation between units, in decibels, on the whole
        matrix.
    hold_db : float, optional
        Hold each channel at this many decibels above its highest measured
        level, over the band and at each line; zero or more, and not held
        when omitted. The annex's own cap is `CAP_DB`.
    accept_above_cap : str, optional
        The reason a sum was let past the annex's cap, for one made when
        every sum was held at it. The sum is not held, as with no hold, and
        the notes say the reason. Not with `hold_db`.
    band, coherence_confidence, coherence_floor, cross_bands, repair, ticker
        As for `derive_annex`.
    """
    rule = damage_weighted_levels(
        exponent=exponent, service_seconds=service_seconds, test_seconds=test_seconds,
        margin_db=margin_db, hold_db=hold_db, accept_above_cap=accept_above_cap)
    c = damage_weighted_sum(records, exponent=exponent, service_seconds=service_seconds,
                            test_seconds=test_seconds, band=band, ticker=ticker)
    return rebuild(c, 'damage_weighted', rule, coherence_confidence=coherence_confidence,
                   coherence_floor=coherence_floor, cross_bands=cross_bands, repair=repair,
                   ticker=ticker)


def derive_limit_rebuild(records: Sequence[RecordMatrix], *, statistic: str = 'tolerance',
                         band: tuple[float, float] | None = None,
                         coherence_confidence: float | None = COHERENCE_CONFIDENCE,
                         coherence_floor: float = 0.0,
                         cross_bands: Sequence[tuple[float, float]] | None = None,
                         repair: str = REPAIRS[0], ticker: Ticker | None = None,
                         **limit: Any) -> ReferenceMatrix:
    """A reference with a statistical limit for its levels and the records'
    averaged coherence and phase: this project's own proposal, not standard
    practice, and the result says so (`proposed`, `standing`).

    `statistic` and `limit` (`coverage`, `confidence`, `k`, `sigma_db`) are
    `field_limit.field_limit`'s, with its defaults; the rest are
    `derive_annex`'s. The rebuild G = D C D is realizable whenever the
    average is, by the argument in the module's text. The records count
    alike in the limit, whatever their weights.

    A coverage stated holds at each control and each linear combination of
    them, one at a time. It is not a statement about whole flights. The
    rebuild is exact when the records differ by an overall level, and can
    fall short where the pattern between controls changes from one to the
    next. The count is of records, and records of one unit are not
    independent of one another.

    Where the records' phases differ, the averaged matrix shows less
    coherence than a typical record, and the reference rebuilt on it
    inherits that; `phase_agreement` on the result says where.
    """
    return rebuild(combine(records, band, ticker), 'limit_rebuild',
                   limit_levels(statistic=statistic, **limit),
                   coherence_confidence=coherence_confidence,
                   coherence_floor=coherence_floor, cross_bands=cross_bands, repair=repair,
                   ticker=ticker)


def derive(records: Sequence[RecordMatrix], method: str = 'annex',
           **settings: Any) -> ReferenceMatrix:
    """A reference by one of `METHODS`, with that method's settings."""
    if method not in METHODS:
        raise ValueError(f'unknown method {method!r}; one of ' + ', '.join(METHODS))
    return {'annex': derive_annex, 'limit_rebuild': derive_limit_rebuild,
            'damage_weighted': derive_damage_weighted}[method](records, **settings)


# ---- levels alone ----------------------------------------------------------

def _levels_and_response(levels: Any, frf: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The levels, lines x n, the response over the drives, lines x n x
    drives, and its squared magnitude; refused where a channel answers to no
    drive."""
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
    return y, h, power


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
    from scipy.optimize import nnls

    y, h, power = _levels_and_response(levels, frf)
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


def _adjoint(a: np.ndarray) -> np.ndarray:
    return np.conj(np.swapaxes(a, -1, -2))


def _centered(g: np.ndarray, multipliers: np.ndarray, barrier: np.ndarray, weight: np.ndarray,
              gap: float, tolerance: float, steps: int = 100, price: np.ndarray | None = None
              ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Newton's method, every line at once, on the dual of
    `minimum_drive_coherency` with a logarithmic barrier,

        maximize sum(l) - w/2 |l|^2 + mu log det(I - g^H diag(l) g),

    mu brought down to where the duality gap is `gap` of the cost. The drive
    matrix is mu (I - g^H diag(l) g)^-1, positive definite by its form.
    `price`, lines x drives x drives, stands in for I where the cost is
    trace(price S). Returns the multipliers, the drives and which lines
    converged."""
    lines, n, r = g.shape
    held, mu = multipliers.copy(), barrier.copy()
    drives = np.zeros((lines, r, r), dtype=np.complex128)
    converged = np.zeros(lines, dtype=bool)
    live, at = np.arange(lines), np.arange(n)
    price = np.broadcast_to(np.eye(r), (lines, r, r)) if price is None else price
    for _ in range(steps):
        values, vectors = np.linalg.eigh(
            price[live] - _adjoint(g[live]) @ (held[live][:, :, None] * g[live]))
        inside = values[:, 0] > 1e-15 * values[:, -1]
        live, values, vectors = live[inside], values[inside], vectors[inside]
        if not live.size:
            break
        x, m, w = held[live], mu[live], weight[live]
        root = vectors / np.sqrt(values)[:, None, :]
        moved = g[live] @ root
        k = moved @ _adjoint(moved)
        slope = 1.0 - w[:, None] * x - m[:, None] * _diagonal(k)
        curve = m[:, None, None] * np.abs(k) ** 2
        curve[:, at, at] += w[:, None]
        size = 1.0 / np.sqrt(curve[:, at, at])
        # a unit diagonal, and enough on it that rounding leaves it solvable
        scaled = curve * size[:, :, None] * size[:, None, :] + 1e-13 * np.eye(n)
        step = size * np.linalg.solve(scaled, (size * slope)[..., None])[..., 0]
        decrement = np.sqrt(np.maximum(np.einsum('ki,ki->k', slope, step), 0.0) / m)
        cost = (m * np.real(np.einsum('kia,kij,kja->k', np.conj(root), price[live], root))
                + 0.5 * w * np.sum(x ** 2, axis=1))
        near, last = decrement < 0.3, m * r <= gap * cost
        done = near & last & (np.abs(slope).max(axis=1) < tolerance)
        drives[live[done]] = (m[:, None, None] * (root @ _adjoint(root)))[done]
        converged[live[done]] = True
        # far from the center the step is as long as the concave cost rises
        # along it, found by bisection; near it, Newton's own
        turn = -np.linalg.eigvalsh(_adjoint(moved) @ (step[:, :, None] * moved))[:, ::-1]
        rise = step.sum(axis=1) - w * np.sum(x * step, axis=1)
        fall = w * np.sum(step ** 2, axis=1)
        low = np.zeros(live.size)
        high = np.where(turn[:, 0] < 0, 0.999 / np.maximum(-turn[:, 0], 1e-6), 1e6)
        for _halving in range(30):
            middle = 0.5 * (low + high)
            up = (rise - middle * fall
                  + m * np.sum(turn / (1.0 + middle[:, None] * turn), axis=1)) > 0
            low, high = np.where(up, middle, low), np.where(up, high, middle)
        held[live] = x + (np.where(near, 1.0, low) * ~done)[:, None] * step
        mu[live] = np.where(near & ~last, np.maximum(0.1 * m, 0.5 * gap * cost / r), m)
        live = live[~done]
        if not live.size:
            break
    return held, drives, converged


def _least_drives(g: np.ndarray, power: np.ndarray | None = None) -> np.ndarray:
    """The drive matrices of `minimum_drive_coherency`, lines x drives x
    drives, for the response over the root of each level, `g`; not a number at
    a line where the arithmetic gives out. `power` is a total drive power per
    line known to give the levels: the penalty is then small beside it."""
    lines, n, r = g.shape
    # in the least power any one channel needs by itself, a lower bound
    unit = (1.0 / np.sum(np.abs(g) ** 2, axis=2)).max(axis=1) if power is None else power
    g = g * np.sqrt(unit)[:, None, None]
    held, barrier = np.zeros((lines, n)), np.ones(lines)
    reached = np.zeros(lines, dtype=int)
    starts = [(held.copy(), barrier.copy())]
    live = np.arange(lines)
    for k, weight in enumerate(MISFIT_WEIGHTS):
        # each weight's answer, loosely, starts the next from well inside
        found, drives, good = _centered(g[live], held[live], barrier[live],
                                        np.full(live.size, weight), 0.1, np.inf)
        live, found, drives = live[good], found[good], drives[good]
        reached[live] = k
        held[live] = 0.9 * found
        barrier[live] = (np.real(np.einsum('kii->k', drives))
                         + 0.5 * weight * np.sum(found ** 2, axis=1)) / r
        starts.append((held.copy(), barrier.copy()))
    out = np.zeros((lines, r, r), dtype=np.complex128)
    left = np.arange(lines)
    weights = np.asarray(MISFIT_WEIGHTS)
    while left.size:
        # to a gap of 1e-7 of the cost; where rounding forbids it, to 1e-5,
        # with the levels within 1e-4 of the optimum's, 0.0005 dB
        for gap, tolerance in ((1e-7, 1e-6), (1e-5, 1e-4)):
            if left.size:
                begin = [np.stack([starts[reached[i]][part][i] for i in left])
                         for part in (0, 1)]
                _held, drives, good = _centered(g[left], begin[0], begin[1],
                                                weights[reached[left]], gap, tolerance)
                out[left[good]] = drives[good]
                left = left[~good]
        out[left[reached[left] == 0]] = np.nan
        left = left[reached[left] > 0]
        # a line whose arithmetic gives out is answered at a larger weight
        reached[left] -= 1
    return out * unit[:, None, None]


def _trace(drives: np.ndarray) -> np.ndarray:
    """The total drive power of each line."""
    return np.real(np.einsum('kii->k', drives))


def _least_response(g: np.ndarray, size: np.ndarray
                    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The drive matrices of `minimum_drive_coherency`, lines x drives x
    drives, where the response over the root of each level, `g`, has full row
    rank, the response to them, lines x n x n with ones on the diagonal, and
    which lines are shown to have the least power to 1 %; not a number at a
    line where the arithmetic gives out.

    Every response matrix R then has its drives, B R B^H with B the inverse of
    `g`, so R is what is solved for: the least trace(B^H B R) over the R with
    ones on the diagonal. Solved for the drives, a response near singular makes
    the numbers of the dual span the square of its condition, and the rounding
    hides the slope the solver has to bring to zero. Here R is of the size of
    the levels, and scaling it to them closes what rounding leaves.

    `size`, lines x drives, is each drive's own response. Where the units of the
    drives leave the least power too small a share of the cost's largest term
    for the arithmetic, R is the least with the drives scaled by it.

    What shows a power to be the least is the dual: no drives that give the
    levels take less than the sum of the multipliers, less the rounding of the
    cost's largest term. A least power under that rounding is not seen here:
    the drives give the levels, and their power bounds the least, for a solve
    in the drives."""
    lines, n, r = g.shape
    # an inverse by elimination comes out the same in any unit of a drive
    back = np.linalg.inv(g) if n == r else np.linalg.pinv(g, rcond=1e-15)
    out = np.full((lines, n, n), np.nan, dtype=np.complex128)
    left = np.arange(lines)
    ones = np.broadcast_to(np.eye(n, dtype=np.complex128), (lines, n, n))
    shown = np.zeros(lines, dtype=bool)
    for scaled in (back, size[:, :, None] * back):
        price = _adjoint(scaled) @ scaled
        price = price / np.real(np.einsum('kii->k', price))[:, None, None]
        for gap, tolerance in ((1e-7, 1e-6), (1e-5, 1e-4), (1e-3, 1e-2)):
            if left.size:
                held, found, good = _centered(ones[left], np.full((left.size, n), -1.0),
                                              np.ones(left.size), np.zeros(left.size), gap,
                                              tolerance, price=price[left])
                done = left[good]
                out[done] = coherency(found[good])
                if scaled is back:
                    cost = np.real(np.einsum('kij,kji->k', price[done], out[done]))
                    bound = held[good].sum(axis=1) - n ** 2 * np.finfo(float).eps
                    shown[done] = bound > 0.99 * cost
                left = left[~good]
    return back @ out @ _adjoint(back), out, shown


def minimum_drive_coherency(levels: np.ndarray, frf: np.ndarray
                            ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The coherency of the response to the least total drive power that
    gives the levels, lines x n x n (conj(X_a)·X_b), with the drives'
    cross-spectral matrices, lines x drives x drives in the same convention,
    and how far the response to them is from each level, in decibels, lines x
    n.

    **The problem.** At each line, with h_i the row of the response over the
    drives (`frf`, lines x n x drives) for channel i, y_i its level and S the
    drives' matrix, the response is conj(H) S H^T and

        minimize trace(S)  subject to  conj(h_i) S h_i^T = y_i for every i,
                                       S positive semi-definite.

    The cost and the constraints are linear in S and the set of positive
    semi-definite matrices is convex, so the problem is convex (a
    semidefinite program): a minimum found is the least over all drives,
    correlated or not. The trace adds the drives' powers in their own units.

    **How it is solved.** The levels are divided out, g_i = conj(h_i) /
    sqrt(y_i), and the constraints carried by a penalty,

        minimize trace(S) + |r|^2 / (2 w),   r_i = 1 - g_i S g_i^H,

    whose dual has one real number per control,

        maximize sum(l) - w |l|^2 / 2
        subject to  I - sum_i l_i g_i^H g_i  positive semi-definite,

    with r = w l at the optimum. Both always have an interior, reachable
    levels or not, so Newton's method with a logarithmic barrier solves the
    dual, and gives S = mu (I - sum_i l_i g_i^H g_i)^-1 and a bound on how far
    it is from the least. The weight w is taken down through
    `MISFIT_WEIGHTS`. As w goes to zero S goes to the least trace that gives
    the levels where some S does, and elsewhere to the least trace among the
    S with the least |r|. Those are the nearest drives, by the measure
    `independent_drive_coherency` uses. l_i is how fast the least power
    rises with the level i, so at the last w a level on which the power hangs
    so steeply that w l_i passes `LEVELS_MET_DB` reads as out of reach too:
    two channels all but alike asked for levels that are not.

    **The drives' units.** Drives in different units can make the least power
    many orders larger than any one channel's own, which the penalty would
    read as out of reach too, and so can a response near singular in any
    units. So a line missed is solved again. With no more controls than drives
    and none alike, every set of levels can be given, and the response matrix
    is solved for in place of the drives: the least trace(A R) over the R with
    the levels on the diagonal, A = (g g^H)^-1, by the same barrier. It has the
    levels by its form, and the units enter only through A. Elsewhere each
    drive is scaled by its own response, which the units do not change. Where
    either gives the levels they can be given. Unless the dual shows the power
    that takes to be the least, it then sets the size of the penalty and the
    least power is found in the drives' own units, or, where the arithmetic
    gives out, the answer had stands.
    Whether the levels can be given so does not hang on the units. The
    coherence and phase still do, since the power that is made least adds the
    drives in their units.

    **More controls than drives, and fewer.** With no more controls than
    drives and a response of full row rank, every set of levels can be given:
    each response matrix with that diagonal has its drives. With more, the
    response has to lie in what the drives span, and some levels cannot be
    given by any drives.

    **What to expect of it.** Some least S has a rank whose square is at most
    n, so three controls or fewer can be driven at the least by one motion,
    with every pair's coherence one. The cross terms hold for this response
    alone. For two controls the answer is the closed form for the phase that
    gives the least trace, as described in Smallwood (2007). For more, phases
    chosen pair by pair can leave no valid matrix, as described in Musella et
    al. (2018); this takes the whole matrix at once. Coletti, Davis and Schultz (2026) is described as
    choosing the drives by the misfit to the levels plus a penalty on the
    total drive, which is the penalized form above. The program with the
    levels held, and its solution here, are this project's own.
    """
    y, h, _power = _levels_and_response(levels, frf)
    g = np.conj(h) / np.sqrt(y)[:, :, None]

    def missed(drives: np.ndarray, of: np.ndarray) -> np.ndarray:
        levels_got = np.real(np.einsum('kia,kab,kib->ki', of, drives, np.conj(of)))
        with np.errstate(divide='ignore', invalid='ignore'):
            miss = np.abs(10 * np.log10(np.maximum(levels_got, 0.0))).max(axis=1)
        return ~(miss <= LEVELS_MET_DB)

    drives = _least_drives(g)
    solved = np.zeros(len(g), dtype=bool)
    between = np.empty((*y.shape, y.shape[1]), dtype=np.complex128)
    # whether the levels can be given is judged with each drive in the unit its
    # own response sets, which no unit of a drive changes
    size = np.sqrt(np.sum(np.abs(g) ** 2, axis=1))
    size = np.where(size > 0, size, 1.0)
    at = np.flatnonzero(missed(drives, g))
    if at.size:
        found = np.full((at.size, *drives.shape[1:]), np.nan, dtype=np.complex128)
        response = np.empty((at.size, *between.shape[1:]), dtype=np.complex128)
        full, shown = np.zeros(at.size, dtype=bool), np.zeros(at.size, dtype=bool)
        if g.shape[1] <= g.shape[2]:
            # as many drives as controls and none alike: every set of levels can
            # be given, so the response is solved for and the drives follow
            values = np.linalg.svd(g[at] / size[at, None, :], compute_uv=False)
            full = values[:, -1] > 1e-12 * values[:, 0]
            found[full], response[full], shown[full] = _least_response(g[at[full]], size[at[full]])
            full &= ~missed(found, g[at])
            shown &= full
        rest = at[~full]
        found[~full] = (_least_drives(g[rest] / size[rest, None, :])
                        / (size[rest, :, None] * size[rest, None, :]))
        met = ~missed(found, g[at])
        # they can: the least power in the drives' own units is under what this
        # takes. Not looked for where this is shown to be the least: drives of
        # less power are then only ones that use up `LEVELS_MET_DB`, which can
        # be worth a tenth of the power, and rounding decides which are found
        unsure = np.flatnonzero(met & ~shown)
        again = _trace(found[unsure])
        least = _least_drives(g[at[unsure]], again)
        better = (~missed(least, g[at[unsure]])
                  & (~full[unsure] | (_trace(least) < 0.99 * again)))
        taken = unsure[better]
        found[taken], full[taken] = least[better], False
        # they cannot: the nearest, from whichever solve has an answer
        keep = ~met & np.isfinite(drives[at]).all(axis=(1, 2))
        found[keep] = drives[at[keep]]
        drives[at] = found
        solved[at[full]], between[at[full]] = True, response[full]
    if not np.isfinite(drives).all():
        raise ValueError('the least drive could not be found at a line: the response is too '
                         'near singular there')
    response = np.conj(h) @ drives @ np.swapaxes(h, 1, 2)
    response = 0.5 * (response + _adjoint(response))
    reached = _diagonal(response)
    # the response solved for is positive definite by its form; what comes back
    # through the drives of a response near singular carries their rounding
    between[~solved] = coherency(response[~solved])
    return between, drives, 10 * np.log10(reached / y)


def buzz_test_coherency(frequencies: Any, channels: Sequence[str], *, frf: Any = None,
                        drive_levels: Any = None, low_level: Any = None,
                        called: str = 'low-level run') -> tuple[
        np.ndarray, np.ndarray, dict[str, Any], list[str]]:
    """The coherency of the channels in the laboratory's own low-level run,
    lines x n x n (conj(X_a)·X_b), with the lines it says nothing of a
    channel at, what was read, and what is said of it.

    The run is one of two. `low_level` is its measured matrix, lines x n x n.
    Or it is taken from the response over the drives H (`frf`, lines x n x
    drives) to uncorrelated drives of the densities `drive_levels`, one per
    drive and equal when omitted: conj(H) diag(d) H^T. Only their sizes
    against one another count, since C is that matrix scaled to a unit
    diagonal.

    **The levels are met exactly, and the result is realizable.** With D the
    diagonal of the roots of the levels, the reference is D C D. Its diagonal
    is the levels, since C's is one. For any z, z^H D C D z = (D z)^H C (D z),
    which is not below zero because C, a scaled spectral matrix, is positive
    semi-definite. The drives that give D C D are another matter: with more
    controls than drives there may be none.

    A channel with no response at a line has no cross terms there, and the
    other pairs keep theirs. A line whose matrix is not a number, or is one
    no motion has, has no cross terms at all. Both are named in the notes.

    `called` is what a refusal and a note call it.

    The use of a system identification or buzz test for the coherence and
    phase of a specification is as described in Schultz and Nelson (2022).
    """
    f, n = np.asarray(frequencies, dtype=float), len(channels)
    if (frf is None) == (low_level is None):
        raise ValueError('the buzz test needs the low-level run: the frequency response from the '
                         'drives to the channels, or the matrix measured in it, one of the two')
    if low_level is not None:
        if drive_levels is not None:
            raise ValueError('drive levels set nothing when the low-level run was measured')
        run = np.array(low_level, dtype=np.complex128)
        if run.shape != (f.size, n, n):
            raise ValueError(f'the low-level run is {run.shape}; it must be lines x channels x '
                             f'channels, {(f.size, n, n)}')
        read: dict[str, Any] = {'low_level_input': 'measured matrix', 'drive_levels': None}
        notes = [('the low-level run is a measured matrix, with the coherence of its own drives '
                  'and noise in it')]
    else:
        h = np.asarray(frf, dtype=np.complex128)
        if h.ndim != 3 or h.shape[:2] != (f.size, n) or not h.shape[2]:
            raise ValueError(f'the frequency response is {h.shape}; it must be lines x channels x '
                             f'drives, {(f.size, n)} first')
        d = np.ones(h.shape[2]) if drive_levels is None else np.asarray(drive_levels, dtype=float)
        if d.shape != (h.shape[2],):
            raise ValueError(f'{count_of(d.size, "drive level")} for '
                             f'{count_of(h.shape[2], "drive")}')
        if not np.isfinite(d).all() or (d < 0).any():
            raise ValueError('a drive level is a density: finite and not below zero')
        if not (d > 0).any():
            raise ValueError('one drive at least needs a level above zero')
        run = np.einsum('kia,a,kja->kij', np.conj(h), d, h)
        read = {'low_level_input': 'frequency response', 'drive_levels': d.tolist()}
        notes = ['the low-level run is the response to uncorrelated drives, '
                 + ('all equal, which is assumed' if drive_levels is None else
                    'their densities as ' + ' to '.join(f'{each:g}' for each in d))]
    at = np.arange(n)
    broken = ~np.isfinite(run).all(axis=(1, 2))
    run[broken] = 0.0
    still = ~(_diagonal(run) > 0)
    # a still channel has no cross terms, and a one on its diagonal lets the
    # rest be scaled
    run[np.broadcast_to(still[:, :, None] | still[:, None, :], run.shape)] = 0.0
    run[:, at, at] = np.where(still, 1.0, _diagonal(run))
    c = coherency(run)
    broken |= judge_lines(f, c, tuple(channels)).failing
    c[broken] = np.eye(n)
    still[broken] = False
    lost = broken[:, None] | still
    if lost.all(axis=0).any() or broken.all():
        k = int(np.argmax(lost.all(axis=0)))
        raise ValueError(f'the {called} has no line that says how {channels[k]} moves with '
                         'the others')

    def said(flags: np.ndarray) -> str:
        spans = ', '.join(hertz(a, b) for a, b in flagged_runs(f, flags))
        return f'{int(flags.sum())} of {count_of(f.size, "line")} ({spans})'

    for k in np.flatnonzero(still.any(axis=0)):
        notes.append(f'{channels[k]} does not respond in the {called} at {said(still[:, k])}: '
                     'its pairs have no cross terms there')
    if broken.any():
        notes.append(f'the {called} is not a matrix any motion has at {said(broken)}: there '
                     'are no cross terms there')
    return c, lost.any(axis=1), read, [*notes, BUZZ_HOLDS]


def _low_level_unusable(f: np.ndarray, lost: np.ndarray, called: str = 'low-level run') -> dict[str, Any]:
    """The finding for the lines the low-level run says too little at."""
    return {
        'kind': 'low_level_unusable',
        'where': {'bands': flagged_runs(f, lost), 'count': int(lost.sum()), 'of': int(f.size)},
        'size': {'share': float(lost.mean()), 'allowed': LOW_LEVEL_SHARE},
        'effect': f'the {called} cannot be used at {int(lost.sum())} of {count_of(f.size, "line")}, for a '
                  'control that does not respond or a matrix no motion has. The levels stand as '
                  'given, and the pairs concerned have no cross terms there',
        'default_action': 'none_there',
        'actions': ['none_there', 'change_setup'],
        'person_only': False}


def _misses(f: np.ndarray, y: np.ndarray, error: np.ndarray, missed: np.ndarray,
            channels: Sequence[str]) -> dict[str, dict[str, Any]]:
    """How far the nearest drives' response is from each control's level over
    the lines `missed`, decibels: at the worst line, and in rms over those
    lines. None where they leave the control still."""
    width = np.gradient(f)[missed]
    asked, got = y[missed], y[missed] * 10.0 ** (error[missed] / 10.0)
    out: dict[str, dict[str, Any]] = {}
    for k, name in enumerate(channels):
        at = int(np.argmax(np.abs(error[missed, k])))
        worst, power = float(error[missed, k][at]), float(width @ got[:, k])
        out[name] = {'worst_db': None if np.isinf(worst) else worst,
                     'frequency': float(f[missed][at]),
                     'band_rms_db': 10.0 * float(np.log10(power / (width @ asked[:, k])))
                     if power > 0 else None}
    return out


def _misses_said(controls: dict[str, dict[str, Any]]) -> list[str]:
    """`_misses` in words, a note per control."""
    def off(value: float | None) -> str:
        return 'left still' if value is None else f'off by {value:+.2f} dB'

    return [f'where the nearest drives do not give the levels, {name} is {off(each["worst_db"])} '
            f'at worst, at {hertz(each["frequency"])}, and '
            + ('left still' if each['band_rms_db'] is None else f'{each["band_rms_db"]:+.2f} dB')
            + ' in rms over those lines' for name, each in controls.items()]


def _out_of_reach(f: np.ndarray, y: np.ndarray, error: np.ndarray, channels: Sequence[str],
                  unmet: str, cross: str) -> dict[str, Any]:
    """The finding for the lines whose levels the drives of the fill `cross`
    do not give; `y` the levels and `error`, decibels, are lines x n. Only a
    person settles it, but where the nearest independent drives' cross terms
    are kept and they miss no level by over `NEAREST_DRIVES_DB`."""
    independent = cross == 'independent_drives'
    missed = np.abs(error).max(axis=1) > LEVELS_MET_DB
    line, i = np.unravel_index(int(np.argmax(np.abs(error))), error.shape)
    worst = float(error[line, i])
    far = (f'{channels[i]} at {hertz(f[line])} is left still' if np.isinf(worst) else
           f'{channels[i]} at {hertz(f[line])} is off by {worst:+.1f} dB')
    at = f'{int(missed.sum())} of {count_of(f.size, "line")}'
    done = ('the cross terms are none there' if unmet == 'none' else
            'the nearest independent drives\' cross terms were kept there and are approximate'
            if independent else
            'the cross terms there are those of the nearest such drives and are approximate')
    kept = independent and unmet == 'approximate'
    far_off = abs(worst) > NEAREST_DRIVES_DB
    if kept and far_off:
        done += (f', by drives more than {NEAREST_DRIVES_DB:g} dB off. A person has to accept '
                 'them')
    return {
        'kind': 'levels_out_of_reach',
        'where': {'channel': channels[i], 'frequency': float(f[line]),
                  'bands': flagged_runs(f, missed), 'count': int(missed.sum()),
                  'of': int(f.size)},
        'size': {'worst_db': None if np.isinf(worst) else worst, 'allowed_db': LEVELS_MET_DB,
                 'filled': 'none' if unmet == 'none' else 'independent' if independent else 'nearest',
                 **({'look_db': NEAREST_DRIVES_DB} if kept else {}),
                 'controls': _misses(f, y, error, missed, channels)},
        'effect': (f'independent drives of this setup cannot give the levels at {at}'
                   if independent else
                   f'no drives, correlated or not, of this setup can give the levels at {at}, '
                   'short of a drive power out of all proportion')
                  + f'; at worst {far}. The levels stand as given and {done}',
        'default_action': 'accept_approximate' if kept else 'none_there',
        'actions': ['none_there', 'accept_approximate' if independent else 'accept_by_name',
                    'change_levels', 'change_setup'],
        'person_only': far_off or not kept}


def check_levels(levels: Any) -> None:
    """Raise ValueError unless every channel has a level above zero at every
    line, which every fill of the cross terms needs."""
    y = np.asarray(levels, dtype=float)
    if not (np.isfinite(y).all() and (y > 0).all()):
        raise ValueError('every channel needs a level above zero at every line')


def _nearest_said(c: np.ndarray, repairs: Sequence[Repair], f: np.ndarray, turn: float) -> str:
    """The coherence and phase the constant fill gives at the lines no motion has what was
    entered, so that nobody reads what was entered as what results; '' where one has."""
    if not repairs:
        return ''
    at = np.isin(f, np.concatenate([np.asarray(each.frequencies) for each in repairs]))
    pairs = c[at][:, *np.triu_indices(c.shape[1], 1)]
    coherence = np.abs(pairs) ** 2
    # about the phase entered, so that a turn past 180 degrees splits no range
    phase = turn + np.degrees(np.angle(pairs * np.exp(-1j * np.radians(turn))))

    def between(values: np.ndarray, digits: int, unit: str) -> str:
        low, high = (f'{abs(v):.{digits}f}' if round(float(v), digits) == 0 else f'{v:.{digits}f}'
                     for v in (values.min(), values.max()))
        return (low if low == high else f'{low} to {high}') + unit
    where = 'every line' if at.all() else f'{int(at.sum())} of {count_of(f.size, "line")}'
    return CROSS_NEAREST.format(where, between(coherence, 2, ''), between(phase, 0, ' degrees'))


def from_levels(frequencies: Any, levels: Any, channels: Sequence[str], *,
                cross: str, frf: Any = None, unmet: str | None = None,
                drive_levels: Any = None, low_level: Any = None,
                coherence: float | None = None, phase_deg: float | None = None,
                unit: str | Sequence[str] = '',
                sources: Sequence[str | None] = ()) -> ReferenceMatrix:
    """A reference from autospectra alone.

    The reference's own levels are `levels` exactly, at every line and
    whatever fills the cross terms. Where the drives of a fill cannot give
    them, only the cross terms can come from the nearest drives, as their
    coherence and phase: no level those drives give is carried. How far they
    miss each control is in the finding `levels_out_of_reach` and the notes.
    With the independent drives' cross terms kept, the finding needs a person
    only past `NEAREST_DRIVES_DB` at the worst line.

    Parameters
    ----------
    frequencies, levels : array-like
        The lines above 0 Hz, and the densities, lines x channels.
    channels : sequence of str
        A name per channel.
    cross : str
        One of `CROSS_FILLS`: 'none', every cross term zero;
        'independent_drives', those of `independent_drive_coherency`;
        'minimum_drive', those of `minimum_drive_coherency`;
        'buzz_test', those of the laboratory's own low-level run
        (`buzz_test_coherency`), which meet the levels exactly;
        'measured', those of any other measured matrix, `low_level`, such as
        the field records' own, by the same arithmetic; or
        'constant', one coherence and phase entered for every pair. It has
        no default: it is a choice.
    frf : array-like, optional
        For the fills by drives and one of the two inputs of the buzz test,
        and refused otherwise: response over drive, lines x channels x
        drives, on the same lines.
    unmet : str, optional
        For the two fills by drives, and refused otherwise: one of `UNMET`,
        the cross terms at the lines where the fill's drives do not give the
        levels. When omitted, 'approximate' for the independent drives, the
        nearest drives' cross terms, and 'none' for the minimum drive.
    drive_levels : array-like, optional
        For the buzz test with `frf`: a density per drive, only their sizes
        against one another counting. Equal when omitted.
    low_level : array-like, optional
        For the buzz test, in place of `frf`: the matrix measured in the
        low-level run; for 'measured', the matrix. Lines x channels x channels, on the same lines.
    coherence, phase_deg : float, optional
        For 'constant', and refused otherwise: the ordinary coherence, from 0
        to 1, and the phase of the later channel of a pair against the
        earlier. No motion of three channels or more may have them, and the
        nearest realizable matrix is taken then, as a repair.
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
    check_levels(y)
    if (f <= 0).any():
        raise ValueError('a reference has no level at 0 Hz')
    findings: list[dict[str, Any]] = []
    notes: list[str] = []
    if cross not in CROSS_FILLS:
        raise ValueError(f'cross is {" or ".join(map(repr, CROSS_FILLS))}, not {cross!r}')
    if unmet is not None and unmet not in UNMET:
        raise ValueError(f'unmet is {" or ".join(map(repr, UNMET))}, not {unmet!r}')
    if cross == 'measured':
        if low_level is None:
            raise ValueError('the measured cross terms need the matrix they are measured in')
        if frf is not None or unmet is not None or drive_levels is not None:
            raise ValueError('the measured cross terms are read from a matrix alone')
    elif cross != 'buzz_test' and (drive_levels is not None or low_level is not None):
        raise ValueError('drive levels and a low-level run are read by the buzz test alone')
    settings: dict[str, Any] = {}
    repairs: list[Repair] = []
    if cross != 'constant' and (coherence is not None or phase_deg is not None):
        raise ValueError('a coherence and a phase are entered for the constant fill alone')
    if cross in ('none', 'constant'):
        for what, given in (('a frequency response', frf), ('unmet', unmet)):
            if given is not None:
                raise ValueError(f'{what} sets nothing when the cross terms are {cross}')
        c = np.broadcast_to(np.eye(n, dtype=np.complex128), (f.size, n, n)).copy()
        said = CROSS_NONE
    if cross == 'constant':
        if coherence is None or not 0.0 <= float(coherence) <= 1.0:
            raise ValueError('a constant coherence is a number from 0 to 1')
        turn = float(phase_deg or 0.0)
        if not np.isfinite(turn):
            raise ValueError('a constant phase is a number of degrees')
        upper = np.triu_indices(n, 1)
        term = np.sqrt(float(coherence)) * np.exp(1j * np.radians(turn))
        c[:, upper[0], upper[1]] = term
        c[:, upper[1], upper[0]] = np.conj(term)
        c, repairs = _repaired(f, c, channels, 'cross terms', 'nearest')
        settings = {'coherence': float(coherence), 'phase_deg': turn}
        said = CROSS_CONSTANT.format(float(coherence), turn) + _nearest_said(c, repairs, f, turn)
    elif cross == 'none':
        pass
    elif cross == 'measured':
        c, lost, _read, about = buzz_test_coherency(f, channels, low_level=low_level,
                                                    called='measured matrix')
        # what it opens and closes with is of a laboratory's run
        notes = about[1:-1]
        said = CROSS_MEASURED
        if lost.any():
            said += f', some or none at {int(lost.sum())} of {count_of(f.size, "line")} where it says too little'
        if lost.mean() > LOW_LEVEL_SHARE:
            findings.append(_low_level_unusable(f, lost, 'measured matrix'))
    elif cross == 'buzz_test':
        if unmet is not None:
            raise ValueError('unmet sets nothing for the buzz test, which meets every level')
        c, lost, settings, notes = buzz_test_coherency(
            f, channels, frf=frf, drive_levels=drive_levels, low_level=low_level)
        said = CROSS_BUZZ
        if lost.any():
            said += f', some or none at {int(lost.sum())} of {count_of(f.size, "line")} where it says too little'
        if lost.mean() > LOW_LEVEL_SHARE:
            findings.append(_low_level_unusable(f, lost))
    else:
        independent = cross == 'independent_drives'
        if frf is None:
            raise ValueError(f'{"independent drives need" if independent else "minimum drive needs"}'
                             ' the frequency response from the drives to the channels')
        unmet = unmet or ('approximate' if independent else 'none')
        c, _drives, error = (independent_drive_coherency if independent
                             else minimum_drive_coherency)(y, frf)
        said = CROSS_INDEPENDENT if independent else CROSS_MINIMUM
        missed = np.abs(error).max(axis=1) > LEVELS_MET_DB
        if missed.any():
            findings.append(_out_of_reach(f, y, error, channels, unmet, cross))
            if unmet == 'none':
                c[missed] = np.eye(n)
            else:
                notes += _misses_said(findings[-1]['size']['controls'])
            spans = ', '.join(hertz(a, b) for a, b in flagged_runs(f, missed))
            said = (CROSS_NONE if unmet == 'none' and missed.all() else
                    f'{said}, {unmet} at {int(missed.sum())} of {count_of(f.size, "line")} '
                    f'({spans}) where '
                    'they cannot give the levels')
        if not independent and n > 1 and not (unmet == 'none' and missed.all()):
            pairs = np.abs(c[:, *np.triu_indices(n, 1)]) ** 2
            if unmet == 'none':
                pairs = pairs[~missed]
            notes.append(f'the least drive gives the pairs a coherence of {np.median(pairs):.2f} '
                         'at the median. Its coherence and phase hold for this frequency '
                         'response alone')
    # the record's own checks on lines, names and units
    held = RecordMatrix(f, _congruence(c, np.sqrt(y)), tuple(channels), 1.0, 1.0,
                        unit if isinstance(unit, str) else tuple(unit))
    at = np.arange(n)
    held.matrix[:, at, at] = y
    return ReferenceMatrix(f, held.matrix, held.channels, held.unit, 'levels', said, settings,
                           source=combined_source(list(sources)), repairs=tuple(repairs),
                           notes=tuple(notes), findings=tuple(findings))
